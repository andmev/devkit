// devkit plugin for OpenCode v2 (tested against 2.4.5, package @opencode/plugin).
//
// Plugin API (https://opencode.ai/docs/build/plugins/server; source github.com/sst/opencode tag
// v2.4.5, packages/plugin/src/promise/{plugin,session,tool}.ts):
//   export default { id, setup: async (ctx) => cleanup? }
//   ctx.session.hook("prompt", e => ...)   e.prompt.text is mutable and is stored
//   ctx.session.hook("context", e => ...)  runs on EVERY model call; e.system.push({type:"text",
//                                          text}) is sent but not stored
//   ctx.tool.hook("execute.before", e => ...)  e.tool, e.input (mutable); throwing blocks the call
//   ctx.permission.hook("evaluate", e => ...)  e.action, e.resources (from OpenCode's scanner),
//                                          e.effect and e.message are mutable
//   ctx.location.directory                 the folder of the session
// There is no session start hook, so the session guide is added in the context hook.
//
// The plugin runs the devkit Python scripts: python3 <devkit root>/hooks/<script> --harness
// opencode (core/hooks/harness_io.py has the event format). Devkit root:
// <OPENCODE_CONFIG_DIR, else $XDG_CONFIG_HOME/opencode, else ~/.config/opencode>/devkit
// (an empty OPENCODE_CONFIG_DIR: see the failure policy below).
//   - session_guide.py: the guide text; read once per session and added to every context call.
//   - jev_prompt.py: the route line; appended to the prompt text.
//   - guards and project rules: <root>/rules.json (written by rules.py, format version 1):
//       {"version": 1, "projects": {"<realpath>": {"permissions": [{action, resource, effect}]}},
//        "global": {"permissions": [{action, resource, "effect": "deny"}]},
//        "guards": [{"matcher": "<Claude matcher>", "script": "<absolute path>"}]}
//     Guards run through `python3 <root>/hooks/harness_io.py guard <script> <matcher>`.
//     "global" holds the devkit global deny rules, which rules.py also writes to the OpenCode
//     config. The plugin enforces them too, because an agent's own permissions load after the
//     config rules and win (S/core/src/config/plugin/agent.ts): agents.build allowing
//     "shell *" would make a config deny of "git push *" useless.
//     Project and global rules cover only the tools in COVERED_TOOLS; guards run for all tools.
//   - jev_router.py: sets the model of a `subagent` call. The router answers haiku, sonnet or
//     opus; <root>/models.json maps these to "providerID/modelID" ({"haiku": "...", ...}).
//     Without a mapping the model stays unchanged (an invalid model would fail the call).
//
// Failure policy: the guide, the route line and the router fail open (a warning, the prompt and
// the tool go on). Guards and rules.json fail toward blocking (a guard that does not run, or a
// rules.json that cannot be read, blocks the tool call).
// OPENCODE_CONFIG_DIR set but empty: OpenCode uses the empty value (?? in S/util/src/global.ts:79;
// an empty path is the current folder), so devkit cannot know its root. The plugin warns once,
// skips the guide and the route line (fail open) and blocks every tool call, because its rules
// and guards cannot be read (fail toward blocking). install.py and rules.py stop on it too.
import { spawn, spawnSync } from "node:child_process"
import { readFileSync, readdirSync, realpathSync, statSync } from "node:fs"
import { homedir } from "node:os"
import { basename, dirname, isAbsolute, join, relative, sep } from "node:path"

const SHORT_TIMEOUT_MS = 8000
const GUARD_TIMEOUT_MS = 15000
const SESSION_CACHE_MAX = 500
// The first prompt of a subagent child session (S/core/src/tool/plugin/subagent.ts:168).
const SUBAGENT_PREAMBLE = "You are a subagent spawned by another session."
// Native OpenCode agents with mode subagent (S/core/src/plugin/agent.ts).
const NATIVE_SUBAGENTS = new Set(["general", "explore"])
// The OpenCode tool IDs that devkit project and global rules (rules.json) cover (user decision
// 2026-12-08). Every other tool (webfetch, websearch, subagent, skill, MCP tools) is left to
// OpenCode's native permissions. Guards still run for every tool. Keep in sync with
// _OC_PLUGIN_ACTIONS in core/hooks/rules.py.
export const COVERED_TOOLS = Object.freeze(new Set(["shell", "read", "write", "edit", "patch", "grep", "glob"]))

// Keep the text in sync with OPENCODE_EMPTY_CONFIG_DIR in core/hooks/devkitlib.py.
export const OPENCODE_EMPTY_CONFIG_DIR =
  "OPENCODE_CONFIG_DIR is set but empty. OpenCode uses an empty value as its config folder " +
  "(an empty path is the current folder); devkit cannot follow that safely. Unset " +
  "OPENCODE_CONFIG_DIR or set it to a folder."

/** The OpenCode config folder: OPENCODE_CONFIG_DIR, else $XDG_CONFIG_HOME/opencode, else
 * ~/.config/opencode. Throws when OPENCODE_CONFIG_DIR is set but empty. */
export function opencodeConfigDir(env = process.env) {
  if (env.OPENCODE_CONFIG_DIR === "") throw new Error(OPENCODE_EMPTY_CONFIG_DIR)
  return env.OPENCODE_CONFIG_DIR || join(env.XDG_CONFIG_HOME || join(env.HOME || homedir(), ".config"), "opencode")
}

export function devkitRoot(env = process.env) {
  return join(opencodeConfigDir(env), "devkit")
}

/** The hooks of a plugin that cannot find its devkit root: no guide, no route line, and every
 * tool call is blocked (the rules and guards cannot be read). */
async function rootlessSetup(ctx, why, warn) {
  const message = `devkit: ${why} devkit skips the guide and the route line and blocks every tool call.`
  warn(message)
  await ctx.tool.hook("execute.before", async () => {
    throw new Error(message)
  })
  if (typeof ctx?.permission?.hook === "function") {
    await ctx.permission.hook("evaluate", (e) => {
      if (!e) return
      e.effect = "deny"
      e.message = message
    })
  }
  return () => {}
}

/** Run a command, give it `input` on stdin. Never rejects: {code, stdout, stderr, error?}. */
export function runCommand(cmd, args, input, { timeoutMs = SHORT_TIMEOUT_MS, cwd } = {}) {
  return new Promise((resolve) => {
    let out = ""
    let err = ""
    let done = false
    const finish = (result) => {
      if (done) return
      done = true
      clearTimeout(timer)
      resolve(result)
    }
    let child
    try {
      child = spawn(cmd, args, { stdio: ["pipe", "pipe", "pipe"], cwd })
    } catch (error) {
      resolve({ code: -1, stdout: "", stderr: "", error: String(error) })
      return
    }
    const timer = setTimeout(() => {
      child.kill("SIGKILL")
      finish({ code: -2, stdout: out, stderr: err, error: `timeout after ${timeoutMs} ms` })
    }, timeoutMs)
    child.stdout.on("data", (d) => (out += d))
    child.stderr.on("data", (d) => (err += d))
    child.on("error", (error) => finish({ code: -1, stdout: out, stderr: err, error: String(error) }))
    child.on("close", (code) => finish({ code, stdout: out, stderr: err }))
    child.stdin.on("error", () => {})
    child.stdin.end(input)
  })
}

// ---- project rules (permissions of devkit/rules.json) ----------------------------------

/** Actions whose resources are file paths (S/core/src/permission/policy.ts pathActions). */
const PATH_ACTIONS = new Set(["read", "edit"])

/** OpenCode ignores case for path actions on macOS and Windows, because those volumes open
 * .ENV as .env (S/core/src/permission/policy.ts ignoresCase); other actions only on Windows. */
export function ignoresCase(action, platform = process.platform) {
  return PATH_ACTIONS.has(action) ? platform === "darwin" || platform === "win32" : platform === "win32"
}

/** OpenCode wildcard (packages/core/src/util/wildcard.ts): "*" any text, "?" one character; a
 * trailing " *" also matches nothing. */
export function wildcardMatches(pattern, text, ignoreCase = false) {
  const trailing = pattern.endsWith(" *")
  const body = trailing ? pattern.slice(0, -2) : pattern
  const re = body
    .split("")
    .map((c) => (c === "*" ? ".*" : c === "?" ? "." : c.replace(/[.+^${}()|[\]\\]/g, "\\$&")))
    .join("")
  return new RegExp(`^${re}${trailing ? "( .*)?" : ""}$`, ignoreCase ? "si" : "s").test(text)
}

/** The effect of the LAST rule that matches the action and the resource, or undefined. */
export function ruleEffect(permissions, action, resource, platform = process.platform) {
  let effect
  for (const rule of permissions) {
    if (
      wildcardMatches(rule.action, action) &&
      wildcardMatches(rule.resource, resource, ignoresCase(action, platform))
    ) {
      effect = rule.effect
    }
  }
  return effect
}

/** A path with an environment prefix, as OpenCode reads it with experimental.machines
 * (S/core/src/environment/path.ts parse): "local:/x" is /x on this server (file-access.ts
 * strips the prefix), "<machine>:/x" or "<machine>:~/x" is a path on another machine. Returns
 * {machine, rest} or undefined. */
export function machinePath(path) {
  if (typeof path !== "string") return undefined
  const m = /^([^/\\:]{2,}):(?=\/(?!\/)|~|[A-Za-z]:[\\/]|\\)/.exec(path)
  return m ? { machine: m[1], rest: path.slice(m[0].length) } : undefined
}

/** A tool input with the environment prefix removed from its paths, for the guards, which
 * check path text (local:/p/.env is /p/.env). Patch headers are written in the one form the
 * guard parser reads (no leading space; see patchHeaders). */
export function guardInput(tool, input) {
  if (!input || typeof input !== "object") return input ?? {}
  const strip = (p) => machinePath(p)?.rest ?? p
  const out = { ...input }
  // glob reads "undefined" and "null" as no path (S/core/src/tool/plugin/glob.ts).
  if (tool === "glob" && (out.path === "undefined" || out.path === "null" || out.path === "")) delete out.path
  if (typeof out.path === "string") out.path = strip(out.path)
  if (tool === "patch" && typeof out.patchText === "string")
    out.patchText = out.patchText
      .split("\n")
      .map((line) => {
        const h = patchHeader(line)
        return h?.path ? h.head + strip(h.path) : line
      })
      .join("\n")
  return out
}

function absolute(path, directory) {
  if (typeof path !== "string" || !path) return undefined
  if (path === "~") return homedir()
  if (path.startsWith("~/")) path = join(homedir(), path.slice(2))
  return path.startsWith("/") ? path : join(directory, path)
}

/** How OpenCode can read a path-like input (a file path, a shell workdir, a search folder):
 * {abs: [absolute paths], machine?}. With experimental.machines, "local:/x" is /x on this
 * server (S/core/src/file-access.ts strips the prefix); without it, it is a relative name, so
 * both forms are given, the native one first. "<machine>:/x" is a path on another machine:
 * {abs: [], machine: text}; devkit cannot map it, so callers block it while a deny or ask
 * rule of the action exists. Every caller uses this helper. */
export function pathForms(path, base) {
  if (typeof path !== "string" || !path) return { abs: [] }
  const env = machinePath(path)
  if (env && env.machine !== "local") return { abs: [], machine: path }
  const abs = []
  for (const form of env ? [env.rest, path] : [path]) {
    const a = absolute(form, base)
    if (a !== undefined && !abs.includes(a)) abs.push(a)
  }
  return { abs }
}

/** The folder of a session as OpenCode gives it, with a "local:" prefix removed. */
export function localDirectory(path) {
  const env = machinePath(path)
  return env && env.machine === "local" ? env.rest : path
}

/** realpath of a path that may not exist: the realpath of its nearest existing parent, plus
 * the rest (macOS /var -> /private/var). */
function realish(path) {
  let head = path
  const tail = []
  for (;;) {
    try {
      return join(realpathSync(head), ...tail)
    } catch {
      const parent = dirname(head)
      if (parent === head) return path
      tail.unshift(basename(head))
      head = parent
    }
  }
}

/** The absolute forms of one file path that rules must see: the realpath (the file that is
 * read or written), the lexical path as OpenCode resolves it (no symlink resolved), and the
 * lexical name in the real parent folder and in the real session folder (rules are keyed by
 * real checkout folders: /var/x/CLAUDE.md is also /private/var/x/CLAUDE.md). */
export function pathVariants(path, directory, realDir = realish(directory)) {
  const forms = [realish(path), join(realish(dirname(path)), basename(path))]
  if (inside(path, directory)) forms.push(join(realDir, relative(directory, path)))
  forms.push(path)
  return [...new Set(forms)]
}

function inside(path, folder) {
  return path === folder || path.startsWith(folder.endsWith(sep) ? folder : folder + sep)
}

/** The resource of an absolute path for a base folder, as OpenCode forms it
 * (S/core/src/file-access.ts resolve): a path inside the base is relative to it ("src/x.py",
 * "." for the folder itself); any other path stays absolute. */
export function pathResource(abs, base) {
  const rel = relative(base, abs)
  if (rel === "") return "."
  if (rel !== ".." && !rel.startsWith(".." + sep) && !isAbsolute(rel)) return rel
  return abs
}

/** The nearest folder at or above `dir` and inside `stop` that holds a .git entry: the
 * checkout or git worktree of a file. */
function gitRoot(dir, stop) {
  for (;;) {
    try {
      statSync(join(dir, ".git"))
      return dir
    } catch {}
    const parent = dirname(dir)
    if (dir === stop || parent === dir || !inside(parent, stop)) return undefined
    dir = parent
  }
}

const GIT_TIMEOUT_MS = 5000

/** The git dir that the .git file of a worktree root names (absolute), or undefined (a .git
 * folder, no .git entry, no gitdir line). */
function gitdirOf(top) {
  try {
    const m = /^gitdir:\s*(.+?)\s*$/m.exec(readFileSync(join(top, ".git"), "utf8"))
    return m ? (isAbsolute(m[1]) ? m[1] : join(top, m[1])) : undefined
  } catch {
    return undefined
  }
}

/** True when the .git entry of `top` is a file (a worktree or submodule link), not a folder. */
function isGitFile(top) {
  try {
    return statSync(join(top, ".git")).isFile()
  } catch {
    return false
  }
}

/** The roots of the git worktree that holds `dir`: {top, main} (realpaths; main is the main
 * checkout, the parent of --git-common-dir, as devkitlib.main_worktree_root), or undefined when
 * `dir` is not in a git worktree. Throws when git cannot answer. */
export function gitWorktreeRoots(dir, git = "git") {
  const near = gitRoot(dir, sep)
  if (!near) return undefined // no .git entry at or above: not in git
  // git runs in the folder of that .git entry: `dir` may be a file or a path that does not exist.
  const r = spawnSync(git, ["-C", near, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir"], {
    encoding: "utf8",
    timeout: GIT_TIMEOUT_MS,
    stdio: ["ignore", "pipe", "pipe"],
  })
  // "Not a git repository" means no project rules only for a .git folder. A .git file is a
  // worktree link: a stale or missing git dir must not drop the rules (fail toward blocking).
  if (r.status === 128 && /not a git repository/i.test(r.stderr ?? "") && !isGitFile(near)) return undefined
  if (r.error || r.status !== 0) throw new Error(String(r.error ?? (r.stderr || `exit ${r.status}`).trim()))
  const [top, common] = r.stdout.split("\n").map((l) => l.trim())
  if (!top || !common) throw new Error(`unexpected git output: ${JSON.stringify(r.stdout)}`)
  return { top: realish(top), main: realish(dirname(common)) }
}

/** The project rules with the keys of linked git worktrees outside their main checkout. A
 * folder or file path in `dirs` is mapped to its main checkout (roots(dir): {top, main} or
 * undefined); when that checkout is a key, its rules also apply under the worktree root, so
 * rule paths are relative to the worktree root (as project_rules_hook.py does for Kiro). A path
 * inside a key is skipped unless its nearest .git entry is strictly inside that key (a worktree
 * of another project in that checkout). A git error throws only while some key has rules (fail
 * toward blocking). */
export function worktreeProjects(projects, dirs, roots) {
  const keys = Object.keys(projects ?? {}).filter((k) => projects[k]?.permissions?.length)
  if (!keys.length) return projects
  let out = projects
  // Each path is checked lexically and as its realpath: /wt/.env may link outside /wt, and
  // the lexical /wt/.env is still a file of the worktree /wt.
  const forms = dirs.flatMap((d) => [realish(d), join(realish(dirname(d)), basename(d)), d])
  for (const realDir of new Set(forms)) {
    if (keys.some((k) => inside(realDir, k))) {
      // A nested worktree whose git dir is in <key>/.git is the key's own (exec Case B): the
      // key's rules already apply there. Any other nested .git entry is asked to git.
      const near = gitRoot(realDir, sep)
      const own = (k) => {
        const gd = gitdirOf(near)
        return gd !== undefined && inside(realish(gd), join(k, ".git"))
      }
      if (!near || !keys.some((k) => near !== k && inside(near, k) && !own(k))) continue
    }
    let found
    try {
      found = roots(realDir)
    } catch (error) {
      throw new Error(
        `devkit: git cannot read the worktree of ${realDir} (${error?.message ?? error}); project rules may apply there, so the tool call is blocked`,
      )
    }
    if (!found || found.top === found.main || !projects[found.main]?.permissions?.length) continue
    if (out[found.top]?.permissions?.length) continue // the worktree root has its own rules
    if (out === projects) out = { ...projects }
    out[found.top] = projects[found.main]
  }
  return out
}

// Patch headers that name a file (S/util/src/patch.ts parse): the parser trims each line
// before it tests the header, so " *** Add File: x" is a header too.
const PATCH_HEADS = ["*** Add File: ", "*** Delete File: ", "*** Update File: ", "*** Move to: "]
// A line close to a header (other spacing or case). OpenCode refuses it, so it writes nothing;
// devkit blocks it anyway while an edit deny or ask rule exists (fail toward blocking).
const PATCH_NEAR = /^\*+\s*(?:(?:add|update|delete)\s*file|move\s*to)\s*:/i

/** One patch line as OpenCode reads it: {head, path} for a file header, {head: "", path: ""}
 * for a header that devkit cannot map to a path, else undefined. */
function patchHeader(line) {
  const text = (line.endsWith("\r") ? line.slice(0, -1) : line).trim()
  const head = PATCH_HEADS.find((h) => text.startsWith(h))
  if (head) return { head, path: text.slice(head.length).trim() }
  if (PATCH_NEAR.test(text)) return { head: "", path: "" }
  return undefined
}

/** The files a patch names, as OpenCode's parser finds them, and the header lines that devkit
 * cannot map to a file: {paths, unmapped}. Every line is tested, body lines too: a body line
 * that looks like a header gives one more checked path, never one less. A heredoc wrapper
 * (patch.ts stripHeredoc) changes no header line. */
export function patchHeaders(text) {
  const paths = []
  const unmapped = []
  for (const line of String(text ?? "").split("\n")) {
    const h = patchHeader(line)
    if (!h) continue
    if (h.path) paths.push(h.path)
    else unmapped.push(line.trim())
  }
  return { paths, unmapped }
}

// ---- shell commands --------------------------------------------------------------------

// Words before the real command that only change how it runs (S/core/src/shell/scan.ts
// BASH_PRECOMMANDS, ZSH_PRECOMMANDS), plus common wrappers that run their arguments.
const PRECOMMANDS = new Set([
  "builtin", "command", "time", "!", "noglob", "nocorrect", "exec", "-",
  "nohup", "env", "sudo", "doas", "xargs", "nice", "timeout", "stdbuf", "ionice", "caffeinate", "setsid",
])
const SHELLS = new Set(["sh", "bash", "zsh", "dash", "ksh", "fish"])
// Reserved words that open, continue or close a compound command (if/then, while/do, for,
// select, fi, done, esac). The command after them runs, so they are removed from the front of
// a segment: "then git push" is the command "git push".
const KEYWORDS = new Set([
  "if", "then", "else", "elif", "fi", "do", "done", "while", "until", "for", "select", "esac",
])
// Words that start a construct this parser does not model (case bodies, coprocesses, function
// definitions). With a shell deny or ask rule, such a command is blocked.
const UNMODELLED_HEADS = new Set(["case", "coproc", "function"])
// Text forms this parser does not model: here-documents (the body is shell input), arithmetic
// (( )), and name() function definitions.
const UNMODELLED = [
  [/(?:^|[^<])<<(?!<)-?\s*["'\\]?[A-Za-z_]/, "here-document"],
  [/\(\(/, "arithmetic (( ))"],
  [/[A-Za-z_][\w.:-]*\s*\(\s*\)/, "function definition"],
]
const ASSIGNMENT = /^[A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]*\])?\+?=(?:"(?:\\.|[^"\\])*"|'[^']*'|\\.|[^\s"'])*(?:\s+|$)/

/** One simple command, as OpenCode keeps it for a permission resource: whitespace collapsed,
 * leading VAR=value words and precommands (env, command, exec, sudo, ...) removed. */
function simpleCommand(text) {
  let s = text.trim()
  for (;;) {
    const before = s
    const a = ASSIGNMENT.exec(s)
    if (a) s = s.slice(a[0].length)
    const word = /^\S+/.exec(s)?.[0]
    if (word && KEYWORDS.has(word)) s = s.slice(word.length).trimStart()
    else if (word && PRECOMMANDS.has(word)) {
      s = s.slice(word.length).trimStart()
      while (/^-\S*(\s+|$)/.test(s)) s = s.replace(/^-\S*\s*/, "") // its options
    }
    if (s === before) break
  }
  return s.replace(/\s+/g, " ").trim()
}

/** Why a command cannot be checked against shell rules, or undefined. OpenCode refuses such a
 * command when a shell deny rule exists (S/core/src/shell/permissions.ts UnverifiableError). */
function unverifiable(command, commands) {
  let depth = 0
  for (const c of command) {
    if (c === "(") depth++
    else if (c === ")" && --depth < 0) return "unbalanced parentheses"
  }
  if (depth !== 0) return "unbalanced parentheses"
  if ((command.match(/`/g) ?? []).length % 2) return "unbalanced backticks"
  for (const [re, what] of UNMODELLED) if (re.test(command)) return what
  for (const c of commands) {
    const words = c.split(" ")
    const name = words[0].replace(/["'\\]/g, "")
    if (UNMODELLED_HEADS.has(name)) return `${name} is not analyzed`
    if (name === "eval" || name === "source" || name === ".") return `dynamic execution (${name})`
    if (SHELLS.has(name.split("/").pop()) && words.slice(1).some((a) => /^-[A-Za-z]*c/.test(a)))
      return `dynamic execution (${name} -c)`
    if (name.startsWith("$")) return "a variable as the command"
  }
  return undefined
}

// ---- shell tokenizer: words as the shell reads them ------------------------------------

const ANSI_SIMPLE = { a: "\x07", b: "\b", e: "\x1b", E: "\x1b", f: "\f", n: "\n", r: "\r", t: "\t", v: "\v", "\\": "\\", "'": "'", '"': '"', "?": "?" }

/** The text of the body of an ANSI-C $'...' string (bash QUOTING: \n, \xHH, \NNN, \uHHHH, ...). */
export function ansiC(body) {
  let out = ""
  for (let i = 0; i < body.length; i++) {
    const c = body[i]
    if (c !== "\\" || i + 1 >= body.length) {
      out += c
      continue
    }
    const d = body[++i]
    let m
    if (d in ANSI_SIMPLE) out += ANSI_SIMPLE[d]
    else if ((m = /^[0-7]{1,3}/.exec(body.slice(i)))) {
      out += String.fromCharCode(parseInt(m[0], 8) & 0xff)
      i += m[0].length - 1
    } else if (d === "x" && (m = /^[0-9A-Fa-f]{1,2}/.exec(body.slice(i + 1)))) {
      out += String.fromCharCode(parseInt(m[0], 16))
      i += m[0].length
    } else if ((d === "u" || d === "U") && (m = /^[0-9A-Fa-f]+/.exec(body.slice(i + 1, i + 1 + (d === "u" ? 4 : 8))))) {
      const code = parseInt(m[0], 16)
      out += code <= 0x10ffff ? String.fromCodePoint(code) : "?"
      i += m[0].length
    } else if (d === "c" && i + 1 < body.length) out += String.fromCharCode(body.charCodeAt(++i) & 0x1f)
    else out += "\\" + d
    // bash ends the string at a NUL byte ($'push\0x' is "push").
    const nul = out.indexOf("\0")
    if (nul !== -1) return out.slice(0, nul)
  }
  return out
}

/**
 * Tokenize a shell command as bash reads it: quotes ('...', "...", $'...', $"..."), backslash
 * escapes, line continuations, comments, redirections (dropped with their targets: 2>/dev/null,
 * >out, &>f, 2>&1, <in), separators (; & | && || |& newline), { } groups and (...) subshells.
 * The commands inside $(...), `...`, <(...) and >(...) are listed too, and the word that holds
 * one is dynamic. Returns {commands, reasons}: each command is a list of words {val, pat,
 * dynamic, glob, brace, quoted, raw}: val is the text after quote removal (a dynamic part is
 * "*"), pat an OpenCode wildcard of what the word can be. reasons lists what the tokenizer does
 * not resolve (arithmetic, an open quote, a here-document, ...).
 */
export function tokenizeShell(src) {
  src = String(src ?? "")
  const commands = []
  const reasons = []
  const n = src.length
  let i = 0
  /** i is after an opener; read the list up to its ")" and step past it. */
  const nested = (open) => {
    if (parseList(")")) i++
    else reasons.push(`unbalanced ${open}`)
  }
  function parseList(close) {
    let words = []
    let word = null
    let redirect = false // the next word is a redirection target: dropped
    const fresh = () => ({ val: "", pat: "", bare: "", dynamic: false, glob: false, brace: false, quoted: false, start: i, raw: "" })
    const endWord = () => {
      if (!word) return
      word.raw = src.slice(word.start, i)
      word.brace = /\{[^{}]*(?:,|\.\.)[^{}]*\}/.test(word.bare)
      if (redirect) redirect = false
      else words.push(word)
      word = null
    }
    const endCommand = () => {
      endWord()
      if (words.length) commands.push(words)
      words = []
      redirect = false
    }
    const lit = (text, quoted) => {
      word ??= fresh()
      word.val += text
      word.pat += text
      word.bare += quoted ? "_".repeat(text.length) : text
      if (quoted) word.quoted = true
    }
    const dyn = () => {
      word ??= fresh()
      word.dynamic = true
      word.val += "*"
      word.pat += "*"
      word.bare += "_"
    }
    const sub = (text) => {
      const inner = tokenizeShell(text)
      commands.push(...inner.commands)
      reasons.push(...inner.reasons)
    }
    /** A $ form at i. inQuotes: inside "...". */
    const dollar = (inQuotes) => {
      const next = src[i + 1]
      if (next === "(" && src[i + 2] === "(") {
        reasons.push("arithmetic $(( ))")
        let depth = 0
        for (; i < n; i++) {
          if (src[i] === "(") depth++
          else if (src[i] === ")" && --depth === 0) break
        }
        i++
        dyn()
      } else if (next === "(") {
        i += 2
        nested("$(")
        dyn()
      } else if (next === "[") {
        reasons.push("arithmetic $[ ]")
        const end = src.indexOf("]", i)
        i = end < 0 ? n : end + 1
        dyn()
      } else if (next === "{") {
        const from = i
        let depth = 0
        for (; i < n; i++) {
          if (src[i] === "\\") i++
          else if (src[i] === "{") depth++
          else if (src[i] === "}" && --depth === 0) break
        }
        if (i >= n) reasons.push("unbalanced ${")
        if (/\$\(|`|<\(|>\(/.test(src.slice(from, i))) reasons.push("a command inside ${...}")
        i++
        dyn()
      } else if (next !== undefined && /[A-Za-z_]/.test(next)) {
        i += 2
        while (i < n && /\w/.test(src[i])) i++
        dyn()
      } else if (next !== undefined && /[0-9@*#?$!-]/.test(next)) {
        i += 2
        dyn()
      } else if (!inQuotes && next === "'") {
        let j = i + 2
        for (; j < n && src[j] !== "'"; j++) if (src[j] === "\\") j++
        if (j >= n) {
          reasons.push("unterminated $'")
          i = n
          return
        }
        lit(ansiC(src.slice(i + 2, j)), true)
        i = j + 1
      } else if (!inQuotes && next === '"') i++ // $"..." reads as "..."
      else {
        lit("$", inQuotes)
        i++
      }
    }
    const backtick = () => {
      let j = i + 1
      let inner = ""
      for (; j < n && src[j] !== "`"; j++) {
        if (src[j] === "\\" && j + 1 < n && "`\\$".includes(src[j + 1])) inner += src[++j]
        else inner += src[j]
      }
      if (j >= n) {
        reasons.push("unbalanced backticks")
        i = n
      } else i = j + 1
      sub(inner)
      dyn()
    }
    while (i < n) {
      const c = src[i]
      if (c === "\\") {
        if (src[i + 1] === "\n") i += 2
        else if (src[i + 1] === "\r" && src[i + 2] === "\n") i += 3
        else {
          lit(i + 1 < n ? src[i + 1] : "\\", true)
          i += 2
        }
      } else if (c === "'") {
        const end = src.indexOf("'", i + 1)
        if (end < 0) {
          reasons.push("unterminated '")
          i = n
        } else {
          lit(src.slice(i + 1, end), true)
          i = end + 1
        }
      } else if (c === '"') {
        word ??= fresh()
        word.quoted = true
        i++
        for (;;) {
          if (i >= n) {
            reasons.push('unterminated "')
            break
          }
          const d = src[i]
          if (d === '"') {
            i++
            break
          }
          if (d === "\\" && i + 1 < n && '$`"\\\n'.includes(src[i + 1])) {
            if (src[i + 1] !== "\n") lit(src[i + 1], true)
            i += 2
          } else if (d === "$") dollar(true)
          else if (d === "`") backtick()
          else {
            lit(d, true)
            i++
          }
        }
      } else if (c === "$") dollar(false)
      else if (c === "`") backtick()
      else if (c === " " || c === "\t" || c === "\r") {
        endWord()
        i++
      } else if (c === "#" && !word) {
        while (i < n && src[i] !== "\n") i++
      } else if ((c === "<" || c === ">") && src[i + 1] === "(") {
        i += 2
        nested(`${c}(`)
        dyn()
      } else if (c === "<" || c === ">" || (c === "&" && src[i + 1] === ">")) {
        // A redirection; an all-digit word right before it is its file descriptor.
        if (word && !word.quoted && !word.dynamic && /^\d+$/.test(src.slice(word.start, i))) word = null
        else endWord()
        const op = /^(?:&>>|&>|<<<|<<-|<<|<>|<&|>>|>\||>&|<|>)/.exec(src.slice(i))[0]
        if (op === "<<" || op === "<<-") reasons.push("here-document")
        i += op.length
        redirect = true
      } else if (c === ";" || c === "&" || c === "|" || c === "\n") {
        endCommand()
        i++
      } else if (c === "(") {
        if (word) reasons.push("( inside a word")
        endCommand()
        i++
        nested("(")
      } else if (c === ")") {
        if (close === ")") {
          endCommand()
          return true
        }
        reasons.push("unbalanced parentheses")
        endCommand()
        i++
      } else if (!word && (c === "{" || c === "}") && /[\s;&|]/.test(src[i + 1] ?? " ")) {
        endCommand() // the group words { and }
        i++
      } else if (c === "*" || c === "?") {
        lit(c, false)
        word.glob = true
        i++
      } else if (c === "[") {
        const end = src.indexOf("]", i + 2)
        const body = end < 0 ? "" : src.slice(i, end + 1)
        if (end > 0 && !/[\s;&|<>()'"`$\\]/.test(body)) {
          word ??= fresh()
          word.val += body
          word.pat += "?"
          word.bare += body
          word.glob = true
          i = end + 1
        } else {
          lit("[", false)
          i++
        }
      } else {
        lit(c, false)
        i++
      }
    }
    endCommand()
    return close === undefined
  }
  parseList(undefined)
  return { commands, reasons }
}

const ASSIGNMENT_WORD = /^[A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]*\])?\+?=/

/** The precommand name of a word ("/usr/bin/env" is env), or undefined. */
function precommand(w) {
  const name = w.val.includes("/") ? w.val.split("/").pop() : w.val
  return PRECOMMANDS.has(name) ? name : undefined
}

// Characters that env -S reads differently from the shell (\ escapes, ${VAR}, # comments) or
// that the shell tokenizer would read as operators: such a split string is not analyzed.
const ENV_SPLIT_UNSURE = /[\\$#;&|<>()`\n\r]/

/** The split string of an env option at words[k], or undefined when that word is no split
 * option. env -S STRING, -SSTRING, -iS STRING, --split-string=STRING, --split-string STRING
 * (and its unique prefixes --s, --sp, ...) split STRING into arguments that run as the command
 * (GNU and BSD env). Returns {word, value, next}: word is the word that holds the string (for
 * a dynamic check), next the index after the option. */
function envSplit(words, k) {
  const v = words[k].val
  if (v.startsWith("--")) {
    const [name, ...rest] = v.slice(2).split("=")
    if (!name || !"split-string".startsWith(name)) return undefined
    if (rest.length) return { word: words[k], value: rest.join("="), next: k + 1 }
    return { word: words[k + 1], value: words[k + 1]?.val, next: k + 2 }
  }
  const s = v.indexOf("S")
  if (!/^-[A-Za-z0-9]/.test(v) || s < 0) return undefined
  if (s + 1 < v.length) return { word: words[k], value: v.slice(s + 1), next: k + 1 }
  return { word: words[k + 1], value: words[k + 1]?.val, next: k + 2 }
}

/** The forms of one tokenized simple command that can run: leading VAR=value words, reserved
 * words and precommands (with their options) removed. After a precommand each later word is
 * also tried as the command (sudo -u root git push runs "git push"). Options that carry a
 * command are read as that command: env -S 'git push' is "git push"; a split string that
 * cannot be split as env does adds a reason to ctx.reasons. After xargs, a command also gets
 * arguments from stdin: ctx.patterns gets "<command word> *". */
function commandForms(words, ctx = { reasons: [], patterns: [] }, depth = 0) {
  let k = 0
  let firstPre = -1
  let xargs = false
  for (;;) {
    while (k < words.length && ASSIGNMENT_WORD.test(words[k].raw)) k++
    const w = words[k]
    if (!w || w.dynamic) break
    const pre = precommand(w)
    if (KEYWORDS.has(w.val) || w.val === "{" || w.val === "}") k++
    else if (pre) {
      if (firstPre < 0) firstPre = k
      if (pre === "xargs") xargs = true
      const envAt = k
      k++
      while (words[k] && words[k].val.startsWith("-")) {
        if (words[k].val === "--") {
          k++
          break
        }
        const split = pre === "env" ? envSplit(words, k) : undefined
        if (!split) {
          k++
          continue
        }
        if (!split.word || split.value === undefined) return [] // env -S without a string fails
        const inner = split.word.dynamic || ENV_SPLIT_UNSURE.test(split.value) ? undefined : tokenizeShell(split.value)
        if (!inner || inner.reasons.length || inner.commands.length > 1 || depth > 8) {
          ctx.reasons.push("env -S with a string that devkit cannot split")
          k = split.next
          continue
        }
        // The split words take the place of the option: env reads them as its own arguments
        // (more options, VAR=value, then the command), followed by the rest of the words.
        const nested = [words[envAt], ...(inner.commands[0] ?? []), ...words.slice(split.next)]
        return commandForms(nested, ctx, depth + 1)
      }
    } else break
  }
  const forms = [words.slice(k)]
  if (firstPre >= 0)
    for (let j = firstPre + 1; j < words.length; j++) {
      if (j !== k) forms.push(words.slice(j))
      // A later precommand (sudo -u me env -S '...') is read as one too.
      if (depth < 8 && !words[j].dynamic && precommand(words[j])) forms.push(...commandForms(words.slice(j), ctx, depth + 1))
    }
  const result = forms.filter((f) => f.length)
  if (xargs) for (const f of result) ctx.patterns.push(`${f[0].pat} *`)
  return result
}

/** The tokenized view of a command: {resources, patterns, reasons}. resources: each simple
 * command after quote removal, without redirections, assignments and precommands. patterns:
 * an OpenCode wildcard for each command with a dynamic or glob word ($X, $(...), *, ?, [..]):
 * a deny or ask rule that can match it blocks. reasons: forms that block when a shell deny or
 * ask rule exists (a dynamic or glob command word, brace expansion, arithmetic, eval, sh -c). */
export function tokenizedShell(text) {
  const { commands, reasons } = tokenizeShell(text)
  const resources = []
  const patterns = []
  for (const words of commands) {
    for (const form of commandForms(words, { reasons, patterns })) {
      const head = form[0]
      const name = head.val
      if (head.dynamic) reasons.push("a dynamic command word")
      else if (head.glob) reasons.push("a glob in the command word")
      if (form.some((w) => w.brace)) reasons.push("brace expansion")
      if (UNMODELLED_HEADS.has(name)) reasons.push(`${name} is not analyzed`)
      if (name === "eval" || name === "source" || name === ".") reasons.push(`dynamic execution (${name})`)
      if (SHELLS.has(name.split("/").pop()) && form.slice(1).some((w) => /^-[A-Za-z]*c/.test(w.val)))
        reasons.push(`dynamic execution (${name} -c)`)
      resources.push(form.map((w) => w.val).join(" "))
      if (form.some((w) => w.dynamic || w.glob)) patterns.push(form.map((w) => w.pat).join(" "))
    }
  }
  return { resources, patterns, reasons }
}

/** The shell resources of a command. Two views, both checked (an extra resource can only
 * block more):
 * - coarse: the whole text and every piece between separators, also inside $(...), backticks
 *   and (...) subshells, as OpenCode finds nested commands (S/core/src/shell/parse.ts), each
 *   also without quote characters;
 * - tokenized (tokenizedShell): quotes removed as the shell does ($'push' is push), and
 *   redirections, assignments and precommands removed (2>/dev/null git push is git push).
 * Returns {resources, patterns, reason}; reason is set when the command cannot be analyzed. */
export function shellResources(command) {
  const text = String(command ?? "").replace(/\\\r?\n/g, " ")
  const commands = text
    .split(/\$\(|<\(|>\(|[()`;&|\n{}]/)
    .map(simpleCommand)
    .filter(Boolean)
  const resources = new Set([text, text.replace(/\s+/g, " ").trim()])
  for (const c of commands) {
    resources.add(c)
    resources.add(simpleCommand(c.replace(/["'\\]/g, "")))
  }
  const tokens = tokenizedShell(String(command ?? ""))
  for (const r of tokens.resources) resources.add(r)
  resources.delete("")
  return {
    resources: [...resources],
    patterns: [...new Set(tokens.patterns)],
    reason: unverifiable(text, commands) ?? tokens.reasons[0],
  }
}

/** The decision of shell rules `perms` for an analyzed command ({resources, patterns,
 * reason} of shellResources): undefined, or {effect, text}. */
function shellVerdict(perms, analysis, platform, what = "cannot be analyzed") {
  const strict = perms.filter((r) => wildcardMatches(r.action, "shell") && (r.effect === "deny" || r.effect === "ask"))
  if (!strict.length) return undefined
  for (const resource of analysis.resources) {
    const effect = ruleEffect(perms, "shell", resource, platform)
    if (effect === "deny" || effect === "ask") return { effect, text: `shell ${resource}` }
  }
  if (analysis.reason)
    return {
      effect: "deny",
      text: `shell command that ${what} (${analysis.reason}) while a shell rule exists; rewrite it without eval, sh -c, a variable command or brace expansion`,
    }
  const ic = ignoresCase("shell", platform)
  for (const pattern of analysis.patterns ?? []) {
    const rule = strict.find((r) => wildcardIntersects(String(r.resource ?? ""), pattern, ic))
    if (rule) return { effect: rule.effect, text: `shell ${pattern} (a variable, substitution or glob can make it ${rule.resource})` }
  }
  return undefined
}

/** The checks that a tool call asks for: {action, resource} for a fixed resource, {action,
 * path} (absolute) for a file path, {action, reason} for a shell command that cannot be
 * analyzed. Tools without a rule form give []. */
export function permissionTargets(tool, input, directory) {
  const data = input && typeof input === "object" ? input : {}
  // A path as typed, and (machines on) local:/x as /x. A path on another machine is a
  // {machine} target: blocked when a deny or ask rule of that action exists.
  const path = (action, p) => {
    const forms = pathForms(p, directory)
    if (forms.machine) return [{ action, machine: forms.machine }]
    return forms.abs.map((abs) => ({ action, path: abs }))
  }
  switch (tool) {
    case "shell":
      return [{ action: "shell", analysis: shellResources(data.command) }]
    case "read":
      return path("read", data.path)
    case "grep":
    case "glob": {
      // Claude Code applies Read rules to Grep and Glob: the searched folder is a read path,
      // and every file the search can reach under it is a read path too (see searchHit).
      // glob reads the text "undefined" or "null" as no path, the session folder
      // (S/core/src/tool/plugin/glob.ts); grep keeps it as a folder name (grep.ts).
      const none = !data.path || (tool === "glob" && (data.path === "undefined" || data.path === "null"))
      const where = none ? "." : data.path
      const forms = pathForms(where, directory)
      if (forms.machine)
        return [{ action: tool, resource: String(data.pattern ?? "*") }, { action: "read", machine: where }]
      const dir = forms.abs[0]
      const search = {
        dir,
        // grep: --hidden and the include glob; glob: the pattern, hidden files only on request
        // (S/core/src/ripgrep.ts grep and glob).
        glob: tool === "grep" ? data.include : data.pattern,
        hidden: tool === "grep" || data.hidden === true,
      }
      return [
        { action: tool, resource: String(data.pattern ?? "*") },
        ...path("read", where),
        { action: "read", search },
      ]
    }
    case "edit":
    case "write":
      return path("edit", data.path)
    case "patch": {
      const { paths, unmapped } = patchHeaders(data.patchText)
      return [
        ...paths.flatMap((p) => path("edit", p)),
        ...unmapped.map((line) => ({ action: "edit", unmapped: line })),
      ]
    }
    default:
      // Not in COVERED_TOOLS: OpenCode's native permissions decide.
      return []
  }
}

/** The (action, resource) pairs of a tool call, with paths relative to `base`. */
export function permissionChecks(tool, input, directory, base = directory) {
  return permissionTargets(tool, input, directory)
    .filter((t) => !t.search && !t.machine && !t.unmapped)
    .flatMap((t) =>
      t.analysis
        ? t.analysis.resources.map((r) => [t.action, r])
        : [[t.action, t.path === undefined ? t.resource : pathResource(t.path, base)]],
    )
}

/** The decision of the project rules for one tool call: undefined, or {effect, text} for a
 * deny or ask. Rules are keyed by the realpath of a checkout and a rule path is relative to
 * that checkout (rules.py). A key applies when the session folder or the target file is inside
 * it. A file path is tried relative to the key, to its git worktree inside the key and to the
 * session folder; any deny or ask blocks. */
export function projectDecision(projects, tool, input, directory, platform = process.platform) {
  const realDir = realish(directory)
  const keys = Object.keys(projects ?? {})
  for (const target of permissionTargets(tool, input, directory)) {
    if (target.search) {
      const found = searchDecision(projects, target.search, realDir, platform)
      if (found) return found
      continue
    }
    // OpenCode matches the lexical path (S/core/src/file-access.ts path.resolve, no realpath):
    // CLAUDE.md stays CLAUDE.md when it links to AGENTS.md. The file that is read is the
    // realpath. Every form is checked (pathVariants); any deny or ask blocks.
    const forms = target.path === undefined ? [undefined] : pathVariants(target.path, directory, realDir)
    for (const abs of forms)
    for (const key of keys) {
      const perms = projects[key]?.permissions ?? []
      if (!perms.length || !(inside(realDir, key) || (abs && inside(abs, key)))) continue
      if (target.analysis) {
        const found = shellVerdict(perms, target.analysis, platform)
        if (found) return found
        continue
      }
      if (target.machine || target.unmapped) {
        // A path on another machine (experimental.machines) or a patch header that devkit
        // cannot read: devkit cannot map it to the rules, so any deny or ask rule of the
        // action blocks it.
        const rule = perms.find((r) => (r.effect === "deny" || r.effect === "ask") && wildcardMatches(r.action, target.action))
        if (rule)
          return target.machine
            ? { effect: "deny", text: `${target.action} ${target.machine} (a path on another machine while a ${target.action} rule exists)` }
            : { effect: "deny", text: `${target.action} by the patch line "${target.unmapped}" (devkit cannot read its path while an ${target.action} rule exists)` }
        continue
      }
      let resources = [target.resource]
      if (abs) {
        const bases = new Set([key])
        if (inside(abs, key)) {
          const git = gitRoot(dirname(abs), key)
          if (git) bases.add(git)
        }
        if (inside(realDir, key)) bases.add(realDir)
        resources = [...new Set([...bases].map((b) => pathResource(abs, b)))]
      }
      for (const resource of resources) {
        const effect = ruleEffect(perms, target.action, resource, platform)
        if (effect === "deny" || effect === "ask") return { effect, text: `${target.action} ${resource}` }
      }
    }
  }
  return undefined
}

/** The decision of the project shell rules for the resources that OpenCode's own shell scanner
 * made (permission "evaluate" hook): undefined, or {effect, text}. `reason` is set when the
 * scanner could not analyze the command (S/core/src/shell/permissions.ts). */
export function shellEvaluation(projects, resources, reason, directory, platform = process.platform) {
  const realDir = realish(directory)
  for (const [key, entry] of Object.entries(projects ?? {})) {
    const perms = entry?.permissions ?? []
    if (!perms.length || !inside(realDir, key)) continue
    if (reason && perms.some((r) => wildcardMatches(r.action, "shell") && (r.effect === "deny" || r.effect === "ask")))
      return { effect: "deny", text: `shell command that OpenCode cannot analyze (${reason}) while a shell rule exists` }
    // OpenCode keeps the text of each command as written (quotes, redirections): devkit reads
    // each one again with its own tokenizer (git $'push' is git push).
    for (const resource of resources ?? []) {
      const found = shellVerdict(perms, shellResources(String(resource)), platform)
      if (found) return found
    }
  }
  return undefined
}

// ---- grep and glob: the files a search can read ----------------------------------------

const SEARCH_WALK_MAX = 5000

/** True when some text matches both OpenCode wildcards `a` and `b` ("*" any text, "?" one
 * character). A trailing " *" also matches nothing. */
export function wildcardIntersects(a, b, ignoreCase = false) {
  const forms = (p) => (p.endsWith(" *") ? [p, p.slice(0, -2)] : [p])
  const fold = (p) => (ignoreCase ? p.toLowerCase() : p)
  for (const x of forms(fold(a)))
    for (const y of forms(fold(b))) {
      const memo = new Map()
      const f = (i, j) => {
        const k = i * (y.length + 1) + j
        if (memo.has(k)) return memo.get(k)
        memo.set(k, false)
        let r
        if (i === x.length && j === y.length) r = true
        else if (x[i] === "*") r = f(i + 1, j) || (j < y.length && f(i, j + 1))
        else if (y[j] === "*") r = f(i, j + 1) || (i < x.length && f(i + 1, j))
        else r = i < x.length && j < y.length && (x[i] === y[j] || x[i] === "?" || y[j] === "?") && f(i + 1, j + 1)
        memo.set(k, r)
        return r
      }
      if (f(0, 0)) return true
    }
  return false
}

/** A ripgrep --glob as a test of a path relative to the search folder. A glob without "/"
 * matches the file name at any depth; "!" negates. Forms it does not model match every path. */
export function globTest(glob) {
  if (typeof glob !== "string" || !glob || glob === "*") return () => true
  let g = glob
  const negate = g.startsWith("!")
  if (negate) g = g.slice(1)
  const anyDepth = !g.replace(/\/$/, "").includes("/")
  g = g.replace(/^\//, "").replace(/\/$/, "")
  let re = ""
  let braces = 0
  for (let i = 0; i < g.length; i++) {
    const c = g[i]
    if (c === "*" && g[i + 1] === "*") {
      i++
      if (g[i + 1] === "/") {
        i++
        re += "(?:.*/)?"
      } else re += ".*"
    } else if (c === "*") re += "[^/]*"
    else if (c === "?") re += "[^/]"
    else if (c === "[") {
      const end = g.indexOf("]", i + 2)
      if (end < 0) return () => true
      const body = g.slice(i + 1, end).replace(/^!/, "^").replace(/\\/g, "\\\\")
      re += `[${body}]`
      i = end
    } else if (c === "{") {
      braces++
      re += "(?:"
    } else if (c === "}" && braces) {
      braces--
      re += ")"
    } else if (c === "," && braces) re += "|"
    else if (c === "\\" && i + 1 < g.length) re += g[++i].replace(/[.*+?^${}()|[\]\\/]/g, "\\$&")
    else re += c.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&")
  }
  if (braces) return () => true
  let rx
  try {
    rx = new RegExp(anyDepth ? `(?:^|/)${re}$` : `^${re}(?:/.*)?$`)
  } catch {
    return () => true
  }
  return (rel) => rx.test(rel) !== negate
}

/** The OpenCode wildcards of every path a search can reach, as a superset: `pre` is the
 * search folder as a resource prefix ("" or "dir/"). A "**" + "/" matches zero or more
 * folders, so each one gives two forms: removed, and "*" + "/" (OpenCode's "*" crosses "/"). */
export function searchWildcards(pre, glob) {
  if (typeof glob !== "string" || !glob || glob.startsWith("!") || /[[{\\]/.test(glob)) return [pre + "*"]
  let forms = [glob.replace(/^\//, "")]
  while (forms.some((f) => f.includes("**/"))) {
    if (forms.length > 64) return [pre + "*"]
    forms = forms.flatMap((f) => (f.includes("**/") ? [f.replace("**/", ""), f.replace("**/", "*/")] : [f]))
  }
  const wild = forms.map((f) => f.replace(/\*\*/g, "*")).map((g) => (g.includes("/") ? pre + g : pre + "*" + g))
  return [...new Set(wild)]
}

/** The first file that the search reads and that a deny or ask rule covers: {effect, text},
 * or undefined. Each read deny or ask rule whose pattern can overlap the searched files is
 * checked against the files that exist, from the literal start of the pattern. A walk that
 * passes SEARCH_WALK_MAX entries counts as a hit (fail toward blocking). */
function searchDecision(projects, search, realDir, platform) {
  if (!search.dir) return undefined
  const dir = realish(search.dir)
  try {
    if (!statSync(dir).isDirectory()) return undefined // a file: the plain read check covers it
  } catch {
    return undefined // nothing to read
  }
  const ic = ignoresCase("read", platform)
  const fold = (t) => (ic ? t.toLowerCase() : t)
  const matchesGlob = globTest(search.glob)
  const searched = (abs) => {
    if (!inside(abs, dir) || abs === dir) return false
    const rel = relative(dir, abs)
    const parts = rel.split(sep)
    if (parts.includes(".git")) return false
    if (!search.hidden && parts.some((p) => p.startsWith("."))) return false
    return matchesGlob(parts.join("/"))
  }
  for (const [key, entry] of Object.entries(projects ?? {})) {
    const perms = entry?.permissions ?? []
    if (!(inside(realDir, key) || inside(dir, key) || inside(key, dir))) continue
    const bases = new Set([key])
    if (inside(realDir, key)) bases.add(realDir)
    if (inside(dir, key)) {
      const git = gitRoot(dir, key)
      if (git) bases.add(git)
    }
    for (const rule of perms) {
      if (!(rule.effect === "deny" || rule.effect === "ask") || !wildcardMatches(rule.action, "read")) continue
      const pattern = String(rule.resource ?? "")
      for (const base of bases) {
        const prefix = pathResource(dir, base)
        const pre = prefix === "." ? "" : `${prefix}/`
        if (!searchWildcards(pre, search.glob).some((w) => wildcardIntersects(pattern, w, ic))) continue
        const literal = pattern.split(/[*?]/)[0]
        const lit = fold(literal)
        const start = isAbsolute(pattern) ? dirname(literal + "x") : join(base, dirname(literal + "x"))
        let count = 0
        let hit
        const walk = (folder) => {
          let entries
          try {
            entries = readdirSync(folder, { withFileTypes: true })
          } catch {
            return
          }
          for (const ent of entries) {
            if (hit) return
            if (++count > SEARCH_WALK_MAX) {
              hit = { effect: rule.effect, text: `read under ${prefix} (more than ${SEARCH_WALK_MAX} files to check against ${pattern}; search a narrower folder or use an include pattern)` }
              return
            }
            const abs = join(folder, ent.name)
            const res = pathResource(abs, base)
            if (ent.isDirectory()) {
              const r = fold(res) + "/"
              if ((inside(abs, dir) || inside(dir, abs)) && (r.startsWith(lit) || lit.startsWith(r)) && ent.name !== ".git")
                walk(abs)
            } else if (searched(abs) && wildcardMatches(pattern, res, ic)) {
              const effect = ruleEffect(perms, "read", res, platform)
              if (effect === "deny" || effect === "ask")
                hit = { effect, text: `read ${res} (a ${search.glob ? `search with ${search.glob}` : "search"} under ${prefix} reaches it)` }
            }
          }
        }
        walk(start)
        if (hit) return hit
      }
    }
  }
  return undefined
}

const EFFECTS = new Set(["allow", "deny", "ask"])
const isObject = (v) => v !== null && typeof v === "object" && !Array.isArray(v)
const extraKey = (o, keys) => Object.keys(o).find((k) => !keys.includes(k))

/** What is wrong with the data of devkit/rules.json, or undefined. Every field has a fixed
 * type (see the format at the top of this file); anything else is a problem, so a rule that
 * devkit cannot read blocks the call instead of being skipped. */
export function rulesProblem(data) {
  if (!isObject(data)) return "the top level is not an object"
  const extra = extraKey(data, ["version", "projects", "global", "guards"])
  if (extra !== undefined) return `unknown key ${JSON.stringify(extra)}`
  if (data.version !== undefined && data.version !== 1) return `unknown version ${JSON.stringify(data.version)}`
  const block = (b, where, effects) => {
    if (!isObject(b)) return `${where} is not an object`
    const k = extraKey(b, ["permissions"])
    if (k !== undefined) return `${where} has the unknown key ${JSON.stringify(k)}`
    if (b.permissions === undefined) return undefined
    if (!Array.isArray(b.permissions)) return `${where}.permissions is not a list`
    for (const [i, r] of b.permissions.entries()) {
      const at = `${where}.permissions[${i}]`
      if (!isObject(r)) return `${at} is not an object`
      const rk = extraKey(r, ["action", "resource", "effect"])
      if (rk !== undefined) return `${at} has the unknown key ${JSON.stringify(rk)}`
      if (typeof r.action !== "string" || typeof r.resource !== "string") return `${at} needs string action and resource`
      if (!effects.has(r.effect)) return `${at} has the effect ${JSON.stringify(r.effect)}`
    }
    return undefined
  }
  if (data.projects !== undefined) {
    if (!isObject(data.projects)) return "projects is not an object"
    for (const [key, entry] of Object.entries(data.projects)) {
      if (!isAbsolute(key)) return `the project key ${JSON.stringify(key)} is not an absolute path`
      const why = block(entry, `projects[${JSON.stringify(key)}]`, EFFECTS)
      if (why) return why
    }
  }
  if (data.global !== undefined) {
    const why = block(data.global, "global", new Set(["deny"]))
    if (why) return why
  }
  if (data.guards !== undefined) {
    if (!Array.isArray(data.guards)) return "guards is not a list"
    for (const [i, g] of data.guards.entries()) {
      if (!isObject(g) || extraKey(g, ["matcher", "script"]) !== undefined || typeof g.matcher !== "string" || typeof g.script !== "string")
        return `guards[${i}] is not a {matcher, script} item of strings`
    }
  }
  return undefined
}

// Path actions whose resources OpenCode expands from ~ and $HOME in config rules
// (S/core/src/config/plugin/agent.ts expandPermissions).
const HOME_ACTIONS = new Set(["external_directory", "read", "edit"])

function expandHome(rule) {
  if (!HOME_ACTIONS.has(rule.action)) return rule
  const r = rule.resource
  if (r === "~" || r === "$HOME") return { ...rule, resource: homedir() }
  const rest = r.startsWith("~/") ? r.slice(2) : r.startsWith("$HOME/") ? r.slice(6) : undefined
  return rest === undefined ? rule : { ...rule, resource: join(homedir(), rest) }
}

export function loadRules(path) {
  let text
  try {
    text = readFileSync(path, "utf8")
  } catch (error) {
    if (error && error.code === "ENOENT") return { projects: {}, global: [], guards: [] }
    throw new Error(`devkit: cannot read ${path} (${error}); the tool call is blocked`)
  }
  let data
  try {
    data = JSON.parse(text)
  } catch (error) {
    throw new Error(`devkit: ${path} is not valid JSON (${error}); the tool call is blocked`)
  }
  const problem = rulesProblem(data)
  if (problem) throw new Error(`devkit: ${path} has an unexpected form (${problem}); the tool call is blocked`)
  return {
    projects: data.projects ?? {},
    global: (data.global?.permissions ?? []).map(expandHome),
    guards: data.guards ?? [],
  }
}

/** The decision of the devkit global deny rules for one tool call: undefined or {effect,
 * text}. A path resource is relative to the session folder, else absolute, as OpenCode forms
 * it for its config rules (S/core/src/file-access.ts). */
export function globalDecision(perms, tool, input, directory, platform = process.platform) {
  if (!perms?.length) return undefined
  return projectDecision({ [realish(directory)]: { permissions: perms } }, tool, input, directory, platform)
}

/** The decision for a shell command that runs on another machine (workdir "<machine>:/x"):
 * devkit cannot map it, so a shell deny or ask rule of the session's projects, of a project
 * that holds the path part, or of the global rules blocks it. */
export function machineShellDecision(projects, globalPerms, machine, directory) {
  const realDir = realish(directory)
  const rest = machinePath(machine)?.rest ?? ""
  const strict = (perms) =>
    (perms ?? []).some((r) => wildcardMatches(r.action, "shell") && (r.effect === "deny" || r.effect === "ask"))
  const hit =
    strict(globalPerms) ||
    Object.entries(projects ?? {}).some(
      ([key, entry]) => (inside(realDir, key) || (isAbsolute(rest) && inside(rest, key))) && strict(entry?.permissions),
    )
  return hit ? { effect: "deny", text: `shell in ${machine} (a folder on another machine while a shell rule exists)` } : undefined
}

function loadModels(path) {
  try {
    const data = JSON.parse(readFileSync(path, "utf8"))
    return data && typeof data === "object" ? data : {}
  } catch {
    return {}
  }
}

// ---- the plugin ------------------------------------------------------------------------

/**
 * options (for tests): root, python, run(cmd, args, input, {timeoutMs, cwd}), warn(message),
 * directory (default ctx.location.directory), env, git (the git program).
 */
export function createPlugin(options = {}) {
  return {
    id: "devkit",
    setup: async (ctx) => {
      const env = options.env ?? process.env
      const warn = options.warn ?? ((message) => console.error(message))
      let root = options.root
      if (root === undefined) {
        try {
          root = devkitRoot(env)
        } catch (error) {
          return rootlessSetup(ctx, String(error?.message ?? error), warn)
        }
      }
      const python = options.python ?? env.DEVKIT_PYTHON ?? "python3"
      const run = options.run ?? runCommand
      const directory = localDirectory(options.directory ?? ctx?.location?.directory ?? process.cwd())
      const rulesPath = join(root, "rules.json")
      const hook = (script) => [join(root, "hooks", script), "--harness", "opencode"]
      const gitProgram = options.git ?? "git"

      // The worktree roots of each path, cached by the folder of its nearest .git entry (a git
      // call blocks the event loop briefly). Only a linked worktree is cached, with the text of
      // its .git file; a cached entry is used only while that file is unchanged and the git dir
      // that it names exists (git worktree remove or add changes it). "Not a linked worktree"
      // and a failed call are never cached, so a folder that becomes a worktree later is seen.
      const worktreeRoots = new Map()
      const dotGit = (top) => {
        try {
          const gd = gitdirOf(top)
          if (gd === undefined) return undefined
          statSync(gd)
          return readFileSync(join(top, ".git"), "utf8")
        } catch {
          return undefined // a .git folder (main checkout), no entry or a missing git dir
        }
      }
      const rootsOf = (dir) => {
        const near = gitRoot(dir, sep)
        if (!near) return undefined
        const hit = worktreeRoots.get(near)
        if (hit && dotGit(near) === hit.text) return hit.roots
        worktreeRoots.delete(near)
        const roots = gitWorktreeRoots(near, gitProgram)
        const text = roots && roots.top !== roots.main && roots.top === near ? dotGit(near) : undefined
        if (text !== undefined) {
          worktreeRoots.set(near, { roots, text })
          while (worktreeRoots.size > SESSION_CACHE_MAX) worktreeRoots.delete(worktreeRoots.keys().next().value)
        }
        return roots
      }
      /** The project rules for these folders, with linked worktrees outside the root mapped. */
      const projectsFor = (rules, dirs) => worktreeProjects(rules.projects, dirs, rootsOf)

      /** Run a devkit hook script. Returns the trimmed stdout, or undefined when it failed. */
      const callScript = async (script, event) => {
        const result = await run(python, hook(script), JSON.stringify({ cwd: directory, ...event }), {
          timeoutMs: SHORT_TIMEOUT_MS,
          cwd: directory,
        })
        if (result.code !== 0) {
          warn(`devkit: ${script} failed (${result.error ?? `exit ${result.code}`}); continuing without it`)
          return undefined
        }
        return result.stdout.trim()
      }

      // Per-session state. A long-running server sees many sessions: entries go on
      // session.deleted (S/schema/src/session-event.ts Deleted) and the oldest go past the cap.
      const guides = new Map()
      const children = new Map()
      const remember = (map, key, value) => {
        map.set(key, value)
        while (map.size > SESSION_CACHE_MAX) map.delete(map.keys().next().value)
      }
      const forget = (sessionID) => {
        guides.delete(sessionID)
        children.delete(sessionID)
      }

      /** True for a subagent child session (S/core/src/tool/plugin/subagent.ts creates it with
       * parentID and prompts it through sessions.prompt, which fires the prompt hook). Claude
       * Code fires neither SessionStart nor UserPromptSubmit for subagents, so devkit skips the
       * guide and the route line there. Signals: the parentID of ctx.session.get; when that
       * call fails, the subagent preamble of the first prompt, else the agent of the call. */
      const isChild = (sessionID, { text, agent } = {}) => {
        if (!children.has(sessionID)) {
          const fallback = () =>
            typeof text === "string"
              ? text.startsWith(SUBAGENT_PREAMBLE)
              : typeof agent === "string" && (agent.startsWith("devkit-") || NATIVE_SUBAGENTS.has(agent))
          const pending = (async () => {
            if (typeof ctx?.session?.get !== "function") return fallback()
            try {
              const found = await ctx.session.get({ sessionID })
              const info = found && typeof found === "object" && "data" in found ? found.data : found
              if (info && typeof info === "object" && "id" in info) return Boolean(info.parentID)
            } catch {}
            return fallback()
          })()
          remember(children, sessionID, pending)
        }
        return children.get(sessionID)
      }

      // session guide: one call per session, the text is kept and added to every context call.
      const guideFor = (sessionID) => {
        if (!guides.has(sessionID)) {
          const pending = callScript("session_guide.py", {
            hook_event_name: "SessionStart",
            session_id: sessionID,
          }).then((text) => {
            if (text === undefined) guides.delete(sessionID) // a failed call is tried again
            return text ?? ""
          })
          remember(guides, sessionID, pending)
        }
        return guides.get(sessionID)
      }

      await ctx.session.hook("context", async (e) => {
        if (await isChild(e.sessionID, { agent: e.agent })) return
        const guide = await guideFor(e.sessionID)
        if (guide) e.system.push({ type: "text", text: guide })
      })

      await ctx.session.hook("prompt", async (e) => {
        if (await isChild(e.sessionID, { text: e.prompt?.text ?? "" })) return
        const route = await callScript("jev_prompt.py", {
          hook_event_name: "UserPromptSubmit",
          session_id: e.sessionID,
          prompt: e.prompt?.text ?? "",
        })
        if (route) e.prompt.text = `${e.prompt.text}\n\n${route}`
      })

      // Clean up on session.deleted. A plugin without the event API keeps only the cap.
      const abort = new AbortController()
      if (typeof ctx?.event?.subscribe === "function") {
        ;(async () => {
          try {
            for await (const event of ctx.event.subscribe({ types: ["session.deleted"], signal: abort.signal })) {
              const id = event?.data?.sessionID ?? event?.properties?.sessionID
              if (event?.type === "session.deleted" && id) forget(id)
            }
          } catch (error) {
            if (!abort.signal.aborted) warn(`devkit: session events stopped (${error}); old sessions stay until the cap`)
          }
        })()
      }

      /** The folders a tool call works in: {dirs, machine?}. A shell workdir is read as
       * OpenCode reads it (pathForms: "local:/p" is /p); the first folder is the native one.
       * Else the session folder. */
      const toolPlaces = (e) => {
        const workdir = e.tool === "shell" && e.input && typeof e.input === "object" ? e.input.workdir : undefined
        const forms = pathForms(workdir, directory)
        if (forms.machine) return { dirs: [directory], machine: forms.machine }
        return { dirs: forms.abs.length ? forms.abs : [directory] }
      }

      const checkRules = (rules, e) => {
        if (!COVERED_TOOLS.has(e.tool)) return
        const places = toolPlaces(e)
        const dirs = [directory, ...places.dirs.filter((d) => d !== directory)]
        // The target files and search folders map worktrees too: /wt/.env from a session
        // elsewhere must meet the rules of the main checkout of /wt.
        const targets = dirs.flatMap((d) =>
          permissionTargets(e.tool, e.input, d).flatMap((t) => (t.path ?? t.search?.dir) ?? []),
        )
        const projects = projectsFor(rules, [...new Set([...dirs, ...targets])])
        let decision
        let scope = "project"
        if (places.machine) decision = machineShellDecision(projects, rules.global, places.machine, directory)
        for (const dir of dirs) {
          if (decision) break
          decision = projectDecision(projects, e.tool, e.input, dir)
        }
        for (const dir of dirs) {
          if (decision) break
          decision = globalDecision(rules.global, e.tool, e.input, dir)
          if (decision) scope = "global"
        }
        if (decision?.effect === "deny") {
          throw new Error(`devkit: ${scope} rule denies ${decision.text}`)
        }
        if (decision?.effect === "ask") {
          throw new Error(`devkit: ${scope} rule asks before ${decision.text}; the plugin cannot ask, so the call is blocked`)
        }
      }

      const runGuards = async (rules, e) => {
        for (const guard of rules.guards) {
          const event = JSON.stringify({
            hook_event_name: "PreToolUse",
            session_id: e.sessionID,
            cwd: toolPlaces(e).dirs[0],
            tool_name: e.tool,
            tool_input: guardInput(e.tool, e.input),
          })
          const result = await run(
            python,
            [join(root, "hooks", "harness_io.py"), "guard", guard.script, guard.matcher],
            event,
            { timeoutMs: GUARD_TIMEOUT_MS, cwd: directory },
          )
          if (result.code !== 0) {
            const why = result.stderr.trim() || result.error || `exit ${result.code}`
            throw new Error(`devkit guard ${guard.script} blocked ${e.tool}: ${why}`)
          }
        }
      }

      const route = async (e) => {
        if (!e.input || typeof e.input !== "object" || e.input.model) return
        const out = await callScript("jev_router.py", {
          hook_event_name: "PreToolUse",
          session_id: e.sessionID,
          tool_name: e.tool,
          tool_input: e.input,
        })
        if (!out) return
        let choice
        try {
          choice = JSON.parse(out)?.hookSpecificOutput?.updatedInput?.model
        } catch {
          warn("devkit: jev_router.py gave output that is not JSON; the model stays unchanged")
          return
        }
        const model = typeof choice === "string" ? loadModels(join(root, "models.json"))[choice] : undefined
        if (typeof model === "string" && model) e.input = { ...e.input, model }
      }

      /** The folders of each shell call, by its tool call (sessionID, messageID, call id), for
       * the permission "evaluate" hook: OpenCode scans the command in the call's workdir
       * (S/core/src/tool/plugin/shell.ts), and that event names the call only by `source`. */
      const shellCalls = new Map()
      const callKey = (sessionID, messageID, id) => JSON.stringify([sessionID, messageID, id])
      const rememberShell = (e) => {
        if (e.tool !== "shell" || e.id === undefined) return
        const places = toolPlaces(e)
        const key = callKey(e.sessionID, e.messageID, e.id)
        shellCalls.delete(key)
        shellCalls.set(key, [directory, ...places.dirs.filter((d) => d !== directory)])
        while (shellCalls.size > SESSION_CACHE_MAX) shellCalls.delete(shellCalls.keys().next().value)
      }
      /** The folders whose rules apply to a permission event: the session folder and, for a
       * shell call that execute.before saw, its workdir. */
      const eventDirs = (e) => {
        const src = e.source
        const dirs = src?.type === "tool" ? shellCalls.get(callKey(e.sessionID, src.messageID, src.id)) : undefined
        return dirs ?? [directory]
      }

      /** Native read permission events: the path that OpenCode reads in the end. The read tool
       * can read another file than the one in its input (filename recovery: "a b.txt" reads
       * "a b.txt", S/core/src/tool/plugin/read.ts alternatePath) and asks for that file's read
       * permission again; execute.before saw only the input. Project and global read rules apply
       * to each resource (relative to the session folder, else absolute). A deny of any level
       * and of any resource wins over every ask; the global rules come first. Errors set deny. */
      const readEvaluation = (e) => {
        try {
          const rules = loadRules(rulesPath)
          const paths = (e.resources ?? [])
            .map(String)
            .filter((t) => !t.startsWith("skill://"))
            .flatMap((t) => pathForms(t, directory).abs)
          const projects = projectsFor(rules, [directory, ...paths])
          let ask
          for (const resource of e.resources ?? []) {
            const text = String(resource)
            if (text.startsWith("skill://")) continue // a skill file, not a path (S/core/src/skill.ts)
            const levels = [
              ["global", () => globalDecision(rules.global, "read", { path: text }, directory)],
              ["project", () => projectDecision(projects, "read", { path: text }, directory)],
            ]
            for (const [scope, decide] of levels) {
              const decision = decide()
              if (!decision) continue
              const message = `devkit: ${scope} rule ${decision.effect === "deny" ? "denies" : "asks before"} ${decision.text}`
              if (decision.effect === "deny") {
                e.effect = "deny"
                e.message = message
                return
              }
              ask ??= { effect: decision.effect, message }
            }
          }
          if (ask) {
            e.effect = ask.effect
            e.message = ask.message
          }
        } catch (error) {
          e.effect = "deny"
          e.message = String(error?.message ?? error)
        }
      }

      await ctx.tool.hook("execute.before", async (e) => {
        const rules = loadRules(rulesPath)
        // Guards, project rules and global denies apply to child sessions too, as in Claude Code.
        rememberShell(e)
        checkRules(rules, e)
        await runGuards(rules, e)
        if (e.tool === "subagent") await route(e)
      })

      // Project shell rules also run on OpenCode's own permission evaluation, which gets the
      // subcommands from OpenCode's shell scanner (S/core/src/permission.ts evaluateInput,
      // S/plugin/src/promise/permission.ts). The plugin's own parser above blocks first and more
      // coarsely; this hook closes what that parser misses. An ask rule asks the user here.
      // A permission hook may not throw (S/core/src/plugin/hooks.ts), so errors set deny.
      if (typeof ctx?.permission?.hook === "function") {
        await ctx.permission.hook("evaluate", (e) => {
          if (!e || e.effect === "deny") return
          if (e.action === "read") {
            readEvaluation(e)
            return
          }
          if (e.action !== "shell") return
          try {
            const rules = loadRules(rulesPath)
            let scope = "project"
            // The project keys come from the call's workdir too, not from the session folder
            // alone (a call from /q may run in /p).
            let decision
            const dirs = eventDirs(e)
            const projects = projectsFor(rules, dirs)
            for (const dir of dirs) {
              decision ??= shellEvaluation(projects, e.resources, e.metadata?.reason, dir)
            }
            if (!decision && rules.global.length) {
              // The global denies also win over an agent's own allow, which OpenCode
              // evaluates after the config rules (see "global" at the top).
              decision = shellEvaluation(
                { [realish(directory)]: { permissions: rules.global } },
                e.resources,
                e.metadata?.reason,
                directory,
              )
              scope = "global"
            }
            if (!decision) return
            e.effect = decision.effect
            e.message = `devkit: ${scope} rule ${decision.effect === "deny" ? "denies" : "asks before"} ${decision.text}`
          } catch (error) {
            e.effect = "deny"
            e.message = String(error?.message ?? error)
          }
        })
      }

      return () => abort.abort()
    },
  }
}

export default createPlugin()

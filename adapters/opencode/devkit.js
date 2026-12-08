// devkit plugin for OpenCode v2 (tested against 2.4.5, package @opencode/plugin).
//
// Plugin API (https://opencode.ai/docs/build/plugins/server; source github.com/sst/opencode tag
// v2.4.5, packages/plugin/src/promise/{plugin,session,tool}.ts):
//   export default { id, setup: async (ctx) => cleanup? }
//   ctx.session.hook("prompt", e => ...)   e.prompt.text is mutable and is stored
//   ctx.session.hook("context", e => ...)  runs on EVERY model call; e.system.push({type:"text",
//                                          text}) is sent but not stored
//   ctx.tool.hook("execute.before", e => ...)  e.tool, e.input (mutable); throwing blocks the call
//   ctx.location.directory                 the folder of the session
// There is no session start hook, so the session guide is added in the context hook.
//
// The plugin runs the devkit Python scripts: python3 <devkit root>/hooks/<script> --harness
// opencode (core/hooks/harness_io.py has the event format). Devkit root:
// <OPENCODE_CONFIG_DIR, else $XDG_CONFIG_HOME/opencode, else ~/.config/opencode>/devkit.
//   - session_guide.py: the guide text; read once per session and added to every context call.
//   - jev_prompt.py: the route line; appended to the prompt text.
//   - guards and project rules: <root>/rules.json (written by rules.py, format version 1):
//       {"version": 1, "projects": {"<realpath>": {"permissions": [{action, resource, effect}]}},
//        "guards": [{"matcher": "<Claude matcher>", "script": "<absolute path>"}]}
//     Guards run through `python3 <root>/hooks/harness_io.py guard <script> <matcher>`.
//   - jev_router.py: sets the model of a `subagent` call. The router answers haiku, sonnet or
//     opus; <root>/models.json maps these to "providerID/modelID" ({"haiku": "...", ...}).
//     Without a mapping the model stays unchanged (an invalid model would fail the call).
//
// Failure policy: the guide, the route line and the router fail open (a warning, the prompt and
// the tool go on). Guards and rules.json fail toward blocking (a guard that does not run, or a
// rules.json that cannot be read, blocks the tool call).
import { spawn } from "node:child_process"
import { readFileSync, realpathSync, statSync } from "node:fs"
import { homedir } from "node:os"
import { basename, dirname, isAbsolute, join, relative, sep } from "node:path"

const SHORT_TIMEOUT_MS = 8000
const GUARD_TIMEOUT_MS = 15000
const SESSION_CACHE_MAX = 500
// The first prompt of a subagent child session (S/core/src/tool/plugin/subagent.ts:168).
const SUBAGENT_PREAMBLE = "You are a subagent spawned by another session."
// Native OpenCode agents with mode subagent (S/core/src/plugin/agent.ts).
const NATIVE_SUBAGENTS = new Set(["general", "explore"])

export function devkitRoot(env = process.env) {
  const config =
    env.OPENCODE_CONFIG_DIR ||
    join(env.XDG_CONFIG_HOME || join(env.HOME || homedir(), ".config"), "opencode")
  return join(config, "devkit")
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

function absolute(path, directory) {
  if (typeof path !== "string" || !path) return undefined
  if (path.startsWith("~/")) path = join(homedir(), path.slice(2))
  return path.startsWith("/") ? path : join(directory, path)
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

function patchPaths(text) {
  const paths = []
  for (const line of String(text ?? "").split("\n")) {
    const m = /^\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+)$/.exec(line)
    if (m) paths.push(m[1].trim())
  }
  return paths
}

// ---- shell commands --------------------------------------------------------------------

// Words before the real command that only change how it runs (S/core/src/shell/scan.ts
// BASH_PRECOMMANDS, ZSH_PRECOMMANDS), plus common wrappers that run their arguments.
const PRECOMMANDS = new Set([
  "builtin", "command", "time", "coproc", "!", "noglob", "nocorrect", "exec", "-",
  "nohup", "env", "sudo", "doas", "xargs",
])
const SHELLS = new Set(["sh", "bash", "zsh", "dash", "ksh", "fish"])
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
    if (word && PRECOMMANDS.has(word)) {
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
  for (const c of commands) {
    const words = c.split(" ")
    const name = words[0].replace(/["'\\]/g, "")
    if (name === "eval" || name === "source" || name === ".") return `dynamic execution (${name})`
    if (SHELLS.has(name.split("/").pop()) && words.slice(1).some((a) => /^-[A-Za-z]*c/.test(a)))
      return `dynamic execution (${name} -c)`
    if (name.startsWith("$")) return "a variable as the command"
  }
  return undefined
}

/** The shell resources of a command: the whole text and every simple command, also the ones
 * inside $(...), backticks and (...) subshells, as OpenCode finds nested commands
 * (S/core/src/shell/parse.ts). Splitting is coarse on purpose (a separator inside quotes also
 * splits): an extra resource can only block more. Each command is also tried without quote
 * characters (g"it" push runs git push). Returns {resources, reason}; reason is set when the
 * command cannot be analyzed. */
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
  resources.delete("")
  return { resources: [...resources], reason: unverifiable(text, commands) }
}

/** The checks that a tool call asks for: {action, resource} for a fixed resource, {action,
 * path} (absolute) for a file path, {action, reason} for a shell command that cannot be
 * analyzed. Tools without a rule form give []. */
export function permissionTargets(tool, input, directory) {
  const data = input && typeof input === "object" ? input : {}
  const path = (action, p) => {
    const abs = absolute(p, directory)
    return abs === undefined ? [] : [{ action, path: abs }]
  }
  switch (tool) {
    case "shell": {
      const { resources, reason } = shellResources(data.command)
      const out = resources.map((resource) => ({ action: "shell", resource }))
      return reason ? [...out, { action: "shell", reason }] : out
    }
    case "read":
      return path("read", data.path)
    case "grep":
    case "glob":
      // Claude Code applies Read rules to Grep and Glob: the searched folder is a read path.
      return [{ action: tool, resource: String(data.pattern ?? "*") }, ...path("read", data.path || ".")]
    case "edit":
    case "write":
      return path("edit", data.path)
    case "patch":
      return patchPaths(data.patchText).flatMap((p) => path("edit", p))
    case "websearch":
      return [{ action: "websearch", resource: "*" }]
    case "webfetch":
      return [{ action: "webfetch", resource: String(data.url ?? "*") }]
    case "subagent":
      return [{ action: "subagent", resource: String(data.agent ?? "*") }]
    case "skill":
      return [{ action: "skill", resource: String(data.id ?? "*") }]
    default:
      return []
  }
}

/** The (action, resource) pairs of a tool call, with paths relative to `base`. */
export function permissionChecks(tool, input, directory, base = directory) {
  return permissionTargets(tool, input, directory)
    .filter((t) => !t.reason)
    .map((t) => [t.action, t.path === undefined ? t.resource : pathResource(t.path, base)])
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
    const abs = target.path === undefined ? undefined : realish(target.path)
    for (const key of keys) {
      const perms = projects[key]?.permissions ?? []
      if (!perms.length || !(inside(realDir, key) || (abs && inside(abs, key)))) continue
      if (target.reason) {
        if (perms.some((r) => wildcardMatches(r.action, "shell") && (r.effect === "deny" || r.effect === "ask")))
          return {
            effect: "deny",
            text: `shell command that cannot be analyzed (${target.reason}) while a shell rule exists; rewrite it without eval, sh -c or a variable command`,
          }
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

function loadRules(path) {
  let text
  try {
    text = readFileSync(path, "utf8")
  } catch (error) {
    if (error && error.code === "ENOENT") return { projects: {}, guards: [] }
    throw new Error(`devkit: cannot read ${path} (${error}); the tool call is blocked`)
  }
  let data
  try {
    data = JSON.parse(text)
  } catch (error) {
    throw new Error(`devkit: ${path} is not valid JSON (${error}); the tool call is blocked`)
  }
  const ok =
    data &&
    typeof data === "object" &&
    !Array.isArray(data) &&
    (data.projects === undefined || (data.projects && typeof data.projects === "object")) &&
    (data.guards === undefined ||
      (Array.isArray(data.guards) &&
        data.guards.every((g) => g && typeof g.matcher === "string" && typeof g.script === "string")))
  if (!ok) throw new Error(`devkit: ${path} has an unexpected form; the tool call is blocked`)
  return { projects: data.projects ?? {}, guards: data.guards ?? [] }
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
 * directory (default ctx.location.directory), env.
 */
export function createPlugin(options = {}) {
  return {
    id: "devkit",
    setup: async (ctx) => {
      const env = options.env ?? process.env
      const root = options.root ?? devkitRoot(env)
      const python = options.python ?? env.DEVKIT_PYTHON ?? "python3"
      const run = options.run ?? runCommand
      const warn = options.warn ?? ((message) => console.error(message))
      const directory = options.directory ?? ctx?.location?.directory ?? process.cwd()
      const rulesPath = join(root, "rules.json")
      const hook = (script) => [join(root, "hooks", script), "--harness", "opencode"]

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

      /** The folder a tool call works in: the shell workdir, else the session folder. */
      const toolDirectory = (e) => {
        const workdir = e.tool === "shell" && e.input && typeof e.input === "object" ? e.input.workdir : undefined
        return absolute(workdir, directory) ?? directory
      }

      const checkProjectRules = (rules, e) => {
        const where = toolDirectory(e)
        const decision =
          projectDecision(rules.projects, e.tool, e.input, directory) ??
          (where !== directory ? projectDecision(rules.projects, e.tool, e.input, where) : undefined)
        if (decision?.effect === "deny") {
          throw new Error(`devkit: project rule denies ${decision.text}`)
        }
        if (decision?.effect === "ask") {
          throw new Error(`devkit: project rule asks before ${decision.text}; the plugin cannot ask, so the call is blocked`)
        }
      }

      const runGuards = async (rules, e) => {
        for (const guard of rules.guards) {
          const event = JSON.stringify({
            hook_event_name: "PreToolUse",
            session_id: e.sessionID,
            cwd: toolDirectory(e),
            tool_name: e.tool,
            tool_input: e.input ?? {},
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

      await ctx.tool.hook("execute.before", async (e) => {
        const rules = loadRules(rulesPath)
        // Guards and project rules apply to child sessions too, as in Claude Code.
        checkProjectRules(rules, e)
        await runGuards(rules, e)
        if (e.tool === "subagent") await route(e)
      })

      return () => abort.abort()
    },
  }
}

export default createPlugin()

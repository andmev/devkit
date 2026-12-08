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
import { readFileSync, realpathSync } from "node:fs"
import { homedir } from "node:os"
import { isAbsolute, join, relative, sep } from "node:path"

const SHORT_TIMEOUT_MS = 8000
const GUARD_TIMEOUT_MS = 15000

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

/** OpenCode wildcard (packages/core/src/util/wildcard.ts): "*" any text, "?" one character; a
 * trailing " *" also matches nothing. */
export function wildcardMatches(pattern, text) {
  const trailing = pattern.endsWith(" *")
  const body = trailing ? pattern.slice(0, -2) : pattern
  const re = body
    .split("")
    .map((c) => (c === "*" ? ".*" : c === "?" ? "." : c.replace(/[.+^${}()|[\]\\]/g, "\\$&")))
    .join("")
  return new RegExp(`^${re}${trailing ? "( .*)?" : ""}$`, "s").test(text)
}

/** The effect of the LAST rule that matches the action and the resource, or undefined. */
export function ruleEffect(permissions, action, resource) {
  let effect
  for (const rule of permissions) {
    if (wildcardMatches(rule.action, action) && wildcardMatches(rule.resource, resource)) {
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

/** The resource of a path, as OpenCode forms it (S/core/src/file-access.ts resolve): a path
 * inside the working directory is relative to it ("src/x.py", "." for the folder itself);
 * any other path is absolute. rules.py writes project rules in this form (".env*"), so an
 * absolute resource would never match them. The directory is also tried as its realpath
 * (macOS /var -> /private/var). */
function pathResource(path, directory) {
  const abs = absolute(path, directory)
  if (abs === undefined) return ""
  const bases = [directory]
  try {
    const real = realpathSync(directory)
    if (real !== directory) bases.push(real)
  } catch {}
  for (const base of bases) {
    const rel = relative(base, abs)
    if (rel === "") return "."
    if (rel !== ".." && !rel.startsWith(".." + sep) && !isAbsolute(rel)) return rel
  }
  return abs
}

function patchPaths(text) {
  const paths = []
  for (const line of String(text ?? "").split("\n")) {
    const m = /^\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+)$/.exec(line)
    if (m) paths.push(m[1].trim())
  }
  return paths
}

/** The (action, resource) pairs that a tool call asks for. A shell command also gives each
 * subcommand, as OpenCode does. Tools without a rule form give []. */
export function permissionChecks(tool, input, directory) {
  const data = input && typeof input === "object" ? input : {}
  switch (tool) {
    case "shell": {
      const command = String(data.command ?? "")
      const parts = command.split(/&&|\|\||[;&|\n]/).map((p) => p.trim()).filter(Boolean)
      return [command, ...parts].map((resource) => ["shell", resource])
    }
    case "read":
      return [["read", pathResource(data.path, directory)]]
    case "edit":
    case "write":
      return [["edit", pathResource(data.path, directory)]]
    case "patch":
      return patchPaths(data.patchText).map((p) => ["edit", pathResource(p, directory)])
    case "websearch":
      return [["websearch", "*"]]
    case "webfetch":
      return [["webfetch", String(data.url ?? "*")]]
    case "subagent":
      return [["subagent", String(data.agent ?? "*")]]
    case "skill":
      return [["skill", String(data.id ?? "*")]]
    default:
      return []
  }
}

function projectPermissions(rules, directory) {
  let real = directory
  try {
    real = realpathSync(directory)
  } catch {}
  let best
  for (const key of Object.keys(rules.projects)) {
    if ((real === key || real.startsWith(key.endsWith(sep) ? key : key + sep)) && (!best || key.length > best.length)) {
      best = key
    }
  }
  return best === undefined ? [] : rules.projects[best].permissions ?? []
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

      // session guide: one call per session, the text is kept and added to every context call.
      const guides = new Map()
      const guideFor = (sessionID) => {
        if (!guides.has(sessionID)) {
          const pending = callScript("session_guide.py", {
            hook_event_name: "SessionStart",
            session_id: sessionID,
          }).then((text) => {
            if (text === undefined) guides.delete(sessionID) // a failed call is tried again
            return text ?? ""
          })
          guides.set(sessionID, pending)
        }
        return guides.get(sessionID)
      }

      await ctx.session.hook("context", async (e) => {
        const guide = await guideFor(e.sessionID)
        if (guide) e.system.push({ type: "text", text: guide })
      })

      await ctx.session.hook("prompt", async (e) => {
        const route = await callScript("jev_prompt.py", {
          hook_event_name: "UserPromptSubmit",
          session_id: e.sessionID,
          prompt: e.prompt?.text ?? "",
        })
        if (route) e.prompt.text = `${e.prompt.text}\n\n${route}`
      })

      const checkProjectRules = (rules, tool, input) => {
        const permissions = projectPermissions(rules, directory)
        if (!permissions.length) return
        for (const [action, resource] of permissionChecks(tool, input, directory)) {
          const effect = ruleEffect(permissions, action, resource)
          if (effect === "deny") {
            throw new Error(`devkit: project rule denies ${action} ${resource}`)
          }
          if (effect === "ask") {
            throw new Error(`devkit: project rule asks before ${action} ${resource}; the plugin cannot ask, so the call is blocked`)
          }
        }
      }

      const runGuards = async (rules, e) => {
        for (const guard of rules.guards) {
          const event = JSON.stringify({
            hook_event_name: "PreToolUse",
            session_id: e.sessionID,
            cwd: directory,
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
        checkProjectRules(rules, e.tool, e.input)
        await runGuards(rules, e)
        if (e.tool === "subagent") await route(e)
      })
    },
  }
}

export default createPlugin()

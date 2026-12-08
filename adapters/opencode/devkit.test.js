// Tests of the devkit OpenCode plugin. Run: node --test adapters/opencode/
// The Python calls are faked, except in the last group, which runs the real harness_io.py.
import assert from "node:assert/strict"
import { chmodSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { dirname, join } from "node:path"
import { afterEach, describe, test } from "node:test"
import { fileURLToPath } from "node:url"

import plugin, { createPlugin, devkitRoot, permissionChecks, ruleEffect, runCommand, wildcardMatches } from "./devkit.js"

const here = dirname(fileURLToPath(import.meta.url))
const tmp = []
const tempDir = () => {
  const dir = realpathSync(mkdtempSync(join(tmpdir(), "devkit-oc-")))
  tmp.push(dir)
  return dir
}
afterEach(() => {
  while (tmp.length) rmSync(tmp.pop(), { recursive: true, force: true })
})

/** A fake OpenCode ctx that keeps the hooks. */
function fakeCtx(directory) {
  const hooks = {}
  return {
    hooks,
    location: { directory },
    session: { hook: async (name, fn) => void (hooks[`session.${name}`] = fn) },
    tool: { hook: async (name, fn) => void (hooks[`tool.${name}`] = fn) },
  }
}

/** A fake runner. `script(name, args, event)` returns {code, stdout, stderr}. */
function fakeRunner(script) {
  const calls = []
  const run = async (cmd, args, input) => {
    const event = input ? JSON.parse(input) : undefined
    const name = args[0].split("/").pop()
    const kind = name === "harness_io.py" ? `guard:${args[2]}` : name
    calls.push({ cmd, args, event, kind })
    const r = (await script(kind, args, event)) ?? {}
    return { code: 0, stdout: "", stderr: "", ...r }
  }
  return { run, calls }
}

async function setup({ script = () => ({}), rules, models, directory } = {}) {
  const root = tempDir()
  directory ??= tempDir()
  if (rules !== undefined) writeFileSync(join(root, "rules.json"), typeof rules === "string" ? rules : JSON.stringify(rules))
  if (models !== undefined) writeFileSync(join(root, "models.json"), JSON.stringify(models))
  const runner = fakeRunner(script)
  const warnings = []
  const ctx = fakeCtx(directory)
  await createPlugin({ root, run: runner.run, warn: (m) => warnings.push(m) }).setup(ctx)
  return { ctx, root, directory, warnings, ...runner }
}

const context = (h, sessionID = "s1") => {
  const e = { sessionID, system: [{ type: "text", text: "base" }] }
  return h.ctx.hooks["session.context"](e).then(() => e)
}
const guideScript = (kind) => (kind === "session_guide.py" ? { stdout: "GUIDE TEXT\n" } : undefined)

describe("session guide", () => {
  test("two context calls both carry the guide; the script runs once", async () => {
    const h = await setup({ script: guideScript })
    const first = await context(h)
    const second = await context(h)
    for (const e of [first, second]) {
      assert.deepEqual(e.system, [{ type: "text", text: "base" }, { type: "text", text: "GUIDE TEXT" }])
    }
    assert.equal(h.calls.filter((c) => c.kind === "session_guide.py").length, 1)
  })

  test("each session has its own guide and its own call", async () => {
    const h = await setup({ script: guideScript })
    await context(h, "a")
    await context(h, "b")
    await context(h, "a")
    const calls = h.calls.filter((c) => c.kind === "session_guide.py")
    assert.deepEqual(calls.map((c) => c.event.session_id), ["a", "b"])
  })

  test("the script gets the harness flag, the cwd and a SessionStart event", async () => {
    const h = await setup({ script: guideScript })
    await context(h)
    const call = h.calls[0]
    assert.equal(call.cmd, "python3")
    assert.deepEqual(call.args, [join(h.root, "hooks", "session_guide.py"), "--harness", "opencode"])
    assert.equal(call.event.cwd, h.directory)
    assert.equal(call.event.hook_event_name, "SessionStart")
  })

  test("an empty guide (devkit is off here) adds nothing and is not asked again", async () => {
    const h = await setup({ script: () => ({ stdout: "\n" }) })
    assert.equal((await context(h)).system.length, 1)
    await context(h)
    assert.equal(h.calls.length, 1)
  })

  test("a failed Python call fails open with a warning, then is tried again", async () => {
    let n = 0
    const h = await setup({ script: () => (++n === 1 ? { code: 1, stderr: "boom" } : { stdout: "GUIDE TEXT" }) })
    const first = await context(h)
    assert.equal(first.system.length, 1)
    assert.equal(h.warnings.length, 1)
    assert.match(h.warnings[0], /session_guide\.py failed/)
    const second = await context(h)
    assert.equal(second.system.length, 2)
  })

  test("a Python call that cannot start fails open", async () => {
    const h = await setup({ script: () => ({ code: -1, error: "spawn python3 ENOENT" }) })
    assert.equal((await context(h)).system.length, 1)
    assert.match(h.warnings[0], /ENOENT/)
  })
})

describe("prompt hook", () => {
  const prompt = (h, text = "fix the bug") => {
    const e = { sessionID: "s1", prompt: { text } }
    return h.ctx.hooks["session.prompt"](e).then(() => e)
  }

  test("appends the route line", async () => {
    const h = await setup({ script: (k) => (k === "jev_prompt.py" ? { stdout: "devkit route: simple (p=0.90)\n" } : undefined) })
    const e = await prompt(h)
    assert.equal(e.prompt.text, "fix the bug\n\ndevkit route: simple (p=0.90)")
    const call = h.calls[0]
    assert.deepEqual(call.args, [join(h.root, "hooks", "jev_prompt.py"), "--harness", "opencode"])
    assert.equal(call.event.prompt, "fix the bug")
    assert.equal(call.event.hook_event_name, "UserPromptSubmit")
  })

  test("no output leaves the prompt as it is", async () => {
    const h = await setup()
    assert.equal((await prompt(h)).prompt.text, "fix the bug")
  })

  test("a failed Python call does not block the prompt", async () => {
    const h = await setup({ script: () => ({ code: 3, stderr: "x" }) })
    const e = await prompt(h)
    assert.equal(e.prompt.text, "fix the bug")
    assert.equal(h.warnings.length, 1)
  })
})

const before = (h, tool, input, sessionID = "s1") => {
  const e = { tool, input, sessionID }
  return h.ctx.hooks["tool.execute.before"](e).then(() => e)
}
const GUARD = { matcher: "Bash", script: "/oc/devkit/guards/g.sh" }

describe("guards", () => {
  test("a guard that exits 2 blocks the tool with its message", async () => {
    const h = await setup({
      rules: { version: 1, projects: {}, guards: [GUARD] },
      script: (k) => (k.startsWith("guard:") ? { code: 2, stderr: "devkit guard: rm is denied\n" } : undefined),
    })
    await assert.rejects(before(h, "shell", { command: "rm -rf x" }), /devkit guard: rm is denied/)
  })

  test("the guard runner gets the script, the matcher and the OpenCode event", async () => {
    const h = await setup({ rules: { version: 1, projects: {}, guards: [GUARD] } })
    await before(h, "shell", { command: "ls" })
    const call = h.calls[0]
    assert.deepEqual(call.args, [join(h.root, "hooks", "harness_io.py"), "guard", GUARD.script, GUARD.matcher])
    assert.equal(call.event.tool_name, "shell")
    assert.deepEqual(call.event.tool_input, { command: "ls" })
    assert.equal(call.event.cwd, h.directory)
    assert.equal(call.event.session_id, "s1")
  })

  test("a guard that exits 0 allows the tool; every guard runs", async () => {
    const h = await setup({ rules: { version: 1, projects: {}, guards: [GUARD, { matcher: "*", script: "/g2" }] } })
    await before(h, "shell", { command: "ls" })
    assert.deepEqual(h.calls.map((c) => c.kind), ["guard:/oc/devkit/guards/g.sh", "guard:/g2"])
  })

  test("the first blocking guard stops the others", async () => {
    const h = await setup({
      rules: { version: 1, projects: {}, guards: [GUARD, { matcher: "*", script: "/g2" }] },
      script: () => ({ code: 2, stderr: "no" }),
    })
    await assert.rejects(before(h, "shell", { command: "ls" }))
    assert.equal(h.calls.length, 1)
  })

  test("fail toward blocking: a guard that cannot run, times out or exits 1 blocks", async () => {
    for (const result of [
      { code: -1, error: "spawn python3 ENOENT" },
      { code: -2, error: "timeout after 15000 ms" },
      { code: 1, stderr: "" },
    ]) {
      const h = await setup({ rules: { version: 1, projects: {}, guards: [GUARD] }, script: () => result })
      await assert.rejects(before(h, "read", { path: "a" }), /devkit guard .* blocked read/)
    }
  })

  test("no rules.json: nothing runs, the tool goes on", async () => {
    const h = await setup()
    const e = await before(h, "shell", { command: "ls" })
    assert.equal(h.calls.length, 0)
    assert.deepEqual(e.input, { command: "ls" })
  })

  test("fail toward blocking: a rules.json that cannot be read blocks", async () => {
    for (const rules of ["{bad", "[]", JSON.stringify({ guards: [{ matcher: 1 }] }), JSON.stringify({ guards: "x" })]) {
      const h = await setup({ rules })
      await assert.rejects(before(h, "shell", { command: "ls" }), /devkit: .*rules\.json/)
    }
  })

  test("rules.json is read on every call (learn changes it while OpenCode runs)", async () => {
    const h = await setup()
    await before(h, "shell", { command: "ls" })
    writeFileSync(join(h.root, "rules.json"), JSON.stringify({ guards: [GUARD] }))
    await before(h, "shell", { command: "ls" })
    assert.equal(h.calls.length, 1)
  })
})

describe("project rules", () => {
  const rulesFor = (directory, permissions) => ({ version: 1, projects: { [directory]: { permissions } }, guards: [] })
  const blocked = async (permissions, tool, input) => {
    const directory = tempDir()
    const h = await setup({ directory, rules: rulesFor(directory, permissions) })
    return before(h, tool, input).then(
      () => false,
      (error) => error.message,
    )
  }

  test("a deny rule blocks; the shell resource is the command and each subcommand", async () => {
    const deny = [{ action: "shell", resource: "git push *", effect: "deny" }]
    assert.match(await blocked(deny, "shell", { command: "git push origin main" }), /denies shell/)
    assert.match(await blocked(deny, "shell", { command: "git push" }), /denies shell/)
    assert.match(await blocked(deny, "shell", { command: "echo hi && git push -f" }), /denies shell git push -f/)
    assert.equal(await blocked(deny, "shell", { command: "git status" }), false)
  })

  test("the last matching rule wins", async () => {
    const perms = [
      { action: "shell", resource: "git *", effect: "deny" },
      { action: "shell", resource: "git status", effect: "allow" },
    ]
    assert.equal(await blocked(perms, "shell", { command: "git status" }), false)
    assert.match(await blocked(perms, "shell", { command: "git push" }), /denies/)
  })

  test("an ask rule blocks, because the plugin cannot ask", async () => {
    const ask = [{ action: "shell", resource: "npm publish*", effect: "ask" }]
    assert.match(await blocked(ask, "shell", { command: "npm publish" }), /cannot ask/)
  })

  test("file tools use paths relative to the project as OpenCode does; edit, write and patch share the edit action", async () => {
    const deny = [{ action: "edit", resource: ".env", effect: "deny" }, { action: "edit", resource: "*/.env", effect: "deny" }]
    assert.match(await blocked(deny, "write", { path: ".env", content: "x" }), /denies edit .env$/)
    assert.match(await blocked(deny, "edit", { path: "sub/.env", oldString: "a", newString: "b" }), /denies edit sub\/.env/)
    assert.match(await blocked(deny, "patch", { patchText: "*** Begin Patch\n*** Update File: .env\n*** End Patch" }), /denies edit/)
    assert.equal(await blocked(deny, "read", { path: ".env" }), false)
    assert.match(await blocked([{ action: "read", resource: ".env", effect: "deny" }], "read", { path: ".env" }), /denies read/)
  })

  test("a project rule from rules.py (Read(/.env*) -> read .env*) blocks an absolute path in the project (smoke run 1)", async () => {
    const directory = tempDir()
    const perms = [{ action: "read", resource: ".env*", effect: "deny" }, { action: "edit", resource: ".env*", effect: "deny" }]
    const h = await setup({ directory, rules: rulesFor(directory, perms) })
    await assert.rejects(before(h, "read", { path: join(directory, ".env") }), /denies read .env$/)
    await assert.rejects(before(h, "write", { path: join(directory, ".env.local"), content: "x" }), /denies edit .env.local/)
    await before(h, "read", { path: join(directory, "src", ".env") })
    await before(h, "read", { path: "/elsewhere/.env" })
  })

  test("whole-tool rules", async () => {
    assert.match(await blocked([{ action: "websearch", resource: "*", effect: "deny" }], "websearch", { query: "q" }), /denies websearch/)
    assert.match(await blocked([{ action: "subagent", resource: "*", effect: "deny" }], "subagent", { agent: "general" }), /denies subagent/)
  })

  test("rules of another project do not apply; a subfolder uses the rules of its project", async () => {
    const root = tempDir()
    const sub = join(root, "pkg")
    mkdirSync(sub)
    const rules = {
      version: 1,
      guards: [],
      projects: {
        [root]: { permissions: [{ action: "shell", resource: "rm *", effect: "deny" }] },
        "/some/other/project": { permissions: [{ action: "shell", resource: "ls", effect: "deny" }] },
      },
    }
    const h = await setup({ directory: sub, rules })
    await before(h, "shell", { command: "ls" })
    await assert.rejects(before(h, "shell", { command: "rm x" }), /denies/)
  })

  test("project rules run before the guards", async () => {
    const directory = tempDir()
    const rules = { ...rulesFor(directory, [{ action: "shell", resource: "*", effect: "deny" }]), guards: [GUARD] }
    const h = await setup({ directory, rules })
    await assert.rejects(before(h, "shell", { command: "ls" }))
    assert.equal(h.calls.length, 0)
  })

  test("wildcards and permission checks", () => {
    assert.ok(wildcardMatches("git push *", "git push"))
    assert.ok(wildcardMatches("git push *", "git push origin"))
    assert.ok(!wildcardMatches("git push *", "git pusher"))
    assert.ok(wildcardMatches("a?c", "abc"))
    assert.ok(wildcardMatches("*.env", "/x/y/.env"))
    assert.ok(!wildcardMatches("a.c", "abc"))
    assert.equal(ruleEffect([{ action: "a", resource: "*", effect: "deny" }], "b", "x"), undefined)
    assert.deepEqual(permissionChecks("glob", { pattern: "*" }, "/w"), [])
    assert.deepEqual(permissionChecks("read", { path: "a" }, "/w"), [["read", "a"]])
    assert.deepEqual(permissionChecks("read", { path: "/w/s/a" }, "/w"), [["read", "s/a"]])
    assert.deepEqual(permissionChecks("read", { path: "/w" }, "/w"), [["read", "."]])
    assert.deepEqual(permissionChecks("read", { path: "/wx/a" }, "/w"), [["read", "/wx/a"]])
    assert.deepEqual(permissionChecks("edit", { path: "../b" }, "/w/s"), [["edit", "/w/b"]])
  })
})

describe("router", () => {
  const routerOut = (model) => JSON.stringify({ hookSpecificOutput: { updatedInput: { model } } })
  const input = { agent: "general", description: "d", prompt: "p" }

  test("sets the subagent model that the router gives, mapped by models.json", async () => {
    const h = await setup({
      models: { haiku: "github-copilot/gpt-5-mini" },
      script: (k) => (k === "jev_router.py" ? { stdout: routerOut("haiku") } : undefined),
    })
    const e = await before(h, "subagent", input)
    assert.equal(e.input.model, "github-copilot/gpt-5-mini")
    assert.equal(e.input.agent, "general")
    const call = h.calls.find((c) => c.kind === "jev_router.py")
    assert.deepEqual(call.args, [join(h.root, "hooks", "jev_router.py"), "--harness", "opencode"])
    assert.equal(call.event.tool_name, "subagent")
    assert.deepEqual(call.event.tool_input, input)
  })

  test("no mapping for the model: the input stays as it is", async () => {
    const h = await setup({ models: { sonnet: "a/b" }, script: (k) => (k === "jev_router.py" ? { stdout: routerOut("opus") } : undefined) })
    assert.deepEqual((await before(h, "subagent", input)).input, input)
    const h2 = await setup({ script: (k) => (k === "jev_router.py" ? { stdout: routerOut("opus") } : undefined) })
    assert.deepEqual((await before(h2, "subagent", input)).input, input)
  })

  test("a failed router, bad output or no decision never blocks the tool", async () => {
    for (const result of [{ code: 1, stderr: "x" }, { stdout: "not json" }, { stdout: "" }, { code: -2, error: "timeout" }]) {
      const h = await setup({ models: { haiku: "a/b" }, script: () => result })
      assert.deepEqual((await before(h, "subagent", input)).input, input)
    }
  })

  test("a model that is already set is kept and the router is not asked", async () => {
    const h = await setup({ models: { haiku: "a/b" }, script: () => ({ stdout: routerOut("haiku") }) })
    const e = await before(h, "subagent", { ...input, model: "x/y" })
    assert.equal(e.input.model, "x/y")
    assert.equal(h.calls.length, 0)
  })

  test("other tools do not ask the router; guards run before the router", async () => {
    const h = await setup({ rules: { guards: [GUARD] }, models: { haiku: "a/b" }, script: (k) => (k === "jev_router.py" ? { stdout: routerOut("haiku") } : undefined) })
    await before(h, "shell", { command: "ls" })
    assert.deepEqual(h.calls.map((c) => c.kind), ["guard:/oc/devkit/guards/g.sh"])
    h.calls.length = 0
    await before(h, "subagent", input)
    assert.deepEqual(h.calls.map((c) => c.kind), ["guard:/oc/devkit/guards/g.sh", "jev_router.py"])
  })

  test("a blocking guard stops the router", async () => {
    const h = await setup({ rules: { guards: [{ matcher: "*", script: "/g" }] }, script: () => ({ code: 2, stderr: "no" }) })
    await assert.rejects(before(h, "subagent", input))
    assert.deepEqual(h.calls.map((c) => c.kind), ["guard:/g"])
  })
})

describe("plugin shape and paths", () => {
  test("default export has an id and a setup function", () => {
    assert.equal(plugin.id, "devkit")
    assert.equal(typeof plugin.setup, "function")
  })

  test("devkit root: OPENCODE_CONFIG_DIR, else XDG_CONFIG_HOME, else ~/.config", () => {
    assert.equal(devkitRoot({ OPENCODE_CONFIG_DIR: "/c", XDG_CONFIG_HOME: "/x", HOME: "/h" }), "/c/devkit")
    assert.equal(devkitRoot({ XDG_CONFIG_HOME: "/x", HOME: "/h" }), "/x/opencode/devkit")
    assert.equal(devkitRoot({ HOME: "/h" }), "/h/.config/opencode/devkit")
    assert.equal(devkitRoot({ OPENCODE_CONFIG_DIR: "", XDG_CONFIG_HOME: "", HOME: "/h" }), "/h/.config/opencode/devkit")
  })

  test("runCommand never rejects", async () => {
    const missing = await runCommand("/no/such/command", [], "")
    assert.equal(missing.code, -1)
    const ok = await runCommand("cat", [], "hi")
    assert.deepEqual([ok.code, ok.stdout], [0, "hi"])
    const slow = await runCommand("sleep", ["5"], "", { timeoutMs: 100 })
    assert.equal(slow.code, -2)
  })
})

describe("with the real Python runner (harness_io.py guard)", () => {
  /** A devkit root with hooks/harness_io.py (copied from core/hooks) and a guard script. */
  async function realSetup(guardBody, matcher, directory = tempDir()) {
    const root = tempDir()
    mkdirSync(join(root, "hooks"))
    const source = join(here, "..", "..", "core", "hooks", "harness_io.py")
    writeFileSync(join(root, "hooks", "harness_io.py"), readFileSync(source))
    const script = join(root, "guard.sh")
    writeFileSync(script, `#!/bin/sh\n${guardBody}\n`)
    chmodSync(script, 0o755)
    writeFileSync(join(root, "rules.json"), JSON.stringify({ version: 1, projects: {}, guards: [{ matcher, script }] }))
    const ctx = fakeCtx(directory)
    await createPlugin({ root, warn: () => {} }).setup(ctx)
    return { ctx, root }
  }

  test("a guard on the devkit name Bash blocks the OpenCode shell tool", async () => {
    const h = await realSetup(`grep -q BLOCKME && { echo 'devkit guard: BLOCKME is denied' >&2; exit 2; }; exit 0`, "Bash")
    await assert.rejects(before(h, "shell", { command: "echo BLOCKME" }), /BLOCKME is denied/)
    await before(h, "shell", { command: "echo ok" })
  })

  test("a guard on Edit|Write sees the absolute file_path of edit, write and patch", async () => {
    const directory = tempDir()
    const h = await realSetup(`grep -q '"file_path": "${directory}/' && exit 2; exit 0`, "Edit|Write", directory)
    await assert.rejects(before(h, "write", { path: "a.txt", content: "x" }))
    await assert.rejects(before(h, "edit", { path: "a.txt", oldString: "a", newString: "b" }))
    await assert.rejects(before(h, "patch", { patchText: `*** Begin Patch\n*** Add File: ${directory}/n.txt\n+x\n*** End Patch` }))
    await before(h, "read", { path: "a.txt" })
  })

  test("a matcher that does not select the tool lets it through", async () => {
    const h = await realSetup("exit 2", "Write")
    await before(h, "shell", { command: "ls" })
    await assert.rejects(before(h, "write", { path: "a", content: "x" }))
  })

  test("a guard script that is missing blocks", async () => {
    const h = await realSetup("exit 0", "*")
    rmSync(join(h.root, "guard.sh"))
    await assert.rejects(before(h, "shell", { command: "ls" }), /did not run/)
  })
})

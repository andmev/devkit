// Tests of the devkit OpenCode plugin. Run: node --test adapters/opencode/devkit.test.js
// The Python calls are faked, except in the last group, which runs the real harness_io.py.
import assert from "node:assert/strict"
import {
  chmodSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  realpathSync,
  rmSync,
  statSync,
  symlinkSync,
  writeFileSync,
} from "node:fs"
import { execFileSync } from "node:child_process"
import { homedir, tmpdir } from "node:os"
import { dirname, join } from "node:path"
import { afterEach, describe, test } from "node:test"
import { fileURLToPath } from "node:url"

import plugin, {
  ansiC,
  COVERED_TOOLS,
  createPlugin,
  devkitRoot,
  globTest,
  guardInput,
  machinePath,
  permissionChecks,
  projectDecision,
  ruleEffect,
  runCommand,
  searchWildcards,
  tokenizeShell,
  wildcardIntersects,
  wildcardMatches,
} from "./devkit.js"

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
    permission: { hook: async (name, fn) => void (hooks[`permission.${name}`] = fn) },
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

async function setup({ script = () => ({}), rules, models, directory, git } = {}) {
  const root = tempDir()
  directory ??= tempDir()
  if (rules !== undefined) writeFileSync(join(root, "rules.json"), typeof rules === "string" ? rules : JSON.stringify(rules))
  if (models !== undefined) writeFileSync(join(root, "models.json"), JSON.stringify(models))
  const runner = fakeRunner(script)
  const warnings = []
  const ctx = fakeCtx(directory)
  await createPlugin({ root, run: runner.run, warn: (m) => warnings.push(m), git }).setup(ctx)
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

  test("rules cover only the core tools; other tools are left to OpenCode's native permissions", async () => {
    assert.deepEqual([...COVERED_TOOLS].sort(), ["edit", "glob", "grep", "patch", "read", "shell", "write"])
    for (const [tool, input] of [
      ["webfetch", { url: "https://example.com/x" }],
      ["websearch", { query: "q" }],
      ["subagent", { agent: "general" }],
      ["skill", { id: "x" }],
      ["github_create_issue", { title: "t" }],
    ]) {
      const deny = [{ action: tool, resource: "*", effect: "deny" }, { action: "*", resource: "*", effect: "deny" }]
      assert.equal(await blocked(deny, tool, input), false, tool)
      assert.deepEqual(permissionChecks(tool, input, "/w"), [], tool)
    }
    // A global deny of an out-of-scope tool does nothing in the plugin either.
    const h = await setup({ rules: { version: 1, projects: {}, global: { permissions: [
      { action: "webfetch", resource: "*", effect: "deny" },
    ] }, guards: [] } })
    await before(h, "webfetch", { url: "https://example.com" })
    // The covered tools are still enforced.
    const all = [{ action: "*", resource: "*", effect: "deny" }]
    for (const [tool, input] of [
      ["shell", { command: "ls" }],
      ["read", { path: "a" }],
      ["write", { path: "a", content: "x" }],
      ["edit", { path: "a", oldString: "a", newString: "b" }],
      ["patch", { patchText: "*** Begin Patch\n*** Add File: a\n+x\n*** End Patch" }],
      ["grep", { pattern: "x" }],
      ["glob", { pattern: "*" }],
    ]) assert.match(await blocked(all, tool, input), /denies/, tool)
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
    assert.deepEqual(permissionChecks("glob", { pattern: "*" }, "/w"), [["glob", "*"], ["read", "."]])
    assert.deepEqual(permissionChecks("todo", {}, "/w"), [])
    assert.deepEqual(permissionChecks("read", { path: "a" }, "/w"), [["read", "a"]])
    assert.deepEqual(permissionChecks("read", { path: "/w/s/a" }, "/w"), [["read", "s/a"]])
    assert.deepEqual(permissionChecks("read", { path: "/w" }, "/w"), [["read", "."]])
    assert.deepEqual(permissionChecks("read", { path: "/wx/a" }, "/w"), [["read", "/wx/a"]])
    assert.deepEqual(permissionChecks("edit", { path: "../b" }, "/w/s"), [["edit", "/w/b"]])
  })
})

describe("project rules: review findings", () => {
  const rulesFor = (key, permissions) => ({ version: 1, projects: { [key]: { permissions } }, guards: [] })
  const outcome = (h, tool, input) =>
    before(h, tool, input).then(
      () => false,
      (error) => error.message,
    )

  test("shell forms that hide a denied command are blocked (table)", async () => {
    const directory = tempDir()
    const h = await setup({ directory, rules: rulesFor(directory, [{ action: "shell", resource: "git push *", effect: "deny" }]) })
    const table = [
      ["(git push origin main)", /denies shell git push origin main/],
      ["echo $(git push origin main)", /denies shell git push origin main/],
      ["echo `git push origin main`", /denies shell git push origin main/],
      ["FOO=1 git push origin main", /denies shell git push origin main/],
      ['FOO="a b" BAR=2 git push origin main', /denies shell git push origin main/],
      ["git  push   origin main", /denies shell git push origin main/],
      ["git\tpush origin main", /denies shell git push origin main/],
      ["env FOO=1 git push", /denies shell git push/],
      ["command git push", /denies/],
      ["sudo -E git push", /denies/],
      ['g"it" push origin', /denies/],
      ["git \\\npush origin", /denies/],
      ["ls; { git push; }", /denies/],
      ["cat <(git push)", /denies/],
      ["eval 'git push'", /cannot be analyzed \(dynamic execution \(eval\)\)/],
      ["bash -c 'git push'", /cannot be analyzed \(dynamic execution \(bash -c\)\)/],
      ["sh -ec 'git push'", /cannot be analyzed/],
      ["/bin/zsh -c x", /cannot be analyzed/],
      ["$CMD push origin", /cannot be analyzed \(a variable as the command\)/],
      ["echo (", /cannot be analyzed \(unbalanced parentheses\)/],
      ["echo `x", /cannot be analyzed \(unbalanced backticks\)/],
      ["git status", false],
      ["echo git push", false],
      ["git status && echo $(date)", false],
      ["bash script.sh", false],
    ]
    for (const [command, want] of table) {
      const got = await outcome(h, "shell", { command })
      if (want === false) assert.equal(got, false, command)
      else assert.match(String(got), want, command)
    }
  })

  test("an unanalyzable command passes when no shell deny or ask rule exists", async () => {
    const directory = tempDir()
    const h = await setup({ directory, rules: rulesFor(directory, [{ action: "read", resource: ".env*", effect: "deny" }, { action: "shell", resource: "ls", effect: "allow" }]) })
    assert.equal(await outcome(h, "shell", { command: "eval 'git push'" }), false)
    const h2 = await setup({ directory, rules: rulesFor(directory, [{ action: "shell", resource: "npm publish*", effect: "ask" }]) })
    assert.match(await outcome(h2, "shell", { command: "bash -c x" }), /cannot be analyzed/)
  })

  test("read and edit ignore case on darwin and win32, as OpenCode does", () => {
    const perms = [{ action: "read", resource: ".env*", effect: "deny" }, { action: "shell", resource: "git push *", effect: "deny" }]
    assert.equal(ruleEffect(perms, "read", ".ENV", "darwin"), "deny")
    assert.equal(ruleEffect(perms, "read", ".Env.local", "win32"), "deny")
    assert.equal(ruleEffect(perms, "read", ".ENV", "linux"), undefined)
    assert.equal(ruleEffect(perms, "shell", "GIT PUSH x", "darwin"), undefined)
    assert.equal(ruleEffect(perms, "shell", "GIT PUSH x", "win32"), "deny")
  })

  test("a read of .ENV is blocked by the plugin on this Mac", { skip: process.platform !== "darwin" }, async () => {
    const directory = tempDir()
    const h = await setup({ directory, rules: rulesFor(directory, [{ action: "read", resource: ".env*", effect: "deny" }]) })
    assert.match(await outcome(h, "read", { path: ".ENV" }), /denies read .ENV/)
  })

  test("a session in a subfolder: paths are relative to the project key", async () => {
    const key = tempDir()
    const sub = join(key, "sub")
    mkdirSync(sub)
    const directory = sub
    const h = await setup({ directory, rules: rulesFor(key, [{ action: "read", resource: ".env*", effect: "deny" }]) })
    assert.match(await outcome(h, "read", { path: join(key, ".env") }), /denies read .env$/)
    assert.match(await outcome(h, "read", { path: "../.env" }), /denies read .env$/)
    assert.match(await outcome(h, "read", { path: ".env" }), /denies read/) // relative to the session folder too
    assert.equal(await outcome(h, "read", { path: join(key, "src.txt") }), false)
  })

  test("exec Case B: the session stays in the main checkout, the worker reads a worktree file", async () => {
    const key = tempDir()
    const wt = join(key, ".claude", "worktrees", "x")
    mkdirSync(wt, { recursive: true })
    writeFileSync(join(wt, ".git"), `gitdir: ${join(key, ".git", "worktrees", "x")}\n`)
    const h = await setup({ directory: key, rules: rulesFor(key, [{ action: "read", resource: ".env*", effect: "deny" }, { action: "edit", resource: ".env*", effect: "deny" }]) })
    assert.match(await outcome(h, "read", { path: join(wt, ".env") }), /denies read .env$/)
    assert.match(await outcome(h, "write", { path: join(wt, ".env.local"), content: "x" }), /denies edit .env.local/)
    assert.equal(await outcome(h, "read", { path: join(wt, "src", "a.txt") }), false)
  })

  test("a target file in another project uses that project's rules", async () => {
    const other = tempDir()
    const h = await setup({ rules: rulesFor(other, [{ action: "read", resource: ".env*", effect: "deny" }]) })
    assert.match(await outcome(h, "read", { path: join(other, ".env") }), /denies read .env$/)
  })

  test("grep and glob: the path is a read resource; a bare Grep or Glob rule blocks the tool", async () => {
    const directory = tempDir()
    const h = await setup({ directory, rules: rulesFor(directory, [{ action: "read", resource: ".env*", effect: "deny" }]) })
    assert.match(await outcome(h, "grep", { pattern: ".", path: ".env" }), /denies read .env$/)
    assert.match(await outcome(h, "glob", { pattern: "*", path: join(directory, ".env.d") }), /denies read .env.d/)
    assert.equal(await outcome(h, "grep", { pattern: "x" }), false)
    const h2 = await setup({ directory, rules: rulesFor(directory, [{ action: "grep", resource: "*", effect: "deny" }]) })
    assert.match(await outcome(h2, "grep", { pattern: "x" }), /denies grep x/)
  })

  test("a shell workdir: guards get it as cwd; rules of its project apply", async () => {
    const other = tempDir()
    const h = await setup({
      rules: { version: 1, guards: [GUARD], projects: { [other]: { permissions: [{ action: "shell", resource: "rm *", effect: "deny" }] } } },
    })
    await before(h, "shell", { command: "ls", workdir: other })
    assert.equal(h.calls[0].event.cwd, other)
    await before(h, "shell", { command: "ls", workdir: "sub" })
    assert.equal(h.calls[1].event.cwd, join(h.directory, "sub"))
    await before(h, "read", { path: "a" })
    assert.equal(h.calls[2].event.cwd, h.directory)
    assert.match(await outcome(h, "shell", { command: "rm x", workdir: other }), /denies shell rm x/)
  })
})

describe("project rules: external review findings", () => {
  const rulesFor = (key, permissions) => ({ version: 1, projects: { [key]: { permissions } }, guards: [] })
  const outcome = (h, tool, input) =>
    before(h, tool, input).then(
      () => false,
      (error) => error.message,
    )

  test("shell compound commands: keywords are removed, unmodelled forms block (table)", async () => {
    const directory = tempDir()
    const h = await setup({ directory, rules: rulesFor(directory, [{ action: "shell", resource: "git push *", effect: "deny" }]) })
    const table = [
      ["if true; then git push origin main; fi", /denies shell git push origin main/],
      ["if git push; then :; fi", /denies shell git push/],
      ["if ! git push; then :; else git status; fi", /denies shell git push/],
      ["if false; then :; elif true; then git push; fi", /denies shell git push/],
      ["while true; do git push; done", /denies shell git push/],
      ["until git push; do :; done", /denies shell git push/],
      ["for x in a b; do git push origin $x; done", /denies shell git push origin \$x/],
      ["select x in a; do git push; done", /denies shell git push/],
      ["time git push", /denies shell git push/],
      ["case $x in a) git push;; esac", /denies shell git push/],
      ["case $x in a) echo;; esac", /cannot be analyzed/],
      ["f() { git push; }; f", /denies shell git push|cannot be analyzed/],
      ["g() { echo; }; g", /cannot be analyzed \(function definition\)/],
      ["function f { echo; }", /cannot be analyzed \(function is not analyzed\)/],
      ["cat <<EOF | sh\ngit push\nEOF", /denies|cannot be analyzed/],
      ["cat <<'EOF'\nhello\nEOF", /cannot be analyzed \(here-document\)/],
      ["coproc git status", /cannot be analyzed \(coproc is not analyzed\)/],
      ["echo $((1 + 2))", /cannot be analyzed \(arithmetic/],
      ["if true; then git status; fi", false],
      ["for f in *.md; do wc -l $f; done", false],
      ['git commit -m "fix case and function names"', false],
      ["cat a <<< b", false],
    ]
    for (const [command, want] of table) {
      const got = await outcome(h, "shell", { command })
      if (want === false) assert.equal(got, false, command)
      else assert.match(String(got), want, command)
    }
  })

  test("permission evaluate hook: OpenCode's scanned subcommands meet the project rules", async () => {
    const directory = tempDir()
    const h = await setup({
      directory,
      rules: rulesFor(directory, [
        { action: "shell", resource: "git push *", effect: "deny" },
        { action: "shell", resource: "npm publish*", effect: "ask" },
      ]),
    })
    const evaluate = async (resources, effect = "allow", metadata) => {
      const e = { sessionID: "s1", action: "shell", resources, effect, metadata }
      await h.ctx.hooks["permission.evaluate"](e)
      return e
    }
    const denied = await evaluate(["true", "git push origin main"])
    assert.equal(denied.effect, "deny")
    assert.match(denied.message, /denies shell git push origin main/)
    assert.equal((await evaluate(["npm publish"])).effect, "ask")
    assert.equal((await evaluate(["git status"])).effect, "allow")
    assert.equal((await evaluate(["eval x"], "ask", { reason: "dynamic" })).effect, "deny")
    const read = { sessionID: "s1", action: "read", resources: [".env"], effect: "allow" }
    await h.ctx.hooks["permission.evaluate"](read)
    assert.equal(read.effect, "allow") // no read rule: the read event stays allowed
    // Another project's rules do not apply; a broken rules.json denies.
    const other = await setup({ rules: rulesFor(directory, [{ action: "shell", resource: "*", effect: "deny" }]) })
    const e = { sessionID: "s1", action: "shell", resources: ["ls"], effect: "allow" }
    await other.ctx.hooks["permission.evaluate"](e)
    assert.equal(e.effect, "allow")
    const broken = await setup({ directory, rules: "{not json" })
    const b = { sessionID: "s1", action: "shell", resources: ["ls"], effect: "allow" }
    await broken.ctx.hooks["permission.evaluate"](b)
    assert.equal(b.effect, "deny")
  })

  test("permission evaluate hook: the project of the shell call's workdir applies, not only the session's", async () => {
    const p = tempDir()
    const q = tempDir()
    const h = await setup({ directory: q, rules: rulesFor(p, [{ action: "shell", resource: "git push *", effect: "deny" }]) })
    // execute.before sees the call (workdir /p); OpenCode then scans the command in /p and
    // gives the hook the resource with its unresolved escape.
    const call = { tool: "shell", sessionID: "s1", messageID: "m1", id: "c1", input: { command: "git status", workdir: p } }
    await h.ctx.hooks["tool.execute.before"](call)
    const e = {
      sessionID: "s1",
      action: "shell",
      resources: ["git $'push\\0x' origin main"],
      effect: "allow",
      source: { type: "tool", messageID: "m1", id: "c1" },
    }
    await h.ctx.hooks["permission.evaluate"](e)
    assert.equal(e.effect, "deny")
    assert.match(e.message, /project rule denies shell git push/) // bash ends $'...' at a NUL
    // OpenCode's scanner marks the escape unresolved: the whole command with a reason.
    const u = { ...e, effect: "allow", message: undefined, metadata: { reason: "unsupported escape" } }
    await h.ctx.hooks["permission.evaluate"](u)
    assert.equal(u.effect, "deny")
    assert.match(u.message, /cannot analyze/)
    // The same event for a call in /q (no workdir) keeps /q's rules: none.
    await h.ctx.hooks["tool.execute.before"]({ ...call, id: "c2", input: { command: "git status" } })
    const f = { ...e, effect: "allow", message: undefined, source: { type: "tool", messageID: "m1", id: "c2" } }
    await h.ctx.hooks["permission.evaluate"](f)
    assert.equal(f.effect, "allow")
  })

  test("grep and glob in a folder: files the search reaches meet read rules", async () => {
    const directory = tempDir()
    writeFileSync(join(directory, ".env"), "SECRET=1\n")
    writeFileSync(join(directory, ".env.local"), "SECRET=2\n")
    mkdirSync(join(directory, "src"))
    writeFileSync(join(directory, "src", "a.ts"), "x\n")
    const h = await setup({ directory, rules: rulesFor(directory, [{ action: "read", resource: ".env*", effect: "deny" }]) })
    assert.match(await outcome(h, "grep", { pattern: ".", path: ".", include: ".env" }), /denies read .env /)
    assert.match(await outcome(h, "grep", { pattern: ".", path: directory, include: "*.local" }), /denies read .env.local/)
    assert.match(await outcome(h, "grep", { pattern: "." }), /denies read .env/) // no include: the search reads .env
    assert.match(await outcome(h, "grep", { pattern: ".", include: "{.env,x}" }), /denies read .env/)
    assert.match(await outcome(h, "grep", { pattern: ".", include: "!*.ts" }), /denies read .env/)
    assert.equal(await outcome(h, "grep", { pattern: ".", include: "*.ts" }), false)
    assert.equal(await outcome(h, "grep", { pattern: ".", path: "src" }), false)
    assert.equal(await outcome(h, "grep", { pattern: ".", path: "src/a.ts" }), false)
    // glob: hidden files only on request.
    assert.equal(await outcome(h, "glob", { pattern: "**/*" }), false)
    assert.match(await outcome(h, "glob", { pattern: "**/*", hidden: true }), /denies read .env/)
    // A later allow rule wins for that file (last match).
    const h2 = await setup({
      directory,
      rules: rulesFor(directory, [
        { action: "read", resource: ".env*", effect: "deny" },
        { action: "read", resource: ".env.local", effect: "allow" },
      ]),
    })
    assert.equal(await outcome(h2, "grep", { pattern: ".", include: "*.local" }), false)
    assert.match(await outcome(h2, "grep", { pattern: ".", include: ".env" }), /denies read .env /)
  })

  test("glob path \"undefined\", \"null\" or \"\" is the session folder; grep keeps \"undefined\" as a folder", async () => {
    const directory = tempDir()
    writeFileSync(join(directory, ".env"), "SECRET=1\n")
    const h = await setup({ directory, rules: rulesFor(directory, [{ action: "read", resource: ".env*", effect: "deny" }]) })
    for (const path of ["undefined", "null", ""]) {
      assert.match(await outcome(h, "glob", { pattern: ".env", path, hidden: true }), /denies read .env/, path)
    }
    // grep.ts resolves "undefined" as a folder name: no such folder, nothing to read.
    assert.equal(await outcome(h, "grep", { pattern: ".", path: "undefined" }), false)
  })

  test("grep: a folder with too many files to check blocks when a deny rule can reach it", async () => {
    const directory = tempDir()
    mkdirSync(join(directory, "big"))
    for (let i = 0; i < 5100; i++) writeFileSync(join(directory, "big", `f${i}.txt`), "")
    const h = await setup({ directory, rules: rulesFor(directory, [{ action: "read", resource: "*.pem", effect: "deny" }]) })
    assert.match(await outcome(h, "grep", { pattern: "." }), /more than 5000 files/)
    assert.equal(await outcome(h, "grep", { pattern: ".", include: "*.txt" }), false) // *.txt cannot be *.pem
  })

  test("shell: quotes, redirections and dynamic words are normalized; unresolved forms block (table)", async () => {
    const directory = tempDir()
    const h = await setup({ directory, rules: rulesFor(directory, [{ action: "shell", resource: "git push *", effect: "deny" }]) })
    const table = [
      // Reviewer's forms (OpenCode's scanner keeps their text as written).
      ["2>/dev/null git push origin main", /denies shell git push origin main/],
      ["git $'push' origin main", /denies shell git push origin main/],
      [">out git push", /denies shell git push/],
      ['git "push"', /denies shell git push/],
      ["g\\it push", /denies shell git push/],
      ["$(echo git) push", /denies|cannot be analyzed \(a dynamic command word\)/],
      ["${X}push", /cannot be analyzed \((a dynamic command word|a variable as the command)\)/],
      // More redirections and quoting.
      ["git push origin main 2>&1 >/dev/null", /denies shell git push origin main/],
      ["&>log git push", /denies shell git push/],
      ["git 2>/dev/null push", /denies shell git push/],
      ["<in git push", /denies shell git push/],
      ["git $'\\x70ush'", /denies shell git push/],
      ['git $"push"', /denies shell git push/],
      ["git 'pu'\"sh\" x", /denies shell git push x/],
      ["sudo -u root git push", /denies shell git push/],
      ["git pu?h", /denies shell git pu\?h/],
      ["git pu[s]h x", /denies shell git pu\?h x/],
      ["git $(echo push) origin", /denies shell git \* origin/],
      ["git $X", /denies shell git \*/],
      ["$X", /cannot be analyzed \((a dynamic command word|a variable as the command)\)/],
      ["g* push", /cannot be analyzed \(a glob in the command word\)/],
      ["git {push,status}", /cannot be analyzed \(brace expansion\)/],
      ["echo 'unterminated", /cannot be analyzed \(unterminated '\)/],
      // Allowed: nothing here can run git push.
      ['git commit -m "push it" 2>/dev/null', false],
      ["npm test > out.txt 2>&1", false],
      ["find . -name '*.js' -exec wc -l {} \\;", false],
      ["ls *.md # git push", false],
      ["echo $HOME", false],
      ["git status --porcelain | grep push", false],
    ]
    for (const [command, want] of table) {
      const got = await outcome(h, "shell", { command })
      if (want === false) assert.equal(got, false, command)
      else assert.match(String(got), want, command)
    }
  })

  test("shell: the permission evaluate hook reads OpenCode's resource text with the tokenizer", async () => {
    const directory = tempDir()
    const h = await setup({ directory, rules: rulesFor(directory, [{ action: "shell", resource: "git push *", effect: "deny" }]) })
    for (const resource of ["2>/dev/null git push origin main", "git $'push' origin main", '"git" push']) {
      const e = { sessionID: "s1", action: "shell", resources: [resource], effect: "allow" }
      await h.ctx.hooks["permission.evaluate"](e)
      assert.equal(e.effect, "deny", resource)
    }
    const ok = { sessionID: "s1", action: "shell", resources: ["git status 2>/dev/null"], effect: "allow" }
    await h.ctx.hooks["permission.evaluate"](ok)
    assert.equal(ok.effect, "allow")
  })

  test("tokenizeShell: words, redirections and nested commands", () => {
    const words = (src) => tokenizeShell(src).commands.map((c) => c.map((w) => w.val))
    assert.deepEqual(words("2>/dev/null git push origin main"), [["git", "push", "origin", "main"]])
    assert.deepEqual(words("a 'b c' \"d $X\" e\\ f"), [["a", "b c", "d *", "e f"]])
    assert.deepEqual(words("echo $(git push) | tee >(wc) 2>&1"), [["git", "push"], ["echo", "*"], ["wc"], ["tee", "*"]])
    assert.deepEqual(words("x=1 y=$'a\\tb' cmd"), [["x=1", "y=a\tb", "cmd"]])
    assert.deepEqual(words("a; b && c || d & e\nf"), [["a"], ["b"], ["c"], ["d"], ["e"], ["f"]])
    assert.equal(ansiC("\\x41\\101\\u0042\\n"), "AAB\n")
  })

  test("grep include with **/ matches zero folders too", async () => {
    const directory = tempDir()
    mkdirSync(join(directory, "adapters", "opencode"), { recursive: true })
    writeFileSync(join(directory, "adapters", "opencode", "package.json"), "{}\n")
    mkdirSync(join(directory, "src"))
    writeFileSync(join(directory, "src", "a.ts"), "x\n")
    const h = await setup({ directory, rules: rulesFor(directory, [{ action: "read", resource: "adapters/opencode/package.json", effect: "deny" }]) })
    assert.match(await outcome(h, "grep", { pattern: ".", include: "**/adapters/opencode/package.json" }), /denies read adapters\/opencode\/package.json/)
    assert.match(await outcome(h, "grep", { pattern: ".", include: "**/opencode/**/*.json" }), /denies read adapters\/opencode\/package.json/)
    assert.match(await outcome(h, "grep", { pattern: ".", include: "adapters/**/package.json" }), /denies read/)
    assert.match(await outcome(h, "grep", { pattern: ".", path: "adapters", include: "**/package.json" }), /denies read/)
    assert.equal(await outcome(h, "grep", { pattern: ".", include: "**/src/*.ts" }), false)
    assert.deepEqual(searchWildcards("", "**/a/b.json"), ["a/b.json", "*/a/b.json"])
    assert.deepEqual(searchWildcards("d/", "x/**/y"), ["d/x/y", "d/x/*/y"])
    assert.equal(globTest("**/adapters/opencode/package.json")("adapters/opencode/package.json"), true)
    assert.equal(globTest("a/**/b")("a/b"), true)
    assert.equal(globTest("a/**/b")("a/x/y/b"), true)
  })

  test("local: paths (experimental.machines) meet the project rules and the guards", async () => {
    const directory = tempDir()
    writeFileSync(join(directory, ".env"), "SECRET=1\n")
    const h = await setup({ directory, rules: rulesFor(directory, [{ action: "read", resource: ".env*", effect: "deny" }, { action: "edit", resource: ".env*", effect: "deny" }]) })
    assert.match(await outcome(h, "read", { path: `local:${directory}/.env` }), /denies read .env$/)
    assert.match(await outcome(h, "write", { path: `local:${directory}/.env.x`, content: "" }), /denies edit .env.x/)
    assert.match(await outcome(h, "patch", { patchText: `*** Begin Patch\n*** Update File: local:${directory}/.env\n*** End Patch` }), /denies edit .env/)
    assert.match(await outcome(h, "grep", { pattern: ".", path: `local:${directory}` }), /denies read .env/)
    assert.match(await outcome(h, "read", { path: "gpu:/work/.env" }), /a path on another machine/)
    assert.match(await outcome(h, "grep", { pattern: ".", path: "gpu:~/x" }), /a path on another machine/)
    assert.equal(await outcome(h, "read", { path: `local:${directory}/src.txt` }), false)
    // Without a read rule, a machine path passes; "C:" and URLs are not machine paths.
    const h2 = await setup({ directory, rules: rulesFor(directory, [{ action: "shell", resource: "rm *", effect: "deny" }]) })
    assert.equal(await outcome(h2, "read", { path: "gpu:/work/.env" }), false)
    assert.equal(machinePath("C:/x"), undefined)
    assert.equal(machinePath("https://x"), undefined)
    assert.deepEqual(machinePath("local:/p/.env"), { machine: "local", rest: "/p/.env" })
    // Guards get the path without the prefix.
    assert.deepEqual(guardInput("read", { path: "local:/p/.env" }), { path: "/p/.env" })
    assert.equal(guardInput("patch", { patchText: "*** Add File: local:/p/x\n" }).patchText, "*** Add File: /p/x\n")
  })

  test("wildcardIntersects and globTest", () => {
    assert.equal(wildcardIntersects(".env*", "*local"), true)
    assert.equal(wildcardIntersects("*.pem", "*.ts"), false)
    assert.equal(wildcardIntersects("a?c", "*b*"), true)
    assert.equal(wildcardIntersects("src/*", "lib/*"), false)
    assert.equal(wildcardIntersects(".ENV", ".env", true), true)
    assert.equal(globTest("*.ts")("src/a.ts"), true)
    assert.equal(globTest("*.ts")("src/a.tsx"), false)
    assert.equal(globTest("src/**/*.ts")("src/x/y.ts"), true)
    assert.equal(globTest("src/*.ts")("lib/a.ts"), false)
    assert.equal(globTest("!*.ts")("a.js"), true)
    assert.equal(globTest("*.{js,ts}")("a.ts"), true)
  })
})

describe("external review findings 3", () => {
  const rulesFor = (key, permissions, extra = {}) => ({ version: 1, projects: { [key]: { permissions } }, guards: [], ...extra })
  const outcome = (h, tool, input) =>
    before(h, tool, input).then(
      () => false,
      (error) => error.message,
    )
  const ENV_DENY = [{ action: "edit", resource: ".env*", effect: "deny" }]

  test("patch headers are found as OpenCode's parser finds them (table)", async () => {
    const directory = tempDir()
    const h = await setup({ directory, rules: rulesFor(directory, ENV_DENY) })
    const wrap = (body) => `*** Begin Patch\n${body}\n*** End Patch`
    const blocked = [
      ` *** Add File: ${directory}/.env\n+X=1`,
      `\t*** Add File: .env\n+X=1`,
      `*** Add File:   .env  \n+X=1`,
      `*** Update File: a.txt\r\n*** Move to: .env\r\n@@\n-a\n+b`,
      `*** Update File: a.txt\n  *** Move to: .env\n@@\n-a\n+b`,
      `   *** Delete File: .env`,
      `*** Add File: local:${directory}/.env\n+X=1`,
    ]
    for (const body of blocked) assert.match(await outcome(h, "patch", { patchText: wrap(body) }), /denies edit .env/, body)
    // Wrapped in a heredoc, as patch.ts stripHeredoc accepts.
    assert.match(await outcome(h, "patch", { patchText: `cat <<'EOF'\n${wrap(" *** Add File: .env\n+X")}\nEOF` }), /denies edit .env/)
    // A near-header that devkit cannot read blocks while an edit rule exists.
    assert.match(await outcome(h, "patch", { patchText: wrap("***Add File: .env\n+X") }), /cannot read its path/)
    assert.match(await outcome(h, "patch", { patchText: wrap("*** add file: .env\n+X") }), /cannot read its path/)
    assert.equal(await outcome(h, "patch", { patchText: wrap(" *** Add File: src/a.txt\n+x") }), false)
    // Guards get the header without the leading space.
    assert.equal(guardInput("patch", { patchText: " *** Add File: local:/p/x\n+y" }).patchText, "*** Add File: /p/x\n+y")
  })

  test("shell workdir local:/p meets the rules of /p from a session elsewhere; guards get /p", async () => {
    const project = tempDir()
    const h = await setup({ rules: rulesFor(project, [{ action: "shell", resource: "git push *", effect: "deny" }], { guards: [GUARD] }) })
    assert.match(await outcome(h, "shell", { command: "git push origin main", workdir: `local:${project}` }), /denies shell git push/)
    const ok = await setup({ rules: { version: 1, projects: {}, guards: [GUARD] } })
    await before(ok, "shell", { command: "ls", workdir: `local:${project}` })
    assert.equal(ok.calls[0].event.cwd, project)
    // A workdir on another machine blocks while a shell rule exists.
    const inside = await setup({ directory: project, rules: rulesFor(project, [{ action: "shell", resource: "git push *", effect: "deny" }]) })
    assert.match(await outcome(inside, "shell", { command: "ls", workdir: "gpu:/work" }), /another machine/)
    assert.equal(await outcome(ok, "shell", { command: "ls", workdir: "gpu:/work" }), false)
  })

  test("global devkit denies hold even when an agent allows the action", async () => {
    // OpenCode puts agents.build.permissions ("shell *": allow) after the config rules, so
    // only the plugin can keep the learned deny.
    const h = await setup({ rules: { version: 1, projects: {}, global: { permissions: [
      { action: "shell", resource: "git push *", effect: "deny" },
      { action: "read", resource: "~/.ssh/*", effect: "deny" },
    ] }, guards: [] } })
    assert.match(await outcome(h, "shell", { command: "git push origin main" }), /global rule denies shell git push/)
    assert.equal(await outcome(h, "shell", { command: "git status" }), false)
    assert.match(await outcome(h, "read", { path: "~/.ssh/id_rsa" }), /global rule denies read/)
    const e = { sessionID: "s1", action: "shell", resources: ["git push origin main"], effect: "allow" }
    await h.ctx.hooks["permission.evaluate"](e)
    assert.equal(e.effect, "deny")
    assert.match(e.message, /global rule denies/)
  })

  test("rules.json with a wrong type blocks every call (table)", async () => {
    const directory = tempDir()
    const bad = [
      { version: 1, projects: { [directory]: { permissions: { action: "shell", resource: "*", effect: "deny" } } } },
      { version: 1, projects: { [directory]: { permissions: [{ action: "shell", resource: 1, effect: "deny" }] } } },
      { version: 1, projects: { [directory]: { permissions: [{ action: "shell", resource: "*", effect: "block" }] } } },
      { version: 1, projects: { [directory]: { permissions: [], extra: 1 } } },
      { version: 1, projects: { relative: { permissions: [] } } },
      { version: 1, projects: [] },
      { version: 2, projects: {} },
      { version: 1, unknown: {} },
      { version: 1, global: { permissions: [{ action: "shell", resource: "*", effect: "allow" }] } },
      { version: 1, global: [] },
      { version: 1, guards: [{ matcher: "Bash", script: 1 }] },
      { version: 1, guards: {} },
    ]
    for (const rules of bad) {
      const h = await setup({ directory, rules })
      assert.match(await outcome(h, "read", { path: "a.txt" }), /unexpected form/, JSON.stringify(rules))
      const e = { sessionID: "s1", action: "shell", resources: ["ls"], effect: "allow" }
      await h.ctx.hooks["permission.evaluate"](e)
      assert.equal(e.effect, "deny")
    }
    const good = await setup({ directory, rules: rulesFor(directory, []) })
    assert.equal(await outcome(good, "read", { path: "a.txt" }), false)
  })
})

describe("external review findings 5", () => {
  const rulesFor = (key, permissions, extra = {}) => ({ version: 1, projects: { [key]: { permissions } }, guards: [], ...extra })
  const outcome = (h, tool, input) =>
    before(h, tool, input).then(
      () => false,
      (error) => error.message,
    )
  const evaluate = async (h, action, resources) => {
    const e = { sessionID: "s1", action, resources, effect: "allow" }
    await h.ctx.hooks["permission.evaluate"](e)
    return e
  }

  test("env -S and other precommand options that carry a command (table)", async () => {
    const directory = tempDir()
    const h = await setup({ directory, rules: rulesFor(directory, [{ action: "shell", resource: "git push *", effect: "deny" }]) })
    const blocked = [
      "env -S'git push origin main'",
      "env -S 'git push origin main'",
      'env -S"git push origin main"',
      "env -Sgit\\ push origin main",
      "env -iS'git push origin main'",
      "env -i -S 'git push' origin main",
      "env --split-string='git push origin main'",
      "env --split-string 'git push origin main'",
      "env --sp='git push' origin main",
      "/usr/bin/env -S'git push origin main'",
      "env -S'FOO=1 git push' origin main",
      "env -S'-i git push' origin main",
      "sudo -u me env -S'git push' origin",
      "env -S'env -S\"git push\"' origin",
      "nohup /usr/bin/env -S'git push' origin &",
    ]
    for (const command of blocked) {
      assert.match(await outcome(h, "shell", { command }), /denies shell git push/, command)
      // OpenCode's scanner gives the command as written: the evaluate hook reads it again.
      assert.equal((await evaluate(h, "shell", [command])).effect, "deny", command)
    }
    // A split string that env reads differently from the shell blocks while a shell rule exists.
    const unsure = ["env -S'git\\_push origin'", 'env -S"$CMD"', "env -S'git push; ls'", "env -S'${X}push'", "env -S'#c'"]
    for (const command of unsure) assert.match(await outcome(h, "shell", { command }), /cannot split|denies shell/, command)
    // xargs adds arguments from stdin: a command after it can become any command of that name.
    for (const command of ["echo push | xargs git", "xargs -n1 -I{} git {} origin", "printf x | /usr/bin/xargs git"])
      assert.match(await outcome(h, "shell", { command }), /can make it git push/, command)
    for (const command of ["env -S'git status'", "env FOO=1 git status", "env -- git status", "ls | xargs grep x", "env -u S git status"])
      assert.equal(await outcome(h, "shell", { command }), false, command)
  })

  test("a path meets the rules in its lexical and its real form (symlinks)", async () => {
    const directory = tempDir()
    writeFileSync(join(directory, "AGENTS.md"), "x\n")
    symlinkSync("AGENTS.md", join(directory, "CLAUDE.md"))
    mkdirSync(join(directory, "secret"))
    writeFileSync(join(directory, "secret", "k.txt"), "x\n")
    symlinkSync("secret", join(directory, "link"))
    const deny = (resource) => setup({ directory, rules: rulesFor(directory, [{ action: "read", resource, effect: "deny" }]) })
    // As OpenCode matches it: CLAUDE.md stays CLAUDE.md.
    const lexical = await deny("CLAUDE.md")
    assert.match(await outcome(lexical, "read", { path: "CLAUDE.md" }), /denies read CLAUDE.md/)
    assert.match(await outcome(lexical, "read", { path: join(directory, "CLAUDE.md") }), /denies read CLAUDE.md/)
    assert.equal(await outcome(lexical, "read", { path: "AGENTS.md" }), false)
    // The file that is read: AGENTS.md.
    const real = await deny("AGENTS.md")
    assert.match(await outcome(real, "read", { path: "CLAUDE.md" }), /denies read AGENTS.md/)
    // A symlinked folder: both forms.
    assert.match(await outcome(await deny("link/*"), "read", { path: "link/k.txt" }), /denies read link\/k.txt/)
    assert.match(await outcome(await deny("secret/*"), "read", { path: "link/k.txt" }), /denies read secret\/k.txt/)
    // The native read event of the same file also checks both forms.
    assert.equal((await evaluate(lexical, "read", ["CLAUDE.md"])).effect, "deny")
    assert.equal((await evaluate(real, "read", ["CLAUDE.md"])).effect, "deny")
  })

  test("native read events: the recovered file name meets the read rules", async () => {
    const directory = tempDir()
    writeFileSync(join(directory, "secret file.txt"), "x\n")
    const h = await setup({
      directory,
      rules: rulesFor(directory, [
        { action: "read", resource: "secret file.txt", effect: "deny" },
        { action: "read", resource: "notes/*", effect: "ask" },
      ]),
    })
    // execute.before sees only the name as typed (NBSP); OpenCode then reads "secret file.txt"
    // (read.ts alternatePath) and asks for its read permission: that event is denied.
    assert.equal(await outcome(h, "read", { path: "secret file.txt" }), false)
    const e = await evaluate(h, "read", ["secret file.txt"])
    assert.equal(e.effect, "deny")
    assert.match(e.message, /project rule denies read secret file.txt/)
    assert.equal((await evaluate(h, "read", [join(directory, "secret file.txt")])).effect, "deny")
    assert.equal((await evaluate(h, "read", ["notes/a.md"])).effect, "ask")
    assert.equal((await evaluate(h, "read", ["other.txt"])).effect, "allow")
    assert.equal((await evaluate(h, "read", ["skill://devkit-exec/SKILL.md"])).effect, "allow")
    // Global read denies apply too; a broken rules.json denies.
    const g = await setup({ rules: { version: 1, projects: {}, global: { permissions: [{ action: "read", resource: "~/.ssh/*", effect: "deny" }] }, guards: [] } })
    assert.match((await evaluate(g, "read", [join(homedir(), ".ssh", "id_rsa")])).message, /global rule denies read/)
    // A project ask does not hide a global deny: an agent read allow plus a recovered file
    // name (NBSP -> space) that a global rule denies stays denied (external review case).
    const both = await setup({
      directory,
      rules: {
        version: 1,
        projects: { [directory]: { permissions: [{ action: "read", resource: "secret*", effect: "ask" }] } },
        global: { permissions: [{ action: "read", resource: "*secret file.txt", effect: "deny" }] },
        guards: [],
      },
    })
    const b = await evaluate(both, "read", ["secret file.txt"])
    assert.equal(b.effect, "deny")
    assert.match(b.message, /global rule denies read/)
    assert.equal((await evaluate(both, "read", [join(directory, "secret file.txt")])).effect, "deny")
    assert.equal((await evaluate(both, "read", ["secret-other.txt"])).effect, "ask")
    // A deny of a later resource wins over an ask of an earlier one.
    assert.equal((await evaluate(both, "read", ["secret-other.txt", "secret file.txt"])).effect, "deny")
    const broken = await setup({ directory, rules: "{not json" })
    assert.equal((await evaluate(broken, "read", ["a.txt"])).effect, "deny")
  })
})

describe("child sessions", () => {
  const withSessions = async (sessions, extra = {}) => {
    const h = await setup({
      script: (k) => (k === "session_guide.py" ? { stdout: "GUIDE" } : k === "jev_prompt.py" ? { stdout: "devkit route: x" } : undefined),
      ...extra,
    })
    h.ctx.session.get = async ({ sessionID }) => {
      if (!(sessionID in sessions)) throw new Error("not found")
      return sessions[sessionID]
    }
    return h
  }
  const prompt = (h, sessionID, text = "do it") => {
    const e = { sessionID, prompt: { text } }
    return h.ctx.hooks["session.prompt"](e).then(() => e)
  }

  test("a child session (parentID) gets no route line, no Jev call and no guide", async () => {
    const h = await withSessions({ top: { id: "top" }, kid: { id: "kid", parentID: "top" } })
    assert.equal((await prompt(h, "kid", "brief")).prompt.text, "brief")
    assert.equal((await context(h, "kid")).system.length, 1)
    assert.equal(h.calls.length, 0)
    assert.equal((await prompt(h, "top")).prompt.text, "do it\n\ndevkit route: x")
    assert.equal((await context(h, "top")).system.length, 2)
  })

  test("without session.get: the subagent preamble, else the agent, marks a child", async () => {
    const h = await withSessions({})
    const e = await prompt(h, "kid", "You are a subagent spawned by another session.\nbrief")
    assert.ok(!e.prompt.text.includes("devkit route"))
    const c = { sessionID: "worker", agent: "devkit-worker", system: [] }
    await h.ctx.hooks["session.context"](c)
    assert.equal(c.system.length, 0)
    const t = { sessionID: "top", agent: "build", system: [] }
    await h.ctx.hooks["session.context"](t)
    assert.equal(t.system.length, 1)
  })

  test("guards and project rules still apply to child sessions", async () => {
    const directory = tempDir()
    const h = await withSessions(
      { kid: { id: "kid", parentID: "top" } },
      {
        directory,
        rules: { version: 1, guards: [GUARD], projects: { [directory]: { permissions: [{ action: "shell", resource: "git push *", effect: "deny" }] } } },
      },
    )
    await prompt(h, "kid")
    await assert.rejects(before(h, "shell", { command: "git push" }, "kid"), /denies/)
    await before(h, "shell", { command: "ls" }, "kid")
    assert.deepEqual(h.calls.map((c) => c.kind), ["guard:/oc/devkit/guards/g.sh"])
  })
})

describe("session state cleanup", () => {
  test("session.deleted drops the guide; the cleanup stops the subscription", async () => {
    const root = tempDir()
    const directory = tempDir()
    const runner = fakeRunner((k) => (k === "session_guide.py" ? { stdout: "G" } : undefined))
    const ctx = fakeCtx(directory)
    let push
    let stopped = false
    ctx.event = {
      subscribe: ({ types, signal }) => {
        assert.deepEqual(types, ["session.deleted"])
        signal.addEventListener("abort", () => (stopped = true))
        return {
          async *[Symbol.asyncIterator]() {
            while (!signal.aborted) {
              const event = await new Promise((resolve) => (push = resolve))
              if (event) yield event
            }
          },
        }
      },
    }
    const cleanup = await createPlugin({ root, run: runner.run, warn: () => {} }).setup(ctx)
    const h = { ctx }
    await context(h, "s1")
    await context(h, "s1")
    assert.equal(runner.calls.length, 1)
    push({ type: "session.deleted", data: { sessionID: "s1" } })
    await new Promise((r) => setTimeout(r, 10))
    await context(h, "s1")
    assert.equal(runner.calls.length, 2)
    cleanup()
    push(undefined)
    assert.ok(stopped)
  })

  test("the guide cache is capped", async () => {
    const h = await setup({ script: guideScript })
    for (let i = 0; i < 501; i++) await context(h, `s${i}`)
    await context(h, "s0") // the oldest entry went past the cap: asked again
    assert.equal(h.calls.length, 502)
    await context(h, "s500")
    assert.equal(h.calls.length, 502)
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
    assert.equal(devkitRoot({ XDG_CONFIG_HOME: "", HOME: "/h" }), "/h/.config/opencode/devkit")
    // Set but empty: OpenCode uses it (?? in S/util/src/global.ts:79); devkit cannot follow it.
    assert.throws(() => devkitRoot({ OPENCODE_CONFIG_DIR: "", XDG_CONFIG_HOME: "/x", HOME: "/h" }), /OPENCODE_CONFIG_DIR is set but empty/)
  })

  test("empty OPENCODE_CONFIG_DIR: one warning, no guide or route, every tool call blocked", async () => {
    const runner = fakeRunner(() => ({ stdout: "TEXT" }))
    const warnings = []
    const ctx = fakeCtx(tempDir())
    const env = { OPENCODE_CONFIG_DIR: "", HOME: tempDir() }
    await createPlugin({ env, run: runner.run, warn: (m) => warnings.push(m) }).setup(ctx)
    assert.equal(warnings.length, 1)
    assert.match(warnings[0], /OPENCODE_CONFIG_DIR is set but empty/)
    // No guide and no route line: the session hooks are not registered.
    assert.equal(ctx.hooks["session.context"], undefined)
    assert.equal(ctx.hooks["session.prompt"], undefined)
    for (const tool of ["shell", "read", "websearch", "subagent"]) {
      await assert.rejects(
        ctx.hooks["tool.execute.before"]({ sessionID: "s1", tool, input: { command: "ls", path: "a" } }),
        /OPENCODE_CONFIG_DIR is set but empty/,
      )
    }
    const ev = { action: "shell", effect: "allow", resources: ["ls"] }
    ctx.hooks["permission.evaluate"](ev)
    assert.equal(ev.effect, "deny")
    assert.match(ev.message, /OPENCODE_CONFIG_DIR is set but empty/)
    assert.equal(runner.calls.length, 0)
    assert.equal(warnings.length, 1)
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
    await assert.rejects(before(h, "patch", { patchText: `*** Begin Patch\n  *** Add File: ${directory}/n.txt\n+x\n*** End Patch` }))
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

describe("devkit's own OpenCode skills pass the shell rules", () => {
  // External review (PR3-6): the plugin blocks a shell command that it cannot analyze (a
  // here-document, eval, sh -c, ...) while a shell deny or ask rule exists. Every fenced shell
  // command of the generated OpenCode skills, references and agents must pass the standard
  // setup deny rules (src/skills/setup/SKILL.md), else devkit blocks its own skills.
  const SETUP_DENIES = [
    "git push * main*",
    "git push * HEAD:main*",
    "gh pr merge*",
    "git push --force*",
    "git push -f*",
    "git push * --force*",
    "git push * -f*",
    "git reset --hard*",
  ].map((resource) => ({ action: "shell", resource, effect: "deny" }))
  const out = join(here, "..", "..", "opencode")
  const markdown = (dir) =>
    readdirSync(dir).flatMap((name) => {
      const path = join(dir, name)
      if (statSync(path).isDirectory()) return markdown(path)
      return name.endsWith(".md") ? [path] : []
    })

  test("no fenced shell command is blocked", () => {
    const directory = tempDir()
    const projects = { [directory]: { permissions: SETUP_DENIES } }
    let count = 0
    for (const file of ["skills", "references", "agents"].flatMap((d) => markdown(join(out, d)))) {
      const fence = /^([ \t]*)```(bash|sh|shell|zsh)[^\n]*\n([\s\S]*?)^\1```/gm
      for (const m of readFileSync(file, "utf8").matchAll(fence)) {
        count++
        const found = projectDecision(projects, "shell", { command: m[3] }, directory)
        assert.equal(found, undefined, `${file}: ${found?.text}\n${m[3]}`)
      }
    }
    assert.ok(count >= 5, `only ${count} fenced shell commands found`)
  })
})

describe("project rules: a linked git worktree outside the project root", () => {
  const git = (cwd, ...args) =>
    execFileSync("git", ["-C", cwd, "-c", "user.name=t", "-c", "user.email=t@t", ...args], { stdio: ["ignore", "pipe", "pipe"] })
  /** A main checkout with one commit and a linked worktree in another temp folder. */
  const repoWithWorktree = () => {
    const main = tempDir()
    git(main, "init", "-q")
    git(main, "commit", "-q", "--allow-empty", "-m", "init")
    const wt = join(tempDir(), "wt")
    git(main, "worktree", "add", "-q", "-b", "wt", wt)
    mkdirSync(join(wt, "sub"))
    return { main, wt }
  }
  const PERMS = [
    { action: "shell", resource: "echo SMOKEDENY*", effect: "deny" },
    { action: "read", resource: ".env*", effect: "deny" },
    { action: "edit", resource: ".env*", effect: "deny" },
  ]
  const rulesFor = (key, permissions = PERMS) => ({ version: 1, projects: { [key]: { permissions } }, guards: [] })
  const outcome = (h, tool, input) =>
    before(h, tool, input).then(
      () => false,
      (error) => error.message,
    )

  test("the main checkout's rules apply in the worktree root and a subfolder of it", async () => {
    const { main, wt } = repoWithWorktree()
    for (const directory of [wt, join(wt, "sub")]) {
      const h = await setup({ directory, rules: rulesFor(main) })
      assert.match(await outcome(h, "shell", { command: "echo SMOKEDENY1" }), /project rule denies shell echo SMOKEDENY1/, directory)
      assert.equal(await outcome(h, "shell", { command: "echo hi" }), false, directory)
      // Rule paths are relative to the worktree root.
      assert.match(await outcome(h, "read", { path: join(wt, ".env") }), /denies read .env$/, directory)
      assert.match(await outcome(h, "write", { path: join(wt, ".env.local"), content: "x" }), /denies edit .env.local$/, directory)
      assert.match(await outcome(h, "edit", { path: join(wt, ".env"), oldString: "a", newString: "b" }), /denies edit .env$/, directory)
      assert.equal(await outcome(h, "read", { path: join(wt, "a.txt") }), false, directory)
      // The native permission events see the same rules.
      const shell = { sessionID: "s1", action: "shell", resources: ["echo SMOKEDENY2"], effect: "allow" }
      await h.ctx.hooks["permission.evaluate"](shell)
      assert.equal(shell.effect, "deny", directory)
      const read = { sessionID: "s1", action: "read", resources: [join(wt, ".env")], effect: "allow" }
      await h.ctx.hooks["permission.evaluate"](read)
      assert.equal(read.effect, "deny", directory)
    }
    const sub = await setup({ directory: join(wt, "sub"), rules: rulesFor(main) })
    assert.match(await outcome(sub, "read", { path: "../.env" }), /denies read .env$/)
  })

  test("a shell workdir in the outside worktree uses the main checkout's rules", async () => {
    const { main, wt } = repoWithWorktree()
    const h = await setup({ rules: rulesFor(main) })
    assert.match(await outcome(h, "shell", { command: "echo SMOKEDENY1", workdir: wt }), /denies shell echo SMOKEDENY1/)
  })

  test("a git worktree of another project, or a folder outside git: no project rules", async () => {
    const { wt } = repoWithWorktree()
    const other = tempDir()
    for (const directory of [wt, tempDir()]) {
      const h = await setup({ directory, rules: rulesFor(other) })
      assert.equal(await outcome(h, "shell", { command: "echo SMOKEDENY1" }), false, directory)
      assert.equal(await outcome(h, "read", { path: ".env" }), false, directory)
    }
  })

  test("git fails: blocked inside a git folder while rules exist, else no effect", async () => {
    const { main, wt } = repoWithWorktree()
    const h = await setup({ directory: wt, rules: rulesFor(main), git: "/nonexistent/git" })
    assert.match(await outcome(h, "shell", { command: "echo hi" }), /git cannot read the worktree/)
    const plain = await setup({ directory: tempDir(), rules: rulesFor(main), git: "/nonexistent/git" })
    assert.equal(await outcome(plain, "shell", { command: "echo SMOKEDENY1" }), false)
    const none = await setup({ directory: wt, rules: { version: 1, projects: {}, guards: [] }, git: "/nonexistent/git" })
    assert.equal(await outcome(none, "shell", { command: "echo hi" }), false)
  })

  test("git fails: the permission evaluate hook sets deny for shell and read", async () => {
    const { main, wt } = repoWithWorktree()
    const h = await setup({ directory: wt, rules: rulesFor(main), git: "/nonexistent/git" })
    const shell = { sessionID: "s1", action: "shell", resources: ["echo hi"], effect: "allow" }
    await h.ctx.hooks["permission.evaluate"](shell)
    assert.equal(shell.effect, "deny")
    assert.match(shell.message, /git cannot read the worktree/)
    const read = { sessionID: "s1", action: "read", resources: [join(wt, "a.txt")], effect: "allow" }
    await h.ctx.hooks["permission.evaluate"](read)
    assert.equal(read.effect, "deny")
    assert.match(read.message, /git cannot read the worktree/)
  })

  test("a folder that becomes a worktree after the first lookup gets the rules (no stale cache)", async () => {
    const main = tempDir()
    git(main, "init", "-q")
    git(main, "commit", "-q", "--allow-empty", "-m", "init")
    const wt = join(tempDir(), "wt")
    mkdirSync(wt)
    const h = await setup({ rules: rulesFor(main) })
    assert.equal(await outcome(h, "shell", { command: "echo SMOKEDENY1", workdir: wt }), false)
    git(main, "worktree", "add", "-q", "-b", "wt", wt)
    assert.match(await outcome(h, "shell", { command: "echo SMOKEDENY1", workdir: wt }), /denies shell echo SMOKEDENY1/)
  })

  test("a worktree removed and added again for another project gets the new project's rules", async () => {
    const { main, wt } = repoWithWorktree()
    const other = tempDir()
    git(other, "init", "-q")
    git(other, "commit", "-q", "--allow-empty", "-m", "init")
    const rules = {
      version: 1,
      projects: {
        [main]: { permissions: [{ action: "shell", resource: "echo ADENY*", effect: "deny" }] },
        [other]: { permissions: [{ action: "shell", resource: "echo BDENY*", effect: "deny" }] },
      },
      guards: [],
    }
    const h = await setup({ rules })
    assert.match(await outcome(h, "shell", { command: "echo ADENY1", workdir: wt }), /denies shell echo ADENY1/)
    git(main, "worktree", "remove", "--force", wt)
    git(other, "worktree", "add", "-q", "-b", "wt2", wt)
    assert.equal(await outcome(h, "shell", { command: "echo ADENY1", workdir: wt }), false)
    assert.match(await outcome(h, "shell", { command: "echo BDENY1", workdir: wt }), /denies shell echo BDENY1/)
  })

  test("a target file in an outside worktree is checked against the main checkout's rules", async () => {
    const { main, wt } = repoWithWorktree()
    writeFileSync(join(wt, ".env"), "SECRET=1\n")
    for (const directory of [main, tempDir()]) {
      const h = await setup({ directory, rules: rulesFor(main) })
      const env = join(wt, ".env")
      assert.match(await outcome(h, "read", { path: env }), /denies read .env$/, directory)
      assert.match(await outcome(h, "edit", { path: env, oldString: "a", newString: "b" }), /denies edit .env$/, directory)
      assert.match(await outcome(h, "write", { path: join(wt, ".env.local"), content: "x" }), /denies edit .env.local$/, directory)
      const patchText = `*** Begin Patch\n*** Add File: ${join(wt, ".env.new")}\n+x\n*** End Patch`
      assert.match(await outcome(h, "patch", { patchText }), /denies edit .env.new$/, directory)
      assert.match(await outcome(h, "grep", { pattern: "SECRET", path: wt }), /denies read .env/, directory)
      assert.match(await outcome(h, "glob", { pattern: ".env*", path: wt, hidden: true }), /denies read .env/, directory)
      assert.equal(await outcome(h, "read", { path: join(wt, "a.txt") }), false, directory)
      const read = { sessionID: "s1", action: "read", resources: [env], effect: "allow" }
      await h.ctx.hooks["permission.evaluate"](read)
      assert.equal(read.effect, "deny", directory)
    }
  })

  test("an outside worktree of project A inside the checkout of project B gets both rules", async () => {
    const a = tempDir()
    git(a, "init", "-q")
    git(a, "commit", "-q", "--allow-empty", "-m", "init")
    const b = tempDir()
    git(b, "init", "-q")
    const wt = join(b, "nested", "wt")
    git(a, "worktree", "add", "-q", "-b", "wt", wt)
    const rules = {
      version: 1,
      projects: {
        [a]: { permissions: [{ action: "shell", resource: "echo ADENY*", effect: "deny" }] },
        [b]: { permissions: [{ action: "shell", resource: "echo BDENY*", effect: "deny" }] },
      },
      guards: [],
    }
    const h = await setup({ directory: wt, rules })
    assert.match(await outcome(h, "shell", { command: "echo ADENY1" }), /denies shell echo ADENY1/)
    assert.match(await outcome(h, "shell", { command: "echo BDENY1" }), /denies shell echo BDENY1/)
    assert.equal(await outcome(h, "shell", { command: "echo hi" }), false)
  })

  test("a broken worktree link (stale gitdir) blocks while rules exist; no rules: no effect", async () => {
    const { main, wt } = repoWithWorktree()
    rmSync(join(main, ".git", "worktrees", "wt"), { recursive: true, force: true })
    for (const directory of [wt, join(wt, "sub")]) {
      const h = await setup({ directory, rules: rulesFor(main) })
      assert.match(await outcome(h, "shell", { command: "echo hi" }), /git cannot read the worktree/, directory)
      const read = { sessionID: "s1", action: "read", resources: [join(wt, "a.txt")], effect: "allow" }
      await h.ctx.hooks["permission.evaluate"](read)
      assert.equal(read.effect, "deny", directory)
    }
    const other = await setup({ directory: tempDir(), rules: rulesFor(main) })
    assert.match(await outcome(other, "read", { path: join(wt, ".env") }), /git cannot read the worktree/)
    const none = await setup({ directory: wt, rules: { version: 1, projects: {}, guards: [] } })
    assert.equal(await outcome(none, "shell", { command: "echo hi" }), false)
  })

  test("a .git file and git says 'not a git repository' (older git, stale link): blocked", async () => {
    const { main, wt } = repoWithWorktree()
    const fake = join(tempDir(), "git")
    writeFileSync(fake, `#!/bin/sh\necho "fatal: not a git repository: ${join(main, ".git", "worktrees", "wt")}" >&2\nexit 128\n`)
    chmodSync(fake, 0o755)
    const h = await setup({ directory: wt, rules: rulesFor(main), git: fake })
    assert.match(await outcome(h, "shell", { command: "echo hi" }), /git cannot read the worktree/)
    // A .git folder that git does not accept is not a worktree link: no project rules.
    const plain = tempDir()
    mkdirSync(join(plain, ".git"))
    const p = await setup({ directory: plain, rules: rulesFor(main), git: fake })
    assert.equal(await outcome(p, "shell", { command: "echo SMOKEDENY1" }), false)
  })

  test("a symlink in an outside worktree that links outside it meets the worktree's rules", async () => {
    const { main, wt } = repoWithWorktree()
    const secret = join(tempDir(), "secret.txt")
    writeFileSync(secret, "SECRET=1\n")
    symlinkSync(secret, join(wt, ".env"))
    for (const directory of [main, tempDir()]) {
      const h = await setup({ directory, rules: rulesFor(main) })
      const env = join(wt, ".env")
      assert.match(await outcome(h, "read", { path: env }), /denies read .env$/, directory)
      assert.match(await outcome(h, "edit", { path: env, oldString: "a", newString: "b" }), /denies edit .env$/, directory)
      const read = { sessionID: "s1", action: "read", resources: [env], effect: "allow" }
      await h.ctx.hooks["permission.evaluate"](read)
      assert.equal(read.effect, "deny", directory)
    }
  })

  test("a key for the worktree root with no permissions does not hide the main checkout's rules", async () => {
    const { main, wt } = repoWithWorktree()
    const rules = { version: 1, projects: { [main]: { permissions: PERMS }, [wt]: { permissions: [] } }, guards: [] }
    const h = await setup({ directory: wt, rules })
    assert.match(await outcome(h, "shell", { command: "echo SMOKEDENY1" }), /denies shell echo SMOKEDENY1/)
  })
})

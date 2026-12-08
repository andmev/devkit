# devkit

Personal Claude Code workflow kit (v2). You plan a task with the agent, then the agent runs the
plan alone and opens a PR. You merge.

- **Core:** Umputun's cycle from [cc-thingz](https://github.com/umputun/cc-thingz) (MIT), copied and
  then cut. See `NOTICE`.
- **Discipline:** Bobuk's style: short rules, each from a real mistake; a small tool for a real
  problem; done = checked in the real environment.
- **Learning loop:** Jev notices when you are unhappy; the agent turns it into a deny rule, a
  dated rule or a memory note, by strength.

## devkit puts nothing in your repositories

devkit is a personal plugin. It never writes `AGENTS.md`, `CLAUDE.md`, `CLAUDE.local.md`,
`.claude/settings.json`, `.claude/rules/*`, `docs/` or `.git/info/exclude`, and it never commits or
pushes its own files. In a work project or a project of another person, the project's own rules
come first. The only file in a checkout that devkit writes is `.claude/settings.local.json` (deny
and ask rules; Claude Code reads it, and the global gitignore ignores it).

All devkit data lives in one store folder per project, outside the repository:

```text
~/.devkit/projects/<key>/
  project.md        - key: value lines: remote, root commit, paths, aliases, profile,
                      base branch, setup date, tests targeted, tests full, ci, dev site,
                      stacks and stack keys (docs/reference/stack-layers.md)
  permissions.md    - <item>: allow|ask|deny
  rules.md          dated project lessons (from learn)
  plans/            plans; plans/completed/ after exec
  backlog/          deferred work, one file per item
  runs/             run logs
```

`<key>` comes from the origin remote: `host/owner/repo`. A repository without a remote gets
`local/<folder>-<root12>` (the first 12 characters of the root commit). devkit is active in a project
when `project.md` exists. `python3 core/hooks/devkitlib.py project-dir` prints the folder
(exit 0: active; exit 3: not set up). If the remote changes, setup finds the old folder by the root
commit and the repo name, asks you, and adds the new key under `aliases:`. A fork is a separate
project.

## Install

```bash
claude plugin marketplace add andmev/devkit
claude plugin install devkit@devkit
```

### Kiro CLI

```bash
python3.12 tools/build.py --harness kiro         # only if kiro/ is not built yet
python3 tools/install.py --harness kiro          # copies into ~/.kiro ($KIRO_HOME)
python3 tools/install.py --harness kiro --dev    # symlinks into this checkout
python3 tools/install.py --harness kiro --uninstall
```

`--dev` links skills, agents and references to this checkout, so a rebuild shows at once. Kiro
does not load a symlinked hook file, so the hook file is always a copy: run the install again
after you change it. Call a skill with `/devkit-plan`.

Kiro cuts hook output at about 3,000 characters, so the Kiro session guide stays under 2,800. It
starts with the project folder, the session ID and the project rules (cut with a pointer to
`rules.md` when too long), then gives the path of the full routing guide.

The Kiro `code` tool edits files too. In the devkit hooks, only known read-only operations
(for example `search_symbols`, `find_references`, `get_diagnostics`, and `pattern_rewrite`, which
only previews) count as reads. `rename_symbol`, `format_code`, `format` and every unknown operation
count as writes: a project Edit/Write deny or ask rule blocks them, because a rename can change
other files than `file_path`.

Kiro exec stats show only the credit values that Kiro wrote, with labels: per completed turn the
`usage_summary` value and the last `creditSplit` (main, delegated) of that turn; for the current
turn the last `creditSplit` (live), else the note "credits: pending (Kiro writes usage at turn
end)". Kiro does not document what `creditSplit` values mean across turns, so the stats add no
values. The lead pastes the stats block verbatim into the final report.

### OpenCode (v2.4.5)

OpenCode has a native install for a plugin alone (`opencode plugin add <npm or git spec>`). It
does not install the skills, the agents or the Python hooks that the plugin calls, so use the
installer in a checkout:

```bash
python3.12 tools/build.py --harness opencode     # only if opencode/ is not built yet
python3 tools/install.py --harness opencode          # copies into ~/.config/opencode
python3 tools/install.py --harness opencode --dev    # symlinks into this checkout
python3 tools/install.py --harness opencode --uninstall
```

The folder is `$OPENCODE_CONFIG_DIR`, else `$XDG_CONFIG_HOME/opencode`, else
`~/.config/opencode`. An empty `OPENCODE_CONFIG_DIR` counts as set (OpenCode reads it as the
current folder), so devkit does not use it: `install.py` and `rules.py` stop with an error, the
plugin warns once and blocks tool calls, and `jev_prompt.py` warns and does nothing. Unset the
variable or set a folder. The installer writes only devkit paths (listed in
`devkit/install-manifest.json`) and stops if a path of that name already exists. OpenCode finds
the plugin directory by itself, so `opencode.json` needs no entry. When `~/.devkit/rules/global.md`
exists, the install also applies the global rules (comments in `opencode.jsonc` stay). Rule
lines go to `devkit/global-rules.md`, listed in the `instructions` key; devkit never creates
`AGENTS.md`, so OpenCode still reads `~/.claude/CLAUDE.md`. If you have your own `AGENTS.md`
there, the lines go to a devkit block in it. The model
router uses `devkit/models.json`, built from `opencode models`; set a tier by hand with
`--model haiku=provider/model` or `DEVKIT_OPENCODE_MODELS`. A tier with no model stays unchanged.
Call a skill with `@devkit-plan` (OpenCode skills are not slash commands). `--dev` symlinks as
for Kiro.

### Edit the source

`src/` (skills, agents, references) and `core/` (hooks, rules) are the source. `plugins/devkit`,
`kiro/` and `opencode/` are generated. Change the source, then run
`python3.12 tools/build.py` (`--check --harness all` verifies that the output is current). The
Mac `python3` is 3.9; the build needs 3.12.

### Rules in each harness

The rules live in one place: `~/.devkit/rules/global.md` (permissions, guards, rule lines) and the
`setup rules` and `learn rules` lines in the project's `project.md`. `core/hooks/rules.py` renders
them. For Claude Code it prints a plan; the agent applies it with the Edit tool, so a deny rule
guards the settings files too. For Kiro and OpenCode, `rules.py` writes the native files itself.
It only adds or makes rules stricter. `rules.py` never writes a file whose real path is a Claude
Code file (also through a shared symlink target, for example a dotfiles file that both
`~/.claude/CLAUDE.md` and OpenCode's `AGENTS.md` link to).

Project rules in Kiro: Kiro keys its workspace-roots file to a hash of the folder where Kiro
starts, so that file works only when Kiro starts in the project root. The devkit PreToolUse hook
`project_rules_hook.py` enforces the project rules from any folder and any worktree: it finds the
project by the git top level of the event cwd. A deny rule blocks. Kiro hooks cannot ask, so an
ask rule also blocks, with a message: start Kiro in the project root (where Kiro asks) or run the
command by hand.

Scope in OpenCode: devkit project and global rules cover only the tools shell, read, write, edit,
patch, grep and glob. Every other tool (webfetch, websearch, subagents, skills, MCP tools) uses
OpenCode's native permissions only: a global rule for it goes to the OpenCode config, and a project
rule for it stays Claude-only. Neither is a sandbox.

Project rules in OpenCode also apply when OpenCode starts in a subfolder of the project or in a
linked git worktree outside the project root: the plugin maps the worktree to its main checkout
(`git rev-parse --git-common-dir`) and uses that project's rules, with paths relative to the
worktree root. A git error blocks only inside a git folder while project rules exist.

Project shell rules in OpenCode are at least as strict as OpenCode's own engine, but they are not
a sandbox. The devkit plugin reads each command as the shell does: it removes quotes (`'...'`,
`"..."`, `$'...'`, `$"..."`, backslashes), redirections (`2>/dev/null`, `>out`, `&>f`, `<in`),
leading `VAR=value` words and precommands (`env`, `sudo`, `nohup`, `timeout`, ...), and it also
checks the commands inside `$(...)`, backticks and subshells. A word with a variable, a
substitution or a glob counts as "anything" in that place. When a shell deny or ask rule exists,
devkit blocks the forms it cannot analyze: a variable or substitution as the command, a glob in
the command, brace expansion, arithmetic, `eval`, `sh -c`, here-documents and an open quote.
File rules also apply to `local:/path` (OpenCode `experimental.machines`), also as a shell
`workdir`; a path or workdir on another machine is blocked while a deny or ask rule of that
action exists. Patch headers are read as OpenCode reads them (leading spaces count).

OpenCode global rules: OpenCode loads `opencode.json`, then `opencode.jsonc`, and the last
matching rule wins. `rules.py` checks the rules of both files as one list and writes to the file
that loads last. An agent's own `permissions` (for example `agents.build`) load after the config
rules, so an agent that allows `shell *` would win over a config deny. devkit does not edit your
agents: it also writes the global deny rules to `devkit/rules.json` (`global`), and the plugin
blocks them for every agent. Global ask rules stay in the config only. A `devkit/rules.json`
with a field of the wrong type blocks every tool call until it is fixed.

### Smoke tests

`tools/smoke/opencode.sh` runs OpenCode on the Mac with a free model. When the free models hit
their limit, `tools/smoke/opencode.sh --copilot` uses your GitHub Copilot login
(`github-copilot/claude-haiku-5.5`, or `SMOKE_MODEL=github-copilot/...`). Kiro CLI runs in a Linux VM, so
`tools/smoke/kiro.sh --remote <host>` copies the build there and runs the test.

Result rule: a check that is SKIPPED because the model returned an error (for example the
OpenCode free-model limit, `provider.free-limit`) is not tested. The run is then not a pass: the
last line gives the number of checks not tested and why, and the exit code is 3 (INCONCLUSIVE),
never 0. The same applies to a provider error on any prompt sent, also a prompt with no check
(the unhappy prompt without the Jev key); an error event of another type gives exit 1. A check
SKIPPED for a planned reason (no Jev key) does not change the result. In
`kiro.sh`, a model error gives FAIL or INCONCLUSIVE, never SKIPPED.

## Flow

1. `/devkit:setup` once per project: one question (personal or work), then a permissions preset
   that you can change item by item. Finds the base branch and test commands. Writes `project.md`
   and `permissions.md` into the store folder and the deny/ask rules into
   `.claude/settings.local.json`. No commit, no push, no PR. `project.md` turns devkit on for this
   project; without it the hooks do nothing.
2. `/devkit:brainstorm`: questions one at a time, options with pros and cons.
3. `/devkit:plan`: a plan in the store `plans/` folder with `### Task N` and `- [ ]` boxes, validation commands
   and 3 options for each unclear problem. Review it (agent, Codex, or edit it yourself and say
   "done").
4. `/devkit:exec`: a worktree from fresh `origin/<base>`, one fresh subagent per task, one plain
   review plus fixer, a Codex review loop of at most 2 iterations (open findings go to the final
   report), stats, push, PR, CI watch.
   Decisions the agent took for you are in the PR body. The stats step always runs, also when the
   push or the PR fails; the final report shows the stats or `stats failed: <reason>`.

## Skills

| Skill | Source | What changed |
|---|---|---|
| `brainstorm` | cc-thingz brainstorm | custom rules removed |
| `plan` | cc-thingz planning/make | terminal overlay removed (Rex is not supported); you edit the file and say "done"; 3 options per problem |
| `exec` | cc-thingz planning/exec | 5-lens, smells and critical-only reviews -> one plain review; no bypassPermissions; always a worktree; no finalize, no Mercurial, no override chain; found problems: blocking -> fix, unrelated -> backlog; added push, PR, CI watch |
| `backlog` | cc-thingz workflow/backlog | used by itself during a task; items in `~/.devkit/projects/<key>/backlog/`, not in git; close = delete the file |
| `ask-codex` | cc-thingz thinking-tools/ask-codex | Codex effort high; no polling |
| `learn` | cc-thingz learn + v1 learn | unhappy events -> deny rule / dated rule / memory note; only stricter, never looser; project lessons go to the store `rules.md`, project deny rules to `.claude/settings.local.json` |
| `setup` | own | one question (personal or work), permissions preset, store folder; activation by `project.md` |

## Hooks

| Hook | Event | What it does |
|---|---|---|
| `session_guide.py` | SessionStart | gives Claude the routing guide (`references/routing.md`): what to do for each prompt class |
| `jev_prompt.py` | UserPromptSubmit | one Jev (TypeSafe) request per prompt: prints `devkit route: <class> (p=0.00)` (question, simple, medium, complex, risky; `unknown` on error, timeout of 3 s, no key or Jev denied); logs unhappy prompts and their strength to `~/.claude/feedback/unhappy.jsonl`; reminds Claude to run `learn` for unhandled events |
| `jev_router.py` | PreToolUse (Agent) | Jev picks the subagent model per step |

The two Jev hooks send nothing when the project's `permissions.md` in the store answers `deny`
or `ask` for Jev (a hook cannot ask). Secrets are
redacted before sending. The key comes from `$TYPESAFE_API_KEY` or the Keychain item
`typesafe-api-key`.

How devkit selects the path: a question gets an answer. A small change (about 30 minutes or less,
clear, not risky) is done in the session: worktree, targeted tests, PR. Larger work uses a plan,
your approval and `exec`. Risky work also gets `ask-codex` on the plan. The `devkit route:` line
from Jev is a hint, not a rule. The external Codex review in `exec` runs at most 2 iterations, and
open findings go to the final report.

## Stack layers

Some projects need stack knowledge and guards. A stack layer is a small plugin in this marketplace
that adds domain skills and an optional guard hook to the base. It never replaces a base skill.
`/devkit:setup` enables a detected layer in local scope. Rules, contract and how to add a layer:
[docs/reference/stack-layers.md](docs/reference/stack-layers.md).

```bash
claude plugin install devkit-cloudflare@devkit --scope local
```

The `devkit-cloudflare` guard is a Claude Code hook only (Kiro and OpenCode do not run it). It
reads `wrangler` commands, also behind `npm`, `pnpm`, `yarn` and `bun` scripts (pre and post
scripts too), local script files and local `wrangler` helper functions. Production env words are
built in: `production`, `prod`, `prd`, `live`, `main`, `master`. A production deploy -> deny. A
command name with a variable or a substitution (`$W deploy`) -> deny. A deploy script whose target
env the guard cannot find -> deny if the command chain names a production word, else ask. The
guard reads no project config: for another production env name, keep the ask rules that
`/devkit:setup` writes.

## Context7 and Exa

Both MCP servers are on in Claude Code and Codex (user scope). Their API keys stay in Keychain;
`scripts/mcp-headers/{context7,exa}` print the header. Install the helpers to the stable path
`~/.config/devkit/bin/` (both configs point there):

```bash
sh scripts/install-mcp-headers.sh
```

Store a key with `scripts/keychain-set <service>` (services: `dev-kit-context7`, `exa-api-key`).

## Reference rules

`src/references/` holds planning, development, quality, security and performance rules. They are
not loaded by default. The agent reads the matching file when a task needs it.

## Checks

```bash
claude plugin validate . && claude plugin validate plugins/devkit && claude plugin validate plugins/devkit-cloudflare
python3.12 tools/build.py --harness claude   # the hook tests read the generated plugins/devkit
python3 .github/scripts/run-open-stdin.py 600 python3 -m unittest discover -s core/hooks/tests
python3 .github/scripts/run-open-stdin.py 600 python3 -m unittest discover -s plugins/devkit-cloudflare/hooks/tests
shellcheck $(find . -name '*.sh' -not -path './.git/*')
uv run --with pyyaml python3 .github/scripts/check-frontmatter.py .
```

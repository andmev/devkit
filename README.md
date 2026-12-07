# devkit

Personal Claude Code workflow kit (v2). You plan a task with the agent, then the agent runs the
plan alone and opens a PR. You merge.

- **Core:** Umputun's cycle from [cc-thingz](https://github.com/umputun/cc-thingz) (MIT), copied and
  then cut. See `NOTICE`.
- **Discipline:** Bobuk's style: short rules, each from a real mistake; a small tool for a real
  problem; done = checked in the real environment.
- **Learning loop:** Jev notices when you are unhappy; the agent turns it into a deny rule, a
  dated rule or a memory note, by strength.

## Install

```bash
claude plugin marketplace add andmev/devkit
claude plugin install devkit@devkit
```

## Flow

1. `/devkit:setup` once per project: one question (personal or work), then a permissions preset
   that you can change item by item. Finds the base branch and test commands. Writes the
   `AGENTS.md` "Permissions" and "devkit" sections, `.claude/settings.json` rules and
   `.claude/rules/testing.md` (local-only mode: `CLAUDE.local.md` and
   `.claude/settings.local.json`). Its `## devkit` section turns devkit on for this project; without it the hooks do nothing.
2. `/devkit:brainstorm`: questions one at a time, options with pros and cons.
3. `/devkit:plan`: a plan in `docs/plans/` with `### Task N` and `- [ ]` boxes, validation commands
   and 3 options for each unclear problem. Review it (agent, Codex, or edit it yourself and say
   "done").
4. `/devkit:exec`: a worktree from fresh `origin/<base>`, one fresh subagent per task, one plain
   review plus fixer, a Codex review loop until no CRITICAL/MAJOR, stats, push, PR, CI watch.
   Decisions the agent took for you are in the PR body.

## Skills

| Skill | Source | What changed |
|---|---|---|
| `brainstorm` | cc-thingz brainstorm | custom rules removed |
| `plan` | cc-thingz planning/make | terminal overlay removed (Rex is not supported); you edit the file and say "done"; 3 options per problem |
| `exec` | cc-thingz planning/exec | 5-lens, smells and critical-only reviews -> one plain review; no bypassPermissions; always a worktree; no finalize, no Mercurial, no override chain; found problems: blocking -> fix, unrelated -> backlog; added push, PR, CI watch |
| `backlog` | cc-thingz workflow/backlog | used by itself during a task; writes into the task branch |
| `ask-codex` | cc-thingz thinking-tools/ask-codex | Codex effort high; no polling |
| `learn` | cc-thingz learn + v1 learn | unhappy events -> deny rule / dated rule / memory note; only stricter, never looser |
| `setup` | own | one question (personal or work), permissions preset, activation by the `## devkit` section |

## Hooks

| Hook | Event | What it does |
|---|---|---|
| `session_guide.py` | SessionStart | gives Claude the routing guide (`references/routing.md`): what to do for each prompt class |
| `jev_prompt.py` | UserPromptSubmit | one Jev (TypeSafe) request per prompt: prints `devkit route: <class> (p=0.00)` (question, simple, medium, complex, risky; `unknown` on error, timeout of 3 s, no key or Jev denied); logs unhappy prompts and their strength to `~/.claude/feedback/unhappy.jsonl`; reminds Claude to run `learn` for unhandled events |
| `jev_router.py` | PreToolUse (Agent) | Jev picks the subagent model per step |

The two Jev hooks send nothing when the "Permissions" section of the project's `AGENTS.md` or
`CLAUDE.local.md` answers `deny` or `ask` for Jev (a hook cannot ask). Secrets are
redacted before sending. The key comes from `$TYPESAFE_API_KEY` or the Keychain item
`typesafe-api-key`.

## Context7 and Exa

Both MCP servers are on in Claude Code and Codex (user scope). Their API keys stay in Keychain;
`scripts/mcp-headers/{context7,exa}` print the header. Install the helpers to the stable path
`~/.config/devkit/bin/` (both configs point there):

```bash
sh scripts/install-mcp-headers.sh
```

Store a key with `scripts/keychain-set <service>` (services: `dev-kit-context7`, `exa-api-key`).

## Reference rules

`plugins/devkit/references/` holds planning, development, quality, security and performance rules. They are
not loaded by default. The agent reads the matching file when a task needs it.

## Checks

```bash
claude plugin validate . && claude plugin validate plugins/devkit
python3 -m unittest discover -s plugins/devkit/hooks/tests
shellcheck $(find . -name '*.sh' -not -path './.git/*')
uv run --with pyyaml python3 .github/scripts/check-frontmatter.py .
```

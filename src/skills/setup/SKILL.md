---
name: setup
# {{if:claude}}
description: Per-project setup. Asks one question (personal or work project), applies the permissions preset, finds the base branch and test commands, and writes project.md and permissions.md into the devkit store folder ~/.devkit/projects/<key>/. Deny and ask rules go only to the project's .claude/settings.local.json. Writes nothing else into the repository, never commits and never pushes. project.md turns devkit on for this project. Use when the user says "setup" or "{{skill:setup}}", or on the first devkit run in a project that has no devkit store folder.
# {{end}}
# {{if:kiro}}
description: Per-project setup. Asks one question (personal or work project), applies the permissions preset, finds the base branch and test commands, and writes project.md and permissions.md into the devkit store folder ~/.devkit/projects/<key>/. Deny and ask rules go only to Kiro CLI's per-workspace permissions file ~/.kiro/workspace-roots/<hash>/permissions.yaml, outside the repository. Writes nothing into the repository, never commits and never pushes. project.md turns devkit on for this project. Use when the user says "setup" or "{{skill:setup}}", or on the first devkit run in a project that has no devkit store folder.
# {{end}}
# {{if:opencode}}
description: Per-project setup. Asks one question (personal or work project), applies the permissions preset, finds the base branch and test commands, and writes project.md and permissions.md into the devkit store folder ~/.devkit/projects/<key>/. Deny and ask rules go only to the devkit rules file ~/.config/opencode/devkit/rules.json that the devkit OpenCode plugin enforces, outside the repository. Writes nothing into the repository, never commits and never pushes. project.md turns devkit on for this project. Use when the user says "setup" or "{{skill:setup}}", or on the first devkit run in a project that has no devkit store folder.
# {{end}}
---

# Setup: one question, a preset, a store folder outside the repository

Ask one question, apply the preset, record it. Speak the user's language; write files in
{{if:claude}}
English. Deny rules block in every permission mode
(https://code.claude.com/docs/en/permission-modes). Bash rules match only the command form that
they name (https://code.claude.com/docs/en/permissions#bash-rule-limits).
{{end}}
{{if:kiro}}
English. A deny rule wins over ask and allow rules (https://kiro.dev/docs/permissions.md). A
shell rule matches only the command text that its glob names: another command form can go
around it.
{{end}}
{{if:opencode}}
English. OpenCode has no project rules file outside the repository, so the devkit plugin
enforces the project rules before each tool call. A shell rule matches only the command text
that its pattern names: another command form can go around it.
{{end}}

## Rules for this skill

{{if:claude}}
- devkit puts NOTHING into the project repository. All devkit data goes into the store folder
  `~/.devkit/projects/<key>/`. The only file in the checkout that this skill writes is
  `.claude/settings.local.json` (Claude Code reads it; the user's global gitignore ignores it).
- "The local settings file" is the `.claude/settings.local.json` that Claude Code reads for the
  repository: the one at the root of the MAIN checkout. In a git repository, Claude Code (v2.1.211
  or later) reads and writes the local file at the repository root, and in a worktree it uses the
  file at the main checkout's root
  (https://code.claude.com/docs/en/settings#where-claude-code-keeps-the-local-file-in-a-git-repository).
  Find that root with `git rev-parse --path-format=absolute --git-common-dir`: if the output
  ends in `/.git`, the root is its parent folder; else (a submodule or a bare repository) use
  `git rev-parse --show-toplevel`. A file in a worktree or a sub-folder is only an old copy:
  where both files set the same key, the root file wins. So read and write the root file, also
  when setup runs in a worktree. The docs name exceptions (outside a git repository, a
  repository root that is the home folder, Windows, a root or `.git` / `.claude` that the user
  does not own): then use `.claude/settings.local.json` in the current folder.
- Never write `AGENTS.md`, `CLAUDE.md`, `CLAUDE.local.md`, `.claude/settings.json`,
  `.claude/rules/*`, `.gitignore` or `.git/info/exclude`. Read them only.
{{end}}
{{if:kiro}}
- devkit puts NOTHING into the project repository. All devkit data goes into the store folder
  `~/.devkit/projects/<key>/`. The project rules go to Kiro CLI's per-workspace file
  `~/.kiro/workspace-roots/<sha256(checkout path)[:16]>/permissions.yaml`, outside the
  repository (`~/.kiro` means `$KIRO_HOME` when it is set). This skill writes no file in the
  checkout.
- Never write `AGENTS.md`, `CLAUDE.md`, `CLAUDE.local.md`, `.kiro/` files, `.gitignore` or
  `.git/info/exclude`. Read them only.
{{end}}
{{if:opencode}}
- devkit puts NOTHING into the project repository. All devkit data goes into the store folder
  `~/.devkit/projects/<key>/`. The project rules go to the devkit rules file
  `~/.config/opencode/devkit/rules.json` (one entry per checkout path), outside the repository
  (`~/.config` means `$XDG_CONFIG_HOME` when it is set). The devkit OpenCode plugin reads it.
  This skill writes no file in the checkout.
- Never write `AGENTS.md`, `CLAUDE.md`, `CLAUDE.local.md`, `opencode.json`, `opencode.jsonc`,
  `.opencode/` files, `.gitignore` or `.git/info/exclude`. Read them only.
{{end}}
- Never commit, never push, never open a PR. Do not make a branch or a worktree.
- In a work project or a project of another person, the project's own rules come first. If a
  project rule conflicts with a preset item, keep the stricter value and tell the user.

## 1. Find the store folder (do not ask)

Run:

```bash
python3 "{{devkit_root}}/hooks/devkitlib.py" project-dir
```

- Exit 0: devkit is active. The output is the store folder. This is a rerun: read
  `project.md` and `permissions.md`, show the values and ask if the user wants to change them.
- Exit 3: devkit is not set up. The output is the folder that the current key gives
  (`host/owner/repo` from the origin remote; no remote: `local/<folder>-<root12>`). Do the
  rename check below before you create anything.

Rename check (exit 3 only). A repository can get a new remote (moved to another host, or a
local project that got a remote) while its history stays the same.

1. Get the root commit: `python3 "{{devkit_root}}/hooks/devkitlib.py" root-commit`. It
   prints the oldest root commit of HEAD, the same commit that the store uses.
2. Search `~/.devkit/projects/**/project.md` for a file whose `root commit:` line is the same.
3. For each match (any owner, any name):
   - Ask the user with {{ask}}:
     "Is this the same project as <old key> (moved or renamed), or a fork?" (`same project`,
     `fork` (Recommended when the owner differs)). A fork is a separate project.
     - `same project`: add the current key to the `aliases:` line of that project.md (comma-separated, no
       duplicates). Use that folder as the store folder. Continue as a rerun.
     - `fork`: continue with a new folder for the current key.
4. No match: continue with a new folder.

Create the new folder only in step 5: `python3 "{{devkit_root}}/hooks/devkitlib.py"
project-dir --create`. It prints the folder.

## 2. Find the project facts (do not ask)

1. Repository root: `git rev-parse --show-toplevel`. Remote: `git remote get-url origin` (none:
   write `none`). Root commit: from step 1.
2. Base branch: if `git ls-remote --heads origin develop` returns a line, the base is `develop`.
   Else use the remote default: `git symbolic-ref --short refs/remotes/origin/HEAD` (strip
   `origin/`); if that fails, `git remote show origin` ("HEAD branch").
3. Deploy and database commands: read `package.json` "scripts", `Makefile` targets and
   `wrangler.toml` / `wrangler.json` / `wrangler.jsonc`. Record each command and what it does.
4. Test commands: read `package.json` "scripts", `Makefile`, `pyproject.toml` (pytest, tox,
   nox), `Cargo.toml`, `go.mod` and an existing `.claude/rules/testing.md` (read only). Find the
   targeted command (one file or one test) and the full-suite command(s). Do not run the full
   suites.
{{if:claude}}
5. Read `AGENTS.md`, `CLAUDE.md`, `CLAUDE.local.md`, `.claude/settings.json` and the local
   settings file (see "Rules for this skill"), if they exist. Note the project rules that touch a preset item
{{end}}
{{if:kiro}}
5. Read `AGENTS.md`, `CLAUDE.md`, `CLAUDE.local.md` and `.kiro/steering/*.md`, if they
   exist. Note the project rules that touch a preset item
{{end}}
{{if:opencode}}
5. Read `AGENTS.md`, `CLAUDE.md`, `CLAUDE.local.md`, `opencode.json`, `opencode.jsonc` and
   `.opencode/opencode.json(c)`, if they exist. Note the project rules that touch a preset item
{{end}}
   (for example "never push to main", "ask before deploy"). Do not change these files.

6. Stack signals: a `wrangler.jsonc`, `wrangler.json` or `wrangler.toml` file in the repository
   root or a sub-folder (not `node_modules`), or `wrangler` in a `package.json` dependency
   section. Any signal means the stack `cloudflare`. Also read `.github/workflows/*` for deploy
   commands and environment names (read only).
{{if:claude}}
7. Stack plugins: run `claude plugin list --available --json`. In its `installed` list, the
   devkit entry has the `id` `devkit@<marketplace>`; `<marketplace>` is the devkit marketplace.
   A stack plugin is a plugin of that marketplace named `devkit-*` other than `devkit`: an
   `installed` entry with the `id` `devkit-*@<marketplace>`, or an `available` entry with
   `marketplaceName` `<marketplace>` and `name` `devkit-*`. If the command fails or shows no
   devkit entry, run `claude plugin marketplace list --json` and read
   `<installLocation>/.claude-plugin/marketplace.json` of the marketplace that lists `devkit`.
   Do not read `{{devkit_root}}/../..`: that is the plugin cache, not the marketplace.
   A stack plugin maps to a signal by name (`devkit-cloudflare` = Cloudflare signals). No stack
   plugin found: skip the stack question and say so in the report.
{{end}}
{{if:kiro}}
7. Stack plugins: Kiro CLI has no devkit stack layers yet. Skip the stack question, enable no
   layer, write no `stacks:` line and say so in the report.
{{end}}
{{if:opencode}}
7. Stack plugins: OpenCode has no devkit stack layers yet. Skip the stack question, enable no
   layer, write no `stacks:` line and say so in the report.
{{end}}

Do not ask about CI or a dev site: exec asks when it first needs them.

## 3. Ask one question

Use {{ask}}: "Personal or work project?" (`personal`, `work`). Ask nothing per item.
When step 2.6 found a signal and step 2.7 found the matching stack plugin, ask a second
question in the same {{ask}} call: "Which stack layers do you want to enable for this
project?" (multi-select). Options: each detected stack plugin (marked Recommended), then
`No stack layer`. {{ask}} needs 2 to 4 options, so `No stack layer` is always there;
more than three detected layers: offer the first three and name the others in the report.
`No stack layer`, alone or with others, means no layer. No signal: do not ask, and enable no
layer.
Apply the preset; use the base branch name in item 1. A project rule from step 2.5 that is
stricter than the preset wins.

| # | Item (the permissions.md key) | Personal | Work |
|---|---|---|---|
| 1 | push to <base> | allow | deny |
| 2 | merge a PR | allow | deny |
| 3 | prod deploy | allow | deny |
| 4 | prod DB read | allow | ask |
| 5 | prod DB write and migrations | ask | deny |
| 6 | dev DB migrations without data loss | allow | allow |
| 7 | dev secrets and variables | allow | ask |
| 8 | secrets read (.env files) | allow | deny |
| 9 | force push and reset | ask | deny |
| 10 | paid services (anything billed) | ask | ask |
| 11 | messages to outside people (email, chat) | ask | deny |
| 12 | diffs to Codex (OpenAI) for review | allow | allow |
| 13 | task text to Jev (TypeSafe) for model routing and unhappy detection | allow | allow |

Show the resulting table and say: "Tell me if you want to change any item." Change single
items only when the user asks. If the user sets item 12 or 13 to `ask`, tell the user: for
item 12 the ask-codex and exec skills ask before each Codex call (exec asks once, at the
start); for item 13 the hooks cannot ask, so `ask` works like `deny`.

## 4. Make the rules

Each `deny` value gives `deny` rules. Each `ask` value gives `ask` rules. `allow` gives no rule.

| Item | Rules |
|---|---|
| push to <base> | `Bash(git push * <base>*)`, `Bash(git push * HEAD:<base>*)` |
| merge a PR | `Bash(gh pr merge*)` (GitLab: `Bash(glab mr merge*)`) |
| force push and reset | `Bash(git push --force*)`, `Bash(git push -f*)`, `Bash(git push * --force*)`, `Bash(git push * -f*)`, `Bash(git reset --hard*)` |
| secrets read (.env files) | `Read(/.env*)`, `Read(/**/.env*)` |
| prod deploy | Project commands only, for example `Bash(npm run deploy*)`, `Bash(wrangler deploy*)`, `Bash(make deploy*)` |
| prod DB read | Project commands only that only read, for example a `db:prod:read` script |
| prod DB write and migrations | Project commands only, for example `Bash(wrangler d1 migrations apply * --remote*)` |
| dev secrets and variables | Project commands only, for example `Bash(wrangler secret *)` |
| paid services, messages | Project commands only |

"Project commands only": write a rule only for a command that you found in step 2.3. Do not
guess. If you found none, keep only the permissions.md line and name the item in the report.
{{if:claude}}
Items 6, 12 and 13 never give settings rules.
{{end}}
{{if:kiro,opencode}}
Items 6, 12 and 13 never give rules.
{{end}}

Production env name that the guard hook does not know. The `devkit-cloudflare` guard hook knows
these production names: production, prod, prd, live, main, master. When the project uses another
name for its production env (found in step 2.3 or 2.6, for example `release` or `pro`), write
`ask` rules for it, one set per name `<name>`:

- `Bash(*wrangler*--env <name>*)`
- `Bash(*wrangler*--env=<name>*)`
- `Bash(*wrangler*-e <name>*)`
- `Bash(*wrangler*-e=<name>*)`

{{if:claude,kiro}}
A `*` in a Bash rule matches any text, including spaces, so the leading `*` covers wrappers
(`npx`, `pnpm`, `bunx`) and any flag order; a rule with no trailing space before `*` also
matches longer words
(https://code.claude.com/docs/en/permissions#wildcard-patterns). Show this table in the setup
output; each command must match the rule in the second column:
{{end}}
{{if:opencode}}
A `*` in a Bash rule matches any text, including spaces, so the leading `*` covers wrappers
(`npx`, `pnpm`, `bunx`) and any flag order; a rule with no trailing space before `*` also
matches longer words. The OpenCode `shell` rule that the renderer makes keeps the pattern, and
OpenCode matches `*` in the same way (https://opencode.ai/docs/permissions). Show this table in
the setup output; each command must match the rule in the second column:
{{end}}

| Sample command | Matching rule |
|---|---|
| `npx wrangler deploy --env <name>` | `Bash(*wrangler*--env <name>*)` |
| `wrangler d1 execute DB --remote --env <name>` | `Bash(*wrangler*--env <name>*)` |
| `pnpm wrangler deploy -e <name>` | `Bash(*wrangler*-e <name>*)` |
| `pnpm wrangler deploy -e=<name>` | `Bash(*wrangler*-e=<name>*)` |
| `bunx wrangler deploy --env=<name>` | `Bash(*wrangler*--env=<name>*)` |
| `wrangler deploy --env <name> --dry-run` | `Bash(*wrangler*--env <name>*)` |

These rules ask on every match, also for a read command. They add protection to the hook and
never replace it. Add them to the `setup rules` line.

Pages production branch that the guard hook does not know. The hook treats a Pages deploy with
the `--branch` `main`, `master`, `production`, `prod`, `prd` or `live` (or no `--branch`) as
production. A deploy to the Pages project's production branch is a production deploy
(https://developers.cloudflare.com/pages/functions/wrangler-configuration/#production-and-preview-deployments).
When the project has a Pages project (`pages_build_output_dir` in the wrangler config, or a
`wrangler pages deploy` step in CI) and step 2.3 or 2.6 shows its production branch `<branch>`
with another name (for example the `--branch` of the production deploy step in CI), write these
`ask` rules:

- `Bash(*wrangler*pages*--branch <branch>*)`
- `Bash(*wrangler*pages*--branch=<branch>*)`

If the files do not show the production branch, write no rule and name the gap in the report.

One command can read and write the prod DB (`Bash(wrangler d1 execute * --remote*)`). Write a
rule for it only when items 4 and 5 have the same value. Else write no rule and say in the
{{if:claude}}
report that a read-only token or role must enforce it. Start rule paths with one `/`: that is
the project root (https://code.claude.com/docs/en/permissions#how-path-patterns-match).
Always add the self-protect deny rule `Edit(/.claude/settings.local.json)`. An `Edit` rule
covers every built-in tool that edits files, Write included; a `Write(...)` rule never matches
(https://code.claude.com/docs/en/permissions). On a rerun, remove an old `Write(...)` rule.
{{end}}
{{if:kiro}}
report that a read-only token or role must enforce it. Start rule paths with one `/`: that is
the project root. The rules use the devkit rule syntax `Tool(pattern)`; the renderer makes Kiro
CLI rules from them: `Bash(...)` -> capability `shell`, `Read(...)` -> `fs_read`, `Edit(...)`
-> `fs_write`, and `/x` -> the workspace glob `x`. Add no self-protect rule: the agent's file
tools cannot write `~/.kiro/workspace-roots/` (https://kiro.dev/docs/permissions.md, "Default
behavior").
{{end}}
{{if:opencode}}
report that a read-only token or role must enforce it. Start rule paths with one `/`: that is
the project root. The rules use the devkit rule syntax `Tool(pattern)`; the renderer makes
OpenCode permission rules (`{action, resource, effect}`) from them: `Bash(...)` -> action
`shell`, and the file tools -> `read` or `edit`. Add no self-protect rule: the rules file is not
in the repository.
{{end}}

## 5. Write the files

1. Store folder. If it does not exist, create it with
   `python3 "{{devkit_root}}/hooks/devkitlib.py" project-dir --create`. Create the
   subfolders `plans/`, `plans/completed/`, `backlog/` and `runs/` if they do not exist.
2. `<store>/project.md`. One `- key: value` line per fact. Keep lines that this run does not
   set (for example `ci:` and `dev site:`, which exec adds later, and `aliases:`). On a rerun
   from another checkout, add the current checkout path to `paths:` (comma-separated, no
   duplicates).

   ```markdown
   # devkit project
   - remote: git@github.com:owner/repo.git
   - root commit: 4f1c0d2e9a7b...
   - paths: /Users/me/Developer/repo
   - aliases:
   - profile: work
   - base branch: develop
   - setup date: 2026-12-08
   - tests targeted: npx vitest run <file>
   - tests full: npm test (CI only)
   - setup rules: `Bash(gh pr merge*)` (deny), `Read(/.env*)` (deny), ...
   - stacks: devkit-cloudflare
   - envs: dev, prod
   - dev branch: develop
   - deploy dev: npx wrangler deploy --env dev
   - deploy prod: npx wrangler deploy --env prod
   - rollback: npx wrangler rollback --env prod
   - databases: DB
   - migrations: npx wrangler d1 migrations apply DB --env dev --remote
   ```

   Stack keys. Write `stacks:` with the layers the user picked in section 3 (no layer: no
   `stacks:` line; a rerun removes the old `stacks:` line and the stack keys of each layer
   that the user did not pick). For `devkit-cloudflare` also write `envs:`, `dev branch:`,
   `deploy dev:`, `deploy prod:`, `rollback:`, `databases:` and `migrations:` (the keys that the
   stack skills read). Detect the values from the wrangler config (`env` blocks, `d1_databases`,
   `migrations_dir`) and the CI workflows (deploy steps). `dev branch:` is the branch whose push
   starts the CI workflow that deploys with `--env <dev env>` (its `on.push.branches`, or the
   `branches` of the `workflow_run` that starts it). Never write the base branch there only
   because it is the base branch, and never a production branch. Write only what you found. Do not
   guess: if a value is not in the files, ask once in the final questions of the report (not
   now) and write `unknown` until the user answers. Keep the stack keys of a picked layer that
   this run does not set (for example `dev site:` stays as it is).

   Do not write `ci:` or `dev site:` lines. exec asks for them when a step needs them.

   `tests targeted` and `tests full` hold the commands from step 2.4; if you found none, write
   `none found` and name it in the report. The `setup rules` line lists every rule this run
   writes, with its list. A later run reads it.
3. `<store>/permissions.md`. One line per item, all 13 items:

   ```markdown
   # Permissions
{{if:claude}}
   Only the user changes this file. Claude and Codex obey it.
{{end}}
{{if:kiro}}
   Only the user changes this file. Kiro CLI and Codex obey it.
{{end}}
{{if:opencode}}
   Only the user changes this file. OpenCode and Codex obey it.
{{end}}

   - push to develop: deny
   - merge a PR: deny
   - ...
   ```

{{if:claude}}
4. `<main checkout root>/.claude/settings.local.json`, the local settings file (see "Rules for
   this skill"; in a worktree it is NOT the worktree's file). Before you write, run
   `git -C <main checkout root> check-ignore -q .claude/settings.local.json`. If git does not
   ignore it, do not write any ignore file: tell the user, propose the line `.claude/settings.local.json` for the global
   gitignore (`git config --get core.excludesFile`, else `~/.config/git/ignore`), and write it
   there only after the user's yes.

   Stack layers first. For each picked stack layer, set
   `enabledPlugins["devkit-cloudflare@devkit"]` to `true` (use the plugin name from step 2.7).
   For each layer in the old `stacks:` line that the user did not pick this time, set its
   `enabledPlugins` entry to `false`. Make this change with one {{edit_tool}} call (one
   {{write_tool}} call with `{"enabledPlugins": {...}}` when the file is new), before the rules
   renderer runs: after the renderer the self-protect deny rule is active. Keep every other key.
   No layer to change: skip this edit.

   Then let the devkit rules renderer plan the file from the `setup rules` line of project.md:

   ```bash
   python3 "{{devkit_root}}/hooks/rules.py" apply --harness all-installed --current claude --scope project --project "<main checkout root>"
   ```

   It never writes a Claude Code file. It prints a `claude plan` for
   `.claude/settings.local.json`: the rules to add and to remove, then the exact `old_string`
   and `new_string` for one {{edit_tool}} call (or the full `content` for one {{write_tool}}
   call when the file is new). The plan adds the rules to `permissions.deny` and
   `permissions.ask`, keeps every other key and rule, adds no duplicates and never makes a
   rule weaker. Make the planned change with exactly that tool and text (read the file
   first), so Claude Code's own deny rules apply. After it the self-protect deny rule is
   active. Run the command again: it must print no `claude plan`. Validate the file with
   `python3 -m json.tool`. The command also writes the same rules into every other installed
   harness (Kiro CLI, when devkit is installed there: a file outside the repository), and
   prints the harnesses (`harnesses: ...`) and each rule that Kiro CLI cannot express ("no
   Kiro form"); name these in the report. Exit 1: a file is not valid JSON or has a form that
   the renderer does not understand; nothing changed. Show the error and stop. If a deny rule
   blocks the edit (the self-protect rule `Edit(/.claude/settings.local.json)` or a broader
   rule), do not try other write paths: run the same command again with `--dry-run`, show the
   full new JSON and the rules of the plan, and tell the user to paste it.

Rerun. Before step 5.2 overwrites project.md, copy the value of the old `setup rules` line (no
line: make the value from the old values with the table in step 4, same format). Add it to the
apply command in single quotes: `--previous-setup-rules '<old value>'`. The renderer then
computes the removal of only the old setup rules that the new line does not have, and of an old
`Write(/.claude/settings.local.json)` rule. It keeps the self-protect rules and all other rules.
After the first run the file has the self-protect rule, so the planned edit of a rerun that
changes rules is blocked (see above). If the command is blocked, do the same: do not try other
write paths. A blocked stack layer edit is the same: show the full new merged JSON, including
`enabledPlugins`, and tell the user to paste it.
Never write `.claude/settings.json`: `enabledPlugins` goes only to `.claude/settings.local.json`
(local scope: https://code.claude.com/docs/en/plugins/install).

{{end}}
{{if:kiro}}
4. Kiro CLI project rules. Let the devkit rules renderer write them from the `setup rules` line
   of project.md:

   ```bash
   python3 "{{devkit_root}}/hooks/rules.py" apply --harness all-installed --current kiro --scope project --project "<checkout>"
   ```

   It writes `~/.kiro/workspace-roots/<sha256(checkout path)[:16]>/permissions.yaml` (outside
   the repository; Kiro CLI reads it for this workspace). It adds the deny and ask rules, keeps
   every other rule, adds no duplicates and never makes a rule weaker. It prints each rule that
   Kiro CLI cannot express ("no Kiro form"); name these in the report. It writes atomically and
   puts a backup of the old file next to it (`permissions.yaml.bak-<YYYYMMDD>`). It names the
   other installed harnesses (`harnesses: ...` in the output). It never writes a Claude Code
   file: when this checkout has a Claude Code project rules file and Claude Code is installed,
   it prints a `claude plan` for it (the rules to add and the exact edits). Do not make these
   edits from Kiro CLI: Claude Code's own deny rules protect the file only from Claude Code's
   tools. Name the rules of the plan in the report: the next devkit setup or learn run in
   Claude Code makes the same plan, or the user adds them by hand. It never creates a file in
   the repository. Exit 1: a file has a form that the renderer does not understand; nothing
   changed. Show the error and stop.

Rerun. The Kiro CLI rules are add-only: the renderer never removes a rule (it ignores
`--previous-setup-rules`). If the user made an item less strict, name the old rules in the
report and tell the user to remove them by hand from the permissions.yaml file above. If the
command is blocked, do not try other write paths: run it again with `--dry-run`, show the full
new file and tell the user to paste it.

{{end}}
{{if:opencode}}
4. OpenCode project rules. Let the devkit rules renderer write them from the `setup rules` line
   of project.md:

   ```bash
   python3 "{{devkit_root}}/hooks/rules.py" apply --harness all-installed --current opencode --scope project --project "<checkout>"
   ```

   It writes the entry of this checkout path in `~/.config/opencode/devkit/rules.json` (outside
   the repository; the devkit OpenCode plugin reads it before each tool call). It adds the deny
   and ask rules, keeps every other rule, adds no duplicates and never makes a rule weaker. It
   prints each rule that OpenCode cannot express ("no OpenCode form"); name these in the report.
   It writes atomically and puts a backup of the old file next to it (`rules.json.bak-<YYYYMMDD>`).
   It names the other installed harnesses (`harnesses: ...` in the output). It never writes a
   Claude Code file: when this checkout has a Claude Code project rules file and Claude Code is
   installed, it prints a `claude plan` for it (the rules to add and the exact edits). Do not make
   these edits from OpenCode: Claude Code's own deny rules protect the file only from Claude
   Code's tools. Name the rules of the plan in the report: the next devkit setup or learn run in
   Claude Code makes the same plan, or the user adds them by hand. It never creates a file in the
   repository. Exit 1: a file has a form that the renderer does not understand; nothing changed.
   Show the error and stop.

Rerun. The OpenCode rules are add-only: the renderer never removes a rule (it ignores
`--previous-setup-rules`). If the user made an item less strict, name the old rules in the
report and tell the user to remove them by hand from the rules.json entry of this checkout. If
the command is blocked, do not try other write paths: run it again with `--dry-run`, show the
full new file and tell the user to paste it.

{{end}}
## 6. Activation

{{if:claude}}
devkit is enabled globally, but its hooks do nothing in a project until `<store>/project.md`
exists. The file that you wrote in step 5 turns devkit on for this project. Setup changes plugin
scopes only for stack layers, only in local scope, and only after the user picked them in
section 3. Setup never changes the scope of `devkit` itself or of any other plugin.
{{end}}
{{if:kiro}}
The devkit hooks are installed globally (`~/.kiro/hooks/devkit.json`), but they do nothing in a
project until `<store>/project.md` exists. The file that you wrote in step 5 turns devkit on for
this project. Do not change the installed hooks.
{{end}}
{{if:opencode}}
The devkit OpenCode plugin is installed globally (`~/.config/opencode/plugins/devkit/`), but it
does nothing in a project until `<store>/project.md` exists. The file that you wrote in step 5
turns devkit on for this project. Do not change the installed plugin.
{{end}}

## 7. Report

1. Show: the store folder; each item, value, rules written (or "permissions.md line only");
   base branch; test commands.
2. Work project: tell the user to turn on branch protection for <base> (and `main`) in the
   repository settings (another command form can bypass a Bash deny rule). Do not change them.
{{if:claude}}
3. Say that nothing in the repository changed except the local settings file (give its full
   path), and that nothing was committed or pushed.
4. The rules and the layer choice live in the main checkout's local settings file. Every worktree
   of that checkout uses it (Claude Code v2.1.211 or later). Another clone of the same project
   gets them when setup runs there.
5. Name the enabled stack layers (or "none") and each layer that this rerun turned off
   (`enabledPlugins` set to `false` in the main checkout's local settings file, removed from
   `stacks:`). When a layer plugin is not installed (check with `claude plugin list`), give the
   command: `claude plugin install devkit-cloudflare@devkit
   --scope local`. The `enabledPlugins` entry only turns an installed plugin on. Also list any
   stack key set to `unknown` and the default you used.
6. Tell the user to run `/permissions` to see the active rules.
{{end}}
{{if:kiro}}
3. Say that nothing in the repository changed, and that nothing was committed or pushed.
4. Kiro CLI keeps the rules per workspace path. Another checkout or worktree of the same project
   gets them when setup runs there, or with
   `python3 "{{devkit_root}}/hooks/rules.py" apply --harness kiro --scope project --project "<path>"`.
5. Tell the user where the active rules are: `~/.kiro/settings/permissions.yaml` (global) and
   the workspace file from step 5.4 (this project). Say that Kiro CLI has no devkit stack
   layers yet (step 2.7).
{{end}}
{{if:opencode}}
3. Say that nothing in the repository changed, and that nothing was committed or pushed.
4. The devkit plugin keeps the project rules per checkout path. Another checkout or worktree of
   the same project gets them when setup runs there, or with
   `python3 "{{devkit_root}}/hooks/rules.py" apply --harness opencode --scope project --project "<path>"`.
5. Tell the user where the active rules are: the `permissions` list of
   `~/.config/opencode/opencode.json` (global) and the entry of this checkout in
   `~/.config/opencode/devkit/rules.json` (this project). Say that OpenCode has no devkit stack
   layers yet (step 2.7).
{{end}}

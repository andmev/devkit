---
name: exec
description: "Execute plan tasks sequentially using subagents. Use when user says 'exec', 'execute plan', 'run plan', or wants to implement a plan file task by task with isolated subagents."
allowed-tools: Read, Write, Edit, Glob, Grep, Bash(bash:*), Agent, {{ask}}, {{todo}}, {{todo_update}}, {{worktree}}
---
<!-- Source: umputun/cc-thingz plugins/planning/skills/exec @ 4dda38e, MIT. Changed: Step 11 checks that Step 9 (stats) ran, and Steps 8-11 run one command per shell call; review phases 1, 2 and 4 replaced by one fresh review + fixer; no bypassPermissions; always a worktree (no question); finalize removed; Mercurial removed; override chain, custom rules and user_config removed (fixed defaults); unrelated findings go to the devkit store backlog; plans, progress files and project settings live in the devkit store (~/.devkit), never in the repository; the plan is not committed or copied into the worktree; PR body by project profile; added push, PR and CI watch; external review loop of at most 2 iterations, the last iteration does not fix CRITICAL/MAJOR findings, they go to the final report as open findings. -->

# exec

Execute plan file tasks sequentially, each in an isolated subagent.

## Arguments

{{if:claude,kiro}}
- `$ARGUMENTS` — absolute path to plan file (optional; if omitted, ask user to pick from `<store>/plans/`)
{{end}}
{{if:opencode}}
- the text after `{{skill:exec}}` in the user's message — absolute path to plan file (optional; if omitted, ask user to pick from `<store>/plans/`)
{{end}}

## Settings

These values are fixed:

- task retries: 1
- external review iterations: 2
- plans directory: `<store>/plans/` (see "Store")
{{if:claude}}
- subagent model: {{harness_name}} default. Do not pass `model` on {{agent_calls}}.
{{end}}
{{if:kiro}}
- subagent model: the static `model` of the `{{worker}}` agent file (the build sets it; `invoke_sub_agent` has no model field). Do not pass `model` on {{agent_calls}}.
{{end}}
{{if:opencode}}
- subagent model: the session model, or the model that the devkit plugin router sets on the call. Do not pass `model` on {{agent_calls}}.
{{end}}
- external reviewer: codex CLI through `run-external-review.sh` (reasoning effort `high`)

Subagents run in the permission mode of this session. Do not pass `mode` on {{agent_calls}}.
{{if:opencode}}

The `subagent` tool returns at once: the subagent works in the background, and its result comes
later as a `<background-result kind="subagent">` message. After each `subagent` call of this
skill, end your turn and wait for that message. Do not poll, and do not start the next step before
it arrives. In this skill, "wait for the subagent to return" means: wait for that message.
{{end}}

## Store

devkit keeps all its own files outside the repository, in the devkit store. Get the store folder
first (Step 1):

```bash
python3 "{{devkit_root}}/hooks/devkitlib.py" project-dir
```

- Exit 0: stdout is the absolute path of the store. In this skill, `<store>` is that path.
- Other exit: devkit is not active in this project. Tell the user, suggest `{{skill:setup}}`, and stop.

The store has these items:
- `<store>/project.md` — project settings, one `- key: value` line each (for example
  `- profile: personal`, `- base branch: develop`, `- ci: github`, `- dev site: <url>`).
- `<store>/permissions.md` — the answers of `{{skill:setup}}`.
- `<store>/plans/` and `<store>/plans/completed/` — plans.
- `<store>/backlog/` — deferred-work items, one file per item.
- `<store>/runs/` — progress files and other files of a run.

Rules:
- Never write a devkit file (plan, progress file, backlog item, note, setting) into the repository
  or the worktree. Never commit or push a devkit file. The feature branch has only code commits.
- The plan stays in `<store>/plans/`. exec and its subagents read and edit it by its absolute path.
- Use absolute paths for all store files. Run `mkdir -p` on a store folder before the first write.
- In a work project or a foreign project, the project's own rules (PR template, commit style,
  CONTRIBUTING) come first. See "Project profile".

## Project profile

Read the `profile:` line in `<store>/project.md` in Step 1. Then find out who owns the repository:
`gh repo view --json owner -q .owner.login` and `gh api user -q .login`.
- `personal` and the user owns the repository (the two logins are the same) → the personal rules.
- `work`, no `profile:` line with a repository that the user does not own, or a repository that
  the user does not own (also with `personal`) → the work rules.
- No `profile:` line and the user owns the repository → the personal rules.
- A `gh` command fails or prints nothing (no login, no network, repository not found) → the work
  rules. They are the stricter default.

The profile changes only the commit messages and the PR text (Step 10):
- Personal rules: commit messages as in the prompts; the PR body has the devkit sections.
- Work rules: read the project's rules before the first commit: `CONTRIBUTING.md`,
  `.github/PULL_REQUEST_TEMPLATE.md` (or `.github/pull_request_template.md`,
  `.github/PULL_REQUEST_TEMPLATE/`), `AGENTS.md`/`CLAUDE.md`, and `git log --oneline -15` for the
  commit style. Give the commit style to each subagent as `COMMIT_STYLE`. The PR has only what the
  project expects. The decisions, deviations, stats and backlog list go only to the final report
  (Step 11), never to GitHub.

In both profiles, commit messages never contain devkit notes (plan paths, task numbers, store
paths, the word "devkit").

## Prompt files

Read prompt files from `{{skill_dir:exec}}/references/prompts/` (`task.md`, `fixer.md`, `codex-review.md`, `stats.md`, `progress-file.md`).

### Placeholder Substitution

After reading a prompt file, replace ALL placeholders with actual values before passing to a subagent. Subagents run in fresh contexts without plugin env vars.

{{if:claude,kiro}}
Subagents do not get the SessionStart context of this session, so they do not see the store rules (see https://code.claude.com/docs/en/sub-agents#what-loads-at-startup). Each prompt to a subagent (task, review, fixer, CI fix) tells it to read `RULES_FILE` and `PERMISSIONS_FILE` first and to obey them. The prompt files have this line. Add it to the prompts that this file writes inline.
{{end}}
{{if:opencode}}
Subagents start in a fresh child session with only the prompt that you give, so they do not know the store rules. Each prompt to a subagent (task, review, fixer, CI fix) tells it to read `RULES_FILE` and `PERMISSIONS_FILE` first and to obey them. The prompt files have this line. Add it to the prompts that this file writes inline.
{{end}}

{{if:kiro}}
Kiro CLI subagents do not inherit the worktree. They start in the workspace of this session (the
main checkout in Case B), and this session's `cd "<worktree>" &&` holds for one command only. So
put this text at the start of every prompt to a subagent that works on the code (task, review,
fixer, CI fix), with `WORKTREE_PATH` replaced by `worktree_path` from Step 2 (Case A: the output
of `git rev-parse --show-toplevel`):

```
Work only in the git worktree WORKTREE_PATH. Your shell starts in another folder: start every shell command with cd "WORKTREE_PATH" && (also git and test commands), and give the file tools absolute paths under WORKTREE_PATH. Never edit files or run git in another checkout.
```

{{end}}
{{if:opencode}}
OpenCode subagents do not inherit the worktree. They start in the folder of this session (the
main checkout in Case B), and the `workdir` of a `shell` call holds for that call only. So put
this text at the start of every prompt to a subagent that works on the code (task, review,
fixer, CI fix), with `WORKTREE_PATH` replaced by `worktree_path` from Step 2 (Case A: the output
of `git rev-parse --show-toplevel`):

```
Work only in the git worktree WORKTREE_PATH. Your shell starts in another folder: give every shell call workdir: "WORKTREE_PATH" (also git and test commands), and give the file tools absolute paths under WORKTREE_PATH. Never edit files or run git in another checkout.
```

{{end}}
Always substitute: `PLAN_FILE_PATH` (absolute store path), `PROGRESS_FILE_PATH` (absolute store path), `BACKLOG_DIR` (`<store>/backlog`, absolute), `RULES_FILE` (`<store>/rules.md`, absolute), `PERMISSIONS_FILE` (`<store>/permissions.md`, absolute), `COMMIT_STYLE` (see "Project profile"; `none` with the personal rules), `DEFAULT_BRANCH`, `DEV_SITE` (see "Project settings"; `none known` when no task needs it), `{{devkit_root}}` (resolve to actual absolute path), and phase-specific values (`FINDINGS_LIST`, `DIFF_COMMAND`).

## Project settings (lazy questions)

exec keeps two project settings in `<store>/project.md`: `ci:` and `dev site:`. Example lines:

```markdown
- ci: github
- dev site: https://dev.example.com
```

Rules:
- A line with an empty value (for example `- ci:`) is the same as no line.
- Ask about a setting only when a step needs it and `project.md` does not have it. Ask once per
  project. Do not ask at the start of the run.
- Write the answer as a new `- key: value` line in `<store>/project.md` with the {{edit_tool}} (or
  replace the old line). Do not commit it. Never write it into `AGENTS.md`, `CLAUDE.md` or another
  repository file.
- Task subagents never ask. The orchestrator gets the value and gives it to them in the prompt.

**`ci:`** (values `github`, `hetzner`, `none`). Get it in Step 10 item 0.

**`dev site:`** (a URL). Get it before the first task whose checkboxes need a live check (a check
on a running or deployed site, for example "check the page on the dev site"):
1. Use the `dev site:` line, if it has a value.
2. Else use a URL that is clearly NOT production: a preview URL deployed in this session, or a
   route or domain of a named dev/staging/preview environment (for example `[env.dev]` in
   `wrangler.toml`, a host that starts with `dev.`, `staging.` or `preview.`). Never use a route of
   the default (production) environment. Show the URL to the user in one line, then write it as
   `dev site: <url>`. If you are not sure that it is not production, go to item 3.
3. Else ask the user once with {{ask}}: "Which URL is the dev site for live checks?" Write
   the answer as `dev site: <url>`. If the user has no dev site, write `dev site: none`.

Substitute the value for `DEV_SITE` in each task prompt. With `none`, the task subagent marks the
live check as skipped and logs a `[deviation]` line.

## Language

- The final report (Step 11) and the PR text (title and body) are in the user's language: the
  language the user uses in this conversation.
- Plans, subagent prompts, progress files, commit messages and backlog items stay in English
  (ASD-STE100: short sentences, active verbs).
- With the work rules, the project's rules come first: if the project or its recent PRs use another
  language for commits or PRs, use that language.

## Process

### Step 1. Resolve plan file

Get `<store>` (see "Store"). If the command fails, stop.

{{if:claude,kiro}}
If `$ARGUMENTS` contains a file path, use it as an absolute path. If that path is not inside `<store>/plans/` (compare the `realpath` values), copy the file to `<store>/plans/<same file name>` (if that name exists, add `-2`, `-3`) and use the copy. Never edit, move or delete the original file: it can be a file in the repository. Tell the user the path of the copy. Otherwise, list `.md` files in `<store>/plans/`, excluding `completed/`. If exactly one plan found, use it automatically. If multiple found, ask the user to pick one using {{ask}}. `PLAN_FILE_PATH` is the absolute path of the plan in `<store>/plans/`. Do not copy the plan anywhere else.
{{end}}
{{if:opencode}}
If the text after `{{skill:exec}}` contains a file path, use it as an absolute path. If that path is not inside `<store>/plans/` (compare the `realpath` values), copy the file to `<store>/plans/<same file name>` (if that name exists, add `-2`, `-3`) and use the copy. Never edit, move or delete the original file: it can be a file in the repository. Tell the user the path of the copy. Otherwise, list `.md` files in `<store>/plans/`, excluding `completed/`. If exactly one plan found, use it automatically. If multiple found, ask the user to pick one using {{ask}}. `PLAN_FILE_PATH` is the absolute path of the plan in `<store>/plans/`. Do not copy the plan anywhere else.
{{end}}

Read `<store>/project.md` and find the profile (see "Project profile").

Read the plan file. Count total Task sections (`### Task N:` or `### Iteration N:`) to know the scope.

Check the Codex permission now, while the user is present. Run `python3 "{{devkit_root}}/hooks/devkitlib.py" codex-permission`. It prints `allow`, `ask` or `deny`: the strictest answer over the store permissions.md and the "Permissions" sections of AGENTS.md, CLAUDE.md and CLAUDE.local.md at the checkout root and the main worktree root (read only).
- `deny`: Step 7 does not run. Report "External review: skipped — project permissions deny Codex".
- `ask`: ask the user once now with {{ask}}: "May this run send its diffs to Codex (OpenAI) for review?". A "no" works like `deny`.
- `allow`, no line or no section: Step 7 runs.

Determine the default branch: use the `base branch:` line of `<store>/project.md` when it has one. Else run `bash {{skill_dir:exec}}/scripts/detect-branch.sh` (it prints `develop` when `origin/develop` exists, else the remote default). All diffs use `origin/DEFAULT_BRANCH`, so run `git fetch origin DEFAULT_BRANCH` first.

### Step 2. Worktree

Always run the plan in a git worktree. Do not ask the user. Never change the main checkout.

{{if:kiro}}
Before any other command of this step, record the folder where this Kiro CLI session started: `session_cwd=$(pwd)` (a plain `pwd`, no `cd` before it). Kiro CLI keeps the session logs under a hash of this folder, and the stats step of Step 9 needs it. Also record `session_id`: the value of the `devkit session id:` line that the devkit session hook put into your context at the session start (for example `sess_084a22a5-...`). If there is no such line, `session_id` is empty.

{{end}}
{{if:opencode}}
Before any other command of this step, record the folder of this OpenCode session and its ID: `session_cwd=$(pwd)` and `session_id=$OPENCODE_SESSION_ID` (OpenCode sets this variable in every `shell` call; a plain call, no `workdir`). The stats step of Step 9 needs both. If the variable is empty, `session_id` is empty.

{{end}}
First check where the session is:
- `git rev-parse --git-dir` and `git rev-parse --git-common-dir` — when they differ, the session is in a linked worktree.
- `git branch --show-current` — compare with the default branch from Step 1.

{{if:claude}}
**Case A — the session is in a linked worktree on a feature branch** (not the default branch, not detached). Stay here. Use the current branch as `<name>`. Copy the project's permission rules here too: `main_tree=$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")`; if `$main_tree/.claude/settings.local.json` exists and `.claude/settings.local.json` of this worktree is missing or older (`[ "$main_tree/.claude/settings.local.json" -nt .claude/settings.local.json ]`), run `mkdir -p .claude` and `cp "$main_tree/.claude/settings.local.json" .claude/`. This only reads the main checkout. Go to Step 3.
{{end}}
{{if:kiro}}
**Case A — the session is in a linked worktree on a feature branch** (not the default branch, not detached). Stay here. Use the current branch as `<name>`. The project's permission rules already apply here: the devkit hook `project_rules_hook.py` checks them before each tool call in every folder and worktree of the project. Go to Step 3.
{{end}}
{{if:opencode}}
**Case A — the session is in a linked worktree on a feature branch** (not the default branch, not detached). Stay here. Use the current branch as `<name>`. Apply the project's permission rules to this worktree too (the devkit plugin keeps OpenCode project rules per checkout path, in `~/.config/opencode/devkit/rules.json`): `python3 "{{devkit_root}}/hooks/rules.py" apply --harness opencode --scope project --project "$(git rev-parse --show-toplevel)"`. It only adds rules and writes nothing into the repository. Go to Step 3.
{{end}}

**Case B — all other cases.** Create a new worktree. The main working directory MUST NOT be touched at all: no branch is created or checked out there, and no file changes land there.

1. Record the main tree's path and current branch so you can verify it stayed untouched: `main_tree=$(git rev-parse --show-toplevel)` and `main_branch=$(git branch --show-current)`.
2. Derive the feature branch name with NO git side effects: `name=$(bash {{skill_dir:exec}}/scripts/create-branch.sh --print-name <plan-file-path>)`.
3. Create the worktree from the fresh remote base:
   `git fetch origin DEFAULT_BRANCH`, then
   `git -C "$main_tree" worktree add "$main_tree/.claude/worktrees/<name>" -b <name> origin/DEFAULT_BRANCH`.
{{if:claude}}
   Then copy the project's permission rules into the new worktree, so they apply there too:
   if `$main_tree/.claude/settings.local.json` exists, `mkdir -p "<worktree>/.claude"` and
   `cp "$main_tree/.claude/settings.local.json" "<worktree>/.claude/"` (the user's global
   gitignore keeps it out of git).
{{end}}
{{if:kiro}}
   The project's permission rules need no copy for the new worktree: the devkit hook
   `project_rules_hook.py` checks them before each tool call in every folder and worktree of
   the project.
{{end}}
{{if:opencode}}
   The devkit plugin keeps OpenCode project rules per checkout path. Apply them to the new
   worktree path too, so that they hold for the work there:
   `python3 "{{devkit_root}}/hooks/rules.py" apply --harness opencode --scope project --project "<worktree>"`.
{{end}}
4. If a branch `<name>` already exists, add a short suffix (`-2`, `-3`) to `<name>` and repeat item 3.
5. {{worktree_step}}
6. Every later step (task execution, reviews, stats, push and PR) runs inside the worktree; use `<name>` wherever a branch name is needed. The plan stays in `<store>/plans/`: do not copy it into the worktree. At completion, report `worktree_path` and `<name>`.

### Step 3. Create task list

ALWAYS create tasks using {{todo}} before starting any work. Create one task per plan Task section plus review phases:

For each `### Task N:` section in the plan:
- `{{todo_task}}`

Then add these tasks:
- `{{todo_review}}`
- `{{todo_external}}`
- `{{todo_move}}`
- `{{todo_stats}}`
- `{{todo_pr}}`

Update tasks as you go: {{todo_progress}}

### Step 4. Initialize progress file

Initialize the progress file: `bash {{skill_dir:exec}}/scripts/init-progress.sh <store>/runs/progress-<plan-name>.txt PLAN_FILE_PATH <branch-name>` (derive `<plan-name>` from the plan file stem, e.g., `20261207-fix-issues.md` → `<store>/runs/progress-20261207-fix-issues.txt`). The script makes the `runs/` folder and creates the file with a header. Report the full progress file path to the user.

Record the backlog items that exist before the run: `mkdir -p <store>/backlog && ls <store>/backlog > <store>/runs/backlog-before-<plan-name>.txt`. Step 10 uses this list to find the items that this run added.

All other run files of this skill (review findings, the external review prompt and its `.err` file, the PR body) also go to `<store>/runs/`, never to the repository or the worktree.

IMPORTANT: Always use `{{skill_dir:exec}}/scripts/append-progress.sh` to write to the progress file after initialization. Never write directly.

### Step 5. Task loop

Repeat until no `[ ]` checkboxes remain in any Task section:

1. **Re-read the plan file** (subagent modifies it each iteration)
2. **Find the first Task section** (`### Task N:` or `### Iteration N:`) that still has `[ ]` checkboxes
3. **If none found** — all tasks complete, go to step 6
4. **Announce the task to the user** — before spawning the subagent, output a visible summary:
   - Task number and title (from the `### Task N:` header)
   - List all `[ ]` checkbox items in that task section
   - Example output:
     ```
     --- Task 1: Fix error handling ---
     - [ ] Handle the error from os.ReadFile
     - [ ] Either log and exit or handle gracefully
     ```
5. **Spawn a subagent** using {{agent_tool}} with:
   - `{{subagent_param}}: "{{worker}}"`
   - `{{subagent_label}}: "Execute task N"`
   - The task prompt from `prompts/task.md`, with all placeholders substituted as described in the Placeholder Substitution section above
{{if:kiro,opencode}}
   - At its start, the worktree text of the Placeholder Substitution section, with `WORKTREE_PATH` replaced
{{end}}
6. **After subagent returns**, re-read the plan file and check if that task's checkboxes are now `[x]`
   - If yes — task succeeded, continue loop
   - If no — **retry** with a fresh subagent for the same task, 1 time. If the retry fails, stop and report failure to user
7. **Report to user**: "Task N completed" (one line). The task subagent logs details to the progress file.

CRITICAL: Spawn exactly ONE task subagent per iteration and WAIT for it to return before starting the next. NEVER batch-spawn multiple task subagents in a single message. Plan tasks are ordered and interdependent — later tasks build on the files earlier tasks create, and every task subagent edits the same plan-file checkboxes and overlapping source files, so running them in parallel corrupts the plan and the working tree.

CRITICAL: Do NOT stop the loop based on subagent return text. The ONLY condition to stop is: no `[ ]` checkboxes remain in any Task section (`### Task N:` or `### Iteration N:`). Always re-read the plan file to check.

CRITICAL: You are the ORCHESTRATOR. Never read code, debug errors, investigate diagnostics, or fix issues yourself. If a subagent leaves problems (compiler errors, test failures, lint issues), retry with a fresh subagent — pass the error details in the prompt so it can fix them. All code work happens inside subagents, not in the orchestrator.

Maximum iterations safety limit: 50. If reached, stop and report to user.

### Step 6. Review — one fresh reviewer, then the fixer once

Report to user: "--- Review ---"

Run once (no loop):

1. **Spawn one review agent** — one {{agent_tool}} call with `{{subagent_param}}: "{{worker}}"`, `{{subagent_label}}: "Review"`, and this prompt (substitute `DEFAULT_BRANCH`, `PLAN_FILE_PATH`, `RULES_FILE` and `PERMISSIONS_FILE`):

   ```
   First read RULES_FILE and PERMISSIONS_FILE (if they exist) and obey them. Review the diff `git diff origin/DEFAULT_BRANCH...HEAD` against the plan PLAN_FILE_PATH. Report real bugs, missing tests and broken requirements, each as `SEVERITY: file:line - description` with CRITICAL/MAJOR/MINOR, or NO ISSUES FOUND.
   Do not change files. Do not ask the user anything.
   ```

2. **Collect findings** — report to user with a compact list of findings (one line per finding). Log findings to progress file:
   `bash {{skill_dir:exec}}/scripts/append-progress.sh <progress-file> "review: findings"`
   Then write the findings with the {{write_tool}} to `<store>/runs/review-findings-<plan-name>.txt` (overwrite it) and append that file: `bash {{skill_dir:exec}}/scripts/append-progress.sh <progress-file> < <store>/runs/review-findings-<plan-name>.txt`. Never put review text in an `echo` or another shell string: the shell runs backticks and `$(...)` in it. With no message argument, `append-progress.sh` copies its stdin to the progress file.

3. **If the output has `NO ISSUES FOUND` and no `CRITICAL`, `MAJOR` or `MINOR` tag** → report "Review: clean" and proceed to step 7.

4. **Spawn a fixer agent** — read `prompts/fixer.md`. Launch with `{{subagent_param}}: "{{worker}}"`, `{{subagent_label}}: "Fixer - review"`. Pass the FULL unedited review output as FINDINGS_LIST — the fixer decides what's real, not you.

5. **After fixer returns** → show the "FIXES:" section to the user. Check for uncommitted changes with `git status --porcelain`. If output is non-empty, show every reported path and warn that these uncommitted changes are absent from the committed branch diff used by the next review. This is report-only: do not retry, abort, or commit leftovers because of this check. Proceed to step 7.

### Step 7. External review

Report to user: "--- External review ---"

If Step 1 found `deny` for Codex, or the user said no to the Codex question there, skip this step: report "External review: skipped — no permission for Codex" and proceed to step 8.

Adversarial loop: the external reviewer reviews the code, fixer evaluates and fixes, the reviewer re-reviews. The loop exits early once an iteration produces no `CRITICAL` or `MAJOR` findings — minor-only iterations still get fixed by the fixer, but no further round-trip happens.

All invocations go through `run-external-review.sh`, which takes the prompt as its only argument and runs codex through `run-codex.sh`.

If the script exits 127 AND the `.err` file from item 2 carries the `run-external-review:` marker, codex is not available: report `External review: skipped — <that marker line>`, quoting the reason verbatim, and proceed to step 8. A 127 without that marker came from the reviewer itself — typically a wrapper script whose own inner tool is missing — and is a reviewer failure, not a skip.

Any other non-zero exit is a reviewer failure too, not a clean review: report `External review: reviewer failed (exit <code>) — <last line of the .err file>` and proceed to step 8. So is an exit 0 with empty stdout: report `External review: reviewer failed (no output)`, adding the last line of the `.err` file when it has one. Never treat empty output as "no findings" — the severity scan in item 4 would find nothing and the phase would report success without a review having run. Findings and the clean marker are judged on stdout only: codex echoes the whole prompt on stderr, severity definitions included, so a scan over stderr would read every clean review as blocking findings. A reviewer whose only output is on stderr, with no findings and no `NO ISSUES FOUND` marker on stdout, is a reviewer failure as well.

Loop up to 2 times (the default `external review iterations`):

1. **Resolve the review prompt** — read `prompts/codex-review.md`. Replace `DIFF_COMMAND` with `git diff origin/DEFAULT_BRANCH...HEAD` on every iteration. Fixers commit their changes, so later reviews must include the committed branch diff. Also replace `PLAN_FILE_PATH` (so the reviewer can read the plan for intent) `PROGRESS_FILE_PATH` (so the reviewer can read prior review iterations and fixer responses and avoid re-reporting fixed issues), `RULES_FILE` and `PERMISSIONS_FILE`.

{{if:claude,kiro}}
2. **Run the external reviewer** — first write the resolved prompt to `<store>/runs/external-review-<plan-name>.txt` with the {{write_tool}} (same `<plan-name>` as the progress file, overwrite it each iteration), then run `bash {{skill_dir:exec}}/scripts/run-external-review.sh "$(cat <store>/runs/external-review-<plan-name>.txt)" 2><store>/runs/external-review-<plan-name>.err` with `run_in_background: true`, so the task output holds the reviewer's stdout alone. Do NOT paste the prompt text inline: it contains backticks and may contain `$` (the bundled prompt asks for findings formatted as `` `SEVERITY: file:line - description` ``), and the shell would run those as command substitutions before the reviewer saw the prompt. Write the file with the {{write_tool}} for that same reason — `echo "…" >` or a heredoc with an unquoted delimiter expands the backticks and `$` at write time, so the file the reviewer reads already has the format instruction blanked out. You will be notified when done — do NOT poll or sleep.
{{end}}
{{if:opencode}}
2. **Run the external reviewer** — first write the resolved prompt to `<store>/runs/external-review-<plan-name>.txt` with the {{write_tool}} (same `<plan-name>` as the progress file, overwrite it each iteration), then run `bash {{skill_dir:exec}}/scripts/run-external-review.sh "$(cat <store>/runs/external-review-<plan-name>.txt)" 2><store>/runs/external-review-<plan-name>.err` with the `shell` tool and `background: true`, so the task output holds the reviewer's stdout alone. Do NOT paste the prompt text inline: it contains backticks and may contain `$` (the bundled prompt asks for findings formatted as `` `SEVERITY: file:line - description` ``), and the shell would run those as command substitutions before the reviewer saw the prompt. Write the file with the {{write_tool}} for that same reason — `echo "…" >` or a heredoc with an unquoted delimiter expands the backticks and `$` at write time, so the file the reviewer reads already has the format instruction blanked out. You will be notified when done — do NOT poll or sleep.
{{end}}

3. **Check the output** — the `NO ISSUES FOUND` marker counts as clean only when item 4's severity scan also comes back empty, so run that scan first. Marker present and no `CRITICAL` or `MAJOR` found → phase is done, proceed to step 8. That marker is the only clean result — the contract makes it mandatory — so never infer "clean" from output that lacks it. But the marker alone does not make a review clean either: a reviewer that echoes the phrase while still reporting a blocking finding is treated like any other finding output, and the findings win. Non-empty output without the marker must carry at least one `CRITICAL`, `MAJOR` or `MINOR` tag somewhere in stdout — a tag is what makes the output a review rather than a message. Output with neither the marker nor any tag is a reviewer failure: report `External review: reviewer failed (no findings and no clean marker)`, quoting the reviewer's first output line, and proceed to step 8. This is a whole-output check, not a per-line one — do not require every line to be tagged, or wrapped descriptions and blank separators would fail a real review. Output that clears this gate falls through to item 4 for severity classification.

4. **Classify severity** — scan the reviewer's stdout for `CRITICAL` or `MAJOR` markers (case-insensitive whole-word match). Set `has_blocking = true` if either is present, otherwise `has_blocking = false`. Findings without an explicit severity tag are treated as MINOR — `has_blocking` stays false in that case. That default applies to untagged lines sitting alongside at least one tagged line; item 3 has already rejected output carrying no tag at all, so it can never make an untagged non-review read as minor findings.

5. **Report findings to user** — show a compact list (one line per finding).

6. **Spawn a fixer agent** — skip this item and item 7 when this is iteration 2 (the last allowed iteration) and `has_blocking` is true: go to item 8. Otherwise, spawn the fixer with `{{subagent_param}}: "{{worker}}"` and `{{subagent_label}}: "Fixer - external review"` so the stats phase can group this run. Read `prompts/fixer.md`, pass the reviewer's stdout as FINDINGS_LIST. Fixer verifies, fixes, commits, reports FIXES.

7. **Report fixer results to user** - show FIXES section. Log to progress file the same way as in Step 6 item 2 ({{write_tool}} to a temp file, then `append-progress.sh <progress-file> < <temp file>`). Check for uncommitted changes with `git status --porcelain`. If output is non-empty, show every reported path and warn that these uncommitted changes are absent from the committed branch diff used by the next review. This is report-only: do not retry, abort, or commit leftovers because of this check.

8. **Decide whether to loop**:
   - If `has_blocking` is false → report "External review: only minor findings — fixes applied, stopping loop" and proceed to step 8.
   - Otherwise, if this was iteration 1 → loop back to step 1.
   - Otherwise (iteration 2 with `CRITICAL` or `MAJOR` findings; no fixer ran in this iteration) → write each finding of this review to the progress file as a line `[open] <severity>: <file:line> - <description>` (an untagged finding is `MINOR`), the same way as in Step 6 item 2 ({{write_tool}} to a temp file, then `append-progress.sh <progress-file> < <temp file>`). Report "External review: max iterations reached, open findings listed in the final report" and proceed to step 8.

### Step 8. Move plan

Log completion to progress file: `bash {{skill_dir:exec}}/scripts/append-progress.sh <progress-file> "completed"`

Move the finished plan to `<store>/plans/completed/` (best-effort): `bash {{skill_dir:exec}}/scripts/move-plan.sh PLAN_FILE_PATH`. The script is a no-op when the plan is already under `completed/` or missing. It does a plain `mv` into the `completed/` sibling of the plan's folder. It does not run git: the plan is not in the repository. If the script exits non-zero, report the failure but do not block completion.

When the script prints `moved plan to <dest>`, set `PLAN_FILE_PATH` to `<dest>` (the file under `completed/`). Use this new value in every later step, also in the CI fix prompt of Step 10.

### Step 9. Stats summary

Always run this step before Step 10, also when the push or the PR will fail. Step 10 does not decide whether this step runs.

From Step 8 to Step 11, run each command in its own shell call. Do not join them with `&&` or `;`. A check command that exits 1 because it found nothing (for example a `grep` with no match) is not an error: continue with the next step.

Spawn one {{agent_tool}} call with `{{subagent_param}}: "{{worker}}"`, `{{subagent_label}}: "Stats"`, and the prompt from `prompts/stats.md`. Replace `DEFAULT_BRANCH` and `PROGRESS_FILE_PATH` in the resolved content.

{{if:claude}}
The stats agent reads this session's main log + subagent logs from `~/.claude/projects/<cwd-encoded>/`, aggregates per-phase token/duration/tool-use counts, runs `git diff --shortstat origin/DEFAULT_BRANCH...HEAD` for branch churn, and returns a compact markdown report.
{{end}}
{{if:kiro}}
Also replace `SESSION_CWD` with `session_cwd` from Step 2, `SESSION_ID` with `session_id` from Step 2 (empty if unknown) and `WORKTREE_PATH` with the worktree of the run (`worktree_path`; Case A: the output of `git rev-parse --show-toplevel` in Step 2).

The stats agent reads this session's main log + sub-agent logs through the session reader (`sessions.py --harness kiro`; Kiro CLI keeps them in `~/.kiro/sessions/`), aggregates per-phase credit/duration/tool-use counts (Kiro logs have credits, no tokens), runs `git diff --shortstat origin/DEFAULT_BRANCH...HEAD` for branch churn, and returns a compact markdown report.
{{end}}
{{if:opencode}}
Also replace `SESSION_CWD` with `session_cwd` from Step 2, `SESSION_ID` with `session_id` from Step 2 (empty if unknown) and `WORKTREE_PATH` with the worktree of the run (`worktree_path`; Case A: the output of `git rev-parse --show-toplevel` in Step 2).

The stats agent reads this session's main log + subagent logs through the session reader (`sessions.py --harness opencode`; OpenCode keeps them in its SQLite database `~/.local/share/opencode/opencode.db`), aggregates per-phase token/duration/tool-use counts, runs `git diff --shortstat origin/DEFAULT_BRANCH...HEAD` for branch churn, and returns a compact markdown report.
{{end}}

Show the stats agent's full markdown output to the user verbatim. Do NOT summarize it further — the agent already produces a tight summary. Keep this block unchanged: Step 11 pastes the same block verbatim into the final report, and a one-line summary of it is not enough.

The stats are a report, not a gate. If the stats agent fails or it cannot find the session logs, record "stats failed: <reason>" and continue with Step 10. Step 11 shows the stats or this failure line.

### Step 10. Push, PR and CI

Report to user: "--- Push, PR and CI ---"

The project permissions (`<store>/permissions.md`) can allow more than this step does. Follow them. Without them, use these rules:
- Never merge the PR.
- Never push to the default branch. Push only `<name>`.

0. **Get the CI setting** (see "Project settings"):
   - If `<store>/project.md` has a `ci:` line with a value, use it.
   - Else run `gh repo view --json visibility -q .visibility`. If it prints `PUBLIC`, CI runs on GitHub Actions: write `ci: github`.
   - Else ask the user once with {{ask}}: "Where does CI run for this project: GitHub Actions, Hetzner on-demand, or none?" (options `GitHub Actions`, `Hetzner on-demand`, `None`). Write the answer as `ci: github`, `ci: hetzner` or `ci: none`.
   - Write the new line to `<store>/project.md` (see "Project settings"). Do not commit it.

1. **Collect the report parts**:
   - Decisions: `grep -E '^(\[[^]]*\] )?\[(decision|deviation)\]' <progress-file>`
   - Backlog items added by this run: `ls <store>/backlog | grep -vxF -f <store>/runs/backlog-before-<plan-name>.txt` (each file in `<store>/backlog/` that is not in the list of Step 4).
   - The Stats report from Step 9 (or "stats failed: <reason>").

2. **Push**: `git push -u origin <name>`. If the push fails, report the error and skip the rest of this step.

3. **Open the PR**:
   - If a PR for `<name>` exists (`gh pr view <name> --json number,url`), use it. Do not open a second one.
   - Else write the PR body to `<store>/runs/pr-body-<plan-name>.md` with the {{write_tool}}, then run `gh pr create --base DEFAULT_BRANCH --head <name> --title "<title>" --body-file <store>/runs/pr-body-<plan-name>.md`. Remove backticks, `$` and double quotes from the title first: the shell runs or breaks them.
   - Write the title and the body in the user's language (see "Language").
   - **Personal rules** (see "Project profile"): the title is the plan title. The body has these sections:
     - **Summary** — the plan's goal in 2-5 lines (from its Overview).
     - **Decisions made autonomously / Deviations from the plan** — one bullet per grep line, with its reason. If there are none, write "None logged."
     - **Stats** — the Stats report.
     - **Backlog items added** — one bullet per file, with its title line. If there are none, write "None."
   - **Work rules**: follow the project's PR template and contribution rules (title format, sections, checklists, linked issue). Fill each template section from the plan and the diff. Without a template, the body has only:
     - **What and why** — the change and its reason in 2-5 lines.
     - **Tests** — the tests that were added or changed and the commands that passed.
     Do not put devkit content in the PR: no decisions list, no deviations list, no stats, no backlog list, no plan or store paths. These go only to the final report (Step 11).
   - Record the PR number and URL.

4. **Watch CI** — first check the `ci:` value from item 0:
   - `ci: none` → do not watch. Report "CI: none (project setting)" and go to Step 11.
{{if:claude,opencode}}
   - `ci: hetzner` → do not start a server. The user starts Hetzner runs only on their own demand, and a run costs money. Ask the user with {{ask}}: "CI for this project runs on Hetzner on-demand. Start a paid run for PR <url> now?" Without a clear yes, report "CI: not run (Hetzner run needs your yes)" and go to Step 11. With a yes, start the run in the way that the project documents (AGENTS.md, CLAUDE.md or `.github/workflows/`), reuse a running lease when there is one, and report its result. If the project documents no way, report "CI: Hetzner run not documented" and go to Step 11.
{{end}}
{{if:kiro}}
   - `ci: hetzner` → do not start a server. The user starts Hetzner runs only on their own demand, and a run costs money. Ask the user this plain-text question with numbered options (`Yes`, `No`), then stop until the answer comes: "CI for this project runs on Hetzner on-demand. Start a paid run for PR <url> now?" Without a clear yes, report "CI: not run (Hetzner run needs your yes)" and go to Step 11. With a yes, start the run in the way that the project documents (AGENTS.md, CLAUDE.md or `.github/workflows/`), reuse a running lease when there is one, and report its result. If the project documents no way, report "CI: Hetzner run not documented" and go to Step 11.
{{end}}
   - `ci: github` → continue below.

{{if:claude,kiro}}
   Run `gh pr checks <pr> --watch --fail-fast` with `run_in_background: true`. You will be notified when done — do NOT poll. Then read the result:
{{end}}
{{if:opencode}}
   Run `gh pr checks <pr> --watch --fail-fast` with the `shell` tool and `background: true`. You will be notified when done — do NOT poll. Then read the result:
{{end}}
   - **All checks pass** → CI is green.
   - **No checks reported** → look for workflows: `ls .github/workflows/` and `gh workflow list`. No checks and no workflows = no CI. This is not a failure. Report "CI: none in this repository". No checks but `.github/workflows/` exists → the workflows have not started yet. Wait 30 s (a background `sleep 30`, then its notice) and watch again. Do this up to 5 times. Then report "CI: did not start".
   - **An auth or lookup error** (gh is not logged in, the PR or repository is not found) is not "no CI". Report the error as "CI: unknown — <error line>".
   - **Only a review-bot row shows** (`gh pr checks <pr> --json name,workflow,bucket` gives one row from a code-review app, with no `workflow`) and the repository has workflows → a review bot is not CI; the workflows have not started yet. Wait 30 s (a background `sleep 30`, then its notice) and watch again. Do this up to 5 times. Then report "CI: did not start".
   - **A check fails** → go to item 5.

5. **Fix CI** (max 3 rounds):
{{if:claude,kiro}}
   - Spawn a fresh Agent with `{{subagent_param}}: "{{worker}}"`, `{{subagent_label}}: "CI fix"`. Its prompt names the PR, the failing check names, and tells it to read the failure logs (`gh run view <run-id> --log-failed`), the plan PLAN_FILE_PATH (the value after Step 8) and the progress file PROGRESS_FILE_PATH. Tell it: first read RULES_FILE and PERMISSIONS_FILE (if they exist) and obey them; no human is available, never ask the user; find out if this change caused the failure; if yes, fix it, run the plan's validation commands, commit with `bash {{skill_dir:exec}}/scripts/stage-and-commit.sh "<message>" <files>` (message in the project's commit style COMMIT_STYLE, else `fix: CI failure`; no devkit notes; only code files, never a store file), and log `[decision]`/`[deviation]` lines like the fixer; if the failure does not come from this change, change nothing and reply `NOT CAUSED BY THIS CHANGE: <reason>`; never push.
{{end}}
{{if:opencode}}
   - Start a fresh subagent with the {{agent_tool}}, `{{subagent_param}}: "{{worker}}"`, `{{subagent_label}}: "CI fix"`. Its prompt names the PR, the failing check names, and tells it to read the failure logs (`gh run view <run-id> --log-failed`), the plan PLAN_FILE_PATH (the value after Step 8) and the progress file PROGRESS_FILE_PATH. Tell it: first read RULES_FILE and PERMISSIONS_FILE (if they exist) and obey them; no human is available, never ask the user; find out if this change caused the failure; if yes, fix it, run the plan's validation commands, commit with `bash {{skill_dir:exec}}/scripts/stage-and-commit.sh "<message>" <files>` (message in the project's commit style COMMIT_STYLE, else `fix: CI failure`; no devkit notes; only code files, never a store file), and log `[decision]`/`[deviation]` lines like the fixer; if the failure does not come from this change, change nothing and reply `NOT CAUSED BY THIS CHANGE: <reason>`; never push.
{{end}}
   - If the agent replies `NOT CAUSED BY THIS CHANGE`, stop the CI loop and report its reason.
   - Else run `git push` and go back to item 4.
   - After 3 rounds with CI still red, stop and report "CI: still failing after 3 fix rounds" with the failing check names.

### Step 11. Completion

Write this report in the user's language (see "Language").

Gate: before you write the report, make sure that Step 9 ran. You must have the Stats block of the stats agent or a "stats failed: <reason>" line. If you have neither, run Step 9 now, then write the report. Never write "stats skipped" or a stats line of your own.

With the work rules, this report is the only place for the decisions, deviations, stats and backlog list. Give all of them here.

- **Report autonomous decisions and deviations to the user.** The run had no human to answer questions, so subagents decided judgment calls themselves and logged them. Collect every such entry from the progress file — `grep -E '^(\[[^]]*\] )?\[(decision|deviation)\]' <progress-file>` — and present them in a dedicated section titled **"Decisions made autonomously / Deviations from the plan"**, one bullet per entry with its stated reason, so the user learns every question the run answered on its own and why. If there are none, state "no autonomous decisions or deviations were logged."
- **Report open findings** in a section titled **"Open findings"**: collect the `[open]` lines with `grep -E '^(\[[^]]*\] )?\[open\]' <progress-file>`, one bullet per line. If there are none, state "no open findings." These lines go only to the final report, never to the PR body.
- **Report the backlog items** this run added in `<store>/backlog/` (one line each, absolute path and title), or "no backlog items added".
- Show the Stats report from Step 9 here, or "stats failed: <reason>". Paste the full Stats markdown block verbatim, as the stats agent returned it (all its headings, lines and tables); a one-line summary is not enough. Do this also when the push or the PR failed. With the work rules, this is the only place for the stats (they are not in the PR).
- Report `worktree_path` (when Step 2 created one), the branch `<name>`, the PR URL and the CI result.
- Report the progress file path (`<store>/runs/progress-<plan-name>.txt`).
- Report the final line "All N tasks completed, reviews done, PR <url>, CI <green | none | failing | unknown>". Append ", plan moved to <store>/plans/completed/" ONLY when move-plan.sh actually moved the file (it printed `moved plan to ...`); omit the suffix when the move was a no-op (already under `completed/` or missing) or exited non-zero

## Key rules

- Each subagent gets a fresh context — no accumulated state from previous tasks
- Parent session only tracks: task number, success/failure, retry count
- Plan file is the single source of truth for progress — always re-read it
- No signals — just checkboxes in the plan for task progress
- Maintain progress file (`<store>/runs/progress-<plan-name>.txt`) — see `prompts/progress-file.md` for format and when to write
- Do not modify the plan file yourself during the task and review phases — only subagents modify it. The sole exception is the move in step 8 (after all reviews finish), which the orchestrator performs via `move-plan.sh`
- Do not implement or fix code yourself — only subagents implement and fix
- If a subagent fails or leaves broken code, re-run the loop — do NOT investigate or fix it yourself
- A finding that blocks the task or stops a full implementation: fix it. A finding about unrelated code (not part of the task): do not fix it; record it in `<store>/backlog/` (one file per item, front matter `worth`/`where`/`added`; never in the repository, no commit) and list it in the final report
- NEVER summarize or filter agent findings — pass the full output to the fixer agent verbatim
- All `{{subagent_param}}` values must be `{{worker}}`
{{if:claude}}
- {{agent_calls}} pass neither `mode` nor `model` — subagents run in the session's permission mode on {{harness_name}}'s default model
{{end}}
{{if:kiro}}
- {{agent_calls}} pass neither `mode` nor `model` — subagents run in the session's permission mode on the static model of the `{{worker}}` agent file
{{end}}
{{if:opencode}}
- {{agent_calls}} pass neither `mode` nor `model` — subagents run in the session's permission mode on the session model, or on the model that the devkit plugin router sets
{{end}}
- After reading a prompt file, substitute all placeholders before passing to subagent (see Placeholder Substitution)
- Ask about `ci:` and `dev site:` only when a step needs them and `<store>/project.md` does not have them with a value (see "Project settings")
- Never write devkit files (plan, progress, backlog, notes, settings) into the repository or the worktree, and never commit them. The branch has only code commits. Commit messages follow the project's style and have no devkit notes
{{if:claude}}
- Subagents run with NO human available — they must NEVER ask the user a question (no {{ask}}, no pausing for input). They decide judgment calls the plan does not settle from the project's lint rules, CLAUDE.md, and code conventions, and log each as a `[decision]`/`[deviation]` line for the completion report
{{end}}
{{if:kiro}}
- Subagents run with NO human available — they must NEVER ask the user a question (no question to the user, no pausing for input). They decide judgment calls the plan does not settle from the project's lint rules, AGENTS.md, CLAUDE.md, steering files and code conventions, and log each as a `[decision]`/`[deviation]` line for the completion report
{{end}}
{{if:opencode}}
- Subagents run with NO human available — they must NEVER ask the user a question (no {{ask}}, no pausing for input). They decide judgment calls the plan does not settle from the project's lint rules, AGENTS.md (CLAUDE.md only when the project has no AGENTS.md) and code conventions, and log each as a `[decision]`/`[deviation]` line for the completion report
{{end}}
- The main working directory is never touched — no branch is created or checked out there and no changes land there; all git operations run inside the worktree
- Never merge the PR and never push to the default branch, unless the project permissions allow it

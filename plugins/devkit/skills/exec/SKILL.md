---
name: exec
description: "Execute plan tasks sequentially using subagents. Use when user says 'exec', 'execute plan', 'run plan', or wants to implement a plan file task by task with isolated subagents."
allowed-tools: Read, Write, Edit, Glob, Grep, Bash(bash:*), Agent, AskUserQuestion, TaskCreate, TaskUpdate, EnterWorktree
---
<!-- Source: umputun/cc-thingz plugins/planning/skills/exec @ 4dda38e, MIT. Changed: review phases 1, 2 and 4 replaced by one fresh review + fixer; no bypassPermissions; always a worktree (no question); finalize removed; Mercurial removed; override chain, custom rules and user_config removed (fixed defaults); unrelated findings go to docs/backlog/; added push, PR and CI watch. -->

# exec

Execute plan file tasks sequentially, each in an isolated subagent.

## Arguments

- `$ARGUMENTS` — path to plan file (optional; if omitted, ask user to pick from `docs/plans/`)

## Settings

These values are fixed:

- task retries: 1
- external review iterations: 10
- plans directory: `docs/plans/`
- subagent model: Claude Code default. Do not pass `model` on Agent calls.
- external reviewer: codex CLI through `run-external-review.sh` (reasoning effort `high`)

Subagents run in the permission mode of this session. Do not pass `mode` on Agent calls.

## Prompt files

Read prompt files from `${CLAUDE_PLUGIN_ROOT}/skills/exec/references/prompts/` (`task.md`, `fixer.md`, `codex-review.md`, `stats.md`, `progress-file.md`).

### Placeholder Substitution

After reading a prompt file, replace ALL placeholders with actual values before passing to a subagent. Subagents run in fresh contexts without plugin env vars.

Always substitute: `PLAN_FILE_PATH`, `PROGRESS_FILE_PATH`, `DEFAULT_BRANCH`, `DEV_SITE` (see "Project settings"; `none known` when no task needs it), `${CLAUDE_PLUGIN_ROOT}` (resolve to actual absolute path), and phase-specific values (`FINDINGS_LIST`, `DIFF_COMMAND`).

## Project settings (lazy questions)

exec keeps two project settings in a `## devkit` section: `ci:` and `dev site:`. Read the section in
`AGENTS.md`, else in `CLAUDE.local.md` (at the worktree root and at the main worktree root, as in
Step 1). Example:

```markdown
## devkit
- ci: github
- dev site: https://dev.example.com
```

Rules:
- Ask about a setting only when a step needs it and the section does not have it. Ask once per
  project. Do not ask at the start of the run.
- Write the answer to the `## devkit` section in `AGENTS.md` of the worktree. Make the section if it
  is not there. Commit the change with the current task or with a separate commit before the push:
  `bash ${CLAUDE_PLUGIN_ROOT}/skills/exec/scripts/stage-and-commit.sh "docs: devkit project setting" AGENTS.md`.
- Local-only mode (the "Permissions" section is in `CLAUDE.local.md`, not in `AGENTS.md`): do not
  change `AGENTS.md`. The main checkout is blocked after `EnterWorktree`, so exec cannot write
  `CLAUDE.local.md` there. Give the line to the user in the final report and tell them to add it to
  the `## devkit` section of `CLAUDE.local.md`.
- Task subagents never ask. The orchestrator gets the value and gives it to them in the prompt.

**`ci:`** (values `github`, `hetzner`, `none`). Get it in Step 10 item 0.

**`dev site:`** (a URL). Get it before the first task whose checkboxes need a live check (a check
on a running or deployed site, for example "check the page on the dev site"):
1. Use the `dev site:` line, if the section has it.
2. Else use a URL that is clearly NOT production: a preview URL deployed in this session, or a
   route or domain of a named dev/staging/preview environment (for example `[env.dev]` in
   `wrangler.toml`, a host that starts with `dev.`, `staging.` or `preview.`). Never use a route of
   the default (production) environment. Show the URL to the user in one line, then write it as
   `dev site: <url>`. If you are not sure that it is not production, go to item 3.
3. Else ask the user once with AskUserQuestion: "Which URL is the dev site for live checks?" Write
   the answer as `dev site: <url>`. If the user has no dev site, write `dev site: none`.

Substitute the value for `DEV_SITE` in each task prompt. With `none`, the task subagent marks the
live check as skipped and logs a `[deviation]` line.

## Language

- The final report (Step 11) and the PR text (title and body) are in the user's language: the
  language the user uses in this conversation.
- Plans, subagent prompts, progress files, commit messages and `docs/backlog/` items stay in English
  (ASD-STE100: short sentences, active verbs).

## Process

### Step 1. Resolve plan file

If `$ARGUMENTS` contains a file path, use it. Otherwise, list `.md` files in `docs/plans/`, excluding `completed/`. If exactly one plan found, use it automatically. If multiple found, ask the user to pick one using AskUserQuestion.

Read the plan file. Count total Task sections (`### Task N:` or `### Iteration N:`) to know the scope.

Check the Codex permission now, while the user is present. Read the "Permissions" section of `AGENTS.md` and `CLAUDE.local.md` at the repository root AND at the main worktree root (the parent folder of `git rev-parse --path-format=absolute --git-common-dir`); in a linked worktree the ignored `CLAUDE.local.md` is only in the main one. The strictest answer wins (deny > ask > allow). Find the line about diffs to Codex (OpenAI):
- `deny`: Step 7 does not run. Report "External review: skipped — project permissions deny Codex".
- `ask`: ask the user once now with AskUserQuestion: "May this run send its diffs to Codex (OpenAI) for review?". A "no" works like `deny`.
- `allow`, no line or no section: Step 7 runs.

Determine the default branch: `bash ${CLAUDE_PLUGIN_ROOT}/skills/exec/scripts/detect-branch.sh` (it prints `develop` when `origin/develop` exists, else the remote default). All diffs use `origin/DEFAULT_BRANCH`, so run `git fetch origin DEFAULT_BRANCH` first.

### Step 2. Worktree

Always run the plan in a git worktree. Do not ask the user. Never change the main checkout.

First check where the session is:
- `git rev-parse --git-dir` and `git rev-parse --git-common-dir` — when they differ, the session is in a linked worktree.
- `git branch --show-current` — compare with the default branch from Step 1.

**Case A — the session is in a linked worktree on a feature branch** (not the default branch, not detached). Stay here. Use the current branch as `<name>`. If the plan file is not inside this worktree, or `git status --porcelain -- <plan-file>` shows it, do item 7 below with this worktree as `worktree_path`. Go to Step 3.

**Case B — all other cases.** Create a new worktree. The main working directory MUST NOT be touched at all: no branch is created or checked out there, and no file changes land there.

1. Record the main tree's path and current branch so you can verify it stayed untouched: `main_tree=$(git rev-parse --show-toplevel)` and `main_branch=$(git branch --show-current)`.
2. Derive the feature branch name with NO git side effects: `name=$(bash ${CLAUDE_PLUGIN_ROOT}/skills/exec/scripts/create-branch.sh --print-name <plan-file-path>)`.
3. Create the worktree from the fresh remote base:
   `git fetch origin DEFAULT_BRANCH`, then
   `git -C "$main_tree" worktree add "$main_tree/.claude/worktrees/<name>" -b <name> origin/DEFAULT_BRANCH`.
4. If a branch `<name>` already exists, add a short suffix (`-2`, `-3`) to `<name>` and repeat item 3.
5. **Isolation guard** — run it BEFORE `EnterWorktree`. After `EnterWorktree`, Claude Code blocks every command that sends git into the main checkout (`git -C`, `GIT_DIR`, `cd` then git; see https://code.claude.com/docs/en/worktrees#how-claude-code-enforces-isolation), so the guard cannot run later. Check that `git -C "$main_tree" branch --show-current` still equals `main_branch`. If it changed, STOP and report the isolation breach. Then call the `EnterWorktree` tool with `path` set to the new worktree, and capture its absolute path as `worktree_path`. From now on, Claude Code itself blocks edits and git commands in the main checkout.
6. Every later step (task execution, reviews, stats, the plan move, push and PR) runs inside the worktree; use `<name>` wherever a branch name is needed. At completion, report `worktree_path` and `<name>`.
7. **Plan into the worktree.** The plan skill does not commit the plan (its "Plan commit rule"), and `origin/DEFAULT_BRANCH` does not have it. Let `rel` be the plan path relative to the main tree root (for example `docs/plans/20261207-feature.md`). Always copy it from the main tree (overwrite the worktree copy, so the newest plan edits arrive), then commit it inside the worktree:
   `mkdir -p "$worktree_path/$(dirname "$rel")" && cp "$main_tree/$rel" "$worktree_path/$rel"`, then in the worktree
   `bash ${CLAUDE_PLUGIN_ROOT}/skills/exec/scripts/stage-and-commit.sh "docs: add plan $(basename "$rel")" "$rel"`.
   Skip the commit only when `git status --porcelain -- "$rel"` prints nothing (the copy is the same as the committed file). The `cp` reads the main tree but does not run git there, so the isolation checks allow it. In Case A, the copy source is the plan path the user gave; when that path is already `$worktree_path/$rel`, do not copy. From now on, `PLAN_FILE_PATH` is the absolute path `$worktree_path/$rel`. Use it in every later step and every subagent prompt. Do not change or delete the original file in the main tree; report at completion that it is still there.

### Step 3. Create task list

ALWAYS create tasks using TaskCreate before starting any work. Create one task per plan Task section plus review phases:

For each `### Task N:` section in the plan:
- `TaskCreate(subject="Task N: <title>", description="<checkbox items>", activeForm="Executing task N...")`

Then add these tasks:
- `TaskCreate(subject="Review", description="one fresh review agent + fixer", activeForm="Running review...")`
- `TaskCreate(subject="External review", description="adversarial external review loop", activeForm="Running external review...")`
- `TaskCreate(subject="Move plan", description="move plan to completed/", activeForm="Moving plan...")`
- `TaskCreate(subject="Stats summary", description="aggregate token/duration/git stats from session log", activeForm="Summarizing stats...")`
- `TaskCreate(subject="PR and CI", description="push branch, open PR, watch CI", activeForm="Watching CI...")`

Update tasks as you go: `TaskUpdate(taskId, status="in_progress")` when starting, `TaskUpdate(taskId, status="completed")` when done.

### Step 4. Initialize progress file

Initialize the progress file: `bash ${CLAUDE_PLUGIN_ROOT}/skills/exec/scripts/init-progress.sh /tmp/progress-<plan-name>.txt PLAN_FILE_PATH <branch-name>` (derive `<plan-name>` from the plan file stem, e.g., `fix-issues.md` → `progress-fix-issues`). The script creates the file with a header. Report the full progress file path to the user.

IMPORTANT: Always use `${CLAUDE_PLUGIN_ROOT}/skills/exec/scripts/append-progress.sh` to write to the progress file after initialization. Never write directly.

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
5. **Spawn a subagent** using Agent tool with:
   - `subagent_type: "general-purpose"`
   - `description: "Execute task N"`
   - The task prompt from `prompts/task.md`, with all placeholders substituted as described in the Placeholder Substitution section above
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

1. **Spawn one review agent** — one Agent tool call with `subagent_type: "general-purpose"`, `description: "Review"`, and this prompt (substitute `DEFAULT_BRANCH` and `PLAN_FILE_PATH`):

   ```
   Review the diff `git diff origin/DEFAULT_BRANCH...HEAD` against the plan PLAN_FILE_PATH. Report real bugs, missing tests and broken requirements, each as `SEVERITY: file:line - description` with CRITICAL/MAJOR/MINOR, or NO ISSUES FOUND.
   Do not change files. Do not ask the user anything.
   ```

2. **Collect findings** — report to user with a compact list of findings (one line per finding). Log findings to progress file:
   `bash ${CLAUDE_PLUGIN_ROOT}/skills/exec/scripts/append-progress.sh <progress-file> "review: findings"`
   Then write the findings with the Write tool to `/tmp/review-findings-<plan-name>.txt` (overwrite it) and append that file: `bash ${CLAUDE_PLUGIN_ROOT}/skills/exec/scripts/append-progress.sh <progress-file> < /tmp/review-findings-<plan-name>.txt`. Never put review text in an `echo` or another shell string: the shell runs backticks and `$(...)` in it. With no message argument, `append-progress.sh` copies its stdin to the progress file.

3. **If the output has `NO ISSUES FOUND` and no `CRITICAL`, `MAJOR` or `MINOR` tag** → report "Review: clean" and proceed to step 7.

4. **Spawn a fixer agent** — read `prompts/fixer.md`. Launch with `subagent_type: "general-purpose"`, `description: "Fixer - review"`. Pass the FULL unedited review output as FINDINGS_LIST — the fixer decides what's real, not you.

5. **After fixer returns** → show the "FIXES:" section to the user. Check for uncommitted changes with `git status --porcelain`. If output is non-empty, show every reported path and warn that these uncommitted changes are absent from the committed branch diff used by the next review. This is report-only: do not retry, abort, or commit leftovers because of this check. Proceed to step 7.

### Step 7. External review

Report to user: "--- External review ---"

If Step 1 found `deny` for Codex, or the user said no to the Codex question there, skip this step: report "External review: skipped — no permission for Codex" and proceed to step 8.

Adversarial loop: the external reviewer reviews the code, fixer evaluates and fixes, the reviewer re-reviews. The loop exits early once an iteration produces no `CRITICAL` or `MAJOR` findings — minor-only iterations still get fixed by the fixer, but no further round-trip happens.

All invocations go through `run-external-review.sh`, which takes the prompt as its only argument and runs codex through `run-codex.sh`.

If the script exits 127 AND the `.err` file from item 2 carries the `run-external-review:` marker, codex is not available: report `External review: skipped — <that marker line>`, quoting the reason verbatim, and proceed to step 8. A 127 without that marker came from the reviewer itself — typically a wrapper script whose own inner tool is missing — and is a reviewer failure, not a skip.

Any other non-zero exit is a reviewer failure too, not a clean review: report `External review: reviewer failed (exit <code>) — <last line of the .err file>` and proceed to step 8. So is an exit 0 with empty stdout: report `External review: reviewer failed (no output)`, adding the last line of the `.err` file when it has one. Never treat empty output as "no findings" — the severity scan in item 4 would find nothing and the phase would report success without a review having run. Findings and the clean marker are judged on stdout only: codex echoes the whole prompt on stderr, severity definitions included, so a scan over stderr would read every clean review as blocking findings. A reviewer whose only output is on stderr, with no findings and no `NO ISSUES FOUND` marker on stdout, is a reviewer failure as well.

Loop up to 10 times:

1. **Resolve the review prompt** — read `prompts/codex-review.md`. Replace `DIFF_COMMAND` with `git diff origin/DEFAULT_BRANCH...HEAD` on every iteration. Fixers commit their changes, so later reviews must include the committed branch diff. Also replace `PLAN_FILE_PATH` (so the reviewer can read the plan for intent) and `PROGRESS_FILE_PATH` (so the reviewer can read prior review iterations and fixer responses and avoid re-reporting fixed issues).

2. **Run the external reviewer** — first write the resolved prompt to `/tmp/external-review-<plan-name>.txt` with the Write tool (same `<plan-name>` as the progress file, overwrite it each iteration), then run `bash ${CLAUDE_PLUGIN_ROOT}/skills/exec/scripts/run-external-review.sh "$(cat /tmp/external-review-<plan-name>.txt)" 2>/tmp/external-review-<plan-name>.err` with `run_in_background: true`, so the task output holds the reviewer's stdout alone. Do NOT paste the prompt text inline: it contains backticks and may contain `$` (the bundled prompt asks for findings formatted as `` `SEVERITY: file:line - description` ``), and the shell would run those as command substitutions before the reviewer saw the prompt. Write the file with the Write tool for that same reason — `echo "…" >` or a heredoc with an unquoted delimiter expands the backticks and `$` at write time, so the file the reviewer reads already has the format instruction blanked out. You will be notified when done — do NOT poll or sleep.

3. **Check the output** — the `NO ISSUES FOUND` marker counts as clean only when item 4's severity scan also comes back empty, so run that scan first. Marker present and no `CRITICAL` or `MAJOR` found → phase is done, proceed to step 8. That marker is the only clean result — the contract makes it mandatory — so never infer "clean" from output that lacks it. But the marker alone does not make a review clean either: a reviewer that echoes the phrase while still reporting a blocking finding is treated like any other finding output, and the findings win. Non-empty output without the marker must carry at least one `CRITICAL`, `MAJOR` or `MINOR` tag somewhere in stdout — a tag is what makes the output a review rather than a message. Output with neither the marker nor any tag is a reviewer failure: report `External review: reviewer failed (no findings and no clean marker)`, quoting the reviewer's first output line, and proceed to step 8. This is a whole-output check, not a per-line one — do not require every line to be tagged, or wrapped descriptions and blank separators would fail a real review. Output that clears this gate falls through to item 4 for severity classification.

4. **Classify severity** — scan the reviewer's stdout for `CRITICAL` or `MAJOR` markers (case-insensitive whole-word match). Set `has_blocking = true` if either is present, otherwise `has_blocking = false`. Findings without an explicit severity tag are treated as MINOR — `has_blocking` stays false in that case. That default applies to untagged lines sitting alongside at least one tagged line; item 3 has already rejected output carrying no tag at all, so it can never make an untagged non-review read as minor findings.

5. **Report findings to user** — show a compact list (one line per finding).

6. **Spawn a fixer agent** — with `subagent_type: "general-purpose"` and `description: "Fixer - external review"` so the stats phase can group this run. Read `prompts/fixer.md`, pass the reviewer's stdout as FINDINGS_LIST. Fixer verifies, fixes, commits, reports FIXES.

7. **Report fixer results to user** - show FIXES section. Log to progress file the same way as in Step 6 item 2 (Write tool to a temp file, then `append-progress.sh <progress-file> < <temp file>`). Check for uncommitted changes with `git status --porcelain`. If output is non-empty, show every reported path and warn that these uncommitted changes are absent from the committed branch diff used by the next review. This is report-only: do not retry, abort, or commit leftovers because of this check.

8. **Decide whether to loop**:
   - If `has_blocking` is false → report "External review: only minor findings — fixes applied, stopping loop" and proceed to step 8.
   - Otherwise → loop back to step 1.

If 10 iterations are reached with critical/major issues still found, report "External review: max iterations reached, moving on" and continue.

### Step 8. Move plan

Log completion to progress file: `bash ${CLAUDE_PLUGIN_ROOT}/skills/exec/scripts/append-progress.sh <progress-file> "completed"`

Move the finished plan into its `completed/` subdirectory and commit it (best-effort): `bash ${CLAUDE_PLUGIN_ROOT}/skills/exec/scripts/move-plan.sh PLAN_FILE_PATH`. The script is a no-op when the plan is already under `completed/` or missing, derives the target as a `completed/` sibling of the plan's directory (so it respects worktrees), and commits the move. If the script exits non-zero, report the failure but do not block completion.

This step comes before the push, so the move is part of the PR.

When the script prints `moved plan to <dest>`, set `PLAN_FILE_PATH` to `<dest>` (the file under `completed/`). Use this new value in every later step, also in the CI fix prompt of Step 10.

### Step 9. Stats summary

Spawn one Agent tool call with `subagent_type: "general-purpose"`, `description: "Stats"`, and the prompt from `prompts/stats.md`. Replace `DEFAULT_BRANCH` and `PROGRESS_FILE_PATH` in the resolved content.

The stats agent reads this session's main log + subagent logs from `~/.claude/projects/<cwd-encoded>/`, aggregates per-phase token/duration/tool-use counts, runs `git diff --shortstat origin/DEFAULT_BRANCH...HEAD` for branch churn, and returns a compact markdown report.

Show the stats agent's full markdown output to the user verbatim. Do NOT summarize it further — the agent already produces a tight summary.

The stats are a report, never a gate. This step is best-effort — if the stats agent fails or the session log path can't be resolved, report the failure but do not block completion.

### Step 10. Push, PR and CI

Report to user: "--- Push, PR and CI ---"

The project permissions (the "Permissions" section of the project's `AGENTS.md` or `CLAUDE.local.md`) can allow more than this step does. Follow them. Without them, use these rules:
- Never merge the PR.
- Never push to the default branch. Push only `<name>`.

0. **Get the CI setting** (see "Project settings"):
   - If the `## devkit` section has a `ci:` line, use it.
   - Else run `gh repo view --json visibility -q .visibility`. If it prints `PUBLIC`, CI runs on GitHub Actions: write `ci: github`.
   - Else ask the user once with AskUserQuestion: "Where does CI run for this project: GitHub Actions, Hetzner on-demand, or none?" (options `GitHub Actions`, `Hetzner on-demand`, `None`). Write the answer as `ci: github`, `ci: hetzner` or `ci: none`.
   - Commit the new line before the push (see "Project settings").

1. **Collect the report parts**:
   - Decisions: `grep -E '^(\[[^]]*\] )?\[(decision|deviation)\]' <progress-file>`
   - Backlog items added by this branch: `git diff --name-only --diff-filter=A origin/DEFAULT_BRANCH...HEAD -- docs/backlog/`
   - The Stats report from Step 9 (or "stats failed: <reason>").

2. **Push**: `git push -u origin <name>`. If the push fails, report the error and skip the rest of this step.

3. **Open the PR**:
   - If a PR for `<name>` exists (`gh pr view <name> --json number,url`), use it. Do not open a second one.
   - Else write the PR body to `/tmp/pr-body-<plan-name>.md` with the Write tool, then run `gh pr create --base DEFAULT_BRANCH --head <name> --title "<plan title>" --body-file /tmp/pr-body-<plan-name>.md`. Remove backticks, `$` and double quotes from the title first: the shell runs or breaks them.
   - Write the title and the body in the user's language (see "Language").
   - The body has these sections:
     - **Summary** — the plan's goal in 2-5 lines (from its Overview).
     - **Decisions made autonomously / Deviations from the plan** — one bullet per grep line, with its reason. If there are none, write "None logged."
     - **Stats** — the Stats report.
     - **Backlog items added** — one bullet per file, with its title line. If there are none, write "None."
   - Record the PR number and URL.

4. **Watch CI** — first check the `ci:` value from item 0:
   - `ci: none` → do not watch. Report "CI: none (project setting)" and go to Step 11.
   - `ci: hetzner` → do not start a server. The user starts Hetzner runs only on their own demand, and a run costs money. Ask the user with AskUserQuestion: "CI for this project runs on Hetzner on-demand. Start a paid run for PR <url> now?" Without a clear yes, report "CI: not run (Hetzner run needs your yes)" and go to Step 11. With a yes, start the run in the way that the project documents (AGENTS.md, CLAUDE.md or `.github/workflows/`), reuse a running lease when there is one, and report its result. If the project documents no way, report "CI: Hetzner run not documented" and go to Step 11.
   - `ci: github` → continue below.

   Run `gh pr checks <pr> --watch --fail-fast` with `run_in_background: true`. You will be notified when done — do NOT poll. Then read the result:
   - **All checks pass** → CI is green.
   - **No checks reported** → look for workflows: `ls .github/workflows/` and `gh workflow list`. No checks and no workflows = no CI. This is not a failure. Report "CI: none in this repository". No checks but `.github/workflows/` exists → the workflows have not started yet. Wait 30 s (a background `sleep 30`, then its notice) and watch again. Do this up to 5 times. Then report "CI: did not start".
   - **An auth or lookup error** (gh is not logged in, the PR or repository is not found) is not "no CI". Report the error as "CI: unknown — <error line>".
   - **Only a review-bot row shows** (`gh pr checks <pr> --json name,workflow,bucket` gives one row from a code-review app, with no `workflow`) and the repository has workflows → a review bot is not CI; the workflows have not started yet. Wait 30 s (a background `sleep 30`, then its notice) and watch again. Do this up to 5 times. Then report "CI: did not start".
   - **A check fails** → go to item 5.

5. **Fix CI** (max 3 rounds):
   - Spawn a fresh Agent with `subagent_type: "general-purpose"`, `description: "CI fix"`. Its prompt names the PR, the failing check names, and tells it to read the failure logs (`gh run view <run-id> --log-failed`), the plan PLAN_FILE_PATH (the value after Step 8) and the progress file PROGRESS_FILE_PATH. Tell it: no human is available, never ask the user; find out if this change caused the failure; if yes, fix it, run the plan's validation commands, commit with `bash ${CLAUDE_PLUGIN_ROOT}/skills/exec/scripts/stage-and-commit.sh "fix: CI failure" <files>`, and log `[decision]`/`[deviation]` lines like the fixer; if the failure does not come from this change, change nothing and reply `NOT CAUSED BY THIS CHANGE: <reason>`; never push.
   - If the agent replies `NOT CAUSED BY THIS CHANGE`, stop the CI loop and report its reason.
   - Else run `git push` and go back to item 4.
   - After 3 rounds with CI still red, stop and report "CI: still failing after 3 fix rounds" with the failing check names.

### Step 11. Completion

Write this report in the user's language (see "Language").

Write this report in the user's language (see "Language").

- **Report autonomous decisions and deviations to the user.** The run had no human to answer questions, so subagents decided judgment calls themselves and logged them. Collect every such entry from the progress file — `grep -E '^(\[[^]]*\] )?\[(decision|deviation)\]' <progress-file>` — and present them in a dedicated section titled **"Decisions made autonomously / Deviations from the plan"**, one bullet per entry with its stated reason, so the user learns every question the run answered on its own and why. If there are none, state "no autonomous decisions or deviations were logged."
- **Report the backlog items** this branch added in `docs/backlog/` (one line each), or "no backlog items added".
- Report `worktree_path` (when Step 2 created one), the branch `<name>`, the PR URL and the CI result.
- In local-only mode, report each `## devkit` line that the user must add to `CLAUDE.local.md` (see "Project settings").
- Report the final line "All N tasks completed, reviews done, PR <url>, CI <green | none | failing | unknown>". Append ", plan moved to completed/" ONLY when move-plan.sh actually moved the file (it printed `moved plan to ...`); omit the suffix when the move was a no-op (already under `completed/` or missing) or exited non-zero

## Key rules

- Each subagent gets a fresh context — no accumulated state from previous tasks
- Parent session only tracks: task number, success/failure, retry count
- Plan file is the single source of truth for progress — always re-read it
- No signals — just checkboxes in the plan for task progress
- Maintain progress file (`/tmp/progress-<plan-name>.txt`) — see `prompts/progress-file.md` for format and when to write
- Do not modify the plan file yourself during the task and review phases — only subagents modify it. The sole exception is the move in step 8 (after all reviews finish), which the orchestrator performs via `move-plan.sh`
- Do not implement or fix code yourself — only subagents implement and fix
- If a subagent fails or leaves broken code, re-run the loop — do NOT investigate or fix it yourself
- A finding that blocks the task or stops a full implementation: fix it. A finding about unrelated code (not part of the task): do not fix it; record it in `docs/backlog/` (one file per item, front matter `worth`/`where`/`added`) and list it in the final report
- NEVER summarize or filter agent findings — pass the full output to the fixer agent verbatim
- All `subagent_type` values must be `general-purpose`
- Agent calls pass neither `mode` nor `model` — subagents run in the session's permission mode on Claude Code's default model
- After reading a prompt file, substitute all placeholders before passing to subagent (see Placeholder Substitution)
- Ask about `ci:` and `dev site:` only when a step needs them and the `## devkit` section does not have them (see "Project settings")
- Subagents run with NO human available — they must NEVER ask the user a question (no AskUserQuestion, no pausing for input). They decide judgment calls the plan does not settle from the project's lint rules, CLAUDE.md, and code conventions, and log each as a `[decision]`/`[deviation]` line for the completion report
- The main working directory is never touched — no branch is created or checked out there and no changes land there; all git operations run inside the worktree
- Never merge the PR and never push to the default branch, unless the project permissions allow it

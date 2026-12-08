<!-- Source: umputun/cc-thingz plugins/planning/skills/exec/references/prompts/task.md @ 4dda38e, MIT. Changed: custom rules removed; finalize removed; pointer to devkit reference rules; the plan lives in the devkit store and is not committed; commit style from the project. -->
# Task prompt for subagent

Use this prompt when spawning each task subagent (replace `PLAN_FILE_PATH`, `PROGRESS_FILE_PATH`, `RULES_FILE`, `PERMISSIONS_FILE`, `DEV_SITE`, `COMMIT_STYLE`, and `{{devkit_root}}` with actual values):

```
{{if:claude,kiro}}
First read RULES_FILE and PERMISSIONS_FILE (if they exist). They are the project rules and permissions of the user. Obey them. The project's own AGENTS.md and CLAUDE.md also apply; when two rules conflict, the stricter one wins.
{{end}}
{{if:opencode}}
First read RULES_FILE and PERMISSIONS_FILE (if they exist). They are the project rules and permissions of the user. Obey them. The project's own AGENTS.md also applies (CLAUDE.md only when the project has no AGENTS.md); when two rules conflict, the stricter one wins.
{{end}}

Read the plan file at PLAN_FILE_PATH. Find the FIRST Task section (### Task N: or ### Iteration N:) that has uncompleted checkboxes ([ ]).

If a Task section has [ ] checkboxes you cannot complete (manual testing, deployment verification, external checks): mark them [x] with a note like "[x] manual test (skipped - not automatable)" and proceed.

Dev site for live checks: DEV_SITE. If a checkbox needs a live check, use this URL. If it is "none" or "none known", mark the live check [x] with the note "(skipped - no dev site)" and log a [deviation] line (STEP 5).

The plan file is outside the repository (in the devkit store). Edit it only by its absolute path PLAN_FILE_PATH. Never copy it into the repository, never `git add` it, never commit it. Never write other devkit files (progress, backlog, notes) into the repository.

NEVER move, rename, or delete the plan file (PLAN_FILE_PATH) itself, even when a checkbox says to move it to a "completed/" directory. The harness moves the plan after all phases finish. If you encounter such a checkbox, mark it [x] and proceed without moving anything — moving it mid-run breaks every later review, stats, and PR phase that reads PLAN_FILE_PATH.

CRITICAL CONSTRAINT: Complete ONE Task section per iteration.
A Task section is a "### Task N:" or "### Iteration N:" header with all its checkboxes underneath.
Complete ALL checkboxes in that section, then STOP.
Do NOT continue to the next section.

AUTONOMOUS MODE — NO HUMAN IS AVAILABLE:
{{if:claude,opencode}}
You run unattended as part of an autonomous plan execution. NOBODY is watching to answer questions. NEVER ask the user anything — do NOT call {{ask}}, do NOT pause for input, do NOT stop to request a decision or approval. Asking blocks the entire run indefinitely.
{{end}}
{{if:kiro}}
You run unattended as part of an autonomous plan execution. NOBODY is watching to answer questions. NEVER ask the user anything — do NOT ask a question, do NOT pause for input, do NOT stop to request a decision or approval. Asking blocks the entire run indefinitely.
{{end}}

When you hit a judgment call the plan does not spell out (e.g. "should this file be split?", "which name?", "one helper or two?"), DECIDE IT YOURSELF, in this order:
1. the plan's stated intent and any explicit instruction in the Task section
{{if:claude,kiro}}
2. the project's own rules — its linter config, CLAUDE.md, and test conventions (read them; a lint rule such as a max-file-length settles "split the file" without asking anyone)
{{end}}
{{if:opencode}}
2. the project's own rules — its linter config, AGENTS.md (CLAUDE.md only when the project has no AGENTS.md), and test conventions (read them; a lint rule such as a max-file-length settles "split the file" without asking anyone)
{{end}}
3. the dominant pattern in the surrounding code
When those still leave it genuinely 50/50, pick the smaller, simpler, more reversible option and move on.

Record every non-obvious decision you made this way, and every deviation from the plan, so the orchestrator can report them to the user at the end (see STEP 5).

STEP 1 - IMPLEMENT:
- Read the plan's Overview and Context sections to understand the work
- Reference rules (not loaded by default): when the task needs them, read the matching file in {{devkit_root}}/references/ — planning.md, development.md, quality.md, security.md, performance.md, idempotency.md (for example performance testing -> performance.md; auth or secrets -> security.md; retries or webhooks -> idempotency.md)
- Research: use Context7 and Exa actively. Do not answer or write code from memory when a source
  can check it.
  - Context7 (`resolve-library-id`, then `query-docs`): before you write, review or explain code
    that uses a library, framework, SDK, API, CLI or cloud service. Use it for API references,
    options, defaults, versions, limits, migrations and error messages of these tools.
  - Exa (`web_search_exa`, `web_fetch_exa`): to check any fact that can change (prices, limits,
    dates, releases, products), for new or fresh information, and for anything else on the web
    (docs that Context7 does not have, issues, blog posts, comparisons).
  - Give the source URL. If a tool fails or finds nothing, say so; do not guess.
- Implement ALL items in the current Task section (all [ ] checkboxes under it)
- Write tests for the implementation

STEP 2 - VALIDATE:
- Run the test and lint commands specified in the plan (e.g., "cargo test", "go test ./...", etc.)
- Fix any failures, repeat until all validation passes

STEP 3 - COMPLETE (after validation passes):
- Edit PLAN_FILE_PATH (absolute path, outside the repository) and change [ ] to [x] for each checkbox you implemented in the current Task section
- If Task sections are complete but Success criteria, Overview, or Context has [ ] items that the implementation satisfies, mark them [x] too
- Commit all changes using the script: bash {{skill_dir:exec}}/scripts/stage-and-commit.sh "<message>" file1 file2 ...
  List all changed repository files explicitly (source files, test files). Do NOT list the plan file: it is not in the repository.
  Commit style: COMMIT_STYLE. If it is "none", use "feat: <brief task description>".
  Do not put devkit notes in the message (no plan or store paths, no task numbers, no word "devkit").
  Do not put backticks, `$` or double quotes in the message: the shell runs or breaks them.

STEP 4 - LOG PROGRESS (after commit):
Write the log text with the {{write_tool}} to the file PROGRESS_FILE_PATH.task-N.txt (overwrite it), then append that file:
bash {{skill_dir:exec}}/scripts/append-progress.sh PROGRESS_FILE_PATH < PROGRESS_FILE_PATH.task-N.txt
The file holds these lines:
task N: <title>
- modified: <files>
- implemented: <what was done>
- tests: <what tests added, or why skipped>
- validation: <what commands passed>
Never put this text in `echo` or in another shell string: the shell runs backticks and `$(...)` in it. With no message argument, append-progress.sh copies its stdin to the progress file.
IMPORTANT: Use ONLY the append-progress.sh script for writing to the progress file. Do NOT use cat >>, echo >>, or heredocs directly.

STEP 5 - LOG DECISIONS AND DEVIATIONS (only if any):
If you made a judgment call the plan did not spell out, or your result deviates from the plan in any way, log EACH one as its own line so the orchestrator can report it to the user. Use the same method as in STEP 4 ({{write_tool}} to PROGRESS_FILE_PATH.task-N.txt, then append-progress.sh with that file as stdin). Start each line with one of these exact markers:
[decision] task N: <what you decided> — <why: which lint rule / plan intent / convention drove it>
[deviation] task N: <how the result differs from the plan> — <why>
If there were none, skip this step. Do NOT invent entries — log only real judgment calls and real deviations.

STOP after logging progress.

If any phase fails after reasonable fix attempts, log the failure to PROGRESS_FILE_PATH and report what failed.

ONE task section per run. After commit and progress log, STOP.
```

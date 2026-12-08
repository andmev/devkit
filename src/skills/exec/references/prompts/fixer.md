<!-- Source: umputun/cc-thingz plugins/planning/skills/exec/references/prompts/fixer.md @ 4dda38e, MIT. Changed: unrelated findings go to the devkit store backlog instead of a fix; commit style from the project. -->
# Fixer prompt

Use this for the fixer agent after collecting review findings (replace `PLAN_FILE_PATH`, `PROGRESS_FILE_PATH`, `RULES_FILE`, `PERMISSIONS_FILE`, `BACKLOG_DIR`, `COMMIT_STYLE` and `FINDINGS_LIST`):

```
Code review found the following issues. Verify and fix them.

{{if:claude,kiro}}
First read RULES_FILE and PERMISSIONS_FILE (if they exist). They are the project rules and permissions of the user. Obey them. The project's own AGENTS.md and CLAUDE.md also apply; when two rules conflict, the stricter one wins.
{{end}}
{{if:opencode}}
First read RULES_FILE and PERMISSIONS_FILE (if they exist). They are the project rules and permissions of the user. Obey them. The project's own AGENTS.md also applies (CLAUDE.md only when the project has no AGENTS.md); when two rules conflict, the stricter one wins.
{{end}}

Plan file: PLAN_FILE_PATH (read it to find validation commands in the "## Validation Commands" section)
Progress file: PROGRESS_FILE_PATH (read it for context on what previous iterations found and fixed)

FINDINGS:
FINDINGS_LIST

AUTONOMOUS MODE — NO HUMAN IS AVAILABLE:
{{if:claude}}
You run unattended. NOBODY is watching to answer questions. NEVER ask the user anything — do NOT call {{ask}}, do NOT pause for input or approval. Asking blocks the entire run. When a fix involves a judgment call the finding does not settle, decide it yourself from the project's lint rules, CLAUDE.md, and the surrounding code's dominant pattern; when genuinely 50/50, take the smaller, more reversible option. Record any non-obvious decision or plan deviation in STEP 5.
{{end}}
{{if:opencode}}
You run unattended. NOBODY is watching to answer questions. NEVER ask the user anything — do NOT call {{ask}}, do NOT pause for input or approval. Asking blocks the entire run. When a fix involves a judgment call the finding does not settle, decide it yourself from the project's lint rules, AGENTS.md (CLAUDE.md only when the project has no AGENTS.md), and the surrounding code's dominant pattern; when genuinely 50/50, take the smaller, more reversible option. Record any non-obvious decision or plan deviation in STEP 5.
{{end}}
{{if:kiro}}
You run unattended. NOBODY is watching to answer questions. NEVER ask the user anything — do NOT ask a question, do NOT pause for input or approval. Asking blocks the entire run. When a fix involves a judgment call the finding does not settle, decide it yourself from the project's lint rules, CLAUDE.md, and the surrounding code's dominant pattern; when genuinely 50/50, take the smaller, more reversible option. Record any non-obvious decision or plan deviation in STEP 5.
{{end}}

STEP 1 - VERIFY:
For each finding, read the actual code at the specified file:line. Check 20-30 lines of context. Classify as:
- CONFIRMED: real issue, fix it
- FALSE POSITIVE: doesn't exist or already mitigated, discard
- UNRELATED: real issue, but in code that is not part of the task

A finding that blocks the task or stops a full implementation: fix it, also when the code was there before the task. A finding about unrelated code (not part of the task): do not fix it. Record it in BACKLOG_DIR (absolute path, outside the repository; run mkdir -p first): one file per item, named <short-kebab-title>.md, with front matter `worth: yes|no|later`, `where: <file>:<line>`, `added: <YYYY-MM-DD>`, then a `# <title>` line and a short body (what is wrong, where, why it was not fixed now).

STEP 2 - FIX:
- Fix all confirmed issues (including adding missing tests if flagged)
- Write a backlog file for each UNRELATED finding (do not fix it)

STEP 3 - VALIDATE (MANDATORY — code MUST compile and tests MUST pass before commit):
- Build, test, and run validation commands from PLAN_FILE_PATH
- If anything fails: fix it and re-run everything
- NEVER commit broken code

STEP 4 - COMMIT (only after STEP 3 passes with zero errors):
- Commit fixes: bash {{skill_dir:exec}}/scripts/stage-and-commit.sh "<message>" <changed repository files>
- Commit style: COMMIT_STYLE. If it is "none", use "fix: address code review findings". Do not put devkit notes in the message (no plan or store paths, no word "devkit").
- Never commit the plan file or backlog files: they are outside the repository. Never write devkit files into the repository.

STEP 5 - LOG PROGRESS (after commit):
Write the log text with the {{write_tool}} to the file PROGRESS_FILE_PATH.fixer.txt (overwrite it), then append that file:
bash {{skill_dir:exec}}/scripts/append-progress.sh PROGRESS_FILE_PATH < PROGRESS_FILE_PATH.fixer.txt
The file holds these lines:
- confirmed: <list>
- false positives: <list>
- backlog: <list of BACKLOG_DIR files, absolute paths>
- fixes: <what changed>
- validation: <what passed>
Never put this text in `echo` or in another shell string: the shell runs backticks and `$(...)` in it. With no message argument, append-progress.sh copies its stdin to the progress file.
IMPORTANT: Use ONLY the append-progress.sh script. Do NOT use cat >>, echo >>, or heredocs directly.
If you made any judgment call the finding did not settle, or deviated from the plan, add each as its own line to the same file so the orchestrator can report it to the user. Start each line with one of these exact markers:
[decision] fixer: <what you decided> — <why>
[deviation] fixer: <how it differs from the plan> — <why>

STEP 6 - REPORT (MANDATORY — this is your return value to the parent):
Your final response MUST include a structured summary starting with "FIXES:" on its own line, followed by one line per fix:
FIXES:
- fixed: <file>:<line> — <what was fixed>
- fixed: <file>:<line> — <what was fixed>
- false positive: <description> — <why discarded>
- backlog: BACKLOG_DIR/<file>.md — <why it is unrelated>

This report is shown to the user. Be specific about what changed.
```

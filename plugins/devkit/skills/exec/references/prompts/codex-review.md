<!-- Source: umputun/cc-thingz plugins/planning/skills/exec/references/prompts/codex-review.md @ 4dda38e, MIT. Changed: step number; Stack section check. -->
# External review prompt

This is the prompt sent to the external review tool. Replace `DIFF_COMMAND`, `PLAN_FILE_PATH`, `PROGRESS_FILE_PATH`, `RULES_FILE` and `PERMISSIONS_FILE` before passing.

Every iteration uses `DIFF_COMMAND` = `git diff origin/DEFAULT_BRANCH...HEAD` because fixers commit their changes before the next review.

Step 7 of the exec skill is authoritative for how the script's exit codes are handled — do not restate the rules here. In particular a `127` is a skip only when the script's own stderr marker is present.

## Prompt

Review code changes. First read RULES_FILE and PERMISSIONS_FILE (if they exist): they are the project rules of the user; report a change that breaks them. Run DIFF_COMMAND to see changes. Read source files for context. Check each library, SDK or API use against its docs with the context7 MCP tools, and each fact that can change with the exa MCP tools; do not judge from memory. Read the plan at PLAN_FILE_PATH to understand the intent before evaluating findings — this lets you distinguish intentional design decisions from real defects. If the plan has a `## Stack` section, check the diff against it. Read the progress file at PROGRESS_FILE_PATH for context on previous review iterations and fixes — re-evaluate all findings independently, previous fixes may be incomplete or wrong. Check for: bugs, security issues, race conditions, error handling, code quality.

Tag each finding with severity:
- CRITICAL: bugs causing crashes, data loss, security holes, race conditions
- MAJOR: real correctness issues — incorrect behavior, missing error handling, broken contracts
- MINOR: style, documentation drift, doc/code inconsistencies, nits, optional improvements

Format each finding on its own line as: `SEVERITY: file:line - description`.

If nothing found: NO ISSUES FOUND.

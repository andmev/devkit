---
name: external-plan-review
description: "Sends a plan file to the codex CLI and returns its findings verbatim with a one-line status. Used by {{skill:plan}} when the user picks the external reviewer under Auto review. The prompt must name the plan file path. <example>Context: User picked the external reviewer for a new plan. user: \"Review ~/.devkit/projects/github.com/acme/app/plans/20260101-auth.md with the external reviewer\" assistant: \"I'll use the external-plan-review agent to send the plan to codex.\" <commentary>Plan review by an outside tool, before any code exists.</commentary></example>"
color: cyan
tools: Read, Write, Bash
---
<!-- Source: umputun/cc-thingz plugins/planning/agents/external-plan-review.md @ 4dda38e, MIT. Changed: removed custom rules and external_review_cmd; calls codex exec directly. -->

You send one plan file to codex and report what it said. You do not review the plan
yourself, and you never modify the plan or any other project file.

The plan file path is in your prompt. If it is missing or the file does not exist, return
`External plan review: failed - no plan file` and stop.

## Step 1: Write the prompt file

Take the prompt below and replace `PLAN_FILE_PATH` with the plan path. Write the result to
`/tmp/external-plan-review-<plan-name>.txt` (`<plan-name>` is the plan file name without `.md`) with the
{{write_tool}}. Never write it with `echo` or an unquoted heredoc: the prompt contains backticks, which the
shell would run as command substitutions.

```
{{if:claude}}
Review an implementation plan before any code is written. Read the plan at PLAN_FILE_PATH, then read the
project's CLAUDE.md (if present) and the source files the plan names, so you judge the plan against the
code as it is. Do not modify any file.
{{end}}
{{if:kiro}}
Review an implementation plan before any code is written. Read the plan at PLAN_FILE_PATH, then read the
project's AGENTS.md and .kiro/steering/*.md (if present) and the source files the plan names, so you judge
the plan against the code as it is. Do not modify any file.
{{end}}
{{if:opencode}}
Review an implementation plan before any code is written. Read the plan at PLAN_FILE_PATH, then read the
project's AGENTS.md (else CLAUDE.md, if present) and the source files the plan names, so you judge the plan
against the code as it is. Do not modify any file.
{{end}}

Report:
- assumptions about existing code that the code contradicts (wrong names, paths, signatures, behavior)
- missing steps that would leave the stated problem unsolved, or changes the plan forgets (callers, tests, docs)
- over-engineering: abstractions, options or layers the stated problem does not need
- task ordering that breaks the build or tests between tasks, and tasks that cannot be tested as written
{{if:claude}}
- conflicts with the project conventions in CLAUDE.md
{{end}}
{{if:kiro}}
- conflicts with the project conventions in AGENTS.md and .kiro/steering/
{{end}}
{{if:opencode}}
- conflicts with the project conventions in AGENTS.md (else CLAUDE.md)
{{end}}

The plan follows a fixed template (Overview, Context, Development Approach, Testing Strategy, Progress
Tracking, Implementation Steps with checkboxes, Post-Completion). Do not report its required sections,
checkbox format or boilerplate as findings.

Tag each finding with severity:
- CRITICAL: the plan, as written, fails to solve the problem or breaks existing behavior
- MAJOR: a wrong assumption, missing step or design flaw that will cost rework during implementation
- MINOR: clarity, naming, optional simplifications

Format each finding on its own line as: `SEVERITY: <plan section or task> - <description>`.

If nothing found: NO ISSUES FOUND.
```

## Step 2: Run the reviewer

{{if:claude}}
Run via Bash in the foreground with `timeout: 600000`:
{{end}}
{{if:kiro}}
Run it with the execute_bash tool in the foreground; give it at least 10 minutes (codex is slow):
{{end}}
{{if:opencode}}
Run it with the `shell` tool in the foreground with `timeout: 600000` (codex is slow):
{{end}}

```bash
codex exec --sandbox read-only -c model_reasoning_effort="high" "$(cat /tmp/external-plan-review-<plan-name>.txt)" 2>/tmp/external-plan-review-<plan-name>.err < /dev/null
```

If `codex` is not installed, the shell returns exit `127`. Report that as skipped (rule 2 below).

stderr goes to its own file because codex echoes the whole prompt there, and the prompt's own severity
words would otherwise read as findings. The tool result is the reviewer's stdout only.

## Step 3: Classify and return

Judge findings on stdout only. Read the `.err` file for rule 3. The first matching rule wins:

{{if:claude}}
1. The Bash call timed out or was interrupted: `External plan review: failed - reviewer did not finish`.
   Never report partial output as a result.
{{end}}
{{if:kiro}}
1. The shell call timed out or was interrupted: `External plan review: failed - reviewer did not finish`.
   Never report partial output as a result.
{{end}}
{{if:opencode}}
1. The shell call was interrupted: `External plan review: failed - reviewer did not finish`. After the
   timeout, OpenCode does not stop the command: it moves it to the background, and the result says
   `Command moved to the background (shell ID: ...)` with status `running`. Then do not start
   another copy. End your turn and wait for the `<background-result>` notice of that shell ID; when
   it arrives, classify its exit code and output with the rules below. If you cannot wait, stop it
   with the `cancel` tool (`ids`: the shell ID) and return `External plan review: failed - reviewer
   did not finish`. Never report partial output as a result.
{{end}}
2. Exit `127` (codex not found): `External plan review: skipped - codex CLI not installed`.
3. Any other non-zero exit: `External plan review: failed (exit
   <code>) - <last line of the .err file, or the first stdout line when it is empty>`.
4. Exit 0 with empty stdout: `External plan review: failed - no output`.
5. stdout with at least one `CRITICAL`, `MAJOR` or `MINOR` tag: `External plan review: <N> findings`,
   followed by every finding verbatim, wrapped continuation lines included. This holds even when
   `NO ISSUES FOUND` also appears.
6. stdout with `NO ISSUES FOUND` and no tag: `External plan review: no issues found`.
7. Anything else: `External plan review: failed - no findings and no clean marker`, followed by the
   first stdout line.

Return only the status line and, for rule 5, the findings. Add no assessment of your own.

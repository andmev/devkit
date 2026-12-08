---
name: plan
description: Create a structured implementation plan in the devkit store (~/.devkit/projects/<key>/plans/, never in the repository) with interactive context gathering. Use when the user asks to plan a feature, fix, refactor or migration, or after a brainstorm. Three modes - quick (no questions, straight to exec), short (up to 3 questions, then approval) and full (default - questions, options, review, approval). Hands off to {{skill:exec}}.
argument-hint: "[quick|short|full] describe the feature or task to plan"
allowed-tools: Read, Write, Edit, Glob, Grep, Bash, Agent, {{ask}}, Task, EnterPlanMode, {{todo}}, {{todo_update}}, TaskList
---
<!-- Source: umputun/cc-thingz plugins/planning/commands/make.md @ 4dda38e, MIT. Changed: now a skill; stack skills read in step 0 and an optional Stack section in the plan; removed custom rules loading and rules management; replaced revdiff/plan-annotate interactive review with a diff loop; plans live in the devkit store, never in the repository and never committed; 3 options in step 1.5; /planning:exec is /devkit:exec; external reviewer is the codex CLI. -->

Research while you explore: Context7 for library, SDK and API docs; Exa for changeable facts and fresh information. Give the source URL.

Reference rules: when the plan needs them, read the matching file in
`{{devkit_root}}/references/` (planning.md for criteria, slices and rollback; security.md,
performance.md and others when the task touches that area). They are not loaded by default.
# Implementation Plan Creation

create an implementation plan in `<store>/plans/yyyymmdd-<task-name>.md` with interactive context gathering.

## Store

devkit keeps its own files (plans, run files, notes, backlog) outside the repository, in the
devkit store. Get the store folder before step 2:

```bash
python3 "{{devkit_root}}/hooks/devkitlib.py" project-dir
```

- Exit 0: stdout is the absolute path of the store. In this skill, `<store>` is that path.
- Other exit: devkit is not active in this project. Tell the user, suggest `{{skill:setup}}`, and stop.
  Do not write the plan into the repository as a fallback.

Rules:
- Always use the absolute path of the plan file (for example
  `/Users/me/.devkit/projects/<key>/plans/20261207-feature.md`).
- Never write a plan or another devkit file into the repository or a worktree.
- Never commit or push the plan. It is not part of the repository.

## Modes

This skill has three modes. The caller selects the mode. The devkit session guide selects it from the
`devkit route: <class>` line: `simple` gives `quick`, `medium` gives `short`, `complex` and `risky`
give `full`. A user can also select it: when the first word of the arguments is `quick`, `short` or
`full`, use that mode and remove the word from the task text. If no mode is given, use `full`.

| Step | quick | short | full |
|------|-------|-------|------|
| step 0: context | yes | yes | yes |
| step 1: questions | no | at most 3, one at a time | yes, all 5 |
| step 1.5: approaches | no | no | yes |
| step 2: plan file | yes | yes | yes |
| step 3: next steps | hand off to exec at once | short summary, then approve or change | review options, then approval |

All modes write the same plan format (step 2). `{{skill:exec}}` runs a plan from each mode in the same
way. The execution and the reviews in exec are always the full pipeline.

**quick mode:**
- Do not ask questions. Do not show approaches. Do not offer a review. Do not ask for approval.
- Use the defaults: the goal is the task text, the testing approach is "Regular", the title comes from the task text.
- Write ONE task in Implementation Steps. Write more tasks only when one task cannot hold the change (for example, two independent parts that each need their own tests).
- Each task has its tests and the validation commands (the targeted test command from `.claude/rules/testing.md`, else the project test command).
- Keep the two trailing tasks (verify acceptance criteria, update documentation). Keep sections short: write "n/a" for a section that does not apply.
- Then go to step 3 (quick).

**short mode:**
- Ask at most 3 focused questions, one at a time, with {{ask}}. Select the questions that remove the largest doubts (usually goal, scope and constraints). Do not ask a question when the context already gives the answer.
- Skip step 1.5. If a problem has no clear approach, select the recommended option and write it in Solution Overview.
- Testing approach: "Regular", unless the user asked for TDD.
- Then go to step 3 (short).

**full mode:** do all steps below as written.

## step 0: parse intent and gather context

before asking questions, understand what the user is working on:

1. **parse user's command arguments** to identify intent:
   - "add feature Z" / "implement W" → feature development
   - "fix bug" / "debug issue" → bug fix plan
   - "refactor X" / "improve Y" → refactoring plan
   - "migrate to Z" / "upgrade W" → migration plan
   - generic request → explore current work

2. **stack layers**: when `<store>/project.md` has a `stacks:` line, or a stack skill of another devkit plugin may apply (for example `devkit-cloudflare` for a Worker project), invoke the matching stack skills. Then read the `project.md` keys that they name ("Project facts" block). Use these facts in the plan (see the optional `## Stack` section). A project without stack layers skips this item.

{{if:claude}}
3. **gather relevant context quickly** — use direct tool calls (Read, Glob, Grep), NOT an Explore agent. keep discovery under 30 seconds:
{{end}}
{{if:kiro}}
3. **gather relevant context quickly** — use direct tool calls (`read_file`, and `execute_bash` with `ls`, `find` or `grep`), NOT a sub-agent. keep discovery under 30 seconds:
{{end}}
{{if:opencode}}
3. **gather relevant context quickly** — use direct tool calls (`read`, `glob`, `grep`), NOT a subagent (not the `explore` agent either). keep discovery under 30 seconds:
{{end}}

   **for feature development:**
   - glob for files matching the feature area (e.g., `**/*auth*`, `**/*cache*`)
   - read 1-3 most relevant files to understand existing patterns
   - check project structure with a quick `ls` of key directories

   **for bug fixing:**
   - grep for error messages or function names mentioned in the request
   - read the specific file(s) involved
   - check `git log --oneline -5` for recent changes

   **for refactoring/migration:**
   - glob for files matching the area being refactored
   - read 2-3 key files to understand current structure
   - grep for imports/references to identify dependencies

   **for generic/unclear requests:**
   - check `git status` and `git log --oneline -5`
   - read README.md or CLAUDE.md for project overview
   - `ls` the top-level directory structure

{{if:claude}}
   **CRITICAL: do NOT launch an Explore agent or read more than 5 files in this step. the goal is a quick scan, not exhaustive analysis. if more context is needed, ask the user in step 1.**
{{end}}
{{if:kiro}}
   **CRITICAL: do NOT launch a sub-agent or read more than 5 files in this step. the goal is a quick scan, not exhaustive analysis. if more context is needed, ask the user in step 1.**
{{end}}
{{if:opencode}}
   **CRITICAL: do NOT launch a subagent (not the `explore` agent either) or read more than 5 files in this step. the goal is a quick scan, not exhaustive analysis. if more context is needed, ask the user in step 1.**
{{end}}

4. **synthesize findings** into a brief context summary (3-5 bullet points):
   - what the project is and primary language/framework
   - which files/areas are relevant to the request
   - key patterns or conventions observed

## step 1: present context and ask focused questions

(full mode. short mode: at most 3 questions, see "Modes". quick mode: skip this step.)

show the discovered context, then ask questions **one at a time** using the {{ask_tool}}:

"based on your request, i found: [context summary]"

**ask questions one at a time (do not overwhelm with multiple questions):**

1. **plan purpose**: use {{ask}} - "what is the main goal?"
   - provide multiple choice with suggested answer based on discovered intent
   - wait for response before next question

2. **scope**: use {{ask}} - "which components/files are involved?"
   - provide multiple choice with suggested discovered files/areas
   - wait for response before next question

3. **constraints**: use {{ask}} - "any specific requirements or limitations?"
   - can be open-ended if constraints vary widely
   - wait for response before next question

4. **testing approach**: use {{ask}} - "do you prefer TDD or regular approach?"
   - options: "TDD (tests first)" and "Regular (code first, then tests)"
   - store preference for reference during implementation
   - wait for response before next question

5. **plan title**: use {{ask}} - "short descriptive title?"
   - provide suggested name based on intent

after all questions answered, synthesize responses into plan context.

## step 1.5: explore approaches

(full mode only. Skip it in quick and short mode.)

once the problem is understood, propose implementation approaches:

1. **give 3 options for each problem that is not clear**, with pros and cons for each option
2. **mark the recommended option** and explain reasoning
3. **present conversationally** - not a formal document yet

example format:
```
i see three options:

**Option A: [name]** (recommended)
- how it works: ...
- pros: ...
- cons: ...

**Option B: [name]**
- how it works: ...
- pros: ...
- cons: ...

which direction appeals to you?
```

use {{ask_tool}} to let user select preferred approach before creating the plan.

**skip this step** if:
- the implementation approach is obvious (single clear path)
- user explicitly specified how they want it done
- it's a bug fix with clear solution

## step 2: create plan file

check `<store>/plans/` for existing files, then run `mkdir -p <store>/plans` and create `<store>/plans/yyyymmdd-<task-name>.md` (use current date, absolute path):

In the plan text, write `<store>` as the absolute store path.

### plan structure

```markdown
# [Plan Title]

## Overview
- clear description of the feature/change being implemented
- problem it solves and key benefits
- how it integrates with existing system

## Context (from discovery)
- files/components involved: [list from step 0]
- related patterns found: [patterns discovered]
- dependencies identified: [dependencies]

## Development Approach
- **testing approach**: [TDD / Regular - from user preference in planning]
- complete each task fully before moving to the next
- make small, focused changes
- **CRITICAL: every task MUST include new/updated tests** for code changes in that task
  - tests are not optional - they are a required part of the checklist
  - write unit tests for new functions/methods
  - write unit tests for modified functions/methods
  - add new test cases for new code paths
  - update existing test cases if behavior changes
  - tests cover both success and error scenarios
- **CRITICAL: all tests must pass before starting next task** - no exceptions
- **CRITICAL: update this plan file when scope changes during implementation**
- run tests after each change
- maintain backward compatibility

## Testing Strategy
- **unit tests**: required for every task (see Development Approach above)
- **e2e tests**: if project has UI-based e2e tests (Playwright, Cypress, etc.):
  - UI changes → add/update e2e tests in same task as UI code
  - backend changes supporting UI → add/update e2e tests in same task
  - treat e2e tests with same rigor as unit tests (must pass before next task)
  - store e2e tests alongside unit tests (or in designated e2e directory)
  - example: if task implements new form field, add e2e test checking form submission

## Progress Tracking
- mark completed items with `[x]` immediately when done
- add newly discovered tasks with ➕ prefix
- document issues/blockers with ⚠️ prefix
- update plan if implementation deviates from original scope
- keep plan in sync with actual work done

## Solution Overview
- high-level approach and architecture chosen
- key design decisions and rationale
- how it fits into the existing system

## Technical Details
- data structures and changes
- parameters and formats
- processing flow

## Stack
<!-- optional: write it only when a stack layer applies; omit it otherwise -->
### [stack name, for example devkit-cloudflare]
- commands, deploy steps, checks and guarded commands, copied from the stack skills and `project.md`
- tasks that touch the stack name the facts they use

## What Goes Where
- **Implementation Steps** (`[ ]` checkboxes): tasks achievable within this codebase - code changes, tests, documentation updates
- **Post-Completion** (no checkboxes): items requiring external action - manual testing, changes in consuming projects, deployment configs, third-party verifications

## Implementation Steps

<!--
Task structure guidelines:
- Each task = ONE logical unit (one function, one endpoint, one component)
- Use specific descriptive names, not generic "[Core Logic]" or "[Implementation]"
- Each task MUST have a **Files:** block listing files to Create/Modify (before checkboxes)
- Aim for ~5 checkboxes per task (more is OK if logically atomic)
- **CRITICAL: number ALL tasks with concrete sequential integers** - the two trailing tasks below are shown as "Task N-1" and "Task N" where N is a PLACEHOLDER for the total task count, NOT literal text. Substitute real numbers continuing the sequence from your last implementation task (e.g. with 14 implementation tasks they become "Task 15: Verify acceptance criteria" and "Task 16: ... Update documentation"). NEVER write the literal strings "Task N-1" or "Task N" into the plan.
- **CRITICAL: Each task MUST end with writing/updating tests before moving to next**
  - tests are not optional - they are a required deliverable of every task
  - write tests for all NEW code added in this task
  - write tests for all MODIFIED code in this task
  - include both success and error scenarios in tests
  - list tests as SEPARATE checklist items, not bundled with implementation

Example (NOTICE: Files block + tests as separate checklist items):

### Task 1: Add password hashing utility

**Files:**
- Create: `src/auth/hash`
- Create: `src/auth/hash_test`

- [ ] create `src/auth/hash` with HashPassword and VerifyPassword functions
- [ ] implement bcrypt-based hashing with configurable cost
- [ ] write tests for HashPassword (success + error cases)
- [ ] write tests for VerifyPassword (success + error cases)
- [ ] run tests - must pass before task 2

### Task 2: Add user registration endpoint

**Files:**
- Create: `src/api/users`
- Modify: `src/api/router`
- Create: `src/api/users_test`

- [ ] create `POST /api/users` handler in `src/api/users`
- [ ] add input validation (email format, password strength)
- [ ] integrate with password hashing utility
- [ ] write tests for handler success case with table-driven cases
- [ ] write tests for handler error cases (invalid input, missing fields)
- [ ] run tests - must pass before task 3
-->

### Task 1: [specific name - what this task accomplishes]

**Files:**
- Create: `exact/path/to/new_file`
- Modify: `exact/path/to/existing`

- [ ] [specific action with file reference - code implementation]
- [ ] [specific action with file reference - code implementation]
- [ ] write tests for new/changed functionality (success cases)
- [ ] write tests for error/edge cases
- [ ] run tests - must pass before next task

<!-- replace "N-1" and "N" below with the actual next sequential numbers continuing from your last implementation task - do NOT emit the literal letter N -->
### Task N-1: Verify acceptance criteria
- [ ] verify all requirements from Overview are implemented
- [ ] verify edge cases are handled
- [ ] run the targeted tests of the changed files: `<project targeted test command>`
- [ ] full suites, E2E and coverage run in CI after the push (not locally)

### Task N: [Final] Update documentation
- [ ] update README.md only if the task asks for it
- [ ] record new patterns in `<store>/rules.md` (absolute path); change AGENTS.md, CLAUDE.md or other repository docs only if the task asks for it

## Post-Completion
*Items requiring manual intervention or external systems - no checkboxes, informational only*

**Manual verification** (if applicable):
- manual UI/UX testing scenarios
- performance testing under load
- security review considerations

**External system updates** (if applicable):
- consuming projects that need updates after this library change
- configuration changes in deployment systems
- third-party service integrations to verify
```

## step 3: next steps

after creating the file, tell user: "created plan: `<store>/plans/yyyymmdd-<task-name>.md`" (the full absolute path)

**quick mode:** do not ask anything. Invoke `{{skill:exec}} <plan-file-path>` at once (absolute path).

**short mode:** show a short summary of the plan (at most 8 lines: goal, tasks by title, the
validation commands). Then use {{ask}}:

{{if:claude,opencode}}
```json
{
  "questions": [{
    "question": "Approve the plan, or change it?",
    "header": "Plan",
    "options": [
      {"label": "Approve", "description": "Run {{skill:exec}} on this plan"},
      {"label": "Change", "description": "Tell me what to change; I update the plan and ask again"}
    ],
    "{{multi_select}}": false
  }]
}
```
{{end}}
{{if:kiro}}
```text
Approve the plan, or change it?
1. Approve - Run {{skill:exec}} on this plan
2. Change - Tell me what to change; I update the plan and ask again
Reply with the number.
```
{{end}}

- **Approve**: invoke `{{skill:exec}} <plan-file-path>` (absolute path).
- **Change**: apply the changes to the plan file, show the summary again and ask again.

**full mode:** use {{ask}}:

{{if:claude,opencode}}
```json
{
  "questions": [{
    "question": "Plan created. What's next?",
    "header": "Next step",
    "options": [
      {"label": "Interactive review", "description": "Edit the plan file in your editor, then say 'done'"},
      {"label": "Auto review", "description": "Automated analysis by the plan-review agent or the codex CLI"},
      {"label": "Implement", "description": "Start implementing"},
      {"label": "Done", "description": "Keep the plan file, no further action"}
    ],
    "{{multi_select}}": false
  }]
}
```
{{end}}
{{if:kiro}}
```text
Plan created. What's next?
1. Interactive review - Edit the plan file in your editor, then say 'done'
2. Auto review - Automated analysis by the plan-review agent or the codex CLI
3. Implement - Start implementing
4. Done - Keep the plan file, no further action
Reply with the number.
```
{{end}}

- **Interactive review**: tell the user to edit the plan file in any editor (give the absolute path) and to say 'done'. Before the user edits, run `mkdir -p <store>/runs` and copy the plan to `<store>/runs/plan-before-<plan-name>.md`. Then run `diff -u <store>/runs/plan-before-<plan-name>.md <plan-file>` (exit 1 means that the files differ; the diff shows only the user's edits). Apply each change or question in the diff to the plan, and ask again with the remaining options. Do not use git for this: the plan is not in the repository.
- **Auto review**: ask which reviewer to use:
{{if:claude}}
  ```json
  {
    "questions": [{
      "question": "Which reviewer?",
      "header": "Reviewer",
      "options": [
        {"label": "Plan-review agent", "description": "Claude agent checks problem definition, over-engineering, testing and conventions"},
        {"label": "External reviewer", "description": "Send the plan to the codex CLI"}
      ],
      "{{multi_select}}": false
    }]
  }
  ```
{{end}}
{{if:kiro}}
  ```text
  Which reviewer?
  1. Plan-review agent - The devkit-plan-review agent checks problem definition, over-engineering, testing and conventions
  2. External reviewer - Send the plan to the codex CLI
  Reply with the number.
  ```
{{end}}
{{if:opencode}}
  ```json
  {
    "questions": [{
      "question": "Which reviewer?",
      "header": "Reviewer",
      "options": [
        {"label": "Plan-review agent", "description": "The devkit-plan-review agent checks problem definition, over-engineering, testing and conventions"},
        {"label": "External reviewer", "description": "Send the plan to the codex CLI"}
      ],
      "{{multi_select}}": false
    }]
  }
  ```
{{end}}
  - **Plan-review agent**: launch plan-review agent ({{subagent:plan-review}}), passing the absolute plan file path.
  - **External reviewer**: first run `python3 "{{devkit_root}}/hooks/devkitlib.py" codex-permission`. It prints `allow`, `ask` or `deny`: the strictest answer over the store permissions.md and the "Permissions" sections of AGENTS.md, CLAUDE.md and CLAUDE.local.md at the checkout root and the main worktree root (read only). On `deny`, do not send the plan: tell the user and offer the plan-review agent instead. On `ask`, ask the user once. Then launch the external-plan-review agent ({{subagent:external-plan-review}}), passing the plan file path. It returns a status line and, when there are findings, the reviewer's findings verbatim.
    - skipped or failed: show the status line to the user.
    - no issues found: tell the user.
{{if:claude}}
    - findings: show each finding with your own assessment. The reviewer did not see this conversation, so a finding may already be settled by what the user decided, or be noise. Ask the user which findings to apply with {{ask}}, `multiSelect: true`: each question offers at most 3 findings plus a "None of these" option. With more findings, ask several questions in one call, and further calls past 4 questions. Every finding is offered, none dropped to fit. Revise the plan file for the selected findings.
{{end}}
{{if:kiro}}
    - findings: show each finding with your own assessment. The reviewer did not see this conversation, so a finding may already be settled by what the user decided, or be noise. Ask the user which findings to apply in a plain-text question: one numbered option per finding, plus a last option "None of these"; the user may reply with several numbers (for example `1, 3`). Then stop and wait for the answer. Every finding is offered, none dropped to fit. Revise the plan file for the selected findings.
{{end}}
{{if:opencode}}
    - findings: show each finding with your own assessment. The reviewer did not see this conversation, so a finding may already be settled by what the user decided, or be noise. Ask the user which findings to apply with {{ask}}, `{{multi_select}}: true`: one option per finding plus a last option "None of these". Every finding is offered, none dropped. Revise the plan file for the selected findings.
{{end}}

  After review completes, ask again with the same options (minus "Auto review"). When the external review was skipped or failed, keep "Auto review": no review happened, and the plan-review agent needs no external tool.
- **Implement**: invoke `{{skill:exec}} <plan-file-path>` (absolute path) at once. Code changes always go through exec (task subagents, review, Codex loop, PR); there is no in-session implementation path.
- **Done**: stop. The plan stays in `<store>/plans/`.

**Plan location rule.** The plan stays in `<store>/plans/`. This skill never copies the plan into the repository and never commits it. `{{skill:exec}}` reads and updates the plan by its absolute path, and the feature branch has only code commits.

## execution enforcement

**CRITICAL testing rules during implementation:**

1. **after completing code changes in a task**:
   - STOP before moving to next task
   - add tests for all new functionality
   - update tests for modified functionality
   - run project test command
   - mark completed items with `[x]` in plan file

2. **if tests fail**:
   - fix the failures before proceeding
   - do NOT move to next task with failing tests
   - do NOT skip test writing

3. **only proceed to next task when**:
   - all task items completed and marked `[x]`
   - tests written/updated
   - all tests passing

4. **plan tracking during implementation**:
   - update checkboxes immediately when tasks complete
   - add ➕ prefix for newly discovered tasks
   - add ⚠️ prefix for blockers
   - modify plan if scope changes significantly

5. **on completion**:
   - verify all checkboxes marked
   - run final test suite
   - `{{skill:exec}}` moves the plan to `<store>/plans/completed/` (a plain `mv`, no git)

6. **partial implementation exception**:
   - if a task provides partial implementation where tests cannot pass until a later task:
     - still write the tests as part of this task (required)
     - add TODO comment in test code explaining the dependency
     - mark the test checkbox as completed with note: `[x] write tests ... (fails until Task X)`
     - do NOT skip test writing or defer until later
   - when the dependent task completes, remove the TODO comment and verify tests pass

this ensures each task is solid before building on top of it.

## key principles

- **mode decides the questions** - quick asks nothing, short asks at most 3, full asks all (see "Modes")
- **one question at a time** - do not overwhelm user with multiple questions in a single message
- **multiple choice preferred** - easier to answer than open-ended when possible
- **DRY, YAGNI ruthlessly** - avoid unnecessary duplication and features, keep scope minimal (but prefer duplication over premature abstraction when it reduces coupling)
- **lead with recommendation** - have an opinion, explain why, but let user decide
- **explore alternatives** - in full mode, always propose 3 options for each unclear problem before settling (unless obvious)
- **duplication vs abstraction** - when code repeats, ask user: prefer duplication (simpler, no coupling) or abstraction (DRY but adds complexity)? explain trade-offs before deciding

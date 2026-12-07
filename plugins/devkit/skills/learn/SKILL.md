---
name: learn
description: Two jobs. (1) Turn recorded user frustration (~/.claude/feedback/unhappy.jsonl) into stricter rules - a deny rule or hook, a dated CLAUDE.md/AGENTS.md line, or a memory note, by strength. (2) Update project CLAUDE.md with strategic knowledge discovered during this session — or CLAUDE.local.md when the discovery is per-developer/per-checkout and that file already exists. Defers to any project- or user-defined memory-placement guidance instead of overriding it. Use when user says "learn", "/learn", "what did I complain about", "improve your rules", "save knowledge", "update claude.md", "capture learnings", at the start of a session when a reminder says that unhandled unhappy records exist, or at end of significant work sessions.
allowed-tools: Read, Edit, Write, Bash, Glob, Grep, AskUserQuestion
---
<!-- Source: umputun/cc-thingz plugins/workflow/skills/learn/SKILL.md @ 4dda38e477f32c5fbb42de71e36e3431668157b4, MIT; andmev/dev-kit plugins/kit/skills/learn/SKILL.md part B @ main (export 2026-12-07), own code. Changed: description and tools; removed the commit-skill reference; added "Two jobs" and the section "Rules from the user's frustration" (decision D25: strength-based fixes, add or make stricter only, handled.jsonl); the knowledge part no longer claims that the skill never writes ~/.claude/CLAUDE.md. -->

# Learn

## Two jobs

1. **Rules from the user's frustration.** Do this first when `~/.claude/feedback/unhappy.jsonl` has
   unhandled records. See [Rules from the user's frustration](#rules-from-the-users-frustration).
   This job does not ask the user. It acts and reports.
2. **Project knowledge.** All sections from "Analysis Process" to "Important Guidelines" below.

When the user says "what did I complain about" or "improve your rules", do job 1 only. When a
session-start reminder triggers the skill, do job 1, then continue with the user's request.
Otherwise do job 1, then job 2.

## Project knowledge

Review the current conversation history and identify strategic, reusable project knowledge that should be captured in the project CLAUDE.md file. When the project has opted into Claude Code's three-tier memory convention by creating `CLAUDE.local.md`, route genuinely personal or environment-specific discoveries there instead.

## Analysis Process

1. **Review Session History**
   - Examine all files read and modified during this session
   - Identify patterns discovered while working on tasks
   - Note architectural insights gained from exploring the codebase

2. **Extract Strategic Knowledge**
   - Filter out tactical details (bug fixes, specific implementations)
   - Focus on reusable patterns and project structure
   - Identify conventions and architectural decisions

3. **Categorize Findings**
   - Project architecture and structure
   - Data flow patterns
   - External service integrations
   - Project-specific conventions
   - Key dependencies and their purposes
   - Configuration patterns
   - Testing strategies
   - Build and deployment processes
   - Operational knowledge (debugging, DevOps)

## Destinations

This skill writes to one of two files in the project root:

- **`CLAUDE.md`** (project memory, committed, team-shared) — the default destination. Use for architecture, conventions, integration patterns, and any other knowledge useful to the whole team.
- **`CLAUDE.local.md`** (local memory, gitignored personal overrides) — used only when **both** conditions hold:
  1. `CLAUDE.local.md` already exists in the project (the project has opted into the three-tier memory convention).
  2. The discovery describes per-developer / per-checkout state — not just *mentions* something personal, but the knowledge itself is meaningful only to the current developer on this machine. Examples: a tool-loading workaround that depends on this developer's interpreter / runtime setup, a personal alias, a per-checkout env override.

  **Counter-example:** *"We keep credentials in `~/.aws/credentials`"* mentions a user-home path but describes a team-wide convention — the path is illustrative, not per-developer state. Such notes belong in project CLAUDE.md. When in doubt about whether a discovery is genuinely personal, default to project CLAUDE.md.

The project-knowledge job never writes to the user's global `~/.claude/CLAUDE.md` (user memory) — only reads it to avoid duplicating cross-project knowledge. Only the frustration job writes there.

**Default for ambiguous cases: project CLAUDE.md.** Leaking personal config into a committed file is a loud error that reviewers catch quickly; hiding project-wide knowledge in a gitignored personal file is a silent error that rots over time.

## What Qualifies

**INCLUDE** - Strategic discoveries from this session:
- Architectural patterns uncovered while working
- Project structure insights gained from navigation
- Conventions noticed across multiple files
- Integration patterns discovered
- Configuration approaches identified
- Testing strategies observed
- Build/deployment processes encountered
- Performance optimizations found
- Security implementations discovered
- Operational knowledge:
  - Database locations and connection details per environment
  - Useful queries discovered during debugging
  - Testing procedures and verification steps
  - Deployment workflows and commands
  - Log locations and monitoring endpoints
  - Environment-specific quirks and gotchas

**EXCLUDE** - Session-specific tactical work:
- The specific bug we fixed
- The particular feature we implemented
- Temporary workarounds we used
- One-off code changes
- TODO items we encountered
- Historical context about changes

## Decision Criteria

Ask yourself for each discovery:
- "Will this help understand the project in 6 months?"
- "Is this a pattern that appears multiple times?"
- "Does this represent a project-wide convention?"
- "Would knowing this speed up future development?"
- "Would this save debugging time in the future?" (for operational knowledge)

## Workflow

### 1. Check for Existing Memory-Placement Guidance
Before applying the routing rules below, scan the project's root `CLAUDE.md`, any `.claude/rules/*.md` files, the user's global `~/.claude/CLAUDE.md`, and any `~/.claude/rules/*.md` files for documented memory-placement guidance — for example, a placement decision tree, an instruction to use a project-specific triage command, or specific destinations beyond `CLAUDE.md` / `CLAUDE.local.md`. If such guidance exists, defer to it: follow the documented workflow or place each discovery according to its rules instead of using this skill's defaults. The remaining steps apply only when no such guidance is found.

### 2. Check Existing Memory Content
Read the current content of project `CLAUDE.md`, `CLAUDE.local.md` (if present), and the user's global `~/.claude/CLAUDE.md` to avoid duplication — including cross-project entries already captured in user memory.

### 3. Early Exit if Nothing Found
If no new strategic knowledge was discovered during this session:
- Report "no new strategic knowledge to capture"
- Do NOT use AskUserQuestion tool
- End the skill execution

### 4. Classify Each Discovery
For each discovery, determine its destination per the [Destinations](#destinations) rules: default to project CLAUDE.md, and route to `CLAUDE.local.md` only when both file-exists and personal-content criteria are met (and the counter-example caveat doesn't apply).

### 5. New Knowledge to Add
Present discovered knowledge formatted for the chosen destination, tagging each block with its inferred file:
```markdown
## [Section Name] → project CLAUDE.md
- Discovery 1
- Discovery 2
```

### 6. User Confirmation with AskUserQuestion Tool

**CRITICAL**: Use AskUserQuestion tool for granular selection of what to save.

Build options dynamically based on discoveries:
- First option: "All knowledge" - save everything to its inferred destination
- Last option before custom: "None" - skip saving entirely
- Middle options: Individual knowledge items (up to 2-3 most significant), each labelled with its inferred destination
- User can always type custom selection via "Other"

Example with 3 discoveries (2 project, 1 personal):
```yaml
question: "Which knowledge should I save?"
options:
  - label: "All (3 items)"
    description: "Save all discovered patterns to their inferred destinations"
  - label: "Service discovery pattern → project CLAUDE.md"
    description: "Project-wide convention for how modules find each other"
  - label: "Local toolchain variant → CLAUDE.local.md"
    description: "Per-checkout build runner override (only relevant on this machine)"
  - label: "None"
    description: "Skip saving, nothing worth keeping"
```

Example with 1 discovery:
```yaml
question: "Save this knowledge?"
options:
  - label: "Yes → project CLAUDE.md"
    description: "Save: [brief description of the discovery]"
  - label: "No"
    description: "Skip saving"
```

After user selection:
- "All" -> save everything to its inferred destination
- "None" -> end without saving
- Specific item -> save only that item, to the inferred destination shown in the label
- "Other" -> user types custom selection of **which discoveries** to save (comma-separated item names). Destinations follow the labels shown — `"Other"` does NOT redirect a destination to an arbitrary path. To override a routing decision, the user should decline the auto-classification, edit the destination file manually, or re-invoke the skill with explicit instructions.

## Important Guidelines
- Only capture genuinely new discoveries from this session
- Don't duplicate existing project CLAUDE.md, `CLAUDE.local.md`, or user CLAUDE.md content
- Focus on patterns observed, not specific code written
- Keep descriptions concise and actionable
- MUST use AskUserQuestion tool for confirmation (not plain text questions)
- If no knowledge found, exit early without asking
- **Defer to project- or user-level memory-placement guidance discovered in step 1** — do not override existing conventions with this skill's defaults

## Rules from the user's frustration

Decision D25. A hook writes a record to `~/.claude/feedback/unhappy.jsonl` when a user prompt shows
that the user is unhappy with the agent. This job finds what the agent did wrong and makes a rule so
that it does not happen again.

### Input

- `~/.claude/feedback/unhappy.jsonl`: one JSON object per line. Fields: `ts` (local time,
  `YYYY-MM-DDTHH:MM:SS`), `cwd` (project folder), `p` (probability), `prompt` (redacted text),
  `strength` (`mild` | `medium` | `strong`). A record without `strength` is `medium`.
- `~/.claude/feedback/handled.jsonl`: the records that this job handled. One JSON object per line.
- The current conversation, and the session transcripts in `~/.claude/projects/<project>/*.jsonl`.

The record id is `<ts>-<first 12 hex chars of sha256(prompt)>`. This command prints the unhandled
records with their id and strength:

```bash
python3 -I - <<'EOF'
import hashlib, json, os
d = os.path.expanduser("~/.claude/feedback")
def rid(r): return r.get("ts", "") + "-" + hashlib.sha256(r.get("prompt", "").encode()).hexdigest()[:12]
done = set()
if os.path.exists(os.path.join(d, "handled.jsonl")):
    for line in open(os.path.join(d, "handled.jsonl")):
        try: done.add(json.loads(line)["id"])
        except Exception: pass
if os.path.exists(os.path.join(d, "unhappy.jsonl")):
    for line in open(os.path.join(d, "unhappy.jsonl")):
        try: r = json.loads(line)
        except Exception: continue
        if rid(r) not in done:
            r["id"] = rid(r)
            if not r.get("strength"): r["strength"] = "medium"
            print(json.dumps(r, ensure_ascii=False))
EOF
```

If it prints nothing, report "no new unhappy records" and stop this job.

### Steps

1. **Find the mistake.** For each record, find what the agent did just before the prompt. If the
   record is from this session, use the conversation. Else search the transcripts of the project
   (the folder name is `cwd` with `/` and `.` changed to `-`) for a short part of the prompt, and
   read the agent's actions before it. Write the cause in one short sentence, in your own words.
   If the record is not about the agent (for example, the user is angry at a slow CI or a third-party
   tool), the action is `none`.
2. **Group.** Records with the same cause make one fix. The strongest strength in the group wins.
3. **Check for a duplicate.** Search the target files (table below) for a rule about the same
   behaviour. If one exists, merge into it: make it stricter if necessary and add the new date to
   its incident list. Do not add a second rule.
   If a rule for the cause exists and the user is unhappy again, the rule did not work. Go one level
   up: mild -> medium, medium -> strong.
4. **Fix by strength.**

   | Strength | Fix | Where |
   |---|---|---|
   | `strong` | A hard guard. A `permissions.deny` pattern, for example `Bash(git push --force *)`. If the action is a shell command, also a Codex rule. If no permission pattern can express it, a PreToolUse hook command. Also add the medium rule line that names the guard, so the date and cause are recorded. | `~/.claude/settings.json`; `~/.codex/rules/devkit.rules`; hook script in `~/.claude/hooks/` |
   | `medium` | One dated rule line. | `~/.claude/CLAUDE.md` if the behaviour is wrong in all projects; the project `AGENTS.md` (else `CLAUDE.md`) if it is specific to the project in `cwd` |
   | `mild` | A memory note (`type: feedback`) and one index line in `MEMORY.md`. | `~/.claude/projects/<project>/memory/` |

   - **Deny rule.** Copy `~/.claude/settings.json` to `settings.json.bak-<YYYYMMDD>` first. Edit the
     JSON with a script (load, append to `permissions.deny`, dump), never by hand. Load it again to
     prove that it is valid JSON. Syntax: https://code.claude.com/docs/en/permissions
   - **Codex rule.** Append to `~/.codex/rules/devkit.rules` (create it if necessary):

     ```starlark
     # YYYY-MM-DD: <cause>
     prefix_rule(
         pattern = ["git", "push", ["--force", "-f"]],
         decision = "forbidden",
         justification = "YYYY-MM-DD: <cause>. <what to do instead>",
         match = ["git push --force origin main"],
     )
     ```

     Prove it: `codex execpolicy check --rules ~/.codex/rules/devkit.rules <command tokens>` must
     show `forbidden`. Syntax: https://github.com/openai/codex/blob/main/codex-rs/execpolicy/README.md
   - **Hook.** Write a small script `~/.claude/hooks/devkit-guard-<slug>.sh` that reads the tool
     input JSON on stdin, writes the reason (with date and cause) to stderr and exits 2 to block;
     it exits 0 in all other cases. Add it to `hooks.PreToolUse` in `~/.claude/settings.json` with a
     `matcher` for the tool name (same backup and script edit as for a deny rule). Prove it: send one
     sample input that must be blocked (exit 2) and one that must pass (exit 0).
     Docs: https://code.claude.com/docs/en/hooks
   - **Rule line.** Use the style of the target file. Keep it to one line where possible: what to do,
     then the incident date and the cause in brackets. Example for `~/.claude/CLAUDE.md`:
     `23. **Force push.** Never force-push a shared branch. (2026-12-07: agent force-pushed main.)`
     For a project file, follow the project rules for changes (worktree, branch); do not edit a main
     checkout that you did not create.
   - **Memory note.** Use the format of the notes that are in the folder: front matter `name`,
     `description`, `metadata.type: feedback`; body with the date, **Why:** and **How to apply:**.
5. **Mark as handled.** For each record, append to `~/.claude/feedback/handled.jsonl`:
   `{"id": "<id>", "handled": "<YYYY-MM-DD>", "strength": "<strength>", "action": "deny|codex-rule|hook|rule|memory|merged|none", "file": "<path>", "cause": "<one sentence>"}`.
   Write this line only after the fix is in place and proved.
6. **Report.** One line per change: `<file>: <rule>`. One line per record with action `none`.

### Limits

- **Add or make stricter only.** This job never removes a rule, a deny pattern, a Codex rule or a
  hook, and never makes one weaker. Only the user does that. If a new rule conflicts with an
  existing one, do not change either: report the conflict to the user.
- **Short rules.** Each rule comes from a real mistake and carries its date and cause. One idea per
  rule. Do not explain the rule at length.
- **No prompt text in rules.** Write the cause in your own words. Never copy the prompt, secrets or
  personal data into a rule, a note or `handled.jsonl`.
- **No guess.** If you cannot find what the agent did wrong, do not invent a cause. Use a memory note
  that says what is unknown, and report it.
- If a guard file cannot be written (for example, a permission rule protects it), add the medium rule
  line instead and report the guard that the user must add.

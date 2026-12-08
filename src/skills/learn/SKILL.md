---
name: learn
description: Two jobs. (1) Turn recorded user frustration (~/.claude/feedback/unhappy.jsonl) into stricter rules - a deny rule or hook, a dated rule line (global ~/.claude/CLAUDE.md, or the project's rules.md in the devkit store ~/.devkit/projects/<key>/), or a memory note, by strength. (2) Save strategic project knowledge discovered during this session to the project's rules.md in the devkit store. Never writes AGENTS.md, CLAUDE.md or CLAUDE.local.md in a project repository. Reads project- or user-defined memory-placement guidance first. Use when user says "learn", "/learn", "what did I complain about", "improve your rules", "save knowledge", "update claude.md", "capture learnings", at the start of a session when a reminder says that unhandled unhappy records exist, or at end of significant work sessions.
allowed-tools: Read, Edit, Write, Bash, Glob, Grep, {{ask}}
---
<!-- Source: umputun/cc-thingz plugins/workflow/skills/learn/SKILL.md @ 4dda38e477f32c5fbb42de71e36e3431668157b4, MIT; andmev/dev-kit plugins/kit/skills/learn/SKILL.md part B @ main (export 2026-12-07), own code. Changed: description and tools; removed the commit-skill reference; added "Two jobs" and the section "Rules from the user's frustration" (decision D25: strength-based fixes, add or make stricter only, handled.jsonl); the knowledge part no longer claims that the skill never writes ~/.claude/CLAUDE.md; v0.3 (2026-12-08): project lessons and knowledge go to <store>/rules.md, project deny rules to .claude/settings.local.json, nothing into the repository. -->

# Learn

## Two jobs

1. **Rules from the user's frustration.** Do this first when `~/.claude/feedback/unhappy.jsonl` has
   unhandled records. See [Rules from the user's frustration](#rules-from-the-users-frustration).
   This job does not ask the user. It acts and reports.
2. **Project knowledge.** All sections from "Analysis Process" to "Important Guidelines" below.

When the user says "what did I complain about" or "improve your rules", do job 1 only. When a
session-start reminder triggers the skill, do job 1, then continue with the user's request.
Otherwise do job 1, then job 2.

## The devkit store

devkit puts nothing into a project repository. Project lessons and project knowledge go to
`<store>/rules.md`, where `<store>` is the project's devkit store folder. Get it with:

```bash
python3 "{{devkit_root}}/hooks/devkitlib.py" project-dir
```

Run it in the project folder (for a record from another project: `cd "<cwd>" && python3 ...`).
Exit 0: the output is the store folder. Exit 3: devkit is not set up for that project; it has
no `rules.md`. Then write no project rule: report the lesson and offer `{{skill:setup}}`.

`rules.md` format: a `# Project rules` heading, then one dated line per lesson, newest last:
`- <what to do>. (YYYY-MM-DD: <cause>.)`

Never write `AGENTS.md`, `CLAUDE.md`, `CLAUDE.local.md` or `.claude/rules/*` in a project. In a
work project or a project of another person, the project's own rules come first: if a lesson
conflicts with a project rule, do not write it; report the conflict.

## Project knowledge

Review the current conversation history and identify strategic, reusable project knowledge that should be captured in the project's `<store>/rules.md`.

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

The project-knowledge job writes to one file: **`<store>/rules.md`** (see [The devkit store](#the-devkit-store)). It is outside the repository, so it is never committed and it does not reach the team. Use it for architecture, conventions, integration patterns, operational knowledge and per-checkout facts of this project.

The project-knowledge job never writes to the user's global `~/.claude/CLAUDE.md` (user memory) — only reads it to avoid duplicating cross-project knowledge. Only the frustration job writes there.

If the project has no store folder (exit 3), write nothing: show the discoveries and offer `{{skill:setup}}`.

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
Before applying the routing rules below, scan the project's root `AGENTS.md` and `CLAUDE.md`, any `.claude/rules/*.md` files, the user's global `~/.claude/CLAUDE.md`, and any `~/.claude/rules/*.md` files for documented memory-placement guidance — for example, a placement decision tree, an instruction to use a project-specific triage command, or specific destinations. If such guidance exists, defer to it, with one limit: devkit does not write files in the repository. If the guidance puts a discovery into a repository file, show the text and the target file to the user and let the user add it. The remaining steps apply only when no such guidance is found.

### 2. Check Existing Memory Content
Read `<store>/rules.md`, the project `AGENTS.md`, `CLAUDE.md` and `CLAUDE.local.md` (if present), and the user's global `~/.claude/CLAUDE.md` to avoid duplication — including cross-project entries already captured in user memory.

### 3. Early Exit if Nothing Found
If no new strategic knowledge was discovered during this session:
- Report "no new strategic knowledge to capture"
- Do NOT use {{ask_tool}}
- End the skill execution

### 4. Classify Each Discovery
For each discovery, determine its destination per the [Destinations](#destinations) rules: `<store>/rules.md`, or the place that the guidance from step 1 names.

### 5. New Knowledge to Add
Present discovered knowledge formatted for the chosen destination, tagging each block with its inferred file:
```markdown
## [Section Name] → rules.md
- Discovery 1
- Discovery 2
```

### 6. User Confirmation with {{ask}} Tool

**CRITICAL**: Use {{ask_tool}} for granular selection of what to save.

Build options dynamically based on discoveries:
- First option: "All knowledge" - save everything to its inferred destination
- Last option before custom: "None" - skip saving entirely
- Middle options: Individual knowledge items (up to 2-3 most significant), each labelled with its inferred destination
- User can always type custom selection via "Other"

Example with 3 discoveries:
```yaml
question: "Which knowledge should I save?"
options:
  - label: "All (3 items)"
    description: "Save all discovered patterns to their inferred destinations"
  - label: "Service discovery pattern → rules.md"
    description: "Project-wide convention for how modules find each other"
  - label: "Local toolchain variant → rules.md"
    description: "Per-checkout build runner override (only relevant on this machine)"
  - label: "None"
    description: "Skip saving, nothing worth keeping"
```

Example with 1 discovery:
```yaml
question: "Save this knowledge?"
options:
  - label: "Yes → rules.md"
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
- Don't duplicate existing `rules.md`, project AGENTS.md / CLAUDE.md / `CLAUDE.local.md`, or user CLAUDE.md content
- Never write a file in the project repository
- Focus on patterns observed, not specific code written
- Keep descriptions concise and actionable
- MUST use {{ask_tool}} for confirmation (not plain text questions)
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
- The current conversation, and the session transcripts of the project. Read them only through
  the session reader (it knows where the harness keeps its logs): `S` is
  `python3 "{{devkit_root}}/hooks/sessions.py"`; `S list --harness {{harness_id}} --cwd <cwd>` lists the sessions
  (newest first), and `S show --harness {{harness_id}} --file <path> --prompts-only` prints the prompts of one
  session as JSON.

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
   (`S list`, then `S show --file <path>`) for a short part of the prompt, and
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
   | `strong` | A hard guard. A `permissions.deny` pattern, for example `Bash(git push --force *)`. If the action is a shell command, also a Codex rule. If no permission pattern can express it, a PreToolUse hook command. Also add the medium rule line that names the guard, so the date and cause are recorded. | Deny rule: `~/.claude/settings.json` if the behaviour is wrong in all projects; `<cwd>/.claude/settings.local.json` if it is specific to the project in `cwd`. `~/.codex/rules/devkit.rules`; hook script in `~/.claude/hooks/` |
   | `medium` | One dated rule line. | `~/.claude/CLAUDE.md` if the behaviour is wrong in all projects; `<store>/rules.md` of the project in `cwd` if it is specific to that project (see [The devkit store](#the-devkit-store)) |
   | `mild` | A memory note (`type: feedback`) and one index line in `MEMORY.md`. | `~/.claude/projects/<project>/memory/` |

   - **Canonical rules first.** devkit keeps one rule set for every harness. Global deny rules,
     guards and global rule lines go first to `~/.devkit/rules/global.md`; project deny rules go
     to the `learn rules:` line of `<store>/project.md`. Then the renderer writes them into the
     Claude files. Use only these commands (`R` is `python3 "{{devkit_root}}/hooks/rules.py"`;
     put each text in single quotes):

     ```bash
     R migrate --harness claude      # once, only if ~/.devkit/rules/global.md does not exist
     R add --scope global --kind deny --match '<rule>' --date YYYY-MM-DD --cause '<cause>'
     R add --scope project --project "<cwd>" --kind deny --match '<rule>'
     R apply --harness claude --scope global                       # or:
     R apply --harness claude --scope project --project "<cwd>"
     ```

     `migrate` imports the rules that learn wrote before (deny and ask rules of
     `~/.claude/settings.json`, `devkit-guard-*` hooks, dated lines of `~/.claude/CLAUDE.md`) and
     changes no Claude file. `apply` adds or makes stricter only, keeps every other rule and
     key, writes atomically, makes a backup (`<file>.bak-<YYYYMMDD>`; project: in
     `<store>/backups/`) and stops with exit 1 and no change if a file is not valid JSON.
   - **Deny rule.** Global (`~/.claude/settings.json`): `add --scope global --kind deny`, then
     `apply --scope global`. Syntax: https://code.claude.com/docs/en/permissions
     Project (`<cwd>/.claude/settings.local.json`; Claude Code reads it; the global gitignore
     ignores it; never `.claude/settings.json`): `add --scope project`, then `apply --scope
     project`. Setup protects this file with the deny rule `Edit(/.claude/settings.local.json)`
     (an `Edit` rule covers Write too). Never write a `Write(...)`, `Glob(...)` or `Grep(...)`
     rule: they never match. If the apply command is blocked, do not go around it with another
     write path: use the last item of **Limits**.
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
   - **Hook.** Write a small script `~/.devkit/rules/guards/devkit-guard-<slug>.sh` that reads
     the tool input JSON on stdin, writes the reason (with date and cause) to stderr and exits 2
     to block; it exits 0 in all other cases. Then run `R add --scope global --kind guard --match
     '<tool name>' --script devkit-guard-<slug>.sh --date YYYY-MM-DD --cause '<cause>'` and `R
     apply --harness claude --scope global`. The renderer copies the script to
     `~/.claude/hooks/` and adds it to `hooks.PreToolUse` in `~/.claude/settings.json` with a
     `matcher` for the tool name. Prove it: send one sample input to
     `~/.claude/hooks/devkit-guard-<slug>.sh` that must be blocked (exit 2) and one that must
     pass (exit 0). Docs: https://code.claude.com/docs/en/hooks
   - **Rule line.** Use the style of the target file. Keep it to one line where possible: what to do,
     then the incident date and the cause in brackets. Example for `~/.claude/CLAUDE.md`:
     `23. **Force push.** Never force-push a shared branch. (2026-12-07: agent force-pushed main.)`
     For a global rule, run `R add --scope global --kind line --match '<line without its
     number>'` and `R apply --harness claude --scope global`: the renderer adds the line to
     `~/.claude/CLAUDE.md` with the next number (or as a bullet, in the style of the file). To
     merge into an existing global line, edit the line in `~/.devkit/rules/global.md` and in
     `~/.claude/CLAUDE.md` to the same text.
     For a project rule, append the line to `<store>/rules.md`. It is outside the repository: no
     worktree, branch or commit is necessary.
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

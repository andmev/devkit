---
name: learn
# {{if:claude}}
description: Two jobs. (1) Turn recorded user frustration (~/.claude/feedback/unhappy.jsonl) into stricter rules - a deny rule or hook, a dated rule line (global ~/.claude/CLAUDE.md, or the project's rules.md in the devkit store ~/.devkit/projects/<key>/), or a memory note, by strength. (2) Save strategic project knowledge discovered during this session to the project's rules.md in the devkit store. Never writes AGENTS.md, CLAUDE.md or CLAUDE.local.md in a project repository. Reads project- or user-defined memory-placement guidance first. Use when user says "learn", "/learn", "what did I complain about", "improve your rules", "save knowledge", "update claude.md", "capture learnings", at the start of a session when a reminder says that unhandled unhappy records exist, or at end of significant work sessions.
# {{end}}
# {{if:kiro}}
description: Two jobs. (1) Turn recorded user frustration (~/.kiro/feedback/unhappy.jsonl) into stricter rules - a deny rule or guard hook, a dated rule line (Kiro CLI global steering ~/.kiro/steering/devkit-rules.md, or the project's rules.md in the devkit store ~/.devkit/projects/<key>/), or a note, by strength. (2) Save strategic project knowledge discovered during this session to the project's rules.md in the devkit store. Never writes AGENTS.md, CLAUDE.md, CLAUDE.local.md or .kiro/ files in a project repository. Reads project- or user-defined memory-placement guidance first. Use when user says "learn", "/learn", "what did I complain about", "improve your rules", "save knowledge", "update steering", "capture learnings", at the start of a session when a reminder says that unhandled unhappy records exist, or at end of significant work sessions.
# {{end}}
# {{if:opencode}}
description: Two jobs. (1) Turn recorded user frustration (~/.config/opencode/devkit/feedback/unhappy.jsonl) into stricter rules - a deny rule or guard, a dated rule line (OpenCode global rules: the devkit block of ~/.config/opencode/AGENTS.md if the user has that file, else ~/.config/opencode/devkit/global-rules.md, or the project's rules.md in the devkit store ~/.devkit/projects/<key>/), or a note, by strength. (2) Save strategic project knowledge discovered during this session to the project's rules.md in the devkit store. Never writes AGENTS.md, CLAUDE.md, CLAUDE.local.md, opencode.json or .opencode/ files in a project repository. Reads project- or user-defined memory-placement guidance first. Use when user says "learn", "@devkit-learn", "what did I complain about", "improve your rules", "save knowledge", "update AGENTS.md", "capture learnings", at the start of a session when a reminder says that unhandled unhappy records exist, or at end of significant work sessions.
# {{end}}
allowed-tools: Read, Edit, Write, Bash, Glob, Grep, {{ask}}
---
<!-- Source: umputun/cc-thingz plugins/workflow/skills/learn/SKILL.md @ 4dda38e477f32c5fbb42de71e36e3431668157b4, MIT; andmev/dev-kit plugins/kit/skills/learn/SKILL.md part B @ main (export 2026-12-07), own code. Changed: description and tools; removed the commit-skill reference; added "Two jobs" and the section "Rules from the user's frustration" (decision D25: strength-based fixes, add or make stricter only, handled.jsonl); the knowledge part no longer claims that the skill never writes ~/.claude/CLAUDE.md; v0.3 (2026-12-08): project lessons and knowledge go to <store>/rules.md, project deny rules to .claude/settings.local.json, nothing into the repository. -->

# Learn

## Two jobs

{{if:claude}}
1. **Rules from the user's frustration.** Do this first when `~/.claude/feedback/unhappy.jsonl` has
{{end}}
{{if:kiro}}
1. **Rules from the user's frustration.** Do this first when `~/.kiro/feedback/unhappy.jsonl` has
{{end}}
{{if:opencode}}
1. **Rules from the user's frustration.** Do this first when `~/.config/opencode/devkit/feedback/unhappy.jsonl` has
{{end}}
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

{{if:claude}}
Never write `AGENTS.md`, `CLAUDE.md`, `CLAUDE.local.md` or `.claude/rules/*` in a project. In a
{{end}}
{{if:kiro}}
Never write `AGENTS.md`, `CLAUDE.md`, `CLAUDE.local.md` or `.kiro/` files in a project. In a
{{end}}
{{if:opencode}}
Never write `AGENTS.md`, `CLAUDE.md`, `CLAUDE.local.md`, `opencode.json(c)` or `.opencode/` files in a project. In a
{{end}}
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

{{if:claude}}
The project-knowledge job never writes to the user's global `~/.claude/CLAUDE.md` (user memory) — only reads it to avoid duplicating cross-project knowledge. Only the frustration job writes there.
{{end}}
{{if:kiro}}
The project-knowledge job never writes to the user's global Kiro CLI steering files (`~/.kiro/steering/*.md`) — only reads them to avoid duplicating cross-project knowledge. Only the frustration job writes there, through the rules renderer (`~/.kiro/steering/devkit-rules.md`).
{{end}}
{{if:opencode}}
The project-knowledge job never writes to the user's global OpenCode instruction files (`~/.config/opencode/AGENTS.md`, `~/.config/opencode/devkit/global-rules.md`) — only reads them to avoid duplicating cross-project knowledge. Only the frustration job writes there, through the rules renderer (a devkit block in one of them).
{{end}}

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
{{if:claude}}
Before applying the routing rules below, scan the project's root `AGENTS.md` and `CLAUDE.md`, any `.claude/rules/*.md` files, the user's global `~/.claude/CLAUDE.md`, and any `~/.claude/rules/*.md` files for documented memory-placement guidance — for example, a placement decision tree, an instruction to use a project-specific triage command, or specific destinations. If such guidance exists, defer to it, with one limit: devkit does not write files in the repository. If the guidance puts a discovery into a repository file, show the text and the target file to the user and let the user add it. The remaining steps apply only when no such guidance is found.
{{end}}
{{if:kiro}}
Before applying the routing rules below, scan the project's root `AGENTS.md` and `CLAUDE.md`, any `.kiro/steering/*.md` files, and the user's global Kiro CLI steering files `~/.kiro/steering/*.md` (`$KIRO_HOME/steering/` when `KIRO_HOME` is set) for documented memory-placement guidance — for example, a placement decision tree, an instruction to use a project-specific triage command, or specific destinations. If such guidance exists, defer to it, with one limit: devkit does not write files in the repository. If the guidance puts a discovery into a repository file, show the text and the target file to the user and let the user add it. The remaining steps apply only when no such guidance is found.
{{end}}
{{if:opencode}}
Before applying the routing rules below, scan the project's root `AGENTS.md` and `CLAUDE.md`, and the user's global OpenCode instruction files `~/.config/opencode/AGENTS.md` (or the Claude Code global instruction file while that file is missing) and `~/.config/opencode/devkit/global-rules.md` (below `$OPENCODE_CONFIG_DIR`, else `$XDG_CONFIG_HOME/opencode`, when set) for documented memory-placement guidance — for example, a placement decision tree, an instruction to use a project-specific triage command, or specific destinations. If such guidance exists, defer to it, with one limit: devkit does not write files in the repository. If the guidance puts a discovery into a repository file, show the text and the target file to the user and let the user add it. The remaining steps apply only when no such guidance is found.
{{end}}

### 2. Check Existing Memory Content
{{if:claude}}
Read `<store>/rules.md`, the project `AGENTS.md`, `CLAUDE.md` and `CLAUDE.local.md` (if present), and the user's global `~/.claude/CLAUDE.md` to avoid duplication — including cross-project entries already captured in user memory.
{{end}}
{{if:kiro}}
Read `<store>/rules.md`, the project `AGENTS.md`, `CLAUDE.md` and `CLAUDE.local.md` (if present), and the user's global Kiro CLI steering files (`~/.kiro/steering/*.md`) to avoid duplication — including cross-project entries already captured there.
{{end}}
{{if:opencode}}
Read `<store>/rules.md`, the project `AGENTS.md`, `CLAUDE.md` and `CLAUDE.local.md` (if present), and the user's global OpenCode instruction files (`~/.config/opencode/AGENTS.md`, else the Claude Code global instruction file, and `~/.config/opencode/devkit/global-rules.md`) to avoid duplication — including cross-project entries already captured there.
{{end}}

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

{{if:claude}}
### 6. User Confirmation with {{ask}} Tool
{{end}}
{{if:kiro}}
### 6. User Confirmation with Numbered Options
{{end}}
{{if:opencode}}
### 6. User Confirmation with the `question` Tool
{{end}}

**CRITICAL**: Use {{ask_tool}} for granular selection of what to save.

Build options dynamically based on discoveries:
- First option: "All knowledge" - save everything to its inferred destination
- Last option before custom: "None" - skip saving entirely
- Middle options: Individual knowledge items (up to 2-3 most significant), each labelled with its inferred destination
{{if:claude}}
- User can always type custom selection via "Other"
{{end}}
{{if:kiro}}
- The user can always reply with free text instead of a number
{{end}}
{{if:opencode}}
- The `question` tool adds a "Type your own answer" option: the user can always type a custom selection
{{end}}

{{if:claude,opencode}}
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
{{end}}
{{if:kiro}}
Example with 3 discoveries:
```text
Which knowledge should I save?
1. All (3 items) - Save all discovered patterns to their inferred destinations
2. Service discovery pattern → rules.md - Project-wide convention for how modules find each other
3. Local toolchain variant → rules.md - Per-checkout build runner override (only relevant on this machine)
4. None - Skip saving, nothing worth keeping
Reply with the numbers, or name the items in your own words.
```

Example with 1 discovery:
```text
Save this knowledge?
1. Yes → rules.md - Save: [brief description of the discovery]
2. No - Skip saving
Reply with the number.
```
{{end}}

After user selection:
- "All" -> save everything to its inferred destination
- "None" -> end without saving
- Specific item -> save only that item, to the inferred destination shown in the label
{{if:claude}}
- "Other" -> user types custom selection of **which discoveries** to save (comma-separated item names). Destinations follow the labels shown — `"Other"` does NOT redirect a destination to an arbitrary path. To override a routing decision, the user should decline the auto-classification, edit the destination file manually, or re-invoke the skill with explicit instructions.
{{end}}
{{if:kiro}}
- Free text -> the user names **which discoveries** to save (item numbers or names). Destinations follow the labels shown — free text does NOT redirect a destination to an arbitrary path. To override a routing decision, the user should decline the auto-classification, edit the destination file manually, or re-invoke the skill with explicit instructions.
{{end}}
{{if:opencode}}
- "Type your own answer" -> user types custom selection of **which discoveries** to save (comma-separated item names). Destinations follow the labels shown — a typed answer does NOT redirect a destination to an arbitrary path. To override a routing decision, the user should decline the auto-classification, edit the destination file manually, or re-invoke the skill with explicit instructions.
{{end}}

## Important Guidelines
- Only capture genuinely new discoveries from this session
{{if:claude}}
- Don't duplicate existing `rules.md`, project AGENTS.md / CLAUDE.md / `CLAUDE.local.md`, or user CLAUDE.md content
{{end}}
{{if:kiro}}
- Don't duplicate existing `rules.md`, project AGENTS.md / CLAUDE.md / `CLAUDE.local.md`, or user steering content
{{end}}
{{if:opencode}}
- Don't duplicate existing `rules.md`, project AGENTS.md / CLAUDE.md / `CLAUDE.local.md`, or user AGENTS.md content
{{end}}
- Never write a file in the project repository
- Focus on patterns observed, not specific code written
- Keep descriptions concise and actionable
{{if:claude,opencode}}
- MUST use {{ask_tool}} for confirmation (not plain text questions)
{{end}}
{{if:kiro}}
- MUST ask with numbered options for confirmation (not an open question)
{{end}}
- If no knowledge found, exit early without asking
- **Defer to project- or user-level memory-placement guidance discovered in step 1** — do not override existing conventions with this skill's defaults

## Rules from the user's frustration

{{if:claude}}
Decision D25. A hook writes a record to `~/.claude/feedback/unhappy.jsonl` when a user prompt shows
{{end}}
{{if:kiro}}
Decision D25. A hook writes a record to `~/.kiro/feedback/unhappy.jsonl` when a user prompt shows
{{end}}
{{if:opencode}}
Decision D25. The devkit plugin writes a record to `~/.config/opencode/devkit/feedback/unhappy.jsonl` when a user prompt shows
{{end}}
that the user is unhappy with the agent. This job finds what the agent did wrong and makes a rule so
that it does not happen again.

### Input

{{if:claude}}
- `~/.claude/feedback/unhappy.jsonl`: one JSON object per line. Fields: `ts` (local time,
{{end}}
{{if:kiro}}
- `~/.kiro` in this section means `$KIRO_HOME` when `KIRO_HOME` is set.
- `~/.kiro/feedback/unhappy.jsonl`: one JSON object per line. Fields: `ts` (local time,
{{end}}
{{if:opencode}}
- `~/.config/opencode` in this section means `$OPENCODE_CONFIG_DIR` when it is set, else `$XDG_CONFIG_HOME/opencode` when `XDG_CONFIG_HOME` is set.
- `~/.config/opencode/devkit/feedback/unhappy.jsonl`: one JSON object per line. Fields: `ts` (local time,
{{end}}
  `YYYY-MM-DDTHH:MM:SS`), `cwd` (project folder), `p` (probability), `prompt` (redacted text),
  `strength` (`mild` | `medium` | `strong`). A record without `strength` is `medium`.
{{if:claude}}
- `~/.claude/feedback/handled.jsonl`: the records that this job handled. One JSON object per line.
{{end}}
{{if:kiro}}
- `~/.kiro/feedback/handled.jsonl`: the records that this job handled. One JSON object per line.
{{end}}
{{if:opencode}}
- `~/.config/opencode/devkit/feedback/handled.jsonl`: the records that this job handled. One JSON object per line.
{{end}}
- The current conversation, and the session transcripts of the project. Read them only through
  the session reader (it knows where the harness keeps its logs): `S` is
  `python3 "{{devkit_root}}/hooks/sessions.py"`; `S list --harness {{harness_id}} --cwd <cwd>` lists the sessions
  (newest first), and `S show --harness {{harness_id}} --file <path> --prompts-only` prints the prompts of one
  session as JSON. Without `--prompts-only`, `show` also prints the assistant replies (`replies`)
  and the tool results (`results`); use them when a complaint is about a wrong answer or a false
  success claim. A text longer than 4,000 characters is cut and marked.

The record id is `<ts>-<first 12 hex chars of sha256(prompt)>`. This command prints the unhandled
records with their id and strength:

```bash
python3 -I - <<'EOF'
import hashlib, json, os
{{if:claude}}
d = os.path.expanduser("~/.claude/feedback")
{{end}}
{{if:kiro}}
d = os.path.join(os.environ.get("KIRO_HOME") or os.path.expanduser("~/.kiro"), "feedback")
{{end}}
{{if:opencode}}
d = os.path.join(os.environ.get("OPENCODE_CONFIG_DIR") or os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "opencode"), "devkit", "feedback")
{{end}}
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

{{if:claude}}
If it prints nothing, report "no new unhappy records" and skip the **Steps**, but still do the
catch-up: `R migrate --harness claude`, then the apply of the last paragraph of **Canonical
rules first** (step 4). Rules that a Kiro CLI run added reach Claude Code only through it, and
old Claude rules reach Kiro CLI only through `migrate`. Then stop this job.
{{end}}
{{if:kiro,opencode}}
If it prints nothing, report "no new unhappy records" and stop this job.
{{end}}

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
{{if:claude}}
   | `strong` | A hard guard. A `permissions.deny` pattern, for example `Bash(git push --force *)`. If the action is a shell command, also a Codex rule. If no permission pattern can express it, a PreToolUse hook command. Also add the medium rule line that names the guard, so the date and cause are recorded. | Deny rule: `~/.claude/settings.json` if the behaviour is wrong in all projects; `<cwd>/.claude/settings.local.json` if it is specific to the project in `cwd`. `~/.codex/rules/devkit.rules`; hook script in `~/.claude/hooks/` |
   | `medium` | One dated rule line. | `~/.claude/CLAUDE.md` if the behaviour is wrong in all projects; `<store>/rules.md` of the project in `cwd` if it is specific to that project (see [The devkit store](#the-devkit-store)) |
   | `mild` | A memory note (`type: feedback`) and one index line in `MEMORY.md`. | `~/.claude/projects/<project>/memory/` |
{{end}}
{{if:kiro}}
   | `strong` | A hard guard. A deny rule, for example `Bash(git push --force *)` (devkit rule syntax; the renderer makes a Kiro CLI `shell` deny rule from it). If the action is a shell command, also a Codex rule. If no deny rule can express it, a guard script that a Kiro CLI PreToolUse hook runs. Also add the medium rule line that names the guard, so the date and cause are recorded. | Deny rule: `~/.kiro/settings/permissions.yaml` if the behaviour is wrong in all projects; `~/.kiro/workspace-roots/<sha256(cwd)[:16]>/permissions.yaml` if it is specific to the project in `cwd`. `~/.codex/rules/devkit.rules`; guard script in `~/.kiro/devkit/guards/` |
   | `medium` | One dated rule line. | Global steering `~/.kiro/steering/devkit-rules.md` if the behaviour is wrong in all projects; `<store>/rules.md` of the project in `cwd` if it is specific to that project (see [The devkit store](#the-devkit-store)) |
   | `mild` | A note: one dated line (Kiro CLI has no auto-memory). | `<store>/notes/feedback.md` of the project in `cwd` |
{{end}}
{{if:opencode}}
   | `strong` | A hard guard. A deny rule, for example `Bash(git push --force *)` (devkit rule syntax; the renderer makes an OpenCode `shell` deny rule from it). If the action is a shell command, also a Codex rule. If no deny rule can express it, a guard script that the devkit OpenCode plugin runs before the tool call. Also add the medium rule line that names the guard, so the date and cause are recorded. | Deny rule: the `permissions` list of `~/.config/opencode/opencode.json` (or `opencode.jsonc`) if the behaviour is wrong in all projects; the entry of `cwd` in `~/.config/opencode/devkit/rules.json` if it is specific to the project in `cwd`. `~/.codex/rules/devkit.rules`; guard script in `~/.config/opencode/devkit/guards/` |
   | `medium` | One dated rule line. | The devkit block of the global rule file (`~/.config/opencode/devkit/global-rules.md`, or `~/.config/opencode/AGENTS.md` when the user has that file) if the behaviour is wrong in all projects; `<store>/rules.md` of the project in `cwd` if it is specific to that project (see [The devkit store](#the-devkit-store)) |
   | `mild` | A note: one dated line (OpenCode has no auto-memory). | `<store>/notes/feedback.md` of the project in `cwd` |
{{end}}

{{if:claude}}
   - **Canonical rules first.** devkit keeps one rule set for every harness. Global deny rules,
     guards and global rule lines go first to `~/.devkit/rules/global.md`; project deny rules go
     to the `learn rules:` line of `<store>/project.md`. Then the renderer writes them into the
     files of every installed harness (Claude Code, and Kiro CLI when devkit is installed
     there), so one rule reaches all of them. Use only these commands (`R` is `python3
     "{{devkit_root}}/hooks/rules.py"`; put each text in single quotes):

     ```bash
     R migrate --harness claude      # every Claude learn run, also when global.md exists
     R add --scope global --kind deny --match '<rule>' --date YYYY-MM-DD --cause '<cause>'
     R apply --harness all-installed --current claude --scope global          # or:
     R apply --harness all-installed --current claude --scope project --project "<cwd>"
     R list --project "<cwd>"        # check: the project rule is in the output
     ```

     A project rule goes into `<store>/project.md` with the {{edit_tool}}, never with a shell
     command or a script (the store path has `github.com` in it): add `` `<rule>` (deny) `` to
     the end of the `- learn rules:` line, comma-separated, or add the line
     `` - learn rules: `<rule>` (deny) `` at the end of the file when it has none. Skip it when
     the line has the rule already. Then run the project `apply` and `list`.
     `migrate` imports the rules that learn wrote before (deny and ask rules of
     `~/.claude/settings.json`, `devkit-guard-*` hooks, dated lines of `~/.claude/CLAUDE.md`)
     that `global.md` does not have yet, and changes no Claude file. It is safe to repeat (a
     second run adds nothing), so run it on every Claude learn run: a Kiro CLI run can make
     `global.md` first, and the old Claude rules must still reach it. `apply` writes the files
     of the other installed harnesses (Kiro CLI: atomically, with a backup
     `<file>.bak-<YYYYMMDD>` next to the file) and never writes a Claude Code file. For Claude
     Code it prints a `claude plan`: per file the rules or lines that it adds, then the exact `old_string` and `new_string` for one {{edit_tool}} call (or
     the `content` for one {{write_tool}} call when the file is new, and `chmod +x` for a new
     guard script). Make each planned change with exactly that tool and text (read the file
     first), so Claude Code's own deny rules apply as for any other edit. Then run the same
     `apply` again: it must print no `claude plan`. The plan adds or makes stricter only and
     keeps every other rule and key. `apply` stops with exit 1 and no change if a file is not
     valid JSON or has a form that it does not understand. It prints the harnesses
     (`harnesses: ...`) and each rule that Kiro CLI cannot express ("no Kiro form"); report
     these. If a deny rule blocks a planned edit, do not go around it with another write path:
     use the last item of **Limits** and report the rules of the plan.
     At the end of this job, run `R migrate --harness claude`, then `R apply --harness
     all-installed --current claude --scope global` (and `--scope project --project "<cwd>"`
     when the project has a store folder) once more and make its `claude plan`, also when this
     run added no rule: a learn or setup run in Kiro CLI leaves its Claude Code changes as a plan for Claude Code.
   - **Deny rule.** Global (`~/.claude/settings.json`): `add --scope global --kind deny`, then
     `apply --scope global` and make the plan. Syntax: https://code.claude.com/docs/en/permissions
     Project (`<cwd>/.claude/settings.local.json`; Claude Code reads it; the global gitignore
     ignores it; never `.claude/settings.json`): add the rule to `project.md` (see above), then
     `apply --scope project` and make the plan. Setup protects this file with the deny rule
     `Edit(/.claude/settings.local.json)` (an `Edit` rule covers Write too), so the planned
     edit is blocked when that rule (or a broader `Edit` or `Read` deny rule) is in force; the
     files of the other harnesses are still written. Then use the last item of **Limits**: add
     the medium rule line and report the rules of the plan for the user to add. Never write a
     `Write(...)`, `Glob(...)` or `Grep(...)` rule: they never match. If the apply command is
     blocked, do not go around it with another write path: use the last item of **Limits**.
{{end}}
{{if:kiro}}
   - **Canonical rules first.** devkit keeps one rule set for every harness. Global deny rules,
     guards and global rule lines go first to `~/.devkit/rules/global.md`; project deny rules go
     to the `learn rules:` line of `<store>/project.md`. Then the renderer writes them into the
     files of every installed harness (Kiro CLI, and Claude Code when it is on this machine), so
     one rule reaches all of them. Use only these commands (`R` is `python3
     "{{devkit_root}}/hooks/rules.py"`; put each text in single quotes):

     ```bash
     R add --scope global --kind deny --match '<rule>' --date YYYY-MM-DD --cause '<cause>'
     R apply --harness all-installed --current kiro --scope global          # or:
     R apply --harness all-installed --current kiro --scope project --project "<cwd>"
     R list --project "<cwd>"        # check: the project rule is in the output
     ```

     A project rule goes into `<store>/project.md` with the {{edit_tool}}, never with a shell
     command or a script (the store path has `github.com` in it): add `` `<rule>` (deny) `` to
     the end of the `- learn rules:` line, comma-separated, or add the line
     `` - learn rules: `<rule>` (deny) `` at the end of the file when it has none. Skip it when
     the line has the rule already. Then run the project `apply` and `list`.
     Write `<rule>` in the devkit rule syntax `Tool(pattern)`: `Bash(<command glob>)`,
     `Read(<path>)` or `Edit(<path>)`; a path that starts with one `/` is the project root. The
     renderer makes a Kiro CLI rule `{capability, match, effect}` from it: `Bash` -> `shell`,
     `Read` -> `fs_read`, `Edit` -> `fs_write`. It prints the harnesses it wrote
     (`harnesses: ...`) and each rule that Kiro CLI cannot express ("no Kiro form"); report
     these. `apply` adds or makes stricter only, keeps every other rule, writes atomically,
     makes a backup next to the file (`<file>.bak-<YYYYMMDD>`, below `~/.kiro`) and stops with
     exit 1 and no change if a file has a form that it does not understand. It never writes a
     Claude Code file: when Claude Code is installed, it prints a `claude plan` for it (the
     rules or lines to add, and the exact edits). Do not make these edits from Kiro CLI: Claude
     Code's own deny rules protect its files only from Claude Code's tools. Report the rules of
     the plan: the next devkit learn run in Claude Code makes the same plan (its rules job ends
     with an `apply` for every scope), or the user adds them by hand. A run from Kiro CLI never
     creates a project file of another harness.
   - **Deny rule.** Global (`~/.kiro/settings/permissions.yaml`): `add --scope global --kind
     deny`, then `apply --scope global`. Project (`~/.kiro/workspace-roots/<sha256(cwd)[:16]>/permissions.yaml`;
     outside the repository; Kiro CLI reads it for the workspace `cwd`): add the rule to
     `project.md` (see above), then `apply --scope project`. A deny rule wins over ask and allow
     rules. Syntax: https://kiro.dev/docs/permissions.md. The agent's file tools cannot write
     these files (same page, "Default behavior"), so no self-protect rule is necessary. If the
     apply command is blocked, do not go around it with another write path: use the last item
     of **Limits**.
{{end}}
{{if:opencode}}
   - **Canonical rules first.** devkit keeps one rule set for every harness. Global deny rules,
     guards and global rule lines go first to `~/.devkit/rules/global.md`; project deny rules go
     to the `learn rules:` line of `<store>/project.md`. Then the renderer writes them into the
     files of every installed harness (OpenCode, and Claude Code when it is on this machine), so
     one rule reaches all of them. Use only these commands (`R` is `python3
     "{{devkit_root}}/hooks/rules.py"`; put each text in single quotes):

     ```bash
     R add --scope global --kind deny --match '<rule>' --date YYYY-MM-DD --cause '<cause>'
     R apply --harness all-installed --current opencode --scope global          # or:
     R apply --harness all-installed --current opencode --scope project --project "<cwd>"
     R list --project "<cwd>"        # check: the project rule is in the output
     ```

     A project rule goes into `<store>/project.md` with the {{edit_tool}}, never with a shell
     command or a script (the store path has `github.com` in it): add `` `<rule>` (deny) `` to
     the end of the `- learn rules:` line, comma-separated, or add the line
     `` - learn rules: `<rule>` (deny) `` at the end of the file when it has none. Skip it when
     the line has the rule already. Then run the project `apply` and `list`.
     Write `<rule>` in the devkit rule syntax `Tool(pattern)`: `Bash(<command glob>)`,
     `Read(<path>)` or `Edit(<path>)`; a path that starts with one `/` is the project root. The
     renderer makes an OpenCode permission rule `{action, resource, effect}` from it: `Bash` ->
     `shell`, `Read` -> `read`, `Edit` -> `edit`. It prints the harnesses it wrote
     (`harnesses: ...`) and each rule that OpenCode cannot express ("no OpenCode form"); report
     these. `apply` adds or makes stricter only, keeps every other rule, key and comment,
     writes atomically, makes a backup next to the file (`<file>.bak-<YYYYMMDD>`, below
     `~/.config/opencode`) and stops with exit 1 and no change if a file has a form that it does
     not understand. It never writes a Claude Code file: when Claude Code is installed, it prints
     a `claude plan` for it (the rules or lines to add, and the exact edits). Do not make these
     edits from OpenCode: Claude Code's own deny rules protect its files only from Claude Code's
     tools. Report the rules of the plan: the next devkit learn run in Claude Code makes the same
     plan (its rules job ends with an `apply` for every scope), or the user adds them by hand. A
     run from OpenCode never creates a project file of another harness.
   - **Deny rule.** Global (the `permissions` list of `~/.config/opencode/opencode.json`, or
     `opencode.jsonc` when that file exists): `add --scope global --kind deny`, then `apply
     --scope global`. OpenCode uses the last rule that matches, so the renderer appends its rules
     at the end. Syntax: https://opencode.ai/docs/permissions. Project (the entry of `cwd` in
     `~/.config/opencode/devkit/rules.json`; outside the repository; the devkit plugin enforces
     it before each tool call, because OpenCode has no project rules file outside the
     repository): add the rule to `project.md` (see above), then `apply --scope project`. If the
     apply command is blocked, do not go around it with another write path: use the last item
     of **Limits**.
{{end}}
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
{{if:claude}}
   - **Hook.** Write a small script `~/.devkit/rules/guards/devkit-guard-<slug>.sh` that reads
     the tool input JSON on stdin, writes the reason (with date and cause) to stderr and exits 2
     to block; it exits 0 in all other cases. Then run `R add --scope global --kind guard --match
     '<tool name>' --script devkit-guard-<slug>.sh --date YYYY-MM-DD --cause '<cause>'` and `R
     apply --harness all-installed --current claude --scope global`. Its `claude plan` creates
     the script in `~/.claude/hooks/` ({{write_tool}}, then `chmod +x`) and adds it to
     `hooks.PreToolUse` in `~/.claude/settings.json` with a `matcher` for the tool name
     ({{edit_tool}}); make both changes. Kiro CLI, when installed, gets the script from the same
     command and runs it through a runner that gives it the same tool names. Prove it: send one sample input to
     `~/.claude/hooks/devkit-guard-<slug>.sh` that must be blocked (exit 2) and one that must
     pass (exit 0). Docs: https://code.claude.com/docs/en/hooks
   - **Rule line.** Use the style of the target file. Keep it to one line where possible: what to do,
     then the incident date and the cause in brackets. Example for `~/.claude/CLAUDE.md`:
     `23. **Force push.** Never force-push a shared branch. (2026-12-07: agent force-pushed main.)`
     For a global rule, run `R add --scope global --kind line --match '<line without its
     number>'` and `R apply --harness all-installed --current claude --scope global`: its
     `claude plan` adds the line to `~/.claude/CLAUDE.md` with the next number (or as a bullet,
     in the style of the file); make that edit. To merge into an existing global line (for
     example, to make it stricter), give the line the same new text with the {{edit_tool}} in
     every file that has it: `~/.devkit/rules/global.md` and the rule file of each installed
     harness (`R harnesses --current claude` prints them): `~/.claude/CLAUDE.md` for Claude
     Code, the devkit block of `<KIRO_HOME or ~/.kiro>/steering/devkit-rules.md` for Kiro CLI.
     Then run `R apply --harness all-installed --current claude --scope global`: it must print
     no change for the line (no `claude plan` for `CLAUDE.md`, no Kiro steering change).
     For a project rule, append the line to `<store>/rules.md`. It is outside the repository: no
     worktree, branch or commit is necessary.
   - **Memory note.** Use the format of the notes that are in the folder: front matter `name`,
     `description`, `metadata.type: feedback`; body with the date, **Why:** and **How to apply:**.
{{end}}
{{if:kiro}}
   - **Hook.** Write a small script `~/.devkit/rules/guards/devkit-guard-<slug>.sh` that reads
     the tool input JSON on stdin, writes the reason (with date and cause) to stderr and exits 2
     to block; it exits 0 in all other cases. Then run `R add --scope global --kind guard --match
     '<tool name>' --script devkit-guard-<slug>.sh --date YYYY-MM-DD --cause '<cause>'` and `R
     apply --harness all-installed --current kiro --scope global`. `<tool name>` is the devkit
     name (`Bash`, `Write`, `Edit`, `Read`, `mcp__<server>__<tool>`), and the script checks the
     devkit names: `tool_name` is `Bash` (not `execute_bash`), and a file path is in
     `tool_input.file_path`. The renderer maps a matcher of plain names to every Kiro CLI tool ID
     of those names (`Write` -> `fs_write`, `fs_append`, `delete_file`; `Bash` -> `execute_bash`;
     `mcp__<server>__<tool>` -> `@<server>/<tool>`); a regex matcher (`(Bash|Write)`, `Bash.*`,
     `.*`) gets a hook with no matcher (every tool), and the runner tests the regex against each
     devkit name of the tool (`str_replace`: `Edit`, `MultiEdit`), as Claude Code does. It
     copies the script to `~/.kiro/devkit/guards/` and adds a PreToolUse hook to
     `~/.kiro/hooks/devkit-guards.json` that runs it through `~/.kiro/devkit/guards/_run_guard.py`
     (it gives the script the devkit names). A matcher that mixes an MCP tool with other tools
     has no Kiro form: the renderer reports it; use one guard per MCP tool. Prove it: run the
     hook `command` from `~/.kiro/hooks/devkit-guards.json` with one sample Kiro input
     (`{"tool_name": "execute_bash", "tool_input": {"command": "..."}}`) on stdin that must be
     blocked (exit 2) and one that must pass (exit 0). Docs: https://kiro.dev/docs/hooks.md
   - **Rule line.** Keep it to one line where possible: what to do, then the incident date and the
     cause in brackets. Example:
     `**Force push.** Never force-push a shared branch. (2026-12-07: agent force-pushed main.)`
     For a global rule, run `R add --scope global --kind line --match '<line>'` and `R apply
     --harness all-installed --current kiro --scope global`: the renderer adds the line as a
     bullet to the devkit block of
     the global steering file `~/.kiro/steering/devkit-rules.md` (front matter `inclusion:
     always`: every Kiro CLI session loads it). To merge into an existing global line (for
     example, to make it stricter), give the line the same new text with the {{edit_tool}} in
     `~/.devkit/rules/global.md` and in the devkit block of `~/.kiro/steering/devkit-rules.md`.
     Then run `R apply --harness all-installed --current kiro --scope global`. When Claude Code
     is installed (`R harnesses --current kiro` names it), its `claude plan` adds the new line
     to the Claude Code rule file; do not edit that file from Kiro CLI. Report the old and the new
     line: the next devkit learn run in Claude Code adds the new line, and the user deletes the
     old one there.
     For a project rule, append the line to `<store>/rules.md`. It is outside the repository: no
     worktree, branch or commit is necessary.
   - **Note.** Kiro CLI has no auto-memory. Append one line to `<store>/notes/feedback.md` (create
     it with the heading `# Feedback notes`): `- YYYY-MM-DD: <what to watch>. Why: <cause>.` If
     the user is unhappy again for the same cause, the next fix is a medium rule line.
{{end}}
{{if:opencode}}
   - **Hook.** Write a small script `~/.devkit/rules/guards/devkit-guard-<slug>.sh` that reads
     the tool input JSON on stdin, writes the reason (with date and cause) to stderr and exits 2
     to block; it exits 0 in all other cases. Then run `R add --scope global --kind guard --match
     '<tool name>' --script devkit-guard-<slug>.sh --date YYYY-MM-DD --cause '<cause>'` and `R
     apply --harness all-installed --current opencode --scope global`. `<tool name>` is the
     devkit name (`Bash`, `Write`, `Edit`, `Read`, `mcp__<server>__<tool>`), and the script checks
     the devkit names: `tool_name` is `Bash` (not `shell`), and a file path is in
     `tool_input.file_path`. The renderer copies the script to `~/.config/opencode/devkit/guards/`
     and adds it to the `guards` list of `~/.config/opencode/devkit/rules.json`; the devkit
     OpenCode plugin runs it before each matching tool call and gives it the devkit names. Prove
     it: send one sample input (`{"tool_name": "Bash", "tool_input": {"command": "..."}}`) on
     stdin to `~/.config/opencode/devkit/guards/devkit-guard-<slug>.sh` that must be blocked
     (exit 2) and one that must pass (exit 0). Docs: https://opencode.ai/docs/plugins
   - **Rule line.** Keep it to one line where possible: what to do, then the incident date and the
     cause in brackets. Example:
     `**Force push.** Never force-push a shared branch. (2026-12-07: agent force-pushed main.)`
     For a global rule, run `R add --scope global --kind line --match '<line>'` and `R apply
     --harness all-installed --current opencode --scope global`: the renderer adds the line as a
     bullet to the devkit block of the global rule file: the user's `~/.config/opencode/AGENTS.md`
     when it exists, else `~/.config/opencode/devkit/global-rules.md`, which the renderer lists in the
     `instructions` key of `opencode.json(c)`. The renderer never creates `AGENTS.md`: while it is
     missing, OpenCode reads the Claude Code global instruction file, and that must stay so.
     Every OpenCode session loads both files. To merge into an existing global line (for example,
     to make it stricter), give the line the same new text with the {{edit_tool}} in
     `~/.devkit/rules/global.md` and in the devkit block of that global rule file. Then run `R apply --harness all-installed --current opencode
     --scope global`. When Claude Code is installed (`R harnesses --current opencode` names it),
     its `claude plan` adds the new line to the Claude Code rule file; do not edit that file from
     OpenCode. Report the old and the new line: the next devkit learn run in Claude Code adds the
     new line, and the user deletes the old one there.
     For a project rule, append the line to `<store>/rules.md`. It is outside the repository: no
     worktree, branch or commit is necessary.
   - **Note.** OpenCode has no auto-memory. Append one line to `<store>/notes/feedback.md` (create
     it with the heading `# Feedback notes`): `- YYYY-MM-DD: <what to watch>. Why: <cause>.` If
     the user is unhappy again for the same cause, the next fix is a medium rule line.
{{end}}
{{if:claude}}
5. **Mark as handled.** For each record, append to `~/.claude/feedback/handled.jsonl`:
   `{"id": "<id>", "handled": "<YYYY-MM-DD>", "strength": "<strength>", "action": "deny|codex-rule|hook|rule|memory|merged|none", "file": "<path>", "cause": "<one sentence>"}`.
{{end}}
{{if:kiro}}
5. **Mark as handled.** For each record, append to `~/.kiro/feedback/handled.jsonl`:
   `{"id": "<id>", "handled": "<YYYY-MM-DD>", "strength": "<strength>", "action": "deny|codex-rule|hook|rule|note|merged|none", "file": "<path>", "cause": "<one sentence>"}`.
{{end}}
{{if:opencode}}
5. **Mark as handled.** For each record, append to `~/.config/opencode/devkit/feedback/handled.jsonl`:
   `{"id": "<id>", "handled": "<YYYY-MM-DD>", "strength": "<strength>", "action": "deny|codex-rule|hook|rule|note|merged|none", "file": "<path>", "cause": "<one sentence>"}`.
{{end}}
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
{{if:claude}}
- **No guess.** If you cannot find what the agent did wrong, do not invent a cause. Use a memory note
  that says what is unknown, and report it.
{{end}}
{{if:kiro,opencode}}
- **No guess.** If you cannot find what the agent did wrong, do not invent a cause. Use a note
  (see **Note**) that says what is unknown, and report it.
{{end}}
- If a guard file cannot be written (for example, a permission rule protects it), add the medium rule
  line instead and report the guard that the user must add.

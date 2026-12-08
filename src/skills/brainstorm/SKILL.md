---
name: brainstorm
description: Use before any creative work or significant changes. Activates on "brainstorm", "let's brainstorm", "deep analysis", "analyze this feature", "think through", "help me design", "explore options for", or when user asks for thorough analysis of changes, features, or architectural decisions. Guides collaborative dialogue to turn ideas into designs through one-at-a-time questions, approach exploration, and incremental validation.
allowed-tools: Read, Write, Edit, Glob, Grep, Bash, Agent, Skill, {{ask}}, EnterPlanMode
---
<!-- Source: umputun/cc-thingz plugins/brainstorm/skills/brainstorm/SKILL.md @ 4dda38e, MIT. Changed: removed custom rules loading; design notes go to the devkit store, never to the repository; the quick plan option no longer routes every code change through exec; added the "Do it now" option for a small change in the session. -->

Research while you explore: Context7 for library, SDK and API docs; Exa for changeable facts and fresh information. Give the source URL.

# Brainstorm

Turn ideas into designs through collaborative dialogue before implementation.

## Process

### Phase 1: Understand the Idea

Check project context first, then ask questions one at a time:

1. **Gather context** - check files, docs, recent commits relevant to the idea
2. **Ask questions one at a time** - prefer multiple choice when possible
3. **Focus on**: purpose, constraints, success criteria, integration points

Do not overwhelm with multiple questions. One question per message. If a topic needs more exploration, break it into multiple questions.

### Phase 2: Explore Approaches

Once the problem is understood:

1. **Propose 2-3 different approaches** with trade-offs
2. **Lead with recommended option** and explain reasoning
3. **Present conversationally** - not a formal document yet

Example format:
```
I see three approaches:

**Option A: [name]** (recommended)
- how it works: ...
- pros: ...
- cons: ...

**Option B: [name]**
- how it works: ...
- pros: ...
- cons: ...

Which direction appeals to you?
```

### Phase 3: Present Design

After approach is selected:

1. **Break design into sections** of 200-300 words each
2. **Ask after each section** whether it looks right
3. **Cover**: architecture, components, data flow, error handling, testing
4. **Be ready to backtrack** if something doesn't make sense

Do not present entire design at once. Incremental validation catches misunderstandings early.

**Design notes.** Usually the design goes to the plan skill as arguments, and no file is necessary.
If you must write design notes to a file, write them to the devkit store, never to the repository
or a worktree, and never commit them:
1. Get the store: `python3 "{{devkit_root}}/hooks/devkitlib.py" project-dir`. Exit 0: stdout
   is the absolute store path (`<store>`). Other exit: devkit is not active; keep the notes in the
   conversation and write no file.
2. Run `mkdir -p <store>/notes` and write `<store>/notes/yyyymmdd-<topic>.md` (absolute path).
3. Give the absolute path to the user and to the plan skill.

### Phase 4: Next Steps

After design is validated, select the plan mode:
- `full` — the default. Use it for a complex or risky task.
- `short` — use it when the brainstorm showed that the task is small (few files, one clear approach, no risky area). Tell the user: "The brainstorm shows that this task is small, so I use the plan skill in short mode."

Then use {{ask_tool}}:

{{if:claude,opencode}}
```json
{
  "questions": [{
    "question": "Design looks complete. What's next?",
    "header": "Next step",
    "options": [
      {"label": "Write plan", "description": "Create the plan in the devkit store (~/.devkit/projects/<key>/plans/) via {{skill:plan}} (full or short mode)"},
      {"label": "Quick plan", "description": "The design is small: write a one-task plan via {{skill:plan}} quick and run {{skill:exec}}"},
      {"label": "Do it now", "description": "Small change (about 30 min or less, clear, not risky): do it in this session, no plan and no exec"}
    ],
    "{{multi_select}}": false
  }]
}
```
{{end}}
{{if:kiro}}
```text
Design looks complete. What's next?
1. Write plan - Create the plan in the devkit store (~/.devkit/projects/<key>/plans/) via {{skill:plan}} (full or short mode)
2. Quick plan - The design is small: write a one-task plan via {{skill:plan}} quick and run {{skill:exec}}
3. Do it now - Small change (about 30 min or less, clear, not risky): do it in this session, no plan and no exec
Reply with the number.
```
{{end}}

- **Write plan**: invoke `{{skill:plan}} full <task>` (or `{{skill:plan}} short <task>` for a small task, see above) to create the plan file. Pass brainstorm context (discovered files, selected approach, design decisions) as arguments so the plan skill has full context without re-asking questions. For a risky change (database migrations, auth, payments or money, deletes; see the routing guide), also run `ask-codex` on the plan before the user approves it.
- **Quick plan**: invoke `{{skill:plan}} quick <task>`. Quick plan runs `{{skill:exec}}` after the plan.
- **Do it now**: do the change in this session, as the routing guide says for a small change: work in a worktree, make the change, run the targeted tests, open a PR. No plan file, no `{{skill:exec}}`.

## Key Principles

- **One question at a time** - do not overwhelm with multiple questions
- **Multiple choice preferred** - easier to answer than open-ended when possible
- **YAGNI ruthlessly** - remove unnecessary features from all designs, keep scope minimal
- **Explore alternatives** - always propose 2-3 approaches before settling
- **Incremental validation** - present design in sections, validate each
- **Be flexible** - go back and clarify when something doesn't make sense
- **Lead with recommendation** - have an opinion, explain why, but let user decide
- **Duplication vs abstraction** - when code repeats, ask user: prefer duplication (simpler, no coupling) or abstraction (DRY but adds complexity)? explain trade-offs before deciding

## Task Tracking

When implementing after brainstorm:
- Track implementation tasks using available task management tools (task lists, plan file checkboxes, or similar)
- Mark each task as completed immediately when done (do not batch)
- Keep user informed of progress through status updates

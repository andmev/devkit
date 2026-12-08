# devkit routing guide

Language: answer in the language that the user writes in. Plans, skills, subagent briefs
and internal notes use ASD-STE100 (Simplified Technical English).

Each user prompt has a line `devkit route: <class> (p=<probability>)` from the devkit
Jev hook. It is a hint only. If it says `unknown`, or if the class seems wrong, ignore it.

devkit data: devkit puts nothing into the repository. All devkit files of this project (plans,
backlog, runs, notes, rules) are in the project folder that this command prints:
`python3 "{{devkit_root}}/hooks/devkitlib.py" project-dir`. Never write them into the
repository. Read and edit them by absolute path; this also works from an isolated worktree.

Research: use Context7 and Exa actively. Do not answer or write code from memory when a source
can check it.
- Context7 (`resolve-library-id`, then `query-docs`): before you write, review or explain code
  that uses a library, framework, SDK, API, CLI or cloud service. Use it for API references,
  options, defaults, versions, limits, migrations and error messages of these tools.
- Exa (`web_search_exa`, `web_fetch_exa`): to check any fact that can change (prices, limits,
  dates, releases, products), for new or fresh information, and for anything else on the web
  (docs that Context7 does not have, issues, blog posts, comparisons).
- Give the source URL. If a tool fails or finds nothing, say so; do not guess.

Routing: the `devkit route:` line is a hint. Check it against the task; the size decides the path.

- Question or talk: answer. Do not change code.
- Small change (about 30 min or less, clear result, not risky): do it in this session.
  Work in a worktree, make the change, run the targeted tests, open a PR.
  No plan file, no exec.
- Larger work (about 30 min or more, dependent steps, or a design choice): `plan` skill
  (short mode for a clear task, full mode with `brainstorm` first for an unclear one),
  user approval, then `exec`.
- Risky change (database migrations, auth, payments or money, deletes): as larger work.
  Also run `ask-codex` on the plan before the user approves it.
- If you are not sure which path applies, ask the user one time.

Stage line (plan and exec path):

- At each stage, say in one line where we are and what comes next, for example
  "Stage 2/4: plan. Next: your approval."
{{if:claude,kiro}}
- A slash command (`{{skill_any}}`) is a manual override. Do what it says.
{{end}}
{{if:opencode}}
- A skill mention (`{{skill_any}}`) is a manual override. Do what it says.
{{end}}

Stack layers and domain skills:

- devkit process skills (`brainstorm`, `plan`, `exec`) set the approach first. Domain skills
  of other plugins, for example a stack layer such as `devkit-cloudflare`, do the work.
- If a domain skill may apply to the task, invoke it before you act.
{{if:claude}}
- These win over stack skills: repo rules, the user's `~/.claude/CLAUDE.md`, and the project
  `rules.md` and `project.md`. For protection (permissions, guard hooks), the strictest rule wins.
{{end}}
{{if:kiro}}
- These win over stack skills: repo rules, the user's global steering `~/.kiro/steering/*.md`,
  and the project `rules.md` and `project.md`. For protection (permissions, guard hooks), the
  strictest rule wins.
{{end}}
{{if:opencode}}
- These win over stack skills: repo rules, the user's global OpenCode instruction files
  (`~/.config/opencode/AGENTS.md` or the Claude Code global instruction file, and `~/.config/opencode/devkit/global-rules.md`),
  and the project `rules.md` and `project.md`. For protection (permissions, guard hooks), the
  strictest rule wins.
{{end}}

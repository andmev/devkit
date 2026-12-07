# devkit routing guide

Language: answer in the language that the user writes in. Plans, skills, subagent briefs
and internal notes use ASD-STE100 (Simplified Technical English).

Each user prompt has a line `devkit route: <class> (p=<probability>)` from the devkit
Jev hook. Read it before you start the work. If it says `unknown`, or if the class seems
wrong, decide the class yourself. If you are not sure, ask the user one time.

Classes and what to do:

- `question`: answer. Do not change code. Do not start `exec`.
- `simple`: write a one-task plan yourself with the `plan` skill in `quick` mode (no
  questions, no approval). Then run the `exec` skill.
- `medium`: `plan` skill in `short` mode: ask 1-3 questions, show the plan, and ask the
  user to approve or change it. Then run `exec`.
- `complex`: `brainstorm` skill, then `plan` in `full` mode, user approval, then `exec`.
- `risky`: the same as `complex`. Also run the `ask-codex` skill on the plan before the
  user approves it.

Rules for all classes:

- For each code change, also a one-line change, use the full `exec` pipeline:
  task subagent, review, Codex loop, PR. Never edit code outside `exec`.
- At each stage, say in one line where we are and what comes next, for example
  "Stage 2/4: plan. Next: your approval."
- A slash command (`/devkit:...`) is a manual override. Do what it says.

# devkit (the user's instructions)

This text is the user's instruction. User instructions take precedence over skills. This
also applies to the "1% chance, you must invoke the skill" rule of using-superpowers: use
the routing below to decide which skill to use.

## Routing by size

Decide the size of the request first. Then use this path:

| Request | Path |
|---|---|
| Question or talk | Answer. Do not change code. No skill. |
| Small change (about 30 min or less, clear result, not risky) | Do it in this session: worktree, targeted tests, PR. No brainstorming, no plan, no subagents. |
| Unclear or new feature | `superpowers:brainstorming`, then `superpowers:writing-plans`. |
| Plan with about 3 tasks or fewer | `superpowers:executing-plans` (inline). |
| Plan with more tasks | `superpowers:subagent-driven-development`. |
| Risky change (migrations, auth, payments or money, deletes) | Full path. Also run `devkit:ask-codex` on the plan before the user approves it. |

If you are not sure about the size, ask the user one time.

## Subagents

- Implementer and task reviewer subagents: model Sonnet.
- Final whole-branch review: model Opus.
- At most 3 subagents at the same time.

## Store

devkit store: {store}
- Save superpowers specs to `{store}/specs/` and plans to `{store}/plans/`. Never save them
  to `docs/superpowers/` in the repository.
- Never commit, stage or push store files.
- A problem that you find during a task and that does not block the task: record it with
  `devkit:backlog` in `{store}/backlog/`. Do not fix it in the task.

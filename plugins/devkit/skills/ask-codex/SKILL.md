---
name: ask-codex
description: Ask OpenAI Codex (codex CLI, read-only) for a second opinion on a plan, a diff, or a hard bug. Use when the user says "ask codex", "check with codex", "codex review"; before the user approves a plan for a risky change (migrations, auth, payments or money, deletes) or a large plan (more than 3 tasks), also when it is not risky; on the diff of a large change before you say that it is ready; or when you are stuck after 4 or more failed attempts at a fix. Codex analyzes; you implement.
---

# Ask Codex

Codex reads the project in read-only mode and gives findings. It never changes files. You
decide what to do with each finding.

## When

- The user asks for it.
- A risky change: run it on the plan before the user approves the plan.
- A large plan (more than 3 tasks, also when it is not risky): run it on the plan before the user
  approves it and before the task issues are made. A fresh Opus subagent (description starts
  "Plan review:") reviews the same plan.
- A large change (a feature, several tasks, hooks, skills, shared rules): run it on the diff before you
  say that the change is ready. A fresh Opus subagent reviews the same diff.
- In both cases give the Opus reviewer the `Limits` paragraph and the measurement paths of the brief template too.
- You are stuck: 4 or more failed attempts at the same bug.

Codex is slow (2 to 5 minutes). Do not use it for a small change (a large plan is not one).

## Limit: 2 rounds

One round = one Codex run and your fixes. Do at most 2 rounds for the plan and 2 rounds for the
diff of one change. After round 2 of each, stop. Put the open findings into the final report or record them with `devkit:backlog`.
Do not start round 3, also if Codex finds new things. Did round 2 lead to large fixes? Let a fresh Opus
agent check them, or say "not reviewed after the last fixes" and leave the decision to the user.

## Run

1. Get the store path from the line `devkit store: <path>` of your session context. If there
   is no store, use the scratchpad folder for the output file.
   `<name>` below is `codex-<YYYYMMDD-HHMMSS>`, for a review of a plan `codex-plan-<YYYYMMDD-HHMMSS>`: by this
   name the Stop hook knows that it is no review of the diff. Write the name out, without a shell variable.
2. Write the brief (template below) to `<store>/runs/<name>-brief.md` with
   the Write tool. Pass it as `"$(cat <file>)"`: a brief typed into the command line runs
   its backticks as shell commands.
3. Run in the background with the Bash tool (`run_in_background: true`):

```bash
timeout -k5s 600 codex exec -s read-only -C "<repo root>" --skip-git-repo-check \
  -o "<store>/runs/<name>.md" "$(cat "<brief file>")" < /dev/null
```

   The `< /dev/null` is needed: with a prompt as argument, `codex exec` also reads stdin, and the
   stdin of a background shell can stay open for ever.
   No `timeout` on this computer (older macOS)? Leave it out and check the run after 10 minutes.
4. Wait for the completion notice. Do not poll with sleep. A run normally takes 2 to 5 minutes. After 10
   minutes `timeout` ends it (exit status 124 or 137): start it one more time. A stopped run is not a round. If the
   second run also stops, continue without Codex and say so. Stop only your own run (its task id, in Rex your
   own pane). Never `pkill codex`: other sessions and the user run Codex too.
5. Read the `-o` file. It holds the last message of Codex.

### In Rex

When `REX_BLOCK` is set, run Codex in a split pane below yours, so the user watches it next
to the chat. Replace step 3 with these two commands (`devkit-rex-run` is the full path from
the `## Rex` section of your session context):

```bash
rex split -b "$REX_BLOCK" --split=below --ratio 30 --focus=false --keep-open \
  --label codex-<topic> --json -- devkit-rex-run codex "Codex review" -- \
  codex exec -s read-only -C "<repo root>" --skip-git-repo-check \
  -o "<store>/runs/<name>.md" "$(cat "<brief file>")"
rex wait <block> --for 10m --json    # Bash tool, run_in_background: true
```

- Save `.block_ids[0]` (the new pane) from the first command. Run it in the foreground:
  it returns at once.
- If a split of yours is still open, use a tab instead: `rex window new codex-<topic>
  -c "<repo root>" --keep-open --focus=false --json -- <same command>`; save `.window_id`
  and `.block_ids[0]`.
- `rex wait` ends when Codex ends and exits with its status. Did it give up after 10 minutes? Close your pane
  (`rex block close <block>`). Check that it is closed (`rex block ls`), then start one more time. Steps 4 and 5 stay the same.
- After you read the `-o` file, close the pane: `rex block close <block>` (or
  `rex window close <window_id>` for a tab). If the run failed, keep it open for the user
  and say so.
- If the first command fails or times out, first look for the pane (`rex block ls`): it may
  have started. Only if there is none, use the background Bash run above.

If `codex` is not on PATH or the run fails, say so and continue without it. A large change then has only
one review: say that, do not say that it is ready. A large plan then has only one review too: say that before
the approval, the user decides.

## Brief template

```text
You review <a plan | a diff | a bug> in <repo root>. Read-only: do not change files.

Target: <plan file path | `git diff <base>...HEAD` | bug: symptom, what was tried>.
Goal of the change: <one or two sentences>. Measurements and logs: <paths, or none>.

Threat model: personal local tool, one user. No concurrent writers. No attacker in the
user's home folder. Do not report races between two writers, symlink attacks in the home
folder, or unusual file encodings that no person writes.

Limits: for each limit (tokens, money, time, size) that the target adds, changes or newly loads, look in the
target and in the logs that the brief names for a check with the real counter on the largest real case, and that the last step of a
chain still has room for its whole output. A plan: a task that does this check before the limit is relied on is enough.
No such check, only an own estimate or made-up test data: a finding. MAJOR when a real case can reach the
limit and then fails, loses its result or passes the limit unseen (CRITICAL as defined below), else MINOR.

Severity:
- CRITICAL: normal use breaks, data is lost, or a protection is silently removed.
- MAJOR: a real case that a normal user meets gives a wrong result.
- MINOR: everything else.

Reply: one line per finding: SEVERITY: file:line - problem - the case that shows it.
At most 10 findings, most severe first. If nothing is CRITICAL or MAJOR, say so.
```

## After the run

1. Check each CRITICAL and MAJOR finding against the code yourself. Codex can be wrong.
2. Fix the real ones (with a test first when it is code).
3. Report to the user in short: per finding one line: real or not, fixed or open.
4. Round 2 only if round 1 had a real CRITICAL or MAJOR finding, or if the plan or the diff changed much after it.

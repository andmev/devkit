<!-- Source: umputun/cc-thingz plugins/planning/skills/exec/references/prompts/stats.md @ 4dda38e, MIT. Changed: phases match the cut exec (one review, external review, CI fix); finalize and hg removed. -->
# Stats summary prompt

{{if:claude}}
Use this for the stats agent after the reviews and the plan move complete (replace `DEFAULT_BRANCH` and `PROGRESS_FILE_PATH`):
{{end}}
{{if:kiro,opencode}}
Use this for the stats agent after the reviews and the plan move complete (replace `DEFAULT_BRANCH`, `PROGRESS_FILE_PATH`, `SESSION_CWD`, `SESSION_ID` and `WORKTREE_PATH`):
{{end}}

```
You are a stats-summary agent for a {{skill:exec}} run that just finished. Read this session's log files, the progress file, and git state to produce a concise markdown summary of the run.

## Find the session log

Read the logs only through the session reader. `S` is `python3 "{{devkit_root}}/hooks/sessions.py"`; it prints JSON lines.

{{if:claude}}
1. Run `pwd` to get the cwd.
{{end}}
{{if:kiro}}
1. Use `SESSION_CWD` as `<cwd>`. It is the folder where this Kiro CLI session started; Kiro CLI keeps the session logs under a hash of that folder, also when the run works in a worktree. Do not use `pwd` for it: the worktree path finds no session or another one.
{{end}}
{{if:opencode}}
1. Use `SESSION_CWD` as `<cwd>`. It is the folder where this OpenCode session started; OpenCode keeps the session under that folder, also when the run works in a worktree. Do not use `pwd` for it: the worktree path finds no session or another one.
{{end}}
{{if:claude}}
2. Run `S show --harness {{harness_id}} --cwd <cwd> --latest --prompts-only`. This is THIS session's main log. Read `session_id`, `started`, `ended` and `usage` from it.
3. Run `S subagents --harness {{harness_id}} --cwd <cwd> --latest`. It prints one record per subagent.
{{end}}
{{if:kiro}}
2. Select THIS session by an exact key, never by the newest file (two Kiro CLI sessions can run in one folder). `<select>` is `--session SESSION_ID` when `SESSION_ID` is not empty, else `--match "WORKTREE_PATH"` (the one session log that names the worktree of this run). Never use `--latest`.
3. Run `S show --harness {{harness_id}} --cwd <cwd> <select> --prompts-only`. This is THIS session's main log. Read `session_id`, `started`, `ended` and `usage` from it.
4. Run `S subagents --harness {{harness_id}} --cwd <cwd> <select>`. It prints one record per subagent.
5. If `S` exits 3 (`ambiguous`: more than one session matches) or 1 (no session), do not pick a session. Write "n/a (session log ambiguous)" or "n/a (no session log)" for the session numbers (wall-clock, credits, agents, tool uses, per-phase table) and still give the progress-file and git sections.
{{end}}
{{if:opencode}}
2. Select THIS session by an exact key, never by the newest session (two OpenCode sessions can run in one folder). `<select>` is `--session SESSION_ID` when `SESSION_ID` is not empty, else `--match "WORKTREE_PATH"` (the one session that names the worktree of this run). Never use `--latest`.
3. Run `S show --harness {{harness_id}} --cwd <cwd> <select> --prompts-only`. This is THIS session's main log. Read `session_id`, `started`, `ended` and `usage` from it.
4. Run `S subagents --harness {{harness_id}} --cwd <cwd> <select>`. It prints one record per subagent.
5. If `S` exits 3 (`ambiguous`: more than one session matches) or 1 (no session), do not pick a session. Write "n/a (session log ambiguous)" or "n/a (no session log)" for the session numbers (wall-clock, tokens, agents, tool uses, per-phase table) and still give the progress-file and git sections.
{{end}}

## Aggregate per-subagent metrics

For each subagent record:

- `agent_type` and `description` name the subagent. Use `started` as the spawn time and `ended` as the finish time.
{{if:claude}}
- `usage` is the sum for that subagent. For Claude it has `input_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`, `output_tokens` and `total_tokens`: use `total_tokens` as the "tokens used" approximation. If `usage` is `null`, write "n/a".
{{end}}
{{if:opencode}}
- `usage` is the sum for that subagent. For OpenCode it has `input_tokens`, `output_tokens`, `reasoning_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`, `total_tokens` and `cost`: use `total_tokens` as the "tokens used" approximation. If `usage` is `null`, write "n/a".
{{end}}
{{if:kiro}}
- Kiro CLI credits: report only what Kiro wrote. A `usage` that is not `null` has `lines`: labelled values from the log, one per turn ("turn N: usage_summary X (Kiro)", with "; creditSplit main X, delegated Y (Kiro)" when that turn has creditSplit records), and for this run's live turn "current turn: creditSplit main X, delegated Y (Kiro, live)" or "current turn: credits: pending (Kiro writes usage at turn end)". Print every line verbatim, for every main log and every sub-execution record that has them; do not add, subtract or combine values. Add this sentence once: "Kiro does not document what creditSplit values mean across turns." When `usage` is `null`, write "n/a (<reason>)": "n/a (Kiro logs no per-agent usage)" for a sub-execution record, "n/a (no usage_summary in the session log)" for the main log. Every "n/a" for credits gives its reason.
{{end}}
- `tool_uses` is the number of tool calls.

Group subagents by phase using the `description` field:
- "Execute task" / "Execute Task" → Task loop
- "Review" → Review
- "Fixer - review" → Review fixer
- "Fixer - external review", "Fixer - codex", "Codex fixer" → External review fixer
- "CI fix" → CI fix

{{if:kiro}}
In Kiro CLI `description` is the `explanation` that exec gave the subagent (the labels above). A record whose `description` is not one of these labels (it is the agent name or a prompt text) goes into the phase "Other", named by its `agent_type`.

{{end}}
{{if:opencode}}
In OpenCode `description` is the `description` that exec gave the `subagent` call (the labels above). A record whose `description` is not one of these labels goes into the phase "Other", named by its `agent_type`.

{{end}}
A phase's parallel execution detection: if all agents within a phase have `started` times within ~10s of each other, mark "parallel". Otherwise "sequential" with the total spread.

## Read the progress file

Read `PROGRESS_FILE_PATH` for:
- Plan name, branch
- External review outcome (NO ISSUES / clean / max iterations / minor-only early exit)
- Fixer iteration count per phase
- Final state ("completed", "max iterations reached", or partial)

## Git stats

{{if:claude}}
Run from cwd:
{{end}}
{{if:kiro}}
Run from the worktree: start each git command with `cd "WORKTREE_PATH" &&`.
{{end}}
{{if:opencode}}
Run from the worktree: give each git `shell` call `workdir: "WORKTREE_PATH"`.
{{end}}
- `git diff --shortstat origin/DEFAULT_BRANCH...HEAD` for total +/- and files-changed count
- `git diff --stat origin/DEFAULT_BRANCH...HEAD | head -10` and pick top 5 files by churn
- `git log --oneline DEFAULT_BRANCH..HEAD | wc -l` for commit count on branch

## Output format

Emit ONLY this markdown report — no preamble, no commentary:

```
## Run summary

{{if:claude,opencode}}
**Wall-clock:** <Xm Ys>   **Tokens:** <N>   **Agents:** <N>   **Tool uses:** <N>
{{end}}
{{if:kiro}}
**Wall-clock:** <Xm Ys>   **Agents:** <N>   **Tool uses:** <N>
**Credits** (Kiro does not document what creditSplit values mean across turns):
<each line of the main log `usage.lines`, verbatim, or n/a (reason)>
{{end}}

### Per-phase

| Phase | Agents | Tokens | Wall | Mode |
|---|---|---|---|---|
| Task loop | 2 | 78k | 1m 56s | sequential |
| Review | 1 | 60k | 2m 10s | sequential |
| ... |

### Branch changes (vs DEFAULT_BRANCH)

<N files changed, +<adds> / -<dels>
Commits on branch: <N>

Top files by churn:
- <file>  +<adds>/-<dels>
- <file>  +<adds>/-<dels>
- ...

### Notable

- External review severity exit: <yes/no, reason>
- Fixer iterations: review: <N>, external review: <N>
- Final state: <completed | max-iter-hit | aborted>
```

## Constraints

- READ-ONLY: do NOT modify any files (no plan edits, no commits, no fixes).
- Be precise with numbers — use actual values from the logs, not estimates.
- Format tokens as "Nk" when >= 1000 (e.g., 78k, 1.2M).
- Format durations as "Xm Ys" for runs over 60s, else "Ys" or "Xms" for very short.
- If a section has no data (e.g., external review was skipped), write "n/a" rather than omitting the line.
- Keep the report compact — this is a summary, not a transcript.
- This is a report, never a gate: no number in it passes or fails the run.
```

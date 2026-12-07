<!-- Reference rules: quality. Not loaded by default. Read when a task needs it (devkit D26). Source: andmev/dev-kit v1 plugins/kit/skills/quality/SKILL.md @ origin/main; built from agency-agents, wshobson/agents, anthropics/knowledge-work-plugins, anthropics/claude-quickstarts, addyosmani/agent-skills. -->

# Engineering quality — review and gate rules

Severity: CRITICAL / MAJOR / MINOR, as in the devkit exec review.

## 1. Review discipline

- Quote the exact line of code for each finding. Give `path:line`.
- Before you report a finding, check the callers, the guards and the tests. If one of them rules
  the defect out, drop the finding.
- Name the failing input or the failing state. A finding without one is a guess.
- Label each finding: `regression` (this change adds it) or `base defect` (the base branch has
  it). Check with `git show <base>:<path>`. Label a base defect in the finding. The verifier
  gives `pre-existing` and the review skill records it with the devkit `backlog` skill. A reviewer does not record
  it. Do not mix it into the fix list.
- Zero findings is a valid result. Write `Findings: 0`. Never invent a finding to fill a report.
- Before you run a probe, check that HEAD is the reviewed ref and that no tracked file is
  modified (`git status --short --untracked-files=no` is empty). Never clean, stash or reset the
  checkout.
- Report only defects in the changed lines, or defects that the change makes reachable.
- Do not report what a linter or formatter owns.
- Use severity CRITICAL / MAJOR / MINOR. Do not add scores.

## 2. Bug checklist

Check each item against the changed code.

- Boundaries: `>` against `>=`, `<` against `<=`, first and last item, empty list, one item.
- Falsy values: `0` and `""` treated as missing (`if (!x)`, `x || default`). Use `??` or an
  explicit `=== undefined` check.
- Units: seconds against milliseconds (`Date.now()`, `exp`, TTL, `setTimeout`). Check both
  sides of each comparison.
- Read-modify-write without a transaction or an atomic statement (`UPDATE ... SET n = n + 1`,
  one batch of statements in a transaction). Two requests can interleave.
- Two callers that race an `INSERT` after a `SELECT`: add a `UNIQUE` constraint and handle the
  conflict (`ON CONFLICT`). A check-then-insert is not safe.
- Claim races: two processes take the same job or the same code. The claim must be one atomic
  statement that checks the old state.
- Partial failure: when step 2 of 3 fails, the data must stay consistent. Look for a write, then
  a call that can fail, then a second write. Test the real boundary, not a mock of it.
- Empty `catch`, a `catch` that only logs and returns success, a promise with no `await`.
- Error propagation: the caller must see the failure. A wrapped error must keep its cause.
- Jobs and loops: one bad record must not stop the batch (log it and continue), and must not
  vanish (count it, mark it, keep it for retry). The job result must show the failures.
- Input: null, undefined, empty string, very long input, negative number, number overflow, wrong
  type from JSON, Unicode.
- Retry or webhook replay: a second delivery must not duplicate the effect. See `idempotency.md`.
- Contract change: grep every caller of a changed signature, return shape or column.

## 3. Simplicity

- Change size: about 100 lines is fine. About 300 needs review in parts. About 1000 must split.
- Refactor and feature in one change: ask to split into two changes.
- Do not write "this is complex". Name the structural fix: extract, inline, merge, delete.
- Name the existing helper when the change duplicates code.
- After a refactor, list the orphaned code (unused exports, files, helpers). Ask before you
  delete it.
- Option or layer "for later" that the spec does not ask for: report it.
- Use `minor` for most simplicity findings. Use `major` only when the complexity hides a defect.

## 4. Merge findings across reviewers

- Same `file:line` (±2) and same defect: one entry. Keep every source.
- The highest severity from any source wins.
- Two or more reviewers on one defect: rank it higher.
- Severity floors:
  - exploitable security defect: at least `critical`;
  - performance defect on a hot path: at least `major`;
  - changed critical path with no test (money, auth, data write, migration): at least `major`.
- A reviewer that failed is noted in the merged file. Never hide it.

## 5. Final gate

- Default verdict is `NEEDS WORK`. Change it to `READY` only with evidence for every criterion.
- A report with zero issues from a reviewer or an agent is a red flag. Check that the reviewer really
  read the diff.
- Assertion is not proof. "Tests pass" needs the command and the result. "Works in the UI" needs
  the real user path and the console output.
- Write a table, one row per requirement:

  | Requirement (quoted from spec) | Evidence observed (command, output, file) | Gap |
  |---|---|---|

- `NOT TESTED` means no evidence exists. It is not `FAIL`. Keep the two apart. A required
  criterion that is `NOT TESTED` keeps the verdict at `NEEDS WORK`.
- Do not invent issues to look strict. A criterion with evidence is a pass.
- Fix attempts fix only the listed findings. Do not widen the scope in a fix round.

## Review checklist: bugs

- Each finding quotes the line and names a failing input.
- Callers, guards and tests checked; ruled-out findings dropped.
- Section 2 walked item by item on the changed code.
- Regression and base defect labelled apart.
- `Findings: 0` written when nothing remains.

## Review checklist: simplicity

- Change size judged; refactor split from feature.
- Each finding names a concrete structural fix or an existing helper.
- Orphaned code listed, not deleted.
- No style findings that a linter owns.

## Checklist for the verifier

- Open the code, the caller and the test for each finding.
- Check `git show <base>:<path>` for a base defect.
- Before a probe: HEAD = reviewed ref, no tracked file modified.
- Reject with `path:line` proof. Confirm only with a triggering input.
- Apply the severity floors from section 4.

Sources: see sources.md.

# Backlog: types and order

## Labels

Run `gh label list -R <owner>/<repo> --limit 200`. Type and area labels that the issues use already stay
as they are (`UI`, `type:spike`). The priority labels, `needs-me`, `in-progress` and `in-review` always
have these names: `next.jq` reads them. Create a missing label before you use it:
`gh label create <name> -R <owner>/<repo> --color <hex> --description "<meaning>"`.
Colors: p0 B60205, p1 D93F0B, p2 C5DEF5, needs-me FBCA04, in-progress 1D76DB, in-review 5319E7.

## Types

Give each issue exactly one type label. The type says what the result is and what proves it. When you
create a label, use the text of "Use it when" as its description.

| Label | Use it when | Proof in "Done when" | Commit | Color |
|---|---|---|---|---|
| `type:bug` | something that worked, or was promised, is wrong | a test that failed before the fix | `fix` | D73A4A |
| `type:feature` | the user can do something new | a test of the new behavior | `feat` | 0E8A16 |
| `type:enhancement` | something that exists becomes better for the user | a test of the changed behavior | `feat` | A2EEEF |
| `type:integration` | the main work is a connection to another system (API, service, device) | one real call to its test environment, and its error case | `feat` | 0052CC |
| `type:performance` | the same behavior, faster or with less memory | the number before and after | `perf` | FF9F1C |
| `type:security` | a weakness or a missing protection | a test that the attack fails | `fix` | 8B0000 |
| `type:technical-debt` | the code becomes simpler, the behavior stays the same | the existing tests pass | `refactor` | D4C5F9 |
| `type:testing` | tests for behavior that exists already | the new tests fail when the behavior breaks | `test` | BFD4F2 |
| `type:documentation` | only text for people changes | the text matches the code; commands were run | `docs` | 0075CA |
| `type:chore` | dependencies, configuration, build, CI, deployment | the pipeline passes | `build`, `ci`, `chore` | EDEDED |
| `type:research` | the answer is not known; the result is a decision, not product code | the answer with its sources, in a comment | none | C2E0C6 |

- Two types fit: take the main result. Wrong behavior is always `type:bug`, also when the fix is large.
- No access to the other system yet (no key, no account): the task ends with the error case, and a
  `needs-me` task after it makes the real call.
- Two results of different types are two issues with "blocked by" (research first, then the feature).
- Tests and documentation of a feature belong to the task of the feature. They are not separate tasks.
- A parent has the type of the whole result. Its sub-issues have their own types.
- Commit: use the style of the repository. The column helps only if it uses Conventional Commits.
- Do its open issues use other type labels (`bug`, `UI`) and no `type:*`? Then continue with those, and
  take a `type:*` label only for a type that is missing. Else use `type:*`, also next to old issues
  with `bug`. Never put both `bug` and `type:bug` on one issue.
- Do not set the issue type of GitHub (Task, Bug, Feature): it has too few values, and only the owner
  of the account can add more.

## Order in the titles

The issue number (`#31`) shows when an issue was created, not when to do it. The code in the title shows
the order:

```text
#30  E2: Customers pay by card
#33  E2.1: Save the payment in the database
#31  E2.2a: Connect the payment service        same number, a and b: at the same time
#34  E2.2b: Show the payment form
#32  E2.3: Send the receipt
```

- Parent: `E<n>: <result>`. Take the next free number: look at open and closed issues with
  `gh issue list -R <owner>/<repo> --state all --limit 1000 --json title --jq '.[].title | select(test("^E[0-9]+:"))'`.
- Sub-issue: `E<n>.<step>: <verb> <result>`. Tasks with the same step number and a letter can run at the same time.
- One issue without a parent has no code: it can be done at any time. If single issues need an
  order, give them a parent.
- A repository that has its own codes (`M1.1.2.a:`) continues them.
- The title says the result in at most about 60 characters. No type, priority or file name in it.

Three things must say the same: the code, "blocked by" and the position in the sub-issue list. So a task
is blocked by the tasks with the number before it. No reason to wait? Then give both the same number
and letters.

## Check the tree

Read the parent back (`gh issue view <P> -R <owner>/<repo> --json subIssues`) and compare it with the
plan. Show the user the tree: number, title, blocked by. Write `Issue: #N` under each task in the plan.
The session that controls the plan keeps the issues current (not its subagents): a task that is
complete in the ledger = its sub-issue closed. After a resume, compare the ledger with the issues first.

## Add or move a task

The task sub-issues of a large plan (more than 3 tasks) wait until both plan reviews ran (or the user
accepted one) and the user approved the plan: a task of a plan that is not reviewed yet gets no issue (also a task added to an
existing parent). One small task added to a plan that was
reviewed already, or that has at most 3 tasks with it, needs no review; more of them, or one that changes
the design, do.

A new task comes between two others, or #31 must be done before #30:

1. Find the place: after each task whose result it needs, before each task that needs it. Rename only
   the open issues whose code changes: `E2.2` becomes `E2.3`, or, if the new task can run at the same
   time, `E2.2` becomes `E2.2a` and the new one is `E2.2b`. Closed issues keep their code. For parents:
   rename the parent and its open sub-issues. Add a new task to the plan file too.
2. Correct "blocked by": `gh issue edit N -R <owner>/<repo> --title "<code>: <text>" --add-blocked-by <A> --remove-blocked-by <B>`.
3. Move the task in the list of the parent (both ids are the `id` from `gh api repos/<owner>/<repo>/issues/N -q .id`):
   `gh api -X PATCH repos/<owner>/<repo>/issues/<P>/sub_issues/priority -F sub_issue_id=<id> -F after_id=<id of the task before it>`
4. Run "What is next". The group `Fix the order:` must be gone.

Codes can change, so commits, branches, comments and plans name an issue only by its number (`#31`).

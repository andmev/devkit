---
name: backlog
description: Read, add, work and close deferred-work items of the project in the devkit store (<store>/backlog/, one file per item, outside the repository). Use when the user says "backlog", "add to backlog", "what is on my backlog", "work the backlog", "clean up the backlog". Use it by yourself when a task finds a problem that is not related to the task and does not block it, and when the session context or Jev says that problems the user reported wait in the inbox.
---

# Backlog

The backlog holds real work that is not done now: a defect that the current change did not
make, an idea worth keeping, a fix that is too large for the current task. It never blocks
anything.

## The store

Find the line `devkit store: <path>` in your session context. The backlog folder is
`<path>/backlog/`. Always use absolute paths.

If the context has no such line, say "no devkit store for this folder" and write nothing.

The store is not in git. Never stage, commit or push an item file. Never write
`docs/backlog/` or another file in the repository.

## Item format

File: `<store>/backlog/<slug>.md`. The slug names the problem, not the file where it is
(`reopen-ignores-last-window.md`).

```markdown
---
worth: later
where: internal/window/library.go:537
added: 2026-12-09
---
# reopen ignores the last frontmost window

Two to five sentences: what is wrong, how it shows, why it was not fixed now.
```

- `worth`: `yes` (fix it), `later` (not sure yet), `no` (keep only as a record).
- `where`: file and line, or a short place name.
- `added`: the date when the item was made.

## Add

1. List `<store>/backlog/`. If an item has the same slug or the same problem, do not add a
   second one. Add one line to the body of the existing item (date and new fact).
2. Else write the new file with the Write tool.
3. Report one line: absolute path and title.

**By yourself during a task:** when you find an unrelated problem that does not block the
task, add the item and continue the task. Do not stop and do not ask. A problem that blocks
the task is fixed in the task, not recorded.

## Inbox

The Jev hook appends each problem that the user reports (a bug, something that does not
work) to `<store>/backlog/inbox.jsonl`: one JSON object per line with `ts`, `cwd`, `prompt`
(secrets removed), `harness`, `p`.

1. Read the inbox. For each line: if the problem is fixed now (in this session, or the code
   shows it), skip it. If it is a duplicate of an item, add one line to that item. Else add
   an item (see Add), `worth: yes`, the user's words in your own short sentences.
2. Then empty the inbox: write it with the Write tool and empty content.
3. Report one line per line of the inbox: added (path), merged or skipped, and why.

## List

Read all items. Show a table sorted by `worth` (`yes`, then `later`, then `no`), then by
`added`: slug, worth, title, where. Do not show the bodies unless the user asks.

## Work one item

1. Read the item. Check that the problem still exists (read the code at `where`).
2. If it does not exist any more, say so and close the item.
3. Else do the work by the normal routing (small change in the session, larger work through
   a plan).
4. When the fix is merged or the user accepts it, close the item.

## Close

Delete the item file. Report one line: the slug and why it is closed (fixed in PR #N, no
longer exists, user decision).

## Clean up

Read all items. For each item: check that the problem still exists. Propose to close the
items that are fixed or that are `worth: no` and older than 90 days. Close only the items
that the user confirms.

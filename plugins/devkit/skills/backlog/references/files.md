# Backlog: public repository, inbox, files

## Public repository

Everybody can read its issues and comments. By yourself, write a file, not an issue. At the end of the
task show the title and the body, and ask one time if it can be a public issue. After a yes,
create the issue and delete the file. The same for the issues of a plan: ask one time for all.
A comment with new facts also needs a yes; labels, `Claimed: <branch>` and links to pushed commits do
not. A security problem or a private detail stays a file.

## Inbox

The Jev hook appends each problem that the user reports to `<store>/backlog/inbox.jsonl`: one
JSON object per line with `ts`, `cwd`, `prompt` (secrets removed), `harness`, `p`.

Jev can add a line while you work, so never clear the live file.

1. If `inbox-work.jsonl` exists there, a session stopped before the end: do its lines first. Then
   rename `inbox.jsonl` to `inbox-work.jsonl`.
2. For each line: if the problem is fixed now, skip it. Else add it (SKILL.md, "Add one issue")
   as `type:bug`, in your own short sentences.
   After an interruption, search first: the issue can exist already.
3. When all lines are done, delete `inbox-work.jsonl`.
4. Report one line per line of the inbox: added, merged or skipped, and why.

## Files

One file per item: `<store>/backlog/<slug>.md` (absolute path, Write tool). The slug names the
problem. The first lines are `---`, `worth: yes|later`, `where: <file:line>`, `added: <date>`,
`---`, `# <title>`, then two to five sentences. Close = delete the file. Do not make files for the
tasks of a plan: the plan has them.

The store is not in git. Never commit an item file or write `docs/backlog/` in the repository.

If files wait in the store and issues can be used now, create the issues (`worth: later` gets
`priority:p2`). Delete a file only after you read its issue back. Public repository: ask first.

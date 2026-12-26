# Backlog: public repository, inbox, files

## Public repository

Everybody can read its issues and comments, so they need one yes of the user:

- The project rules have the line `backlog: issues`: that is the yes. Do not ask.
- New work: ask together with the approval of the plan. The yes is for the parent, its sub-issues and
  their comments. Until then, and after a no, the plan file holds the tasks and their state.
- A problem that you find: write a file. At the end of the task show the title and the body and ask one
  time. After a yes, create the issue and delete the file.
- Always a file, also with a yes: a security problem, a private detail, a name of a customer.

## Repository of another owner

`<owner>` is another account, also when you are an admin there: other people see the issues and get
notifications. With `backlog: issues` in the project rules, use issues. Without it, use files and ask
one time, at the end, if this repository can have issues. After the answer add `backlog: issues` or
`backlog: files` to `<store>/rules.md`, so that nobody asks again.

## Inbox

The Jev hook appends each problem that the user reports to `<store>/backlog/inbox.jsonl`: one
JSON object per line with `ts`, `cwd`, `prompt` (secrets removed), `harness`, `p`.

Jev can add a line while you work, and another session can sort at the same time. So never clear the
live file, and work only on a file that you renamed yourself.

1. Rename it to a new `inbox-<time>.jsonl` that cannot replace a file, and set its time to now (one command
   for each file): `f="inbox-$(date +%Y%m%d-%H%M%S)-$$-$RANDOM.jsonl"; mv -n inbox.jsonl "$f" && touch "$f"`. An `inbox-*.jsonl` that is older than one
   hour is from a session that stopped: rename it in the same way and do it too.
2. For each line: if the problem is fixed now, skip it. Else add it (SKILL.md, "Add one issue")
   as `type:bug`, in your own short sentences.
   After an interruption, search first: the issue can exist already.
3. When all lines are done, delete your renamed file.
4. Report one line per line of the inbox: added, merged or skipped, and why.

## Files

One file per item: `<store>/backlog/<slug>.md` (absolute path, Write tool). The slug names the
problem. The first lines are `---`, `worth: yes|later`, `where: <file:line>`, `added: <date>`,
`---`, `# <title>`, then two to five sentences. Close = delete the file. Do not make files for the
tasks of a plan: the plan has them.

The store is not in git. Never commit an item file or write `docs/backlog/` in the repository.

If files wait in the store and issues can be used now, create the issues (`worth: later` gets
`priority:p2`). Delete a file only after you read its issue back. Public repository: ask first.

---
name: backlog
description: Read, work, and maintain a project's deferred-work items in the devkit store ~/.devkit/projects/<key>/backlog/, one file per item, outside the repository. Use when the user says "backlog", "check backlog", "what's on my backlog", "work the backlog", "address the backlog", "add to backlog", "clean up backlog", or when a review or task produced items that are real but not being fixed now. Use it by yourself when a task finds a problem that is unrelated to the task and does not block it. Owns the item format and the create-then-delete lifecycle.
allowed-tools: Read, Edit, Write, Bash, Grep, Glob, {{ask}}
---
<!-- Source: umputun/cc-thingz plugins/workflow/skills/backlog/SKILL.md @ 4dda38e477f32c5fbb42de71e36e3431668157b4, MIT. Changed: /workflow:backlog -> /devkit:backlog; added the "use by yourself" rule and its write rule; description names the unrelated-problem trigger; v0.3 (2026-12-08): the store is <store>/backlog/ outside the repository, no git branch checks, staging or commits; close = delete the file. -->

# Backlog

**Use this skill by yourself** when, during a task, you find a problem that is unrelated to the task
(not blocking it). A problem that blocks the task is fixed in the task, not recorded.
In this case, do not offer and do not stop the task. Do the dedupe from **Appending**, then write the
item to `<store>/backlog/` with its absolute path. This works the same from the main checkout and from an
isolated worktree: the store is not in the repository, so the item is not in any branch or commit. Inside
a devkit task, the exec skill lists the items of the run in the PR body. Report each item in one line
(absolute path and title).

## The store

`<store>/backlog/` holds work that is real but not being done now: a defect a change did not
introduce, drift with no user-visible symptom, a fix whose blast radius exceeded its value, an idea worth
keeping. One file per item. It is the maintainer's own list — it never gates anything and never reaches a
contributor.

`<store>` is the project's devkit store folder `~/.devkit/projects/<key>/`. Get it with:

```bash
python3 "{{devkit_root}}/hooks/devkitlib.py" project-dir
```

- Exit 0: the output is the store folder. Use `<store>/backlog/` with absolute paths.
- Exit 3: devkit is not set up for this project. Say so plainly, offer `{{skill:setup}}`, and stop. Do not
  write `docs/backlog/` or any other file in the repository.

devkit puts nothing into the repository, and the store is not in git. Do not stage, commit or push an
item file. A project that has its own `docs/backlog/` keeps it: read it if the user asks, but do not write
it. In a work project or a project of another person, the project's own rules come first.

## Item format

`<store>/backlog/<slug>.md`. The slug names the defect, not the file it lives in
(`reopen-fallback-ignores-frontmost.md`), so it can be cited from a commit and dedupe is a filename check.

```markdown
---
worth: later
where: internal/window/library.go:537
added: 2026-08-05
---
# reopen fallback ignores the last-frontmost window

`reopen`'s fallback ignores which window was last frontmost once `frontmost` is nil, so a multi-window
user's last-window capture replays only when the exited window happened to be `windows.first`. Surfaced
reviewing PR #370; the fix touches restore ordering, which is why it was deferred rather than done inline.
```

Three frontmatter fields, written once and rewritten only as **Appending** below allows:

- **`worth: yes | no | later`** — the triage call, and the field the list is ordered by:
  - **`yes`** — the value is agreed and it should be fixed. Says nothing about schedule: an item
    blocked on an upstream release is still `yes` if nobody disputes it is worth doing.
  - **`later`** — the value decision itself is unresolved, not the work. The body must name the unknown
    or the condition that would settle it; without that it is a `yes` or a `no` in disguise.
  - **`no`** — a decision not to fix, kept so the same finding is not rediscovered and re-argued by the
    next review that touches the file. Keep a `no` only while that rationale still earns its place; once
    it does not, delete the file rather than carrying it.
- **`where: path:line`** — omit when the item is not anchored to one place. Its path narrows the dedupe
  search alongside the slug and the line is a navigation hint that moves. Compare paths only when both
  items have `where`; two items missing it are not thereby the same item.
- **`added: YYYY-MM-DD`** — never updated, so it reads as age. A year-old item is itself information.
  Zero-pad it so the values sort lexically.

The H1 is the title. The body below it has no required sections — repro, what was tried, the review that
surfaced it, links, a snippet, in whatever shape suits. A two-line item stays two lines, a gnarly one gets
a page. Two items owe one sentence each, which a two-line body can carry: a `later` names the unknown that
would settle its value decision, and a `no` records why the fix was rejected, without which it cannot do
the anti-rediscovery job it is kept for.

## Lifecycle

Create the file. When the fix is committed, delete the file (`rm <store>/backlog/<slug>.md`) and name the
slug in the fix's commit message. There is no checkbox, no in-progress marker: the file exists or it does
not. Dropping an item decided against is the same operation with a different reason.

## Briefing an item

Both argument forms below put the same four things on screen before asking anything about an item, as
{{if:claude}}
ordinary output rather than inside the `{{ask}}`. The widget covers roughly five lines above
itself, so the question text still names the item and carries the one-line reason for its recommendation.
{{end}}
{{if:kiro,opencode}}
ordinary output rather than inside the question. The question text still names the item and carries
the one-line reason for its recommendation.
{{end}}

- **Summary** — what the item is and why it was filed, in your own words, one or two sentences. Not the
  H1 restated and not the body pasted back.
- **Effort** — what the fix costs: the files and call sites it touches, whether a test already covers the
  path, and whether it is mechanical or a design decision still to be made.
- **Blast radius** — what else the change can reach. Callers, generated files, anything sharing the code
  path, and whether it reverts cleanly. "Contained" is a claim about what depends on the code, so check
  before making it.
- **Materiality** — who is affected today, how badly, and what leaving it costs. Most items have no
  user-visible symptom; say so rather than inflating one.

Each of the last three is ONE line carrying a word and the fact behind it — the word alone asks the user
to take the call on trust, the fact is what lets him disagree with it, and the length is what keeps the
briefing readable above its question. Judge all four against the repo as it stands rather than against
the item's own account: the reasoning in a file goes stale the same way its `where` does.

## Every item as the argument

`{{skill:backlog}} --all` walks every current item to a disposition. Check this mode before slug handling.
An argument that starts with `-` is option syntax, so a file whose name begins with `-` cannot be reached
as a slug; `all.md` is still an ordinary slug and unaffected.

1. {{list_files}} `<store>/backlog/*.md` and read every file in full. Keep `worth: no` items in the
   walk: worth informs the recommendation, it does not filter the list.
2. Before asking anything, verify every `where` and analyze each item's value, complexity, and blockers.
   Identify explicit blockers and relationships between items, ask about real prerequisites before their
   dependents, and carry each relationship into EVERY affected item's briefing — a prerequisite's own
   materiality rises because fixing it unblocks another, so the context runs both ways. The serial flow
   decides one item at a time, so a relationship is context for a question rather than a joint decision.
   For a blocker outside the backlog, recommend leaving the item and name the blocker.
3. Take the items ONE AT A TIME: print that item's briefing, ask about it alone with **{{ask}}**
   with the recommended disposition first, carry out the answer, and only then move to the next. Never
   brief several items and ask afterwards — a batch of briefings is a wall of text with no decision
   attached to any of it, and the answer to one item routinely changes the next. Number them, `item N of
   M`, so the walk's length is visible from the first question. Use the concrete actions from the list
   flow below rather than a single action for the whole list.
4. Carry out each answer before asking about the next item. Immediately before an accepted fix or drop
   — both mutate, a leave does not — re-read the item and verify its `where` again, because an earlier
   fix may have moved or changed it. If that materially changes the recommendation or any part of the
   briefing, print the updated briefing and ask about that item again — an answer given against a
   briefing now known to be stale is not an answer to act on.
   Apply the usual tests, formatters, and linters, and delete a fixed or dropped item file under the
   lifecycle rule above.
5. Continue until every item has a disposition. Never auto-commit the code fixes. If the user later
   authorizes commits, default to one commit per independent fix; delete each item file when its fix is
   committed. A drop needs no commit: delete the file.

## A slug as the argument

`{{skill:backlog}} <slug>` names one item: `<store>/backlog/<slug>.md`, the file name without its extension. Read
that file alone, verify its `where` the same way step 2 below does when it has one, print the briefing
above for it, and go straight to the fix-or-drop question — skip the listing, which is not what was
asked for. A slug matching no file is a mistake worth saying plainly: report it and list what is there
instead of guessing at the nearest name.

## Reading and working the list

1. {{list_files}} `<store>/backlog/*.md` and read each file's frontmatter and H1. If the directory
   does not exist, say so plainly and offer to start one — do not create it empty.
2. **Verify before reporting.** `where` goes stale when a file is renamed or a line moves. For each item
   that has one, check the location still exists and still says what the item claims; report a stale item
   as stale rather than as work. An item without `where` has nothing to verify — carry it through as-is.
3. Report every item, one line each — `yes` first, then `later`, then `no`, oldest `added` first within
   each group. Include `where` for the items that have one. Do not editorialize; the item already carries
   its reasoning.
4. Offer concrete actions with **{{ask}}**, never prose, with a recommendation first:
   - **fix a named item now** — name the specific item in the option label, not "fix something";
   - **drop a named item** — a `no` whose rationale has stopped earning its place;
   - **leave it** — report only, nothing changes.

   With more than four items, group them across several questions rather than truncating the list.
5. On "fix it now": do the work under the usual gates — tests, formatters, linters. Never auto-commit the
   fix. Delete the item file when the fix is committed.

## Appending

When a run produces deferred items, offer to append them; never write silently.

**Dedupe before writing.** The `where` path and the slug find the candidates; what settles it is the defect
each one claims. A shared path is not a duplicate on its own, since one file holds several unrelated defects,
and the trailing line moves with any edit above it. A pre-existing defect surfaces in every
review that touches its file, so the same item arrives repeatedly. If it is already there, say so and leave
it alone. If the new sighting sharpens the description or changes the `worth` call, edit that file in place
rather than adding a second one.

Create `<store>/backlog/` if it does not exist. Write each item with its absolute path. Do not stage,
commit or push it: the store is not in git. Report the absolute path of each file written.
 
## Rules

- **Never post a backlog item to a PR, MR, or issue thread** unless the user explicitly asks. These are the
  maintainer's cleanup notes; surfacing them on a contributor's change reads as scope pressure.
- **Never put an item into the repository.** No `docs/backlog/`, no staging, no commit of an item file.
- **Do not fix an item without being asked.** Reading the backlog is not permission to work it.
- **Prefer deleting to demoting** for an item nobody will ever do and whose reasoning nobody needs — say
  so and offer to drop it. This does not reach a `no` that is still doing its job of stopping a
  rediscovery; that one stays.

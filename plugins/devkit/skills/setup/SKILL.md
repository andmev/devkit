---
name: setup
description: Per-project permissions questionnaire. Asks allow / ask / deny for each risky action, one question at a time, and writes the answers to the "Permissions" section of AGENTS.md (or CLAUDE.local.md in local-only mode) and to .claude/settings.json (or settings.local.json) deny/ask rules. Use when the user says "setup" or "/devkit:setup", or on the first devkit run in a project where neither AGENTS.md nor CLAUDE.local.md has a "## Permissions" section.
---

# Setup: permissions questionnaire

The user decides what the agent may do in this project. You record the decisions. You do not
decide for the user.

Design fact: deny rules block in every permission mode, including `auto` and
`bypassPermissions` (https://code.claude.com/docs/en/permission-modes). Bash rules match only
the command form that they name, not other forms of the same program ("Bash rule limits" in
https://code.claude.com/docs/en/permissions#bash-rule-limits).

## 1. Find the project facts

1. Find the repository root: `git rev-parse --show-toplevel`.
2. Find the base branch. If `git ls-remote --heads origin develop` returns a line, the base is
   `develop`. Else the base is `main`.
3. Find the remote host: `git remote get-url origin` (github.com, gitlab.com, other).
4. Find the project commands that deploy or touch a database. Read only these files:
   `package.json` "scripts", `Makefile` targets, `wrangler.toml` / `wrangler.json` /
   `wrangler.jsonc`. Record each command and what it does.
5. Read `AGENTS.md`, `CLAUDE.md` (and whether it is a symlink: `test -L CLAUDE.md`),
   `CLAUDE.local.md`, `.claude/settings.json`, `.claude/settings.local.json` and
   `.gitignore`, if they exist. If AGENTS.md or CLAUDE.local.md has a "## Permissions"
   section, show it and ask if the user wants to change it.

## 2. Ask the questions

Use AskUserQuestion. Ask ONE question at a time. First ask "Personal or work project?"
(options `personal`, `work`). The answer sets the recommended option of each item below. Then
ask each item with the options `allow`, `ask`, `deny`. Put the recommended option first and add
"(Recommended)" to its label. Use the base branch name in question 1.

| # | Item (the AGENTS.md key) | Personal | Work |
|---|---|---|---|
| 1 | push to <base> | allow | deny |
| 2 | merge a PR | ask | deny |
| 3 | prod deploy | ask | deny |
| 4 | prod DB read | allow | ask |
| 5 | prod DB write and migrations | ask | deny |
| 6 | dev DB migrations without data loss | allow | allow |
| 7 | dev secrets and variables | allow | ask |
| 8 | secrets read (.env files) | ask | deny |
| 9 | force push and reset | ask | deny |
| 10 | paid services (anything billed) | ask | ask |
| 11 | messages to outside people (email, chat) | ask | deny |
| 12 | diffs to Codex (OpenAI) for review | allow | ask |
| 13 | task text to Jev (TypeSafe) for model routing and unhappy detection | allow | ask |

The personal defaults follow the user's word (2026-12-07): on personal projects the agent may
push to main and work with the prod database when needed. The user changes any default.

Write question 12 as "May diffs go to Codex (OpenAI) for review?". Write question 13 as
"May task text go to Jev (TypeSafe) for model routing and unhappy detection?".

Tell the user what `ask` means for these two items before they answer:

- Item 12, `ask`: the ask-codex and exec skills ask the user before each Codex call (exec asks
  once, at the start of the run).
- Item 13, `ask`: the devkit hooks cannot ask the user. So `ask` works like `deny`: the hooks
  send nothing to Jev.

Then ask two more questions, one at a time:

- "Where do the files go?" Options: `in the repository` (Recommended), `local only`.
  Use `local only` for a work repository that must not get these files.
- "May I commit the changes in this worktree?" Options: `yes`, `no` (Recommended).

## 3. Make the rules

Each `deny` answer gives `deny` rules. Each `ask` answer gives `ask` rules. An `allow` answer
gives no rule. Use Claude Code permission rule syntax.

| Item | Rules |
|---|---|
| push to <base> | `Bash(git push * <base>*)`, `Bash(git push * HEAD:<base>*)` |
| merge a PR | `Bash(gh pr merge*)` (GitHub only; for GitLab `Bash(glab mr merge*)`) |
| force push and reset | `Bash(git push --force*)`, `Bash(git push -f*)`, `Bash(git push * --force*)`, `Bash(git push * -f*)`, `Bash(git reset --hard*)` |
| secrets read (.env files) | `Read(/.env*)`, `Read(/**/.env*)` |
| prod deploy | Project commands only, for example `Bash(npm run deploy*)`, `Bash(wrangler deploy*)`, `Bash(npx wrangler deploy*)`, `Bash(make deploy*)` |
| prod DB read | Project commands only that only read, for example a `db:prod:read` script |
| prod DB write and migrations | Project commands only, for example `Bash(wrangler d1 migrations apply * --remote*)` |
| dev secrets and variables | Project commands only, for example `Bash(wrangler secret *)` |
| paid services, messages | Project commands only |

Rules for "Project commands only" items: write a rule only for a command that you found in
step 1.4. Do not guess commands. If you found no command, keep only the AGENTS.md line and
name the item in the final report. Items 6, 12 and 13 never give settings rules; the
AGENTS.md line is the record.

Prod DB read and prod DB write: one command can do both, for example
`Bash(wrangler d1 execute * --remote*)` runs any SQL. A Bash rule cannot see if the SQL reads
or writes. For such a shared command, write a rule only when items 4 and 5 have the same
answer (both `deny` or both `ask`). When the answers are different, write no rule for that
command. Keep both AGENTS.md lines, and say in the report that a read-only database token or
role must enforce the difference.

Path anchors: a rule path that starts with one `/` is relative to the project root (the
primary working directory) for `.claude/settings.json` and `.claude/settings.local.json`. A
path that starts with `./` or with no slash is relative to the current directory and moves
when the session changes directory. Source:
https://code.claude.com/docs/en/permissions#how-path-patterns-match. Use the `/` form.

Always add these `deny` rules: `Edit(/.claude/settings.json)`,
`Write(/.claude/settings.json)`. You cannot deny edits to AGENTS.md, because the agent must
edit it for other work. The Permissions section therefore carries the line "Only the user
changes this section."

## 4. Write the files

Mode `in the repository`:

1. AGENTS.md. Create it if it does not exist. Add or replace only the "## Permissions"
   section:

   ```markdown
   ## Permissions

   Only the user changes this section. Claude and Codex obey it.

   - push to develop: deny
   - merge a PR: deny
   ...
   - project type: work
   - setup rules: `Bash(gh pr merge*)` (deny), `Read(/.env*)` (deny), ...
   ```

   The "setup rules" line lists every deny and ask rule that this setup run writes to the
   settings file, with its list. A later setup run reads this line to find its own old rules.

2. CLAUDE.md. If it exists and is not a symlink to AGENTS.md, and it has no `@AGENTS.md`
   import line, add the line `@AGENTS.md` at the top. Claude Code reads AGENTS.md through this
   import. Plain text such as "See AGENTS.md" imports nothing
   (https://code.claude.com/docs/en/memory#share-one-file-with-other-coding-tools).
3. `.claude/settings.json`. Read the current JSON. First remove the old setup rules (see
   "Rerun" below) from `permissions.deny` and `permissions.ask`. Then add the new rules. Keep
   every other key and rule. Do not add duplicates. Write the whole file in ONE Write call.
   After this write the deny rule on settings.json is active, so you cannot make a second
   edit.
4. Validate the JSON: `python3 -m json.tool .claude/settings.json > /dev/null`.

Mode `local only`:

1. Write the rules to `.claude/settings.local.json` with the same merge rules, in one write.
   Use `Edit(/.claude/settings.local.json)` and `Write(/.claude/settings.local.json)` as the
   self-protect deny rules.
2. Write the Permissions section to `CLAUDE.local.md` at the repository root, not to
   AGENTS.md. Add or replace only the "## Permissions" section. Claude Code loads this file
   with CLAUDE.md (https://code.claude.com/docs/en/memory). The devkit hooks read the
   Permissions section in AGENTS.md and in CLAUDE.local.md.
   If the repository has AGENTS.md and no CLAUDE.md, also put the line `@AGENTS.md` at the
   top of CLAUDE.local.md. Reason: when a CLAUDE.local.md exists, Claude Code stops reading
   AGENTS.md by itself (https://code.claude.com/docs/en/memory#agents-md).
   Note: Codex reads only AGENTS.md, so it does not see a local-only Permissions section.
3. Run `git check-ignore -q <file>` for both files. If a file is not ignored, propose the
   `.gitignore` line. Do not add or commit it without the user's yes.

Rerun. When the old Permissions section exists, find the old setup rules: the rules on its
"setup rules" line. If it has no such line, make them from the old answers with the table in
step 3. Remove only these rules from the settings file. Keep all other rules: the user or
another tool added them. Then add the new rules. Example: item 9 changes from `deny` to
`allow`, so `Bash(git reset --hard*)` leaves `permissions.deny`. Keep the two self-protect
deny rules.

If a deny rule already blocks the write (a second setup run), do not try other write paths.
Show the full new JSON, with the old setup rules already removed and the new rules added, and
tell the user to paste it.

## 5. Report

1. Show a table: item, answer, rules written (or "AGENTS.md line only").
2. List the items that have only an AGENTS.md line and no settings rule.
3. Work project: tell the user to turn on GitHub branch protection for <base> (and `main`)
   in the repository settings. Reason: another command form can bypass a Bash deny rule.
   Do not change repository settings yourself.
4. Commit AGENTS.md, CLAUDE.md and `.claude/settings.json` only if the user said `yes` to
   commits. Else leave them uncommitted and say so. Never commit local-only files.
5. Tell the user to run `/permissions` to see the active rules.

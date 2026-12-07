---
name: setup
description: Per-project setup. Asks one question (personal or work project), applies the permissions preset, finds the base branch and test commands, writes the "Permissions" and "devkit" sections of AGENTS.md (or CLAUDE.local.md in local-only mode), .claude/settings.json (or settings.local.json) deny/ask rules and .claude/rules/testing.md, and enables devkit for this project. Use when the user says "setup" or "/devkit:setup", or on the first devkit run in a project where neither AGENTS.md nor CLAUDE.local.md has a "## devkit" section.
---

# Setup: one question, a preset, project activation

Ask one question, apply the preset, record it. Speak the user's language; write files in
English. Deny rules block in every permission mode
(https://code.claude.com/docs/en/permission-modes). Bash rules match only the command form that
they name (https://code.claude.com/docs/en/permissions#bash-rule-limits).

## 1. Find the project facts (do not ask)

1. Repository root: `git rev-parse --show-toplevel`. Remote host: `git remote get-url origin`.
2. Base branch: if `git ls-remote --heads origin develop` returns a line, the base is `develop`.
   Else use the remote default: `git symbolic-ref --short refs/remotes/origin/HEAD` (strip
   `origin/`); if that fails, `git remote show origin` ("HEAD branch").
3. Deploy and database commands: read `package.json` "scripts", `Makefile` targets and
   `wrangler.toml` / `wrangler.json` / `wrangler.jsonc`. Record each command and what it does.
4. Test commands: read `package.json` "scripts", `Makefile`, `pyproject.toml` (pytest, tox,
   nox), `Cargo.toml`, `go.mod` and `.claude/rules/testing.md`. Find the targeted command (one
   file or one test) and the full-suite command(s). Do not run the full suites.
5. Read `AGENTS.md`, `CLAUDE.md` (and `test -L CLAUDE.md`), `CLAUDE.local.md`,
   `.claude/settings.json`, `.claude/settings.local.json` and `.gitignore`, if they exist.
   If a "## Permissions" section exists, this is a rerun: show the section and ask if the user
   wants to change it.

Do not ask about CI or a dev site: exec asks when it first needs them.

## 2. Ask one question

Use AskUserQuestion: "Personal or work project?" (`personal`, `work`). Ask nothing per item.
A personal project gets no other question: the files go into the repository, in a worktree on a
`claude/devkit-setup` branch, with a PR (the personal preset allows push and merge). A work
project gets one more question, "Where do the files go?" (`in the repository` (Recommended), with
a PR that the user merges; or `local only` for a repository that must not get these files). Apply the preset; use the base branch name in item 1.

| # | Item (the AGENTS.md key) | Personal | Work |
|---|---|---|---|
| 1 | push to <base> | allow | deny |
| 2 | merge a PR | allow | deny |
| 3 | prod deploy | allow | deny |
| 4 | prod DB read | allow | ask |
| 5 | prod DB write and migrations | ask | deny |
| 6 | dev DB migrations without data loss | allow | allow |
| 7 | dev secrets and variables | allow | ask |
| 8 | secrets read (.env files) | allow | deny |
| 9 | force push and reset | ask | deny |
| 10 | paid services (anything billed) | ask | ask |
| 11 | messages to outside people (email, chat) | ask | deny |
| 12 | diffs to Codex (OpenAI) for review | allow | allow |
| 13 | task text to Jev (TypeSafe) for model routing and unhappy detection | allow | allow |

Show the resulting table and say: "Tell me if you want to change any item." Change single
items only when the user asks. If the user sets item 12 or 13 to `ask`, tell the user: for
item 12 the ask-codex and exec skills ask before each Codex call (exec asks once, at the
start); for item 13 the hooks cannot ask, so `ask` works like `deny`.

## 3. Make the rules

Each `deny` value gives `deny` rules. Each `ask` value gives `ask` rules. `allow` gives no rule.

| Item | Rules |
|---|---|
| push to <base> | `Bash(git push * <base>*)`, `Bash(git push * HEAD:<base>*)` |
| merge a PR | `Bash(gh pr merge*)` (GitLab: `Bash(glab mr merge*)`) |
| force push and reset | `Bash(git push --force*)`, `Bash(git push -f*)`, `Bash(git push * --force*)`, `Bash(git push * -f*)`, `Bash(git reset --hard*)` |
| secrets read (.env files) | `Read(/.env*)`, `Read(/**/.env*)` |
| prod deploy | Project commands only, for example `Bash(npm run deploy*)`, `Bash(wrangler deploy*)`, `Bash(make deploy*)` |
| prod DB read | Project commands only that only read, for example a `db:prod:read` script |
| prod DB write and migrations | Project commands only, for example `Bash(wrangler d1 migrations apply * --remote*)` |
| dev secrets and variables | Project commands only, for example `Bash(wrangler secret *)` |
| paid services, messages | Project commands only |

"Project commands only": write a rule only for a command that you found in step 1.3. Do not
guess. If you found none, keep only the AGENTS.md line and name the item in the report. Items
6, 12 and 13 never give settings rules.

One command can read and write the prod DB (`Bash(wrangler d1 execute * --remote*)`). Write a
rule for it only when items 4 and 5 have the same value. Else write no rule and say in the
report that a read-only token or role must enforce it. Start rule paths with one `/`: that is
the project root (https://code.claude.com/docs/en/permissions#how-path-patterns-match).
Always add the deny rules `Edit(/.claude/settings.json)` and `Write(/.claude/settings.json)`.

## 4. Write the files

Mode `in the repository`:

1. AGENTS.md. Create it if it does not exist. Add or replace only these two sections:

   ```markdown
   ## Permissions
   Only the user changes this section. Claude and Codex obey it.

   - push to develop: deny
   - merge a PR: deny
   - setup rules: `Bash(gh pr merge*)` (deny), `Read(/.env*)` (deny), ...

   ## devkit
   - profile: work
   - base branch: develop
   - setup date: 2026-12-07
   ```

   The "setup rules" line lists every rule this run writes, with its list. A later run reads
   it. The exec skill adds `ci:` and `dev site:` lines to "## devkit" later; keep them.
2. CLAUDE.md. If it exists, is not a symlink to AGENTS.md and has no `@AGENTS.md` line, add
   `@AGENTS.md` at the top (https://code.claude.com/docs/en/memory#share-one-file-with-other-coding-tools).
3. `.claude/rules/testing.md`. Create or update it: the targeted test command(s) to use while
   working, and the full-suite command(s) with the note "Full suites run in CI only." Keep
   other content. If you found no test command, write that and name it in the report.
4. `.claude/settings.json`. Read the JSON. Remove the old setup rules (see "Rerun"), add the
   new rules, keep every other key and rule, no duplicates. Write the whole file in ONE Write
   call: after it the self-protect deny rule is active. Validate it with `python3 -m json.tool`.

Mode `local only`: write the rules to `.claude/settings.local.json` (self-protect rules
`Edit(/.claude/settings.local.json)`, `Write(/.claude/settings.local.json)`), and the two
sections to `CLAUDE.local.md` at the repository root. If the repository has AGENTS.md and no
CLAUDE.md, put `@AGENTS.md` at the top of CLAUDE.local.md: with a CLAUDE.local.md, Claude Code
stops reading AGENTS.md by itself (https://code.claude.com/docs/en/memory#agents-md). Codex
reads only AGENTS.md. Write the testing rules into CLAUDE.local.md too, not into
`.claude/rules/`. Run `git check-ignore -q <file>` for each file; if one is not ignored,
propose the `.gitignore` line and add it only after the user's yes.

Rerun. Find the old setup rules on the old "setup rules" line (no line: make them from the old
values with the table in step 3). Remove only these from the settings file, then add the new
rules. Keep the self-protect rules and all other rules. If a deny rule blocks the write, do
not try other write paths: show the full new JSON and tell the user to paste it.

## 5. Activate devkit for this project

devkit works only in projects where setup ran. Run `claude plugin enable devkit@devkit
--scope project` (mode `local only`: `--scope local`). The CLI writes `enabledPlugins` to the
settings file; this is not an agent edit. Then run `claude plugin list`. If devkit shows
`Scope: user` and enabled, tell the user once that devkit should be disabled globally with
`claude plugin disable devkit@devkit --scope user`. Run it only after the user says yes: it
changes the global setup.

## 6. Report

1. Show: each item, value, rules written (or "AGENTS.md line only"); base branch; test commands.
2. Work project: tell the user to turn on branch protection for <base> (and `main`) in the
   repository settings (another command form can bypass a Bash deny rule). Do not change them.
3. In-repository mode: commit AGENTS.md, CLAUDE.md, `.claude/rules/testing.md` and
   `.claude/settings.json` on the `claude/devkit-setup` branch in its worktree, push, open a PR.
   Personal: merge it when CI is green. Work: the user merges. Never commit local-only files.
4. Tell the user to run `/permissions` to see the active rules.

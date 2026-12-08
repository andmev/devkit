---
name: d1-migrations
description: Rules for Cloudflare D1 migrations, checks and rollback with wrangler. Use when you add or apply a D1 migration, query a D1 database, or restore data.
---

# D1 migrations and checks

Source: plugins/cloudflare-stack/skills/d1-migrations/SKILL.md in andmev/dev-kit @ 74e6faf (local repo).
Changed: added the Project facts block (with `envs:` and `base branch:`) and the env-name line.

Sources: borodkina-admin `docs/runbook.md` ("Database migrations", "Rollback"), `wrangler.jsonc`.
Cloudflare docs: https://developers.cloudflare.com/d1/reference/migrations/ and
https://developers.cloudflare.com/d1/reference/time-travel/

## Project facts

Read these keys from the store `project.md` (one `- key: value` line each):
- `databases:` the D1 databases and their bindings, per environment.
- `migrations:` the migrations folder and the apply path (by hand or by the deploy job).
- `envs:` the deployed environments, for example `dev, prod`.
- `base branch:` the branch that pull requests target.

If a key is missing, ask the user once, or read the `d1_databases` block of `wrangler.jsonc` /
`wrangler.toml`.

In the commands below, `--env dev` stands for the non-production env named in `envs:`, and
`<base branch>` for the `base branch:` value. Use the project's names. Do not guess an env name.

## Migration files

- Put migrations in the folder named by `migrations_dir` in the D1 binding.
  Use `migrations_table` to keep two migration histories apart when two apps share one database.
- Add a change as a new numbered file, for example `0003_add_x.sql`. Never edit a file that was applied.
- A migration must work with the code that is live now. Migrations go out before the code.
- Test migrations in the unit tests too. Apply all files to a local SQLite or D1 database.
- Keep the newest migration name in code, and fail closed at start-up or deploy when the
  database lacks it.

## Apply

1. List first: `npx wrangler d1 migrations list <BINDING> --env dev --remote`.
2. Record a rollback point: `npx wrangler d1 time-travel info <database> --env dev`.
   Keep the bookmark.
3. Apply: `npx wrangler d1 migrations apply <BINDING> --env dev --remote`.
4. List again. It must show no pending file.

- A migration that deletes no data may run on dev after step 2.
- A migration that deletes or overwrites data, and any production migration, needs the user's yes.
  Never run the production migration by hand. Let the deploy job do it, after it writes the bookmark.

## Check data (read only)

- `npx wrangler d1 execute <database> --env dev --remote --command "SELECT count(*) FROM <table>"`
- Use `SELECT` for checks. Do not run `UPDATE`, `DELETE` or `DROP` by hand on a shared database.
- Use `--env dev` every time. Without it, the command hits the top-level config.

## Restore

- `npx wrangler d1 time-travel restore <database> --env dev --bookmark=<bookmark>`.
  The guard hook of this plugin always denies it. The user runs it, or says yes in chat first.
- A restore also reverts rows that other apps wrote to a shared database since the bookmark.
  For production, agree it with the user first.
- Then fix the cause on `<base branch>` and release again.

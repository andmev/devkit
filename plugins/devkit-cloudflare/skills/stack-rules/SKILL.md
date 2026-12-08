---
name: stack-rules
description: "Cloudflare Workers + D1 rules that add to the devkit planning, development, quality, performance and security references. Use when you plan, write, review or tune code in a Workers + D1 project."
---

# Stack rules: Cloudflare Workers + D1

Source: plugins/cloudflare-stack/skills/stack-rules/SKILL.md in andmev/dev-kit @ 74e6faf (local repo).
Changed: kit wording replaced by devkit references; the conveyor sections and the `red_list_extra`
paragraph are replaced; the red list names the commands added to the hook.

These rules add to the devkit references. Each section names the reference that it extends. When
a devkit rule says "the database", "the platform" or "the deploy tool", read it with the words
below. For detail, use the other skills of this plugin: `d1-migrations`,
`workers-environments`, `dev-testing`.

Stack terms: the platform is Cloudflare Workers. The database is D1 (SQLite). The deploy tool
is `wrangler`. The local emulator is Miniflare (workerd). The object store is R2. The key-value
store is KV.

## Project facts

This skill has no `project.md` keys of its own. For environments, databases and test commands
use the `workers-environments`, `d1-migrations` and `dev-testing` skills.

## Planning (adds to devkit references/planning.md)

- A vertical slice goes through the route, the logic, D1 and the UI.
- Migrations: the expand, backfill, contract split of references/planning.md applies to D1 migrations.
- Rollback point before a migration: a D1 Time Travel bookmark or an export.
- Rollback step for a deploy trigger: `wrangler rollback`, a flag off, or a restore.

## Development (adds to devkit references/development.md)

- Read the Workers `compatibility_date` and the compatibility flags from the wrangler config.
  Check the docs for that date.
- Prefer real implementations to mocks: Miniflare, local D1, real Durable Object stubs.
- Crash and rollback test in D1: use `batch()` (all statements in one implicit transaction) and
  make the second statement fail. Then read the table and check that the first write is gone.
- Test checklist: crash and rollback tests use local D1 and `batch()`, not a mocked
  transaction. No mock of what Miniflare or local D1 can run.

## Quality (adds to devkit references/quality.md)

- An atomic read-modify-write in D1: `UPDATE ... SET n = n + 1` or `D1.batch`.

## Performance (adds to devkit references/performance.md)

### D1
- N+1 fix: one query (`IN (...)`, a join) or `D1.batch`.
- Batch writes: use `D1.batch` or one multi-row statement, not one request per row.
- Rows read count toward D1 limits and billing, not only rows returned. A full scan costs a read
  per row. Check the current D1 limits and pricing in the Cloudflare docs before you state a
  number.
- Do not call the D1 binding in a loop with `await` when the calls are independent. Batch them.
- Measure a query plan with `EXPLAIN QUERY PLAN` on local D1.

### Workers
- CPU time per request is limited. Heavy synchronous work (big JSON parse, crypto, tight loops)
  belongs in a Queue, a Workflow or a Durable Object, not in the request path.
- Use `ctx.waitUntil(...)` for work after the response (logging, cache writes, analytics). Never
  destructure `ctx`.
- Cache what changes rarely: Cache API for responses, KV for read-heavy small data. Set a TTL.
- Use bindings, not the Cloudflare REST API, from a Worker.
- Many sequential queries to one regional database: check placement. See the
  `cloudflare:workers-best-practices` skill.
- Deep work: use `cloudflare:workers-profiling` for CPU and memory profiles of a deployed
  Worker. Use `cloudflare:workers-best-practices` for runtime patterns. Front end: use the
  `cloudflare:web-perf` skill.
- Performance checklist: after-response work uses `ctx.waitUntil`.

### Check performance when the change has
- D1 calls (`.prepare(`, `.batch(`).
- A Workers hot path: `fetch`, `scheduled` or `queue` handlers, middleware, Durable Object
  methods.
- Cache, KV or R2 code.

## Security (adds to devkit references/security.md)

- Treat every value from outside the Worker as hostile.
- Read the role from a server-side source, for example a D1 row.
- Passwords: PBKDF2 through Web Crypto in Workers. Pick the iteration count from current
  guidance and check the Workers CPU time per request. Run the hash test in workerd or
  Miniflare, not in Node.
- D1: use prepared statements with `bind()` only (`prepare().bind()`). Never build SQL with
  template strings or `+`.
- Output encoding: use Astro escaping. Do not use `set:html` with input unless an allowlist
  sanitizer runs first.
- R2 keys follow the path rules: never join user input into a key without a check.
- Secrets: never put a secret in the `wrangler` config `vars`. Set Workers secrets with
  `wrangler secret put`. Keep local values in `.dev.vars` (gitignored).
- Client prefix: `PUBLIC_` (Astro) and `VITE_` (Vite and the React admin) reach the browser.
- For Workers patterns (secrets, Web Crypto, bindings) see the `cloudflare:workers-best-practices`
  skill. For bot checks on public forms see `cloudflare:turnstile-spin`: verify the token on the
  server with Siteverify, never only in the browser.
- A Turnstile site key is publishable. Do not flag it as a secret.

## Idempotency

- Claim the key atomically: a `UNIQUE` constraint in D1 picks the winner.

## Pre-flight and verification

- Pre-flight (only if the plan uses wrangler): `npx wrangler whoami`. It must show the expected
  account.
- Logs when a dev check fails: `wrangler tail --env dev` or a query on the dev D1, as the plan
  says.
- Dev database migrations that delete no data, or that record a rollback point first, are
  approved in advance (not red).

## Red list (enforced by this plugin's hook)

`hooks/red_list_cf.py` denies these commands. A non-production
`--env` is one whose name has no production part (`production`, `prod`, `prd`, `live`, `main`,
`master`, also inside names like `shop-prod`).

1. `wrangler deploy`, `wrangler publish` or `wrangler versions deploy` without a non-production
   `--env` / `-e` (no env means the production top level).
2. `wrangler pages deploy` (and its aliases `wrangler pages publish` and
   `wrangler pages deployment create`) without a `--branch`, or with the `--branch` `main`,
   `master`, `production`, `prod`, `prd` or `live`. A Pages project can name another production
   branch; the hook does not know it, so `setup` adds `ask` rules for it.
3. `wrangler d1 ... --remote` without a non-production `--env`.
4. A wrangler delete of a cloud resource: a `delete` word in the command path
   (`wrangler delete`, `wrangler d1 delete`, `wrangler kv key delete`,
   `wrangler pages project delete`). `delete` as an option value (`--name delete`) passes.
5. `wrangler rollback` without a non-production `--env` / `-e`.
6. `wrangler secret put|delete|bulk` and `wrangler versions secret put|delete|bulk` without a
   non-production `--env` / `-e`. With a non-production env they pass.
   `wrangler pages secret put|delete|bulk` without `--env preview` (Pages has only `production`,
   the default, and `preview`).
7. `wrangler d1 time-travel restore` (always).

The hook works in two stages. Stage 1: a command that names `wrangler` and a guarded word
(`deploy`, `publish`, `rollback`, `secret`, `delete`, `versions`, `pages`, `restore`, or `d1`
with `remote`) is checked; all other commands pass. A command that names `wrangler` and has
`$'...'`, `$"..."` or a backslash escape (outside single quotes) is always denied. Stage 2: a
checked command passes only in a
plain form: one `wrangler ...` command, directly or after `npx`, `pnpm`, `pnpm exec`,
`pnpm dlx`, `yarn`, `bunx`, `bun x` or `npm exec` (options `-y`, `--yes`, `--` only); no
comment, `$` or backtick; known options before the subcommand; and an explicit non-production
target. The shared shell analyzer (`hooks/shell_analyze.py`, built from devkit's
`core/hooks/shell_analyze.py`) reads the words as bash does: it removes redirections,
`VAR=value` words, `if`/`then`/`do` and precommands (`env`, `sudo`, `command`, `timeout`,
`nohup`, ...), and the bodies of `sh -c`, `bash -c`, `eval` and `env -S` are commands of their
own. Commands that only use read-only text tools (`echo`, `printf`, `grep`, `cat`, `head`,
`tail`, `git log|show|diff|commit`, no redirection) pass. Tools that can run a command from their
arguments (`sed`, `rg`, `less`) are not text tools. Every other form (two commands that name
wrangler, such as `sh -c 'wrangler ...'`, a part that the analyzer cannot resolve) is denied:
"the guard cannot read this command; run it in a plain form". Package scripts and script files
count only as the command word of a command (`git status -- npm run deploy` runs git); `cd dir`
and `env -C dir` set the folder whose package.json is read.

An `--env` or `--branch` value that is empty (`--env ""` selects the production top level) or
a glob counts as production. A repeated `--env` or `--branch` must be safe in every value. For
`--remote`, the last value wins. Backslash-newline continuations are joined first.

The hook denies. It does not read the store. For a production env name that the hook does not
know, the project adds `ask` rules to `.claude/settings.local.json` (the `setup` skill does this).
The hook stops mistakes in plain commands. It is not a sandbox against deliberate obfuscation;
the hard limits are the permission rules and CI.

Sources: these rules come from the earlier dev-kit skills. The
Workers, D1 and Turnstile rules come from the installed Cloudflare skills
(`cloudflare:workers-best-practices`, `cloudflare:turnstile-spin`).

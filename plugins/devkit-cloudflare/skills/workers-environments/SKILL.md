---
name: workers-environments
description: Rules for Cloudflare Workers environments (top-level config vs env.dev vs production), remote commands, deploy and rollback. Use when you edit wrangler.jsonc, run any wrangler command, deploy, or set secrets in a Workers project.
---

# Workers environments

Source: plugins/cloudflare-stack/skills/workers-environments/SKILL.md in andmev/dev-kit @ 74e6faf (local repo).
Changed: added the Project facts block and the env-name line; the rollback line names the guard hook.

Sources: borodkina-admin `wrangler.jsonc` and `docs/runbook.md`; borodkina `AGENTS.md`.
Cloudflare docs: https://developers.cloudflare.com/workers/wrangler/environments/

## Project facts

Read these keys from the store `project.md` (one `- key: value` line each):
- `envs:` the deployed environments, for example `dev, prod`.
- `deploy dev:` and `deploy prod:` how each environment is deployed.
- `rollback:` how the project rolls back.

If a key is missing, ask the user once, or read `wrangler.jsonc` / `wrangler.toml` and the CI
workflows. Do not guess an environment name.

In the commands below, `dev` (`--env dev`, `env.dev`) stands for the non-production env named in
`envs:`, and `develop` stands for the project's base branch. Use the project's names.

## Config layout

- The top level of `wrangler.jsonc` is for local development only. It has no `routes` and no
  custom domain. Then `wrangler deploy` without `--env` cannot publish anything.
- Each deployed environment is a block under `env`: `env.dev` and one for production
  (`env.prod` or `env.production`; use the name the project already has).
- Give each environment its own `name`, `routes`, `vars`, bindings and database. Do not share
  namespace ids or databases that hold different data between dev and production.
- Environments do not inherit `vars`, bindings or triggers. Write them in each block.
- Set `workers_dev: false` and `preview_urls: false` on every environment. A preview URL can
  reach production storage by mistake.
- Write secrets as Worker secrets, never in `wrangler.jsonc` or in git.

## Commands

- Add `--env dev` to every remote command: `deploy`, `secret put`, `tail`, `rollback`,
  `d1 execute --remote`, `d1 migrations apply --remote`, `d1 time-travel`.
- A remote command without `--env` hits the top-level config. Never run it.
- Production commands (`--env prod`, `--env production`) need the user's explicit yes.
  Never run them on your own. The guard hook of this plugin denies the main ones: deploy,
  rollback, secret changes, remote D1 commands and deletes without a non-production env.
- Use the project's pinned `wrangler` through `npx wrangler`, so every session uses the same version.

## Branches and deploy

- `develop` deploys only to the dev environment. The production branch (`master` or `main`) deploys
  to production. Never push or merge into the production branch without an explicit request.
- Let CI deploy. It runs the full tests first, then deploys.
- Do not push a temporary branch if the host builds a preview for each branch (Cloudflare Pages
  does). Check that the previews do not use production storage.

## Rollback

- `npx wrangler rollback --env dev` restores the previous Worker version.
- Rollback does not revert data, bindings, secrets or D1 migrations. So write each migration
  to work with the code that is live now, for one release.
- For data, see the `d1-migrations` skill.

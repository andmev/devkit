---
name: dev-testing
description: How to test a Workers change on the dev environment and with targeted tests, and how to read logs with wrangler tail. Use before you say a Workers change works, when you debug a dev deploy, or when you choose which tests to run.
---

# Testing on dev

Source: plugins/cloudflare-stack/skills/dev-testing/SKILL.md in andmev/dev-kit @ 74e6faf (local repo).
Changed: the test commands and the dev URL come from the store `project.md`; this skill writes no
repository file; the phone-PWA steps are written in here; added the `envs:`, `base branch:` and
`dev branch:` keys and the env-name line.

Cloudflare docs: https://developers.cloudflare.com/workers/wrangler/commands/#tail

## Project facts

Read these keys from the store `project.md` (one `- key: value` line each):
- `dev site:` the URL of the dev environment.
- `tests targeted:` the commands that run only the tests of changed files.
- `envs:` the deployed environments, for example `dev, prod`.
- `base branch:` the branch that pull requests target.
- `dev branch:` the branch whose push deploys the dev environment.

If a key is missing, ask the user once at the end of the run. Do not write a file in the
repository for it.

In the commands below, `--env dev` stands for the non-production env named in `envs:`,
`<base branch>` for the `base branch:` value and `<dev branch>` for the `dev branch:` value. Use
the project's names. Do not guess an env or a branch name.

A push for a dev check goes only to `<dev branch>`. If `dev branch:` is missing or `unknown`, do
not push for a dev check: do not use the base branch in its place, ask the user once at the end
of the run, and mark the dev check as not tested. Never push to a production branch (`main`,
`master`, `production`, or the branch that `deploy prod:` or CI deploys to production) for a dev
check, also when `dev branch:` names it; then ask the user once instead.

## While you work: targeted tests only

- Run only the tests for the files you changed. The `tests targeted:` key of `project.md` gives
  the exact commands.
- Vitest: `npx vitest run <test files>`, `npx vitest related <changed files> --run`,
  or `npx vitest run --changed origin/<base branch>`.
- Node test runner: `node --test tests/<name>.test.mjs`.
- Types and lint: `npm run typecheck`, `npx oxlint --type-aware <changed files>`.
- Browser tests: run one spec with one browser, for example
  `npx playwright test <spec> --project=chromium`. Add another browser only when the change is
  browser-specific.
- Give each worktree its own port for browser tests (`E2E_PORT` or `E2E_PORT_BASE`). Another
  worktree can use the default port.
- Update screenshot baselines only when the change must alter the screen. Say so in the commit.

## Leave to CI

- Do not run full suites, coverage runs or all browsers locally. CI runs them on each pull request
  and each push that the CI workflows name. Run one locally only when CI cannot, and say why.
- A test that times out while other tests run is not a bug until it also fails when run alone.
- Watch CI with `gh run watch <id> --exit-status`. Do not poll with sleep loops.

## Check the change on dev

1. Push to `<dev branch>` (or merge the PR into it once CI is green). CI deploys to dev. See the
   push rule under "Project facts".
2. Open the `dev site:` URL of `project.md` with `playwright-cli` and the saved sign-in state
   (for an interactive check: Claude in Chrome, Claude Code only).
   In the Claude desktop app, the built-in browser also works.
   Order, with `-s=<task>-<site>` on each command: `open`, `state-load <file>`, `goto <url>`,
   check, `close`. Never run `open` again after `state-load`.
   For a phone-only PWA (dev scanner), open with `--mobile`. After `open` and before
   `state-load`, run the init script that makes the page think it is installed:
   `playwright-cli -s=<name> run-code "async page => { await page.context().addInitScript(() => Object.defineProperty(navigator, 'standalone', { value: true })); }"`
   A missing state file or a sign-in form means the state expired. Do not type a password. Mark
   the check as not tested and ask the user once, at the end, to save a new state.
3. Use the feature yourself: click the buttons, fill the forms, read the result.
   Never ask the user to press a button so that you can look.
4. Read the Worker logs while you do it: `npx wrangler tail --env dev`
   (add `--format pretty` or `--status error` to filter).
5. Read the data with a `SELECT` (see the `d1-migrations` skill).
6. If it fails, fix the change, push to `<dev branch>` again, and check again.

## Do not

- Do not test on production. Production needs the user's explicit request.
- Do not use real customer data or real payment methods on dev. Use the sandbox mode of the provider.

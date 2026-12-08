# Stack layers

A stack layer adds knowledge and guards for one technology (for example Cloudflare Workers and D1)
to the base plugin `devkit`. Prior art: [obra/superpowers](https://github.com/obra/superpowers).
It has one core plugin with process skills and extension plugins in the same marketplace that hold
only domain skills. The plugins have no dependencies on each other.

## The three levels

1. **Base `devkit`** (user scope, all projects). Process: brainstorm, plan, exec, setup, learn,
   backlog.
2. **Stack layer** (local scope, only projects where it applies). Domain skills and optional
   guard hooks. Example: `devkit-cloudflare`.
3. **Project** = the devkit store folder `~/.devkit/projects/<key>/`: `project.md` (facts),
   `rules.md` (rules), `permissions.md`. There is no project plugin.

## Precedence

- Behaviour and data: repo rules and the user's `~/.claude/CLAUDE.md` > store `rules.md` and
  `project.md` > stack skills > base defaults.
- Protection: the strictest rule wins (`permissions.md`, stack guard hook, repo rules).
  No level can make protection weaker.

## Layer contract

Allowed:
- Skills with domain process rules.
- One or more guard hooks. A guard hook is `PreToolUse` only. It prints `deny` or `ask` only. It
  has no side effects: it reads stdin and prints the decision. It fails open on bad input. It has
  unittest tests.

Not allowed:
- Skills that duplicate base roles (plan, exec, review, setup, learn, backlog).
- Hooks on other events.
- An `allow` decision.
- Settings files.
- A `.mcp.json` that copies a server that exists in another plugin or connector.

Rules:
- Each skill has a "Project facts" block. It names the `project.md` keys the skill reads. If a key
  is missing, the skill asks the user once or reads the stack config files.
- A skill never writes project facts to a repository file: facts go to `project.md` in the
  store. Code, configuration and migration edits are normal task work.
- A guard hook does not read the store. A project adds extra protection only through `ask` or
  `deny` rules that `setup` writes to `.claude/settings.local.json` (the main checkout's file;
  worktrees use it too).
- Guard threat model: a guard hook stops mistakes of the agent in plain commands. It is not a
  sandbox against deliberate obfuscation; it denies what it cannot read. The hard limits are the
  permission rules and CI.

## Stack keys in `project.md`

`setup` writes `stacks:` and the keys of each picked layer. `devkit-cloudflare` keys: `envs:`,
`dev branch:` (the branch whose push deploys dev; from the CI workflow that deploys with the dev
env, else asked), `deploy dev:`, `deploy prod:`, `rollback:`, `databases:`, `migrations:`. Its
skills also read the base keys `base branch:`, `dev site:` and `tests targeted:`.

## Add a new stack layer

1. Make the folder `plugins/devkit-<stack>/` with `.claude-plugin/plugin.json` (name, description,
   version, author, license). Add no `dependencies`.
2. Add an entry to `.claude-plugin/marketplace.json`: `name`, `source`
   (`./plugins/devkit-<stack>`), `description`.
3. Add skills in `skills/<name>/SKILL.md`. Frontmatter: `name` equal to the folder name, and
   `description`. Add a "Project facts" block with the `project.md` keys. If you copy text, keep a
   source line (path, commit) and a "Changed:" note.
4. Optional guard hook: `hooks/hooks.json` (`PreToolUse` only), the script, and tests in
   `hooks/tests/` (success, deny or ask, bad stdin prints nothing and exits 0, never prints
   `allow`).
5. Teach `setup` the stack signal (config files) so it can offer the layer: edit
   `src/skills/setup/SKILL.md`, then run `python3.12 tools/build.py --harness claude`
   (`plugins/devkit` is generated; never edit it by hand). A layer is a plugin named `devkit-*`
   in the marketplace. A layer folder under `plugins/devkit-<stack>/` is hand-written; the build
   does not touch it.
6. Run the checks: `python3 -m unittest discover -s plugins/devkit-<stack>/hooks/tests`,
   `python3 .github/scripts/check-frontmatter.py .`,
   `claude plugin validate plugins/devkit-<stack>`, `claude plugin validate .`. Add a CI step
   for the new layer's tests to `.github/workflows/ci.yml` (see the devkit-cloudflare step).
7. Enable it per project in local scope:
   `claude plugin install devkit-<stack>@devkit --scope local`.

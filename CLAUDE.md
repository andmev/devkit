# devkit

- Two plugins: `plugins/devkit` (everywhere) and `plugins/devkit-things` (only on a Mac with
  Things). The repository root is their marketplace. `plugins/devkit` never names Things.
- devkit v3 is a thin layer on top of superpowers. Do not copy or change superpowers.
- Harnesses: Claude Code and Copilot CLI only.
- Hooks: Python 3.9 standard library only. A hook never fails the session (exit 0).
  One exception: `devkit-things/hooks/guard.py` must fail when it breaks, so that the command is blocked.
- Size limits: each `SKILL.md` 150 lines or fewer; hook code about 300 lines
  (`tests/test_package.py` checks both).
- Tests: `python3 -m unittest discover -s tests -t . -v < /dev/null`. Targeted:
  `python3 -m unittest tests.test_<name> -v < /dev/null`.
- Base branch: `main`. Work in a worktree. The user merges PRs.
- Each PR that changes a plugin raises `version` in its
  `.claude-plugin/plugin.json`. Claude Code caches a plugin by version and
  does not take a change with the same version. (2026-12-09: 3.0.0 cache kept the old hook.)
- Plans and specs live in the devkit store, not in this repository.

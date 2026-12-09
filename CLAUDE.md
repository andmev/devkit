# devkit

- One plugin in `plugins/devkit`. The repository root is its marketplace.
- devkit v3 is a thin layer on top of superpowers. Do not copy or change superpowers.
- Harnesses: Claude Code and Copilot CLI only.
- Hooks: Python 3.9 standard library only. A hook never fails the session (exit 0).
- Size limits: each `SKILL.md` 150 lines or fewer; hook code about 300 lines
  (`tests/test_package.py` checks both).
- Tests: `python3 -m unittest discover -s tests -t . -v < /dev/null`. Targeted:
  `python3 -m unittest tests.test_<name> -v < /dev/null`.
- Base branch: `main`. Work in a worktree. The user merges PRs.
- Plans and specs live in the devkit store, not in this repository.

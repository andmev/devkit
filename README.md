# devkit v3

A small personal plugin on top of [superpowers](https://github.com/obra/superpowers) for
Claude Code and GitHub Copilot CLI. superpowers gives the method (brainstorm, plan,
execute, review). devkit adds only:

- size routing at session start (small changes skip brainstorming and subagents);
- a store outside the repository (`~/.devkit/projects/<host>/<owner>/<repo>/`) for specs,
  plans, backlog and project rules;
- model and concurrency rules for subagents;
- a Jev hook that records when the user is unhappy, and the `learn` skill that turns these
  records into rules;
- the skills `ask-codex` and `backlog`.

## Install

Claude Code (installs superpowers as a dependency):

```bash
claude plugin marketplace add andmev/devkit
claude plugin install devkit@devkit
```

Copilot CLI (no plugin dependencies, so install superpowers first):

```bash
copilot plugin marketplace add obra/superpowers-marketplace
copilot plugin install superpowers@superpowers-marketplace
copilot plugin marketplace add andmev/devkit
copilot plugin install devkit@devkit
```

## Jev key

The Jev hook needs a TypeSafe API key. Put it in the macOS Keychain:

```bash
security add-generic-password -s typesafe-api-key -a "$USER" -w
```

Or set `TYPESAFE_API_KEY`, or `TYPESAFE_API_KEY_FILE` (a file with only the key). Without a
key, the hook does nothing.

## Develop

```bash
python3 -m unittest discover -s tests -t . -v < /dev/null
```

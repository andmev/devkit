---
name: learn
description: Turn the agent's mistakes (~/.claude/feedback/unhappy.jsonl, written by the devkit Jev hooks from complaints of the user and from mistakes that the agent reports itself) into one rule each, and fix the cause in devkit. Use when the session context says that unhandled unhappy records exist, when a hook says that you report a mistake of your own, when a review finds real mistakes in your work, or when the user says "learn", "what did I complain about", "improve your rules".
---

# Learn

The devkit Jev hook writes a record when a prompt corrects the agent (the user is unhappy
with it). Disagreement in a discussion (design feedback) and reports of other problems are
not recorded here. A second hook writes a record of kind `self` when the agent reports a mistake of
its own. This skill finds what the agent did wrong and writes one rule, so that it does not
happen again. It does not ask the user. It acts and reports.

A complaint of the user: do steps 1-7 now, before you answer. A record of kind `self`: do them in one
background subagent, so that the task does not wait. In both cases, a fix of devkit (step 5) runs in the
background.

## Input

- `~/.claude/feedback/unhappy.jsonl`: one JSON object per line: `ts`, `cwd`, `p`, `prompt`
  (secrets removed, pasted text replaced by `[pasted text]`), `strength` (`mild` | `medium`
  | `strong`; missing = `medium`), `harness`; newer records also `kind` (`correction`) and
  `agent` (the end of what the agent said just before, secrets removed). Kind `self`: the mistake is
  in `agent`, and `session` is the name of the transcript file.
- `~/.claude/feedback/handled.jsonl`: the records that this skill handled.

Print the unhandled records with their id:

```bash
python3 -I - <<'EOF'
import hashlib, json, os
d = os.path.expanduser("~/.claude/feedback")
def rid(r): return r.get("ts", "") + "-" + hashlib.sha256(r.get("prompt", "").encode()).hexdigest()[:12]
def rows(name):
    p = os.path.join(d, name)
    for line in (open(p, encoding="utf-8") if os.path.exists(p) else []):
        try: yield json.loads(line)
        except Exception: pass
done = {r.get("id") for r in rows("handled.jsonl")}
for r in rows("unhappy.jsonl"):
    if rid(r) not in done:
        r["id"] = rid(r); r["strength"] = r.get("strength") or "medium"
        print(json.dumps(r, ensure_ascii=False))
EOF
```

If your brief names a mistake or an id, handle only that one, also when it has no record yet. Else handle
all records that it prints. If there is nothing, say "no new unhappy records" and stop.

Each record belongs to the project of its `cwd`, not to the project of this session: `<store>` and the
memory folder below are those of that project.

Take each record before you work on it: `mkdir -p ~/.claude/feedback/taken && mkdir ~/.claude/feedback/taken/<id>`.
If the second `mkdir` fails, another session has it: skip it, except when the folder is older than two hours.

## Steps

1. **Find the mistake.** For each record, find what the agent did just before the prompt:
   start from `agent` if it is there, then this conversation, or (Claude Code) in the transcripts of the project in
   `~/.claude/projects/`. Write the cause in one short sentence, in your own words. If the
   record is not about the agent (for example slow CI), the action is `none`. If you
   cannot find the cause, do not guess: write a memory note that says what is unknown.
2. **Group.** Records with the same cause make one fix. The strongest strength wins.
3. **Check for a duplicate.** Search the target file for a rule about the same behavior.
   If one exists, merge: make it stricter if necessary and add the new date. If the user is
   unhappy again about a behavior that already has a rule, the rule did not work: go one
   strength up (mild -> medium).
4. **Fix by strength.**

   | Strength | Fix |
   |---|---|
   | mild | A memory note (Claude Code). In Copilot CLI, use a medium rule line instead. |
   | medium, strong | One dated rule line. |

   - **Rule line.** Format: `<what to do>. (YYYY-MM-DD: <cause>.)`.
     - Wrong in all projects: `~/.claude/CLAUDE.md`. Use the style of the file (next number,
       bold short title). Edit tool.
     - Wrong only in this project: `<store>/rules.md` (`<store>` from the line
       `devkit store: <path>` of the session context). Append a `- ` line. Create the file
       with the heading `# Project rules` if it does not exist.
     - Wrong only in this project, but `cwd` is not in a git repository: its sessions load no store. Append
       the rule to the store of the repository that the work was in. Also add a memory note that names the
       full path of that `rules.md`. No such repository: the note holds the rule itself. In
       `handled.jsonl`: action `rule` and the `rules.md`; without one, `memory` and the note. Copilot CLI
       does not load the note: say this in the report.
     - Keep `rules.md` short: when the session text gets too long, the hook names only its path. Then say
       this in the report.
   - **Memory note.** Folder `~/.claude/projects/<slug>/memory/`. Claude Code keeps memory
     under the main checkout, also when you work in a worktree. Get the main checkout:
     `dirname "$(git rev-parse --path-format=absolute --git-common-dir)"`. The slug is that
     path with `/` and `.` changed to `-`. Check that `~/.claude/projects/<slug>/` exists;
     if not, list `~/.claude/projects/` and use the folder that matches the main checkout.
     `cwd` not in a git repository: use the folder there that matches `cwd` itself.
     One file `<name>.md`:

     ```markdown
     ---
     name: <short-kebab-case-name>
     description: <one line>
     metadata:
       type: feedback
     ---

     YYYY-MM-DD: <what happened>.

     **Why:** <why it matters to the user>.

     **How to apply:** <what to do next time>.
     ```

     Then add one line to `MEMORY.md` in the same folder:
     `- [Title](<name>.md) — <hook>`.
5. **Fix the cause in devkit.** Ask: why did devkit let this mistake through? A rule in the text that
   the agent did not follow needs a check in a hook or a step in a skill, not one more rule. If nothing
   in devkit could stop it, write "none" and continue. Else, with write access to `andmev/devkit`:
   - Look at the open pull requests first: is the cause fixed there already? Then note that one and
     continue with step 6. Else make a worktree with a new branch `claude/learned-<name>` from `origin/main` (never work in the
     main checkout).
   - Write a test that fails because of the cause, then the smallest fix. Run the targeted tests, push,
     open the pull request as a draft with "Not reviewed yet, do not merge". The repository is public: no
     names of projects or customers, no words of the user. Never merge, and never change the installed plugin.
   - Hooks and skills are a large change. You start both reviews ("Before you say ready"), fix the real
     findings and write the result into the pull request. If you cannot start one, tell the main session
     which one is missing: it starts it.
   Without write access, or in a project that belongs to an employer: add
   `~/.devkit/projects/github.com/andmev/devkit/backlog/<date>-<name>.md`.
6. **Mark as handled.** After the fix is in place, append one line per record to
   `~/.claude/feedback/handled.jsonl`:
   `{"id": "<id>", "handled": "YYYY-MM-DD", "strength": "<strength>", "action": "memory|rule|merged|none", "file": "<path>", "cause": "<one sentence>", "devkit": "<PR or file or none>"}`
7. **Report.** One line per change: `<file>: <rule>`. One line per record with action
   `none`.

## Limits

- One step of learning: a mistake in the learning itself is fixed there. It does not start a new learning.
- Add or make stricter only. Never remove or weaken a rule. If a new rule conflicts with an
  existing one, change neither and report the conflict.
- One idea per rule. Short. Each rule has its date and cause.
- Never copy the prompt text, secrets or personal data into a rule, a note or
  `handled.jsonl`.
- Never write `CLAUDE.md`, `AGENTS.md` or other files in a project repository. The only exception is the
  worktree of devkit in step 5.

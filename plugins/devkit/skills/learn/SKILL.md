---
name: learn
description: Turn the user's recorded frustration (~/.claude/feedback/unhappy.jsonl, written by the devkit Jev hook) into one rule each - a memory note or a dated rule line. Use when the session context says that unhandled unhappy records exist, or when the user says "learn", "what did I complain about", "improve your rules".
---

# Learn

The devkit Jev hook writes a record when a prompt corrects the agent (the user is unhappy
with it). Disagreement in a discussion (design feedback) and reports of other problems are
not recorded here. This skill finds what the agent did wrong and writes one rule, so that it does not
happen again. It does not ask the user. It acts and reports.

## Input

- `~/.claude/feedback/unhappy.jsonl`: one JSON object per line: `ts`, `cwd`, `p`, `prompt`
  (secrets removed, pasted text replaced by `[pasted text]`), `strength` (`mild` | `medium`
  | `strong`; missing = `medium`), `harness`; newer records also `kind` (`correction`) and
  `agent` (the end of what the agent said just before, secrets removed).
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

If it prints nothing, say "no new unhappy records" and stop.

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
   - **Memory note.** Folder `~/.claude/projects/<slug>/memory/`. Claude Code keeps memory
     under the main checkout, also when you work in a worktree. Get the main checkout:
     `dirname "$(git rev-parse --path-format=absolute --git-common-dir)"`. The slug is that
     path with `/` and `.` changed to `-`. Check that `~/.claude/projects/<slug>/` exists;
     if not, list `~/.claude/projects/` and use the folder that matches the main checkout.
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
5. **Mark as handled.** After the fix is in place, append one line per record to
   `~/.claude/feedback/handled.jsonl`:
   `{"id": "<id>", "handled": "YYYY-MM-DD", "strength": "<strength>", "action": "memory|rule|merged|none", "file": "<path>", "cause": "<one sentence>"}`
6. **Report.** One line per change: `<file>: <rule>`. One line per record with action
   `none`.

## Limits

- Add or make stricter only. Never remove or weaken a rule. If a new rule conflicts with an
  existing one, change neither and report the conflict.
- One idea per rule. Short. Each rule has its date and cause.
- Never copy the prompt text, secrets or personal data into a rule, a note or
  `handled.jsonl`.
- Never write `CLAUDE.md`, `AGENTS.md` or other files in a project repository.

#!/usr/bin/env python3
"""SessionStart hook: give the agent the devkit text, the project rules, the user rules
(Copilot CLI only) and a learn reminder. Prints one JSON object. Always exits 0."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

CAP = 40000
TEXT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "devkit-context.md")


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def build_context(cwd: str, harness: str, home: str) -> str:
    store = lib.store_dir(cwd, create=True) if cwd else ""
    lines = _read(TEXT).splitlines()
    if store:
        text = "\n".join(lines).replace("{store}", store)
    else:  # no store: drop the whole "## Store" section, not only its lines
        keep, skip = [], False
        for line in lines:
            if line.startswith("## "):
                skip = line.strip() == "## Store"
            if not skip:
                keep.append(line)
        text = "\n".join(keep)
    parts = [text.strip()]
    rules = _read(os.path.join(store, "rules.md")) if store else ""
    if rules.strip():
        parts.append("## Project rules (%s)\n\n%s" % (os.path.join(store, "rules.md"),
                                                       rules.strip()))
    if harness == "copilot":
        user = _read(os.path.join(home, ".claude", "CLAUDE.md"))
        if user.strip():
            note = "\n[devkit: cut at %d characters]" % CAP if len(user) > CAP else ""
            parts.append("## User rules (~/.claude/CLAUDE.md)\n\n%s%s" % (user[:CAP], note))
    try:  # a bad feedback file must not remove the rest of the context
        n = lib.unhandled_count(lib.feedback_dir())
    except Exception:
        n = 0
    if n:
        parts.append("devkit: %d unhandled unhappy record(s) in %s. Before other work, run "
                     "the devkit learn skill." % (n, os.path.join(lib.feedback_dir(),
                                                                 "unhappy.jsonl")))
    return "\n\n".join(parts)


def main() -> None:
    h = "claude"
    try:
        h = lib.harness()
        cwd = lib.read_event().get("cwd") or os.getcwd()
        text = build_context(str(cwd), h, os.path.expanduser("~"))
    except Exception:
        text = ""
    sys.stdout.write(json.dumps(lib.context_json(text, h)))
    sys.stdout.flush()


if __name__ == "__main__":
    main()

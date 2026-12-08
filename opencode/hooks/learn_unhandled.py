#!/usr/bin/env python3
"""Print the unhandled unhappy records of OpenCode, one JSON object per line, with "id" and
"strength" set (the learn skill, job 1). OpenCode only: the devkit plugin blocks a shell
command it cannot analyze (a here-document) while a shell deny or ask rule exists, so the
learn skill runs this file with plain arguments. Python 3.9+, standard library only.

Feedback folder: $OPENCODE_CONFIG_DIR, else $XDG_CONFIG_HOME/opencode, else
~/.config/opencode, then devkit/feedback. The record id is
<ts>-<first 12 hex chars of sha256(prompt)>.
"""
import hashlib
import json
import os


def feedback_dir() -> str:
    base = os.environ.get("OPENCODE_CONFIG_DIR") or os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "opencode")
    return os.path.join(base, "devkit", "feedback")


def rid(r: dict) -> str:
    return r.get("ts", "") + "-" + hashlib.sha256(r.get("prompt", "").encode()).hexdigest()[:12]


def main() -> None:
    d = feedback_dir()
    done = set()
    if os.path.exists(os.path.join(d, "handled.jsonl")):
        with open(os.path.join(d, "handled.jsonl"), encoding="utf-8") as f:
            for line in f:
                try:
                    done.add(json.loads(line)["id"])
                except Exception:
                    pass
    if os.path.exists(os.path.join(d, "unhappy.jsonl")):
        with open(os.path.join(d, "unhappy.jsonl"), encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                if not isinstance(r, dict) or rid(r) in done:
                    continue
                r["id"] = rid(r)
                if not r.get("strength"):
                    r["strength"] = "medium"
                print(json.dumps(r, ensure_ascii=False))


if __name__ == "__main__":
    main()

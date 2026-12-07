#!/usr/bin/env python3
"""SessionStart hook: print the devkit routing guide (references/routing.md).

Claude Code adds the plain stdout of a SessionStart hook to Claude's context
(https://code.claude.com/docs/en/hooks). The guide tells Claude how to use the
"devkit route:" line that jev_prompt.py prints for each prompt (D28, D31).
No network. All errors are silent; the hook always exits 0.
"""
import json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import devkitlib  # noqa: E402

GUIDE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "references", "routing.md")


def main() -> None:
    event = {}
    try:
        if not sys.stdin.isatty():          # never wait for input from a terminal
            event = json.load(sys.stdin)
    except Exception:
        event = {}
    cwd = (event.get("cwd") if isinstance(event, dict) else "") or os.getcwd()
    if not devkitlib.devkit_active(cwd):
        return                  # devkit is not set up in this project (D27)
    try:
        with open(GUIDE, encoding="utf-8") as f:
            text = f.read().strip()
    except Exception:
        return
    if text:
        print(text)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)

#!/usr/bin/env python3
"""SessionStart hook: print the devkit routing guide (references/routing.md).

Claude Code adds the plain stdout of a SessionStart hook to Claude's context
(https://code.claude.com/docs/en/hooks). The guide tells Claude how to use the
"devkit route:" line that jev_prompt.py prints for each prompt (D28, D31).
No network. All errors are silent; the hook always exits 0.
"""
import os
import sys

GUIDE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "references", "routing.md")


def main() -> None:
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

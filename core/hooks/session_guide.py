#!/usr/bin/env python3
"""SessionStart hook: print the devkit routing guide (references/routing.md) and the
project rules (<project_dir>/rules.md).

Claude Code adds the plain stdout of a SessionStart hook to Claude's context
(https://code.claude.com/docs/en/hooks). The guide tells Claude how to use the
"devkit route:" line that jev_prompt.py prints for each prompt (D28, D31). In the guide,
${CLAUDE_PLUGIN_ROOT} becomes the real plugin folder, and a last line gives the project
folder in the devkit store. The rules are
the dated lessons of this project; they are in the devkit store, not in the repository.
The output stays under MAX_CHARS: the hook output has a cap of 10000 characters.
No network. All errors are silent; the hook always exits 0.
"""
import json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import devkitlib  # noqa: E402

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUIDE = os.path.join(PLUGIN_ROOT, "references", "routing.md")
MAX_CHARS = 9000


def read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except Exception:
        return ""


def rules_part(folder: str, room: int) -> str:
    """Return the rules.md part, cut to `room` characters with a note, or ""."""
    path = os.path.join(folder, "rules.md")
    rules = read(path)
    if not rules:
        return ""
    part = "## Project rules (from %s)\n\n%s" % (path, rules)
    if len(part) <= room:
        return part
    note = "\n\n[Cut here. Read the full file: %s]" % path
    if room <= len(note) + 200:
        return ""
    return part[:room - len(note)].rstrip() + note


def main() -> None:
    event = {}
    try:
        if not sys.stdin.isatty():          # never wait for input from a terminal
            event = json.load(sys.stdin)
    except Exception:
        event = {}
    cwd = (event.get("cwd") if isinstance(event, dict) else "") or os.getcwd()
    if not devkitlib.devkit_active(cwd):
        return                  # devkit is not set up for this project (D27)
    folder = devkitlib.project_dir(cwd)
    # The Bash tool can lack $CLAUDE_PLUGIN_ROOT, so give the real path and the folder.
    text = read(GUIDE).replace("${CLAUDE_PLUGIN_ROOT}", PLUGIN_ROOT)
    if text:
        text += "\n\ndevkit project folder: %s" % folder
    text = text[:MAX_CHARS]
    rules = rules_part(folder, MAX_CHARS - len(text) - 4)   # "\n\n" between, "\n" at the end, total < MAX_CHARS
    out = "\n\n".join(p for p in (text, rules) if p)
    if out:
        print(out)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)

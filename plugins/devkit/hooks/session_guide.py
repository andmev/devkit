#!/usr/bin/env python3
"""SessionStart hook: print the devkit routing guide (references/routing.md) and the
project rules (<project_dir>/rules.md).

Claude Code and Kiro CLI add the plain stdout of a SessionStart hook to the agent context
(https://code.claude.com/docs/en/hooks, https://kiro.dev/docs/hooks.md). The guide tells the
agent how to use the "devkit route:" line that jev_prompt.py prints for each prompt (D28,
D31). In the guide, the devkit root token of the harness (the Claude plugin root variable or
the Kiro devkit folder expression) becomes the real folder, and a last line gives the project
folder in the devkit store. The rules are
the dated lessons of this project; they are in the devkit store, not in the repository.
The output stays under MAX_CHARS: the hook output has a cap of 10000 characters.
Kiro: Kiro CLI 3.6+ gives the agent only the first part of a hook output above 3,000
characters (https://kiro.dev/docs/hooks/types/ "Long Hook output"). The Kiro output is a short
guide under KIRO_MAX_CHARS: first the project folder, the session ID and the project rules,
then the absolute path of the full routing guide for the agent to read.
No network. All errors are silent; the hook always exits 0.
"""
import os, re, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import devkitlib  # noqa: E402
import harness_io  # noqa: E402

PLUGIN_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUIDE = os.path.join(PLUGIN_ROOT, "references", "routing.md")
MAX_CHARS = 9000
KIRO_MAX_CHARS = 2800           # Kiro cuts at 3,000 characters; keep a margin
KIRO_POINTER = ("devkit routing guide: read %s now, before you start the work. The `devkit route:` "
                "line of each prompt is a hint; the size of the task decides the path. The guide "
                "says where devkit data goes and when to use the plan and exec skills.")
# The root token that the build wrote into the guide: Claude "${..._PLUGIN_ROOT}", Kiro
# "${KIRO_HOME:-$HOME/.kiro}/devkit".
ROOT_TOKEN = re.compile(r"\$\{[A-Z_]*PLUGIN_ROOT\}|\$\{KIRO_HOME:-\$HOME/\.kiro\}/devkit")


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


def kiro_guide(folder: str, sid) -> str:
    """Return the short Kiro guide: header lines, project rules (cut), routing pointer."""
    head = "devkit project folder: %s" % folder
    if isinstance(sid, str) and sid:
        # Kiro: hooks get the session ID, the agent does not; exec stats need it to pick
        # this session's log (sessions.py --session), not the newest one.
        head += "\ndevkit session id: %s" % sid
    pointer = KIRO_POINTER % GUIDE
    rules = rules_part(folder, KIRO_MAX_CHARS - len(head) - len(pointer) - 5)
    return "\n\n".join(p for p in (head, rules, pointer) if p)


def main() -> None:
    harness = harness_io.harness_from_argv()
    event = harness_io.read_event(harness)      # {} on a terminal or bad input
    cwd = event.get("cwd") or os.getcwd()
    if not devkitlib.devkit_active(cwd):
        return                  # devkit is not set up for this project (D27)
    folder = devkitlib.project_dir(cwd)
    if harness == "kiro":
        harness_io.write_result(harness, text=kiro_guide(folder, event.get("session_id")))
        return
    # The shell tool can lack the root variable, so give the real path and the folder.
    text = ROOT_TOKEN.sub(lambda m: PLUGIN_ROOT, read(GUIDE))
    if text:
        text += "\n\ndevkit project folder: %s" % folder
    text = text[:MAX_CHARS]
    rules = rules_part(folder, MAX_CHARS - len(text) - 4)   # "\n\n" between, "\n" at the end, total < MAX_CHARS
    out = "\n\n".join(p for p in (text, rules) if p)
    harness_io.write_result(harness, text=out)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)

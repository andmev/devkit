"""Shared helpers for the devkit hooks. Python 3 standard library only.

Ported from andmev/dev-kit v1 plugins/kit/hooks/kitlib.py; changes: kept only what
jev_router.py uses (state_dir, read_event, emit, git_toplevel, repo_root). Removed the
.claude/conveyor.md config and the conveyor run state. Added jev_denied(), which reads
the project's AGENTS.md "Permissions" section. State folder: ~/.claude/devkit
(tests set DEVKIT_STATE_DIR).

The functions here never raise for bad input: they return safe defaults.
"""
import json
import os
import re
import subprocess
import sys


def state_dir() -> str:
    """Return the folder for devkit logs. Tests set DEVKIT_STATE_DIR."""
    return os.environ.get("DEVKIT_STATE_DIR") or os.path.expanduser("~/.claude/devkit")


def read_event() -> dict:
    """Read the hook event JSON from stdin. Return {} if it is not valid."""
    try:
        data = json.load(sys.stdin)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj))
    sys.stdout.flush()


def git_toplevel(cwd: str) -> str:
    """Return the root of the git worktree that contains cwd, or "" if none."""
    try:
        out = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=1.5,
        )
        if out.returncode == 0:
            return os.path.realpath(out.stdout.strip())
    except Exception:
        pass
    return ""


def repo_root(cwd: str) -> str:
    return git_toplevel(cwd) or os.path.realpath(cwd or os.getcwd())


# ---- Jev permission ------------------------------------------------------
#
# The devkit `setup` questionnaire writes a "Permissions" section into the project's
# AGENTS.md. One of its questions is "May task text go to Jev (TypeSafe)?" with the
# answer allow, ask or deny. The router is ON by default. It is OFF only when a line
# in that section names Jev and has the word "deny", for example:
#
#     ## Permissions
#     - May task text go to Jev (TypeSafe)? deny
#
# This is a plain text check, not a parser. "ask" counts as allowed: a hook cannot ask.

HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
JEV_RE = re.compile(r"\bjev\b", re.IGNORECASE)
DENY_RE = re.compile(r"\bdeny\b", re.IGNORECASE)


def find_agents_md(cwd: str) -> str:
    """Return AGENTS.md at the repository root of cwd, or "" if there is none."""
    path = os.path.join(repo_root(cwd), "AGENTS.md")
    return path if os.path.isfile(path) else ""


def permissions_section(text: str) -> str:
    """Return the body of the first "Permissions" heading, up to the next heading
    of the same or a higher level. Return "" if there is no such heading."""
    lines = (text or "").splitlines()
    for i, line in enumerate(lines):
        m = HEADING_RE.match(line)
        if not m or not m.group(2).lower().startswith("permissions"):
            continue
        level = len(m.group(1))
        body = []
        for nxt in lines[i + 1:]:
            h = HEADING_RE.match(nxt)
            if h and len(h.group(1)) <= level:
                break
            body.append(nxt)
        return "\n".join(body)
    return ""


def jev_denied(cwd: str) -> bool:
    """True if the AGENTS.md "Permissions" section denies sending text to Jev."""
    path = find_agents_md(cwd)
    if not path:
        return False
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            section = permissions_section(f.read())
    except Exception:
        return False
    return any(JEV_RE.search(line) and DENY_RE.search(line) for line in section.splitlines())

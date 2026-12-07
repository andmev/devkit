"""Shared helpers for the devkit hooks. Python 3 standard library only.

Ported from andmev/dev-kit v1 plugins/kit/hooks/kitlib.py; changes: kept only what
jev_router.py uses (state_dir, read_event, emit, git_toplevel, repo_root). Removed the
.claude/conveyor.md config and the conveyor run state. Added jev_denied(), which reads
the "Permissions" section of the project's AGENTS.md and CLAUDE.local.md, and
SECRET_PATTERNS / redact_secrets(), which both Jev hooks use. State folder:
~/.claude/devkit (tests set DEVKIT_STATE_DIR).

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


# ---- Secret redaction ----------------------------------------------------
#
# Both Jev hooks remove these patterns before they send text to TypeSafe.
# The key=value pattern also finds quoted JSON keys, for example {"password":"hunter2"}.

SECRET_PATTERNS = [
    r"sk-[A-Za-z0-9_\-]{16,}",                      # OpenAI / Anthropic style keys
    r"gh[pousr]_[A-Za-z0-9]{20,}", r"github_pat_[A-Za-z0-9_]{20,}",
    r"AKIA[0-9A-Z]{16}", r"xox[abprs]-[A-Za-z0-9\-]{10,}",
    r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}",  # JWT
    r"(?i)bearer\s+[A-Za-z0-9._\-]{16,}",
    r"""(?i)(password|passwd|pwd|secret|token|api[_-]?key)["']?\s*[:=]\s*("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\S+)""",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----",
    r"[A-Za-z0-9+/_\-]{40,}",                         # long opaque strings
    r"[\w.+\-]+@[\w\-]+\.[\w.\-]+",                   # e-mail addresses
]


def redact_secrets(text: str) -> str:
    """Replace each match of SECRET_PATTERNS with [REDACTED]."""
    for pat in SECRET_PATTERNS:
        text = re.sub(pat, "[REDACTED]", text)
    return text


# ---- Jev permission ------------------------------------------------------
#
# The devkit `setup` questionnaire writes a "Permissions" section into the project's
# AGENTS.md (mode "in the repository") or CLAUDE.local.md (mode "local only"), both at
# the repository root. One of its questions is "May task text go to Jev (TypeSafe)?"
# with the answer allow, ask or deny. The hooks send text only when no line in the
# section of either file names Jev and has the word "deny" or "ask", for example:
#
#     ## Permissions
#     - task text to Jev (TypeSafe) for model routing and unhappy detection: ask
#
# A hook cannot ask the user, so "ask" sends nothing, the same as "deny".
# No file or no Permissions section: the hooks send (default on).
# This is a plain text check, not a parser.

HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
JEV_RE = re.compile(r"\bjev\b", re.IGNORECASE)
BLOCK_RE = re.compile(r"\b(deny|ask)\b", re.IGNORECASE)
PERMISSION_FILES = ("AGENTS.md", "CLAUDE.local.md")


def main_worktree_root(cwd: str) -> str:
    """Return the root of the main worktree when cwd is in a linked worktree, else "".
    The parent of `git rev-parse --git-common-dir` is the main worktree root."""
    try:
        out = subprocess.run(
            ["git", "-C", cwd, "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True, text=True, timeout=1.5,
        )
        if out.returncode != 0:
            return ""
        main = os.path.realpath(os.path.dirname(out.stdout.strip()))
    except Exception:
        return ""
    return main if main != git_toplevel(cwd) else ""


def permission_files(cwd: str) -> list:
    """Return the files that can hold the Permissions section: those at the repository
    root of cwd and, in a linked worktree, also those at the main worktree root. An ignored
    CLAUDE.local.md stays in the main worktree when a new worktree is made."""
    roots = [repo_root(cwd)]
    main = main_worktree_root(cwd)
    if main:
        roots.append(main)
    paths = [os.path.join(root, name) for root in roots for name in PERMISSION_FILES]
    return [p for p in paths if os.path.isfile(p)]


def devkit_active(cwd: str) -> bool:
    """True if /devkit:setup ran in this project: AGENTS.md or CLAUDE.local.md (here or in the
    main worktree) has a "## devkit" section. Without it every devkit hook does nothing (D27)."""
    for path in permission_files(cwd):
        try:
            with open(path, encoding="utf-8") as f:
                fence = False
                for line in f:
                    if re.match(r"^\s*(```|~~~)", line):
                        fence = not fence          # skip fenced code blocks
                        continue
                    # a real heading starts at column 0; indented lines are code or quotes
                    if not fence and re.match(r"^##[ \t]+devkit[ \t]*$", line.rstrip("\r\n"), re.IGNORECASE):
                        return True
        except Exception:
            pass
    return False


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
    """True if the hooks must not send text to Jev: the "Permissions" section of
    AGENTS.md or CLAUDE.local.md (in this worktree or in the main worktree) answers
    "deny" or "ask" for Jev."""
    for path in permission_files(cwd):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                section = permissions_section(f.read())
        except Exception:
            continue
        if any(JEV_RE.search(line) and BLOCK_RE.search(line) for line in section.splitlines()):
            return True
    return False

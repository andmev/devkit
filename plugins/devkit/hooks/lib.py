"""Shared helpers for the devkit v3 hooks. Python 3.9 standard library only.

Source: andmev/devkit core/hooks/devkitlib.py and core/hooks/jev_prompt.py @ 226c5b0
(v2). Cut only: store key, secret redaction, record id and count. Removed project.md,
aliases, permissions, OpenCode and the CLI. Added harness() and context_json().

The functions never raise for bad input: they return safe defaults.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse

# ---- Event and output -----------------------------------------------------


def read_event() -> dict:
    """Read the hook event JSON from stdin. Return {} if it is not valid."""
    try:
        data = json.load(sys.stdin)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def harness() -> str:
    """"copilot" in Copilot CLI (it sets COPILOT_CLI), else "claude"."""
    return "copilot" if os.environ.get("COPILOT_CLI") else "claude"


def context_json(text: str, harness: str, event: str = "SessionStart") -> dict:
    """Hook output. Claude Code reads both forms without dedupe, so print one."""
    if harness == "copilot":
        return {"additionalContext": text}
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}


# ---- Secret redaction (v2, unchanged) ------------------------------------

SECRET_PATTERNS = [
    r"sk-[A-Za-z0-9_\-]{16,}",                      # OpenAI / Anthropic style keys
    r"gh[pousr]_[A-Za-z0-9]{20,}", r"github_pat_[A-Za-z0-9_]{20,}",
    r"AKIA[0-9A-Z]{16}", r"xox[abprs]-[A-Za-z0-9\-]{10,}",
    r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}",  # JWT
    r"(?i)bearer\s+[A-Za-z0-9._\-]{16,}",
    r"""(?i)authorization["']?\s*[:=]\s*["']?\w+\s+[^\s"']+""",
    r"\b(?:[Bb]asic|BASIC)\s+(?=[A-Za-z+/]*(?:\d|=|[a-z][A-Z]))(?:[A-Za-z0-9+/]{4})+"  # user and password in base64
    r"(?:[A-Za-z0-9+/]{4}|[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)(?![\w+/=])",
    r"://[^\s/:@]*:[^\s/@]+@",                         # user and password in a URL
    r"""(?i)(password|passwd|pwd|secret|token|api[_-]?key)["']?\s*[:=]\s*("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\S+)""",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----",
    r"[A-Za-z0-9+/_\-]{40,}",                         # long opaque strings
    r"(?<![\w.+\-])[\w.+\-]+@[\w\-]+\.[\w.\-]+",                   # e-mail addresses
]


def redact_secrets(text: str) -> str:
    """Replace each match of SECRET_PATTERNS with [REDACTED]."""
    for pat in SECRET_PATTERNS:
        text = re.sub(pat, "[REDACTED]", text)
    return text


# ---- Project store (v2 key rules, unchanged) -------------------------------
#
#     git@github.com:Owner/Repo.git -> github.com/Owner/Repo (host lowercase, ".git" cut)
#     no origin remote -> local/<main worktree folder>-<root commit[:12]>
#     not a git repository -> "" (no store)

SUBDIRS = ("specs", "plans", "backlog", "runs")
SCP_RE = re.compile(r"^(?:[^@/\s]+@)?([^:/\s]+):(?!//)(.+)$")
SEGMENT_RE = re.compile(r"^[A-Za-z0-9._~+-]+$")


def devkit_home() -> str:
    return os.path.realpath(os.environ.get("DEVKIT_HOME") or os.path.expanduser("~/.devkit"))


def _git(cwd: str, *args: str) -> str:
    try:
        out = subprocess.run(["git", "-C", cwd or ".", *args], capture_output=True,
                             text=True, timeout=1.5, stdin=subprocess.DEVNULL)
        if out.returncode == 0:
            return out.stdout.strip()
    except Exception:
        pass
    return ""


def valid_key(key: str) -> bool:
    parts = (key or "").split("/")
    return all(p not in ("", ".", "..") and SEGMENT_RE.match(p) for p in parts)


def normalize_remote(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    if "://" in url:
        try:
            p = urllib.parse.urlsplit(url)
        except ValueError:
            return ""
        if p.scheme.lower() == "file":
            return ""
        host, path = p.hostname or "", p.path
    else:
        m = SCP_RE.match(url)
        if not m:
            return ""
        host, path = m.group(1), m.group(2)
    host = host.lower()
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[:-4]
    parts = [s for s in path.split("/") if s]
    if len(parts) < 2 or not valid_key(host):
        return ""
    key = "/".join([host] + parts)
    return key if valid_key(key) else ""


def main_worktree_root(cwd: str) -> str:
    if not _git(cwd, "rev-parse", "--show-toplevel"):
        return ""
    common = _git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return os.path.realpath(os.path.dirname(common)) if common else ""


def root_commit(cwd: str) -> str:
    rows = []
    for line in _git(cwd, "log", "--max-parents=0", "--format=%ct %H", "HEAD").splitlines():
        ts, _, sha = line.partition(" ")
        if ts.isdigit() and sha:
            rows.append((int(ts), sha))
    return min(rows)[1] if rows else ""


def project_key(cwd: str) -> str:
    main = main_worktree_root(cwd)
    if not main:
        return ""
    key = normalize_remote(_git(cwd, "remote", "get-url", "origin"))
    if key:
        return key
    root = root_commit(cwd)
    if not root:
        return ""
    name = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(main)) or "repo"
    key = "local/%s-%s" % (name, root[:12])
    return key if valid_key(key) else ""


def store_dir(cwd: str, create: bool = False) -> str:
    """The project store folder, or "" when there is no key. create makes the folders."""
    key = project_key(cwd)
    if not valid_key(key):
        return ""
    root = os.path.join(devkit_home(), "projects")
    folder = os.path.realpath(os.path.join(root, *key.split("/")))
    if not folder.startswith(os.path.realpath(root) + os.sep):
        return ""
    if create:
        for sub in SUBDIRS:
            try:
                os.makedirs(os.path.join(folder, sub), exist_ok=True)
            except OSError:
                pass
    return folder


# ---- Unhappy records -------------------------------------------------------


def feedback_dir() -> str:
    return os.environ.get("DEVKIT_FEEDBACK_DIR") or os.path.expanduser("~/.claude/feedback")


def record_id(r: dict) -> str:
    """Same id as the learn skill: <ts>-<first 12 hex chars of sha256(prompt)>."""
    ts, prompt = str(r.get("ts") or ""), str(r.get("prompt") or "")
    return ts + "-" + hashlib.sha256(prompt.encode()).hexdigest()[:12]


def _records(path: str) -> list:
    out = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    r = json.loads(line)
                    if isinstance(r, dict):
                        out.append(r)
                except Exception:
                    pass
    except OSError:
        pass
    return out


def _listdir(path: str) -> list:
    try:
        return os.listdir(path)
    except OSError:
        return []


def unhandled_count(folder: str) -> int:
    done = {str(r.get("id")) for r in _records(os.path.join(folder, "handled.jsonl"))}
    for name in _listdir(os.path.join(folder, "taken")):  # another session learns from it now
        try:
            if time.time() - os.path.getmtime(os.path.join(folder, "taken", name)) < 2 * 3600:
                done.add(name)
        except OSError:
            pass
    return sum(1 for r in _records(os.path.join(folder, "unhappy.jsonl"))
               if record_id(r) not in done)

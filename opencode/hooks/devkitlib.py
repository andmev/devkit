"""Shared helpers for the devkit hooks. Python 3 standard library only.

Ported from andmev/dev-kit v1 plugins/kit/hooks/kitlib.py; changes: kept only what
jev_router.py uses (state_dir, read_event, emit, git_toplevel, repo_root). Removed the
.claude/conveyor.md config and the conveyor run state. Added SECRET_PATTERNS /
redact_secrets(), which both Jev hooks use, and the devkit project store (v0.3):
project_key(), project_dir(), devkit_active() and jev_denied(). Log folder:
~/.claude/devkit (tests set DEVKIT_STATE_DIR).

devkit puts nothing into the repository. All devkit data of a project is in one folder per
user: ~/.devkit/projects/<key>/ (tests set DEVKIT_HOME). See "Project store" below.

The functions here never raise for bad input: they return safe defaults.

CLI (skills call it as python3 "<devkit root>/hooks/devkitlib.py" <command>):
    project-dir             print the project folder. Exit 0 if devkit is active (project.md
                            exists); else print the folder that setup would use and exit 3.
    project-dir --create    make the folder and plans/, plans/completed/, backlog/, runs/;
                            print the folder; exit 0.
    project-key             print the project key, for example github.com/owner/repo.
    root-commit             print the root commit that the store uses (the oldest root
                            commit of HEAD). The setup skill uses it for the rename check.
    Not in a git repository, or no key: print a message to stderr and exit 2.
"""
import json
import os
import re
import subprocess
import sys
import urllib.parse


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


# ---- Project store ---------------------------------------------------------
#
# One folder per project: <devkit_home()>/projects/<key>/. The key comes from the origin
# remote of the repository. A linked worktree has the same remote, so it has the same key.
#
#     git@github.com:Owner/Repo.git        -> github.com/Owner/Repo
#     ssh://git@GitHub.com:22/Owner/Repo    -> github.com/Owner/Repo
#     https://user:token@github.com/Owner/Repo.git -> github.com/Owner/Repo
#
# The host is lowercase. Owner and repo keep their case. ".git" is removed.
# No origin remote (or a remote without a host, for example a local path):
#     local/<main worktree folder name>-<first 12 chars of the root commit>
# Not a git repository, or no commit and no remote: no key, devkit is not active.
#
# Folder contents: project.md ("- key: value" lines), permissions.md ("- <item>: allow|ask|deny"
# lines), rules.md, plans/, plans/completed/, backlog/, runs/.
# devkit is active for a project when <folder>/project.md exists.
#
# Renamed or moved repository: when the key folder does not exist, project_dir() returns
# another folder only if its project.md has the same "root commit:" AND
# lists the current key under "aliases:". The setup skill adds the alias after it asks the
# user (alias_candidates() finds the folders to ask about). A fork has the same root commit
# but no alias, so it is a separate project.

PROJECT_SUBDIRS = ("plans", os.path.join("plans", "completed"), "backlog", "runs")
SCP_RE = re.compile(r"^(?:[^@/\s]+@)?([^:/\s]+):(?!//)(.+)$")
SEGMENT_RE = re.compile(r"^[A-Za-z0-9._~+-]+$")


def devkit_home() -> str:
    """Return the devkit store root: $DEVKIT_HOME, else ~/.devkit."""
    return os.path.realpath(os.environ.get("DEVKIT_HOME") or os.path.expanduser("~/.devkit"))


# Keep the text in sync with OPENCODE_EMPTY_CONFIG_DIR in adapters/opencode/devkit.js.
OPENCODE_EMPTY_CONFIG_DIR = (
    "OPENCODE_CONFIG_DIR is set but empty. OpenCode uses an empty value as its config folder "
    "(an empty path is the current folder); devkit cannot follow that safely. Unset "
    "OPENCODE_CONFIG_DIR or set it to a folder.")


def opencode_config_dir(home: str = "") -> tuple:
    """The OpenCode global config folder: (folder, "") or ("", error). OPENCODE_CONFIG_DIR,
    else $XDG_CONFIG_HOME/opencode, else ~/.config/opencode (S = github.com/sst/opencode v2.4.5,
    S/util/src/global.ts:79). OpenCode reads the variable with ??, so an empty value is set
    and means the current folder: devkit returns an error for it, it does not follow it. An
    empty XDG_CONFIG_HOME counts as not set."""
    configured = os.environ.get("OPENCODE_CONFIG_DIR")
    if configured == "":
        return "", OPENCODE_EMPTY_CONFIG_DIR
    if configured:
        return configured, ""
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return os.path.join(xdg if xdg else os.path.join(home or os.path.expanduser("~"), ".config"),
                        "opencode"), ""


def projects_root() -> str:
    return os.path.join(devkit_home(), "projects")


def _git(cwd: str, *args: str) -> str:
    """Run git in cwd. Return stripped stdout, or "" on any error."""
    try:
        out = subprocess.run(["git", "-C", cwd or ".", *args],
                             capture_output=True, text=True, timeout=1.5)
        if out.returncode == 0:
            return out.stdout.strip()
    except Exception:
        pass
    return ""


def normalize_remote(url: str) -> str:
    """Return "host/owner/repo" for a remote URL, or "" if the URL has no host.
    Removes the user, password, port, ".git" and the slashes at the ends."""
    url = (url or "").strip()
    if not url:
        return ""
    host = path = ""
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


def valid_key(key: str) -> bool:
    """True if each "/" part of key is a safe folder name: not empty, not "." or "..",
    only SEGMENT_RE characters (no slash, backslash or NUL)."""
    parts = (key or "").split("/")
    return all(p not in ("", ".", "..") and SEGMENT_RE.match(p) for p in parts)


def key_folder(key: str) -> str:
    """Return the store folder of key, or "" if key is not valid or the folder is not
    inside projects_root()."""
    if not valid_key(key):
        return ""
    root = os.path.realpath(projects_root())
    folder = os.path.realpath(os.path.join(root, *key.split("/")))
    return folder if folder.startswith(root + os.sep) else ""


def main_worktree_root(cwd: str) -> str:
    """Return the root of the main worktree of the repository that contains cwd, or ""
    if cwd is not in a git worktree. The parent of `--git-common-dir` is the main root."""
    if not git_toplevel(cwd):
        return ""
    common = _git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common:
        return ""
    return os.path.realpath(os.path.dirname(common))


def root_commit(cwd: str) -> str:
    """Return the hash of the oldest root commit of HEAD, or "" (no commit, no repo)."""
    out = _git(cwd, "log", "--max-parents=0", "--format=%ct %H", "HEAD")
    rows = []
    for line in out.splitlines():
        ts, _, sha = line.partition(" ")
        if ts.isdigit() and sha:
            rows.append((int(ts), sha))
    return min(rows)[1] if rows else ""


def project_key(cwd: str) -> str:
    """Return the store key of the project that contains cwd, or "" (see "Project store")."""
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


def read_fields(path: str) -> dict:
    """Read "- key: value" lines of a markdown file into {lowercase key: [values]}."""
    fields = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = re.match(r"^\s*[-*]\s+([^:]+?)\s*:\s*(.*?)\s*$", line)
                if m:
                    fields.setdefault(m.group(1).strip().lower(), []).append(m.group(2))
    except Exception:
        pass
    return fields


def _repo_name(key: str) -> str:
    """Return the repo name of a key: the last part; for a local key without "-<hash>"."""
    last = key.rstrip("/").rsplit("/", 1)[-1]
    if key.startswith("local/"):
        last = re.sub(r"-[0-9a-f]{12}$", "", last)
    return last.lower()


def _same_commit(a: str, b: str) -> bool:
    a, b = a.strip().lower(), b.strip().lower()
    n = min(len(a), len(b))
    return n >= 7 and a[:n] == b[:n]


def _store_projects() -> list:
    """Return (key, folder) for each folder in the store that has a project.md."""
    root = projects_root()
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        depth = os.path.relpath(dirpath, root).count(os.sep)
        if "project.md" in filenames and dirpath != root:
            found.append((os.path.relpath(dirpath, root).replace(os.sep, "/"), dirpath))
            dirnames[:] = []                # a project folder holds no other project
        elif depth >= 6:
            dirnames[:] = []
        else:
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
    return sorted(found)


def alias_candidates(cwd: str, key: str = "") -> list:
    """Return the store folders (other than the key folder) whose project.md has the same
    root commit as cwd (any owner, any name: a moved, renamed or forked repo). The setup skill
    asks the user about them. Only an alias that the user confirmed joins two keys."""
    key = key or project_key(cwd)
    root = root_commit(cwd) if key else ""
    if not key or not root:
        return []
    out = []
    for other, folder in _store_projects():
        if other == key:
            continue
        fields = read_fields(os.path.join(folder, "project.md"))
        if any(_same_commit(c, root) for c in fields.get("root commit", [])):
            out.append(folder)
    return out


def _aliases(folder: str) -> set:
    values = read_fields(os.path.join(folder, "project.md")).get("aliases", [])
    return {a.strip().strip("`") for v in values for a in re.split(r"[,\s]+", v) if a.strip()}


def project_dir(cwd: str) -> str:
    """Return the existing store folder of the project that contains cwd, or ""."""
    key = project_key(cwd)
    folder = key_folder(key)
    if not folder:
        return ""
    if os.path.isdir(folder):
        return folder
    for other in alias_candidates(cwd, key):
        if key in _aliases(other):
            return other
    return ""


def would_be_dir(cwd: str) -> str:
    """Return the folder that the project uses or will use, or "" if there is no key."""
    folder = key_folder(project_key(cwd))
    if not folder:
        return ""
    return project_dir(cwd) or folder


def devkit_active(cwd: str) -> bool:
    """True if /devkit:setup ran for this project: <project_dir>/project.md exists.
    Without it every devkit hook does nothing (D27)."""
    folder = project_dir(cwd)
    return bool(folder) and os.path.isfile(os.path.join(folder, "project.md"))


# ---- Jev permission ------------------------------------------------------
#
# The setup questionnaire writes <project_dir>/permissions.md, one line per item:
#
#     - task text to Jev (TypeSafe) for model routing and unhappy detection: ask
#
# The repository's own rules come first: a "Permissions" section in AGENTS.md, CLAUDE.md or
# CLAUDE.local.md at the root of the checkout or of the main worktree counts too (read only).
# The strictest answer wins.
# A hook cannot ask the user, so "ask" sends nothing, the same as "deny".
# No Jev line in any of these files: the hooks send (default on).

JEV_RE = re.compile(r"\bjev\b", re.IGNORECASE)
BLOCK_RE = re.compile(r"\b(deny|ask)\b", re.IGNORECASE)


REPO_RULE_FILES = ("AGENTS.md", "CLAUDE.md", "CLAUDE.local.md")
HEADING_RE = re.compile(r"^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$")   # CommonMark: up to 3 spaces


def _read_lines(path: str) -> list:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().splitlines()
    except Exception:
        return []


def permissions_section(lines: list) -> list:
    """Return the lines under each "Permissions" heading, up to the next heading of the
    same or a higher level."""
    out, level = [], 0
    for line in lines:
        m = HEADING_RE.match(line)
        if m:
            n = len(m.group(1))
            if level and n <= level:
                level = 0
            if not level and re.match(r"(?i)permissions\b", m.group(2)):
                level = n
                continue
        if level:
            out.append(line)
    return out


CODEX_RE = re.compile(r"\bcodex\b", re.IGNORECASE)
LEVEL = {"allow": 0, "ask": 1, "deny": 2}


def _answer(lines: list, item_re) -> int:
    """Strictest answer (0 allow, 1 ask, 2 deny, -1 no line) of the lines that name the item.
    Any line format counts: "- item: deny", "- May ... Jev? deny", "Jev - ask"."""
    best = -1
    for line in lines:
        if not item_re.search(line):
            continue
        words = re.findall(r"\b(allow|ask|deny)\b", line, re.IGNORECASE)
        if words:
            best = max(best, LEVEL[words[-1].lower()])
    return best


def _jev_blocked(lines: list) -> bool:
    return _answer(lines, JEV_RE) >= 1


def permission(cwd: str, item_re) -> str:
    """Strictest answer for an item over the store permissions.md and the "Permissions"
    sections of the repository files (checkout root and main worktree root). Returns
    "allow", "ask" or "deny"; no line anywhere = "allow"."""
    best = -1
    folder = project_dir(cwd)
    if folder:
        best = max(best, _answer(_read_lines(os.path.join(folder, "permissions.md")), item_re))
    roots = {r for r in (git_toplevel(cwd), main_worktree_root(cwd)) if r}
    for root in sorted(roots):
        for name in REPO_RULE_FILES:
            best = max(best, _answer(permissions_section(_read_lines(os.path.join(root, name))), item_re))
    return {2: "deny", 1: "ask"}.get(best, "allow")


def jev_denied(cwd: str) -> bool:
    """True if the hooks must not send text to Jev: a Jev line has the answer "deny" or
    "ask" in the store permissions.md or in a "Permissions" section of the repository's
    AGENTS.md, CLAUDE.md or CLAUDE.local.md (checkout root and main worktree root)."""
    return permission(cwd, JEV_RE) != "allow"


# ---- CLI -------------------------------------------------------------------

def cli(argv: list, cwd: str = "") -> int:
    cwd = cwd or os.getcwd()
    cmd = argv[0] if argv else ""
    if cmd in ("codex-permission", "jev-permission") and not argv[1:]:
        print(permission(cwd, CODEX_RE if cmd == "codex-permission" else JEV_RE))
        return 0
    if cmd not in ("project-dir", "project-key", "root-commit") \
            or any(a != "--create" for a in argv[1:]) or (cmd != "project-dir" and argv[1:]):
        sys.stderr.write("usage: devkitlib.py project-dir [--create] | project-key | "
                         "root-commit | codex-permission | jev-permission\n")
        return 2
    if cmd == "root-commit":
        root = root_commit(cwd) if git_toplevel(cwd) else ""
        if not root:
            sys.stderr.write("devkit: no commit here (not a git repository, or no commit)\n")
            return 2
        print(root)
        return 0
    key = project_key(cwd)
    if not key:
        sys.stderr.write("devkit: no project here (not a git repository, or no commit and "
                         "no origin remote)\n")
        return 2
    if cmd == "project-key":
        print(key)
        return 0
    folder = would_be_dir(cwd)
    if not folder:
        sys.stderr.write("devkit: the project key is not a safe folder name\n")
        return 2
    if "--create" in argv[1:]:
        for sub in PROJECT_SUBDIRS:
            os.makedirs(os.path.join(folder, sub), exist_ok=True)
        print(folder)
        return 0
    print(folder)
    return 0 if devkit_active(cwd) else 3


if __name__ == "__main__":
    sys.exit(cli(sys.argv[1:]))

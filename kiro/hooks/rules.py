#!/usr/bin/env python3
"""One rule set for every harness: canonical rules and their native renderers.

Canonical sources (the only place where devkit keeps rules):
- Project rules: `<store>/project.md`, the lines `- setup rules:` (the setup skill writes it)
  and `- learn rules:` (the learn skill adds to it). Syntax: `` `<rule>` (deny|ask|allow) ``,
  comma-separated.
- Global rules: `~/.devkit/rules/global.md` (DEVKIT_HOME in tests). Sections:
  `## Permissions` (`` - deny: `Bash(x *)` (YYYY-MM-DD: cause.) ``), `## Guards`
  (`` - guard: `<tool matcher>` `<script name>` (...) ``, the script is in
  `~/.devkit/rules/guards/`), `## Lines` (`- <rule line text>`).

A rule is written in Claude Code permission syntax (https://code.claude.com/docs/en/permissions).
Record: {scope: global|project, kind: deny|ask|allow|guard|line, match, date, cause} (+ script
for a guard).

Renderers plan the native config of one harness. They add or make stricter only: they never
delete or weaken a rule, and they keep every rule and key that they do not own. The one
exception is `--previous-setup-rules` (a setup rerun after the user changed the preset): it
removes the old setup rules that the new setup rules line no longer has, as setup did before.
A target file with malformed JSON stops the run before any write.

Claude Code files are never written by rules.py. Claude Code applies its own Edit and Read deny
rules only to its own file tools, so a Python writer would bypass them (symlinks, broad
patterns, global files). rules.py prints the planned change (`claude plan`: per file the
exact old_string/new_string for one Edit call, or the content for the Write tool, and the
rules that it adds); the agent makes it with the Edit or Write tool, and a deny rule blocks it
like any other edit. The plan (same output that setup and learn wrote before this module):
- project: `<checkout>/.claude/settings.local.json` `permissions.deny` / `permissions.ask`.
- global: `~/.claude/settings.json` `permissions.*` and `hooks.PreToolUse` guard entries
  (script in `~/.claude/hooks/`); rule lines in `~/.claude/CLAUDE.md`, in the style of the
  file (numbered or bullet list).

Kiro renderer (Task 8; files below KIRO_HOME, default ~/.kiro; see the section "Kiro
renderer" below): rules.py writes these files. Project rules in
`workspace-roots/<sha256(project path)[:16]>/permissions.yaml`, global rules in
`settings/permissions.yaml`, guards as PreToolUse hooks in `hooks/devkit-guards.json` (script
in `devkit/guards/`, run through `devkit/guards/_run_guard.py` that gives the guard the devkit
tool names), rule lines in `steering/devkit-rules.md` with `inclusion: always`. Allow rules
stay Claude-only. A rule that Kiro cannot express is reported, not dropped silently. Writes
are atomic (temp file + rename); a changed file that existed gets a backup next to it
(`<file>.bak-YYYYMMDD`, below KIRO_HOME).

OpenCode renderer (v2.4.5; files below the OpenCode config dir: OPENCODE_CONFIG_DIR, else
$XDG_CONFIG_HOME/opencode, else ~/.config/opencode; see the section "OpenCode renderer"
below): rules.py writes these files. Global rules at the end of the `permissions` array of
`opencode.jsonc` (else `opencode.json`; comments stay), rule lines in a devkit block of the
user's `AGENTS.md` when it exists, else in `devkit/global-rules.md`, which the `instructions`
key of the config lists (devkit never creates AGENTS.md: OpenCode reads ~/.claude/CLAUDE.md
only while it is missing), project rules and guards in the devkit-owned `devkit/rules.json` (the devkit
OpenCode plugin reads it), guard scripts in `devkit/guards/`. Allow rules stay Claude-only. A
rule that OpenCode cannot express is reported. Same atomic writes and backups as Kiro.

CLI (skills run python3 "<devkit root>/hooks/rules.py" <command>):
    apply --harness claude|kiro|opencode|all-installed [--current claude|kiro|opencode]
          [--scope project|global|all] [--project DIR] [--previous-setup-rules TEXT] [--dry-run]
          Writes the Kiro and OpenCode files and prints the claude plan for the agent.
          all-installed: every installed harness (the --current one, Claude Code when
          ~/.claude exists, Kiro CLI when KIRO_HOME/devkit/install-manifest.json exists,
          OpenCode when <OpenCode config dir>/devkit/install-manifest.json exists), so one rule
          change reaches all of them. Only the --current harness creates a new Claude project
          file (it is in the repository); the Kiro and OpenCode project files are outside the
          repository, so any run may create them.
          --dry-run: write nothing, print each full new file.
    add --scope global|project [--project DIR] --kind deny|ask|allow|guard|line --match TEXT
        [--script NAME] [--date YYYY-MM-DD] [--cause TEXT]
    migrate --harness claude|kiro|opencode [--dry-run]   import learn's old rules into global.md
    list [--project DIR]                   print the canonical records as JSON lines
    harnesses [--current claude|kiro|opencode]   print the installed harnesses
Exit 0: done. Exit 1: a rule file or target file is not valid; nothing was written.
Exit 2: bad arguments.

Writes hold an advisory lock (<devkit home>/rules/.write.lock) from the check to the last write.

Python 3.9, standard library only.
"""
import argparse
import datetime
import hashlib
import json
import os
import posixpath
import re
import shlex
import sys
import tempfile

try:
    import fcntl
except ImportError:                                   # not on macOS or Linux: no lock
    fcntl = None

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import devkitlib  # noqa: E402

KINDS = ("deny", "ask", "allow", "guard", "line")
PERMISSION_KINDS = ("deny", "ask", "allow")
STRICTNESS = {"deny": 3, "ask": 2, "allow": 1}
SELF_PROTECT_OLD = "Write(/.claude/settings.local.json)"

RULE_ITEM = re.compile(r"`([^`]+)`\s*\((deny|ask|allow)\)")
PROJECT_LINE = re.compile(r"^\s*[-*]\s+(setup rules|learn rules)\s*:\s*(.*?)\s*$", re.I)
DATE_CAUSE = re.compile(r"\((\d{4}-\d{2}-\d{2}):\s*(.*?)\.?\)\s*$")
PERM_LINE = re.compile(r"^-\s+(deny|ask|allow):\s+`([^`]+)`\s*(.*)$")
GUARD_LINE = re.compile(r"^-\s+guard:\s+`([^`]+)`\s+`([^`]+)`\s*(.*)$")
SCRIPT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
# A dated rule line in CLAUDE.md: ISO date, or "10-11 Nov 2026" / "7 Dec 2026".
DATED = re.compile(r"\(\s*(\d{4}-\d{2}-\d{2}|\d{1,2}(?:-\d{1,2})?\s+[A-Z][a-z]{2}\s+\d{4})")
ITEM = re.compile(r"^(\d+)\.\s+(.*)$|^[-*]\s+(.*)$")

SECTIONS = {"deny": "Permissions", "ask": "Permissions", "allow": "Permissions",
            "guard": "Guards", "line": "Lines"}
GLOBAL_HEADER = ("# devkit global rules\n\n"
                 "Canonical global rules for every harness. devkit learn adds to this file;\n"
                 "`rules.py apply` writes them into each harness. Add or make stricter only.\n"
                 "\n## Permissions\n\n## Guards\n\n## Lines\n")


class RulesError(Exception):
    """A rule file or a target file is not valid. Nothing was written."""


# ---- Paths -------------------------------------------------------------------

def home() -> str:
    return os.path.expanduser("~")


def rules_dir() -> str:
    return os.path.join(devkitlib.devkit_home(), "rules")


def global_md() -> str:
    return os.path.join(rules_dir(), "global.md")


def guards_dir() -> str:
    return os.path.join(rules_dir(), "guards")


def _read(path: str):
    """Return the text of path, or None if it does not exist."""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None


def _read_bytes(path: str):
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def _norm(text: str) -> str:
    return " ".join(text.split())


def _record(scope, kind, match, date=None, cause=None, script=None) -> dict:
    rec = {"scope": scope, "kind": kind, "match": match, "date": date, "cause": cause}
    if kind == "guard":
        rec["script"] = script
    return rec


def _date_cause(rest: str):
    m = DATE_CAUSE.search(rest or "")
    return (m.group(1), m.group(2)) if m else (None, None)


# ---- Canonical rules ---------------------------------------------------------

def parse_rule_items(text: str) -> list:
    """`` `X` (deny), `Y` (ask) `` -> [("deny", "X"), ("ask", "Y")]."""
    return [(m.group(2).lower(), m.group(1)) for m in RULE_ITEM.finditer(text or "")]


def project_records(folder: str, text=None) -> list:
    """The project rules of the store folder: setup rules, then learn rules. text: the
    project.md text that the caller read already (one read, no stale second read)."""
    if text is None:
        text = _read(os.path.join(folder, "project.md"))
    out = []
    for line in (text or "").splitlines():
        m = PROJECT_LINE.match(line)
        if m:
            cause = m.group(1).lower().split()[0]
            out += [_record("project", k, r, cause=cause) for k, r in parse_rule_items(m.group(2))]
    return out


def global_records(text=None) -> list:
    """The records of ~/.devkit/rules/global.md, in file order. text: the global.md text
    that the caller read already (one read, no stale second read)."""
    if text is None:
        text = _read(global_md())
    out, section = [], ""
    for line in (text or "").splitlines():
        if line.startswith("## "):
            section = line[3:].strip().lower()
            continue
        if section == "permissions":
            m = PERM_LINE.match(line)
            if m:
                out.append(_record("global", m.group(1), m.group(2), *_date_cause(m.group(3))))
        elif section == "guards":
            m = GUARD_LINE.match(line)
            if m:
                date, cause = _date_cause(m.group(3))
                out.append(_record("global", "guard", m.group(1), date, cause, m.group(2)))
        elif section == "lines":
            if line.startswith("- ") and line[2:].strip():
                body = line[2:].strip()
                m = re.search(r"\((\d{4}-\d{2}-\d{2})", body)
                out.append(_record("global", "line", body, m.group(1) if m else None))
    return out


def strictest(records: list) -> list:
    """Keep one permission record per match: the strictest one (deny > ask > allow), at the
    place of its first record. Guards and lines pass (one per match/script)."""
    best, order, seen = {}, [], set()
    for rec in records:
        if rec["kind"] in PERMISSION_KINDS:
            key = ("perm", rec["match"])
            if key not in best:
                order.append(key)
                best[key] = rec
            elif STRICTNESS[rec["kind"]] > STRICTNESS[best[key]["kind"]]:
                best[key] = rec
        else:
            key = (rec["kind"], rec["match"], rec.get("script"))
            if key not in seen:
                seen.add(key)
                order.append(key)
                best[key] = rec
    return [best[k] for k in order]


def _all_tools(matcher) -> bool:
    """True for a Claude matcher that selects every tool: "*", "" or no matcher."""
    return matcher is None or (isinstance(matcher, str) and matcher.strip() in ("", "*"))


def _valid_matcher(match: str) -> bool:
    """A Claude Code matcher: "*", plain names (Bash|Write, "Edit, Write") or a regular
    expression such as ^Bash$ (https://code.claude.com/docs/en/hooks#matcher-patterns)."""
    if match == "*" or _plain_names(match) is not None:
        return True
    try:
        re.compile(match)
    except re.error:
        return False
    return True


def _validate(rec: dict) -> dict:
    kind, match = rec.get("kind"), (rec.get("match") or "").strip()
    if kind not in KINDS:
        raise RulesError("unknown kind: %r" % (kind,))
    if kind == "guard" and _all_tools(match):
        match = "*"                     # Claude Code: "" and "*" both select every tool
    if not match or "\n" in match:
        raise RulesError("a rule needs one line of text (--match)")
    if kind in PERMISSION_KINDS and "`" in match:
        raise RulesError("a permission rule cannot contain a backtick")
    date = rec.get("date")
    if date and not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
        raise RulesError("date must be YYYY-MM-DD")
    out = dict(rec, match=match)
    if kind == "guard":
        script = rec.get("script") or ""
        if not SCRIPT_NAME.match(script):
            raise RulesError("guard script must be a file name in %s" % guards_dir())
        if not os.path.isfile(os.path.join(guards_dir(), script)):
            raise RulesError("guard script not found: %s" % os.path.join(guards_dir(), script))
        if "`" in match or not _valid_matcher(match):
            raise RulesError("bad guard matcher: %r" % (match,))
    return out


def _suffix(rec: dict) -> str:
    date, cause = rec.get("date"), (rec.get("cause") or "").strip().rstrip(".")
    if date and cause:
        return " (%s: %s.)" % (date, cause)
    if date:
        return " (%s)" % date
    return ""


def _global_line(rec: dict) -> str:
    if rec["kind"] in PERMISSION_KINDS:
        return "- %s: `%s`%s" % (rec["kind"], rec["match"], _suffix(rec))
    if rec["kind"] == "guard":
        return "- guard: `%s` `%s`%s" % (rec["match"], rec["script"], _suffix(rec))
    return "- %s" % rec["match"]


def _covered(rec: dict, existing: list) -> bool:
    """True if existing records already hold rec, or hold something stricter."""
    for old in existing:
        if rec["kind"] in PERMISSION_KINDS and old["kind"] in PERMISSION_KINDS:
            if old["match"] == rec["match"] and STRICTNESS[old["kind"]] >= STRICTNESS[rec["kind"]]:
                return True
        elif rec["kind"] == "guard" and old["kind"] == "guard":
            if old["script"] == rec["script"] and old["match"] == rec["match"]:
                return True
        elif rec["kind"] == "line" and old["kind"] == "line":
            if _norm(old["match"]) == _norm(rec["match"]):
                return True
    return False


def _insert_in_section(text: str, section: str, line: str) -> str:
    lines = text.splitlines()
    head = "## " + section
    if head not in lines:
        while lines and not lines[-1].strip():
            lines.pop()
        return "\n".join(lines + ["", head, line]) + "\n"
    start = lines.index(head) + 1
    end = start
    while end < len(lines) and not lines[end].startswith("## "):
        end += 1
    last = end
    while last > start and not lines[last - 1].strip():
        last -= 1
    lines.insert(last, line)
    return "\n".join(lines) + "\n"


def _global_text_with(records: list, text: str):
    """Return (new text, added records) for global.md with the new records added."""
    existing = global_records(text) if text is not None else []
    text = text if text is not None else GLOBAL_HEADER
    added = []
    for rec in records:
        rec = _validate(dict(rec, scope="global"))
        if _covered(rec, existing + added):
            continue
        text = _insert_in_section(text, SECTIONS[rec["kind"]], _global_line(rec))
        added.append(rec)
    return text, added


def add_global(rec: dict) -> bool:
    """Add one record to global.md. Return False if it (or a stricter one) is there."""
    path = global_md()
    # One read: the check in _write_all compares the file with these bytes, so a rule that
    # another process adds after this read stops the write (no lost rule).
    before = _read_bytes(path)
    old = None if before is None else before.decode("utf-8")
    text, added = _global_text_with([rec], old)
    if added:
        _write_all([Change(path, before, text.encode("utf-8"), backup=None)])
    return bool(added)


def add_project(folder: str, rec: dict) -> bool:
    """Add one deny/ask/allow rule to the `- learn rules:` line of <store>/project.md."""
    rec = _validate(dict(rec, scope="project"))
    if rec["kind"] not in PERMISSION_KINDS:
        raise RulesError("a project rule is deny, ask or allow")
    path = os.path.join(folder, "project.md")
    text = _read(path)
    if text is None:
        raise RulesError("devkit is not set up: %s is missing" % path)
    if _covered(rec, project_records(folder, text)):
        return False
    item = "`%s` (%s)" % (rec["match"], rec["kind"])
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = PROJECT_LINE.match(line)
        if m and m.group(1).lower() == "learn rules":
            lines[i] = line.rstrip() + (", " if m.group(2) else " ") + item
            break
    else:
        lines.append("- learn rules: " + item)
    new = "\n".join(lines) + "\n"
    _write_all([Change(path, text.encode("utf-8"), new.encode("utf-8"), backup=None)])
    return True


# ---- Changes and atomic writes -----------------------------------------------

class Change:
    """One planned file write. before is None for a new file."""

    def __init__(self, path, before, after, backup, executable=False, by_agent=False,
                 notes=()):
        self.path, self.before, self.after = path, before, after
        self.backup, self.executable = backup, executable
        # by_agent: a Claude Code file. rules.py never writes it; the agent makes the change
        # with the Edit (or Write) tool, so Claude Code's own deny rules apply. notes: the
        # rules or lines that the change adds or removes (for the report when a deny rule
        # blocks the edit).
        self.by_agent, self.notes = by_agent, list(notes)

    def __eq__(self, other):
        return isinstance(other, Change) and vars(self) == vars(other)

    def __repr__(self):
        return "Change(%r)" % self.path


def _backup_path(path: str) -> str:
    """The base backup name, next to the file. _write_all reserves a free name from it
    (never overwrites)."""
    return os.path.join(os.path.dirname(path), os.path.basename(path) + ".bak-"
                        + datetime.datetime.now().strftime("%Y%m%d"))


def _write_backup(base: str, data: bytes) -> str:
    """Write data to base, or base-2, base-3, ... with exclusive creation. Return the path."""
    os.makedirs(os.path.dirname(base), exist_ok=True)
    n = 1
    while True:
        path = base if n == 1 else "%s-%d" % (base, n)
        try:
            with open(path, "xb") as f:
                f.write(data)
            return path
        except FileExistsError:
            n += 1


def _atomic_write(path: str, data: bytes, executable: bool) -> None:
    # Write through a symlink (a dotfiles repository links settings.json, CLAUDE.md and the
    # like): os.replace on the link itself would turn it into a regular file.
    path = os.path.realpath(path)
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    try:
        mode = os.stat(path).st_mode & 0o7777
    except FileNotFoundError:
        mode = 0o755 if executable else 0o644
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", dir=folder)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode | (0o111 if executable else 0))
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


class _Lock:
    """An advisory lock (fcntl.flock) on <devkit home>/rules/.write.lock. Every rules.py
    write holds it from the check to the last write, so two processes cannot both pass the
    check and then overwrite each other. One lock file for all targets: a lock file next to
    a project file would be a new file in the repository."""

    def __enter__(self):
        self.f = None
        if fcntl is None:
            return self
        path = os.path.join(rules_dir(), ".write.lock")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.f = open(path, "a")
        fcntl.flock(self.f.fileno(), fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        if self.f is not None:
            fcntl.flock(self.f.fileno(), fcntl.LOCK_UN)
            self.f.close()
        return False


def _write_all(changes: list, claude_paths=()) -> None:
    """Write the changes. Under the lock, first check that no target changed since it was
    read (another process): then stop before any write. A change whose real file is a
    Claude Code file (_is_claude_file; claude_paths: the Claude files of the plan) stops the
    run before any write: only an agent Edit changes those."""
    if not changes:
        return
    if any(c.by_agent for c in changes):              # a Claude Code file: never from Python
        raise ValueError("rules.py does not write Claude Code files; the agent edits them")
    for c in changes:
        if _is_claude_file(c.path, claude_paths):
            raise RulesError("%s resolves to the Claude Code file %s; rules.py never writes "
                             "it and nothing was changed. Make it a separate file, or let "
                             "the agent edit it" % (c.path, os.path.realpath(c.path)))
    with _Lock():
        for c in changes:
            if _read_bytes(c.path) != c.before:
                raise RulesError("%s changed while devkit read it; nothing was changed, run "
                                 "again" % c.path)
        for c in changes:
            if c.before is not None and c.backup:
                c.backup = _write_backup(c.backup, c.before)
            _atomic_write(c.path, c.after, c.executable)


# ---- Claude renderer -----------------------------------------------------------

def _no_constant(name):
    raise ValueError("%s is not JSON" % name)


def _load_json(path: str):
    """Return (text or None, dict). Raise RulesError for malformed JSON or a non-object."""
    text = _read(path)
    if text is None:
        return None, {}
    try:
        data = json.loads(text, parse_constant=_no_constant)
    except ValueError as e:
        raise RulesError("%s is not valid JSON (%s); nothing was changed" % (path, e))
    if not isinstance(data, dict):
        raise RulesError("%s is not valid JSON settings (not an object); nothing was changed"
                         % path)
    return text, data


def _dump(data: dict) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")


def _permissions(data: dict, path: str) -> dict:
    perms = data.get("permissions")
    if perms is None:
        return {}
    if not isinstance(perms, dict) or any(
            not isinstance(perms.get(k, []), list) for k in PERMISSION_KINDS):
        raise RulesError("%s: permissions has an unexpected form; nothing was changed" % path)
    return perms


def _add_permissions(data: dict, records: list, path: str, retire=()) -> bool:
    """Add the permission records to data["permissions"] (add-or-stricter). retire is a
    list of (kind, rule) to remove first (setup rerun only). Return True if data changed."""
    perms = _permissions(data, path)
    changed = False
    for kind, rule in retire:
        lst = perms.get(kind)
        if isinstance(lst, list) and rule in lst:
            lst.remove(rule)
            changed = True
    for rec in records:
        if rec["kind"] not in PERMISSION_KINDS:
            continue
        rule, kind = rec["match"], rec["kind"]
        if any(rule in perms.get(k, []) for k in PERMISSION_KINDS
               if STRICTNESS[k] >= STRICTNESS[kind]):
            continue
        perms.setdefault(kind, []).append(rule)
        changed = True
    if changed:
        data["permissions"] = perms
    return changed


def _claude_md_lines(text: str):
    """Yield (start, end, prefix kind, body) of each list item block in CLAUDE.md text."""
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        m = ITEM.match(lines[i])
        if not m:
            i += 1
            continue
        j = i + 1
        while j < len(lines) and lines[j].strip() and lines[j][:1] in (" ", "\t"):
            j += 1
        body = _norm(" ".join([m.group(2) or m.group(3)] + lines[i + 1:j]))
        yield i, j, ("number" if m.group(1) else "bullet"), int(m.group(1) or 0), body
        i = j


def _claude_md_with(text, bodies: list):
    """Return CLAUDE.md text with the missing rule lines added in the style of the file."""
    text = text or ""
    added = False
    for body in bodies:
        if _norm(body) in _norm(text):
            continue
        items = list(_claude_md_lines(text))
        numbered = [it for it in items if it[2] == "number"]
        lines = text.splitlines()
        if numbered:
            last = numbered[-1]
            new = "%d. %s" % (max(it[3] for it in numbered) + 1, body)
            lines.insert(last[1], new)
        elif items:
            lines.insert(items[-1][1], "- " + body)
        else:
            while lines and not lines[-1].strip():
                lines.pop()
            lines += ([""] if lines else []) + ["- " + body]
        text = "\n".join(lines) + "\n"
        added = True
    return text if added else None


def _hook_scripts(entry) -> list:
    if not isinstance(entry, dict) or not isinstance(entry.get("hooks"), list):
        return []
    return [h.get("command", "") for h in entry["hooks"] if isinstance(h, dict)]


def _command_path(cmd: str) -> str:
    """The program path of a hook command, with ~ expanded ("" if it cannot be split)."""
    try:
        parts = shlex.split(cmd or "")
    except ValueError:
        return ""
    return os.path.expanduser(parts[0]) if len(parts) == 1 else ""


def _has_guard(pre: list, matcher: str, dst: str) -> bool:
    """True if a synchronous command hook with this matcher runs exactly dst."""
    for entry in pre:
        if not isinstance(entry, dict):
            continue
        have = entry.get("matcher")
        if have != matcher and not (_all_tools(have) and _all_tools(matcher)):
            continue
        for h in entry.get("hooks") or []:
            if isinstance(h, dict) and h.get("type", "command") == "command" \
                    and not h.get("async") and _command_path(h.get("command", "")) == dst:
                return True
    return False


# -- the Claude edit plan ----------------------------------------------------------
#
# devkit never writes a Claude Code file with Python. Claude Code checks its own Edit and Read
# deny rules (also through symlinks and for broad patterns) only for its own file tools
# (https://code.claude.com/docs/en/permissions#read-and-edit), so a Python writer would bypass
# them. rules.py plans the change; the agent makes it with the Edit tool (or the Write tool for
# a new file), and a deny rule blocks it exactly as it blocks any other edit.


def edit_pair(before: str, after: str):
    """(old_string, new_string) for one Edit call that turns before into after: the changed
    lines plus context lines until old_string occurs exactly once in before. old_string is
    "" only when before has no non-blank text (then the agent writes the whole file)."""
    a, b = before.split("\n"), after.split("\n")
    lo = 0
    while lo < min(len(a), len(b)) and a[lo] == b[lo]:
        lo += 1
    tail = 0
    while tail < min(len(a), len(b)) - lo and a[-1 - tail] == b[-1 - tail]:
        tail += 1
    hi_a, hi_b = len(a) - tail, len(b) - tail
    grow_up = True
    while True:
        old = "\n".join(a[lo:hi_a])
        if old.strip() and before.count(old) == 1:
            return old, "\n".join(b[lo:hi_b])
        if lo == 0 and hi_a == len(a):
            return (old, "\n".join(b[lo:hi_b])) if old.strip() else ("", after)
        if (grow_up and lo > 0) or hi_a == len(a):
            lo -= 1
        else:
            hi_a, hi_b = hi_a + 1, hi_b + 1
        grow_up = not grow_up


def _perm_notes(old: dict, new: dict) -> list:
    """The permission rules that a change adds or removes, one note each."""
    out = []
    for kind in PERMISSION_KINDS:
        before, after = old.get(kind, []), new.get(kind, [])
        out += ["add to permissions.%s: %s" % (kind, json.dumps(r)) for r in after if r not in before]
        out += ["remove from permissions.%s: %s" % (kind, json.dumps(r))
                for r in before if r not in after]
    return out


class ClaudeRenderer:
    """Claude Code: settings.local.json (project), settings.json + hooks + CLAUDE.md (global)."""

    name = "claude"

    def project_changes(self, checkout: str, folder: str, records: list, previous=None) -> list:
        path = os.path.join(checkout, ".claude", "settings.local.json")
        text, data = _load_json(path)
        retire = []
        if previous is not None:
            new = {(r["kind"], r["match"]) for r in records}
            retire = [p for p in parse_rule_items(previous) if p not in new]
            retire.append(("deny", SELF_PROTECT_OLD))
        old = {k: list(v) for k, v in _permissions(data, path).items()
               if k in PERMISSION_KINDS and isinstance(v, list)}
        if not _add_permissions(data, records, path, retire):
            return []
        after = _dump(data)
        if text is not None and after == text.encode("utf-8"):
            return []
        return [Change(path, None if text is None else text.encode("utf-8"), after, None,
                       by_agent=True, notes=_perm_notes(old, _permissions(data, path)))]

    def global_changes(self, records: list) -> list:
        claude = os.path.join(home(), ".claude")
        changes = []
        # settings.json: permissions and guard hooks
        path = os.path.join(claude, "settings.json")
        text, data = _load_json(path)
        old_perms = {k: list(v) for k, v in _permissions(data, path).items()
                     if k in PERMISSION_KINDS and isinstance(v, list)}
        changed = _add_permissions(data, records, path)
        notes = _perm_notes(old_perms, _permissions(data, path)) if changed else []
        guards = [r for r in records if r["kind"] == "guard"]
        if guards:
            hooks = data.get("hooks", {})
            if not isinstance(hooks, dict) or not isinstance(hooks.get("PreToolUse", []), list):
                raise RulesError("%s: hooks has an unexpected form; nothing was changed" % path)
            pre = hooks.get("PreToolUse", [])
            for g in guards:
                src = os.path.join(guards_dir(), g["script"])
                dst = os.path.join(claude, "hooks", g["script"])
                body = _read_bytes(src)
                if body is None:
                    raise RulesError("guard script not found: %s" % src)
                have = _read_bytes(dst)
                if have is None:
                    if all(c.path != dst for c in changes):
                        changes.append(Change(dst, None, body, None, executable=True,
                                              by_agent=True,
                                              notes=["add guard script (a copy of %s)" % src]))
                elif have != body:                     # never overwrite a script
                    raise RulesError("%s differs from %s; nothing was changed. Compare them "
                                     "and make them the same by hand" % (dst, src))
                if not _has_guard(pre, g["match"], dst):
                    entry = {"matcher": g["match"],
                             "hooks": [{"type": "command", "command": shlex.quote(dst)}]}
                    pre.append(entry)
                    notes.append("add to hooks.PreToolUse: %s" % json.dumps(entry))
                    changed = True
            if pre:
                hooks["PreToolUse"] = pre
                data["hooks"] = hooks
        if changed:
            after = _dump(data)
            if text is None or after != text.encode("utf-8"):
                changes.append(Change(path, None if text is None else text.encode("utf-8"), after,
                                      None, by_agent=True, notes=notes))
        # CLAUDE.md: rule lines
        lines = [r["match"] for r in records if r["kind"] == "line"]
        if lines:
            md = os.path.join(claude, "CLAUDE.md")
            old = _read(md)
            new = _claude_md_with(old, lines)
            if new is not None:
                added = [ln for ln in lines if _norm(ln) not in _norm(old or "")]
                changes.append(Change(md, None if old is None else old.encode("utf-8"),
                                      new.encode("utf-8"), None, by_agent=True,
                                      notes=["add rule line: %s" % ln for ln in added]))
        return changes

    def import_global(self) -> list:
        """Rules that learn wrote into Claude files before global.md existed. Reads only."""
        claude = os.path.join(home(), ".claude")
        recs = []
        _, data = _load_json(os.path.join(claude, "settings.json"))
        perms = _permissions(data, os.path.join(claude, "settings.json"))
        for kind in ("deny", "ask"):                 # allow rules stay Claude-only
            recs += [_record("global", kind, r) for r in perms.get(kind, []) if isinstance(r, str)]
        hooks = data.get("hooks", {})
        pre = hooks.get("PreToolUse", []) if isinstance(hooks, dict) else []
        for entry in pre if isinstance(pre, list) else []:
            for cmd in _hook_scripts(entry):
                path = _command_path(cmd)
                name = os.path.basename(path)
                matcher = entry.get("matcher")
                if _all_tools(matcher):
                    matcher = "*"               # "", "*" and no matcher: every tool
                if name.startswith("devkit-guard-") and SCRIPT_NAME.match(name) \
                        and isinstance(matcher, str) and os.path.isfile(path):
                    recs.append(_record("global", "guard", matcher, script=name, cause=path))
        md = _read(os.path.join(claude, "CLAUDE.md"))
        for _, _, _, _, body in _claude_md_lines(md or ""):
            if DATED.search(body):
                recs.append(_record("global", "line", body))
        return recs


# ---- Kiro renderer -------------------------------------------------------------
#
# Kiro CLI V3 native files (https://kiro.dev/docs/permissions.md, https://kiro.dev/docs/hooks.md,
# https://kiro.dev/docs/steering.md). All of them are below KIRO_HOME (default ~/.kiro):
#   project rules  workspace-roots/<sha256(project path)[:16]>/permissions.yaml (outside the repo)
#   global rules   settings/permissions.yaml
#   guards         hooks/devkit-guards.json (PreToolUse, exit 2 blocks) + devkit/guards/<script>
#   rule lines     steering/devkit-rules.md (front matter inclusion: always)
# Kiro has no standard-library YAML here, so the permissions file is read with a small parser
# for its documented shape (a `rules:` list of capability/match/exclude/effect items). A file
# that the parser does not understand stops the run with no change. New items are appended as
# text after the last rule, so every other line of the user's file stays byte for byte.

SKIPPED = []        # (scope, kind, rule) that has no Kiro form; plan() resets it

KIRO_EFFECTS = {"deny": 3, "ask": 2, "allow": 1, "evaluate": 0}
_FS_TOOLS = {"Read": "fs_read", "Edit": "fs_write", "Write": "fs_write",
             "MultiEdit": "fs_write", "NotebookEdit": "fs_write"}
_TOOL_RULE = re.compile(r"^([A-Za-z][A-Za-z0-9_]*)(?:\((.*)\))?$", re.S)
# The one Kiro <-> devkit tool table: Kiro V3 built-in tool ID -> the devkit (Claude Code)
# names that a guard matcher may use for it; the first name is the one a guard gets when the
# matcher does not choose. IDs: https://kiro.dev/docs/tools/ and the V3 write matcher
# ^(fs_write|fs_append|str_replace|delete_file)$ (https://kiro.dev/docs/cli/v3/migration-guide.md).
# fs_append and delete_file change a file too: an Edit or a Write guard covers them (fail
# toward blocking). `code` (CLI; https://kiro.dev/docs/tools/code-intelligence/) reads code
# and also changes files (AST pattern rewrite, LSP rename/format): it is in both the `read`
# and the `write` tool tags (https://kiro.dev/docs/tools/), so it gets the write names and
# Read. createHook writes a hook file: Write. control_bash_process / control_pwsh_process
# (IDE) start processes: Bash. Other IDs (and MCP tools) pass to the guard as they are.
# KIRO_WRITING_TOOLS in core/hooks/tests/test_rules.py lists every documented ID that can
# change files or run commands; a missing one fails that test.
KIRO_TOOLS = (
    ("execute_bash", ("Bash",)),
    ("execute_pwsh", ("Bash",)),
    ("control_bash_process", ("Bash",)),
    ("control_pwsh_process", ("Bash",)),
    ("read_file", ("Read",)),
    ("list_directory", ("Read",)),
    ("file_search", ("Glob",)),
    ("grep_search", ("Grep",)),
    ("fs_write", ("Write",)),
    ("fs_append", ("Write", "Edit", "MultiEdit")),
    ("str_replace", ("Edit", "MultiEdit")),
    ("delete_file", ("Write", "Edit", "MultiEdit")),
    ("code", ("Edit", "Write", "MultiEdit", "Read")),
    ("createHook", ("Write",)),
    ("web_fetch", ("WebFetch",)),
    ("remote_web_search", ("WebSearch",)),
    ("invoke_sub_agent", ("Agent", "Task")),
)
# Kiro tool ID -> (Kiro tool_input key, Claude tool_input key) pairs. The guard runner copies
# each Kiro value to the Claude key (https://code.claude.com/docs/en/hooks#pretooluse-input:
# file_path, content, old_string, new_string, command) when the Claude key is not there yet;
# the first pair that gives a key wins and the Kiro keys stay. Kiro keys: fs_write/fs_append
# path+text, str_replace path+oldStr+newStr, delete_file targetFile
# (https://github.com/watany-dev/ptuf/blob/main/docs/design/kiro-cli.md, "tool_input");
# file_text/old_str/new_str: the older fs_write form with a command key. Every other tool
# (and a tool not in this table) gets path -> file_path.
KIRO_INPUT_KEYS = (
    ("fs_write", (("path", "file_path"), ("text", "content"), ("file_text", "content"),
                  ("old_str", "old_string"), ("new_str", "new_string"))),
    ("fs_append", (("path", "file_path"), ("text", "content"), ("new_str", "content"))),
    ("str_replace", (("path", "file_path"), ("oldStr", "old_string"),
                     ("newStr", "new_string"), ("old_str", "old_string"),
                     ("new_str", "new_string"))),
    ("delete_file", (("targetFile", "file_path"), ("path", "file_path"))),
    ("execute_bash", (("cmd", "command"),)),
    ("execute_pwsh", (("cmd", "command"),)),
)
# The Kiro `code` tool: its read-only operations. kiro.dev does not publish the operation
# names; these come from kirodotdev/Kiro issue #9402 (search_symbols, lookup_symbols,
# get_document_symbols, pattern_search, pattern_rewrite, get_diagnostics, find_references,
# goto_definition, get_hover, get_completions) and live kiro-cli 3.9.0 hook payloads
# (get_document_symbols, pattern_rewrite). generate_codebase_overview and search_codebase_map
# appear only in a third-party cheat sheet: not proven, so they stay writes. pattern_rewrite
# "Always previews - use write tools to apply" in the 3.9.0 schema, so it is a read; an apply flag (KIRO_CODE_APPLY_FLAGS) makes it a write. Every other
# operation (rename_symbol, format_code, format, an unknown or a missing one) is a write that
# can change files beyond its file_path (https://kiro.dev/docs/tools/code-intelligence/,
# Permissions): it keeps all names of KIRO_TOOLS (fail toward blocking).
KIRO_CODE_READ_OPS = (
    "search_symbols", "lookup_symbols", "get_document_symbols", "pattern_search",
    "pattern_rewrite", "find_references", "goto_definition", "get_diagnostics", "get_hover",
    "get_completions",
)
# key -> the value that asks pattern_rewrite to write (not in the 3.9.0 schema; a guard). A
# value counts as a bool or as a string "true"/"1"/"false"/"0" (any case); any other value
# that is not null is a write (fail toward blocking).
KIRO_CODE_APPLY_FLAGS = (("apply", True), ("write", True), ("dry_run", False),
                         ("preview", False))
KIRO_CODE_READ_NAMES = ("Read",)
# Claude tool name -> its Kiro tool IDs (hook matcher), made from KIRO_TOOLS.
KIRO_TOOL_IDS = {}
for _kiro_id, _names in KIRO_TOOLS:
    for _name in _names:
        KIRO_TOOL_IDS.setdefault(_name, []).append(_kiro_id)


def kiro_home() -> str:
    return os.environ.get("KIRO_HOME") or os.path.join(home(), ".kiro")


def kiro_workspace_hash(path: str) -> str:
    return hashlib.sha256(path.encode("utf-8")).hexdigest()[:16]


def _kiro_path(pattern: str) -> str:
    """Claude path pattern -> Kiro path glob (workspace-relative, home or absolute)."""
    if pattern.startswith("//"):
        return pattern[1:]                      # //etc/x -> /etc/x
    if pattern.startswith("~"):
        return pattern
    if pattern.startswith("/"):
        return pattern[1:]                      # project root relative
    if pattern.startswith("./"):
        pattern = pattern[2:]
    return pattern if pattern.startswith("**") else "**/" + pattern


def kiro_permission(rule: str):
    """Claude permission rule -> (Kiro capability, [globs] or None for all), or None when
    Kiro has no form for it. A None glob list applies to the whole capability."""
    m = _TOOL_RULE.match((rule or "").strip())
    if not m:
        return None
    tool, arg = m.group(1), m.group(2)
    if tool.startswith("mcp__"):
        parts = tool.split("__")
        if len(parts) < 2 or not parts[1] or arg is not None:
            return None
        return "mcp", ["%s/%s" % (parts[1], "__".join(parts[2:]) or "*")]
    if arg is not None and tool != "Bash" and ("(" in arg or ")" in arg):
        return None
    if tool == "Bash":
        if arg is None:
            return "shell", None
        if arg.endswith(":*"):
            arg = arg[:-2] + "*"
        return ("shell", [arg]) if arg else None
    if tool in _FS_TOOLS:
        return _FS_TOOLS[tool], None if arg is None else [_kiro_path(arg)]
    if tool == "WebFetch":
        if arg is None:
            return "web_fetch", None
        if arg.startswith("domain:") and len(arg) > 7:
            return "web_fetch", ["*%s*" % arg[7:]]
        return None
    if tool == "WebSearch" and arg is None:
        return "web_search", None
    return None


_MCP_NAME = re.compile(r"^[A-Za-z0-9_-]+$")


def _kiro_mcp_selector(name: str):
    """mcp__<server>__<tool> -> the Kiro selector @<server>/<tool> (all tools of a server:
    @<server>; every MCP tool: @mcp), or None when the name is not a plain server/tool name.
    Kiro hook events name MCP tools mcp_<server>_<tool>, and a matcher takes the @ selectors
    (https://kiro.dev/docs/hooks/types.md, "MCP tool hooks")."""
    parts = name.split("__")
    server, tool = (parts[1] if len(parts) > 1 else ""), "__".join(parts[2:])
    wild = ("", ".*", "*")
    if server in (".*", "*") and tool in wild:
        return "@mcp"
    if not _MCP_NAME.match(server):
        return None
    if tool in wild:
        return "@" + server
    return "@%s/%s" % (server, tool) if _MCP_NAME.match(tool) else None


# Claude Code matcher forms (https://code.claude.com/docs/en/hooks#matcher-patterns): "*",
# "" -> all tools; only letters, digits, _, -, spaces, "," and "|" -> exact names; anything
# else -> a regular expression, tested unanchored (RegExp.test).
_PLAIN_MATCHER = re.compile(r"^[A-Za-z0-9_\-\s,|]*$")


def _plain_names(matcher: str):
    """The exact names of a plain Claude matcher, or None for a regex matcher."""
    if not _PLAIN_MATCHER.match(matcher):
        return None
    return [n.strip() for n in re.split(r"[|,]", matcher) if n.strip()]


def kiro_matcher(matcher: str):
    """Claude PreToolUse matcher -> Kiro hook matcher.
    - plain known names (Bash|Write) -> every Kiro tool ID of those names
      (execute_bash|execute_pwsh|fs_write|fs_append|delete_file);
    - an MCP matcher -> a Kiro @ selector; it must be the only name of the matcher (a
      selector cannot be part of a regex);
    - a regex matcher such as (Bash|Write), Bash.* or .*, and "*" or "" -> "": the hook has
      no matcher (Kiro: every tool), and the guard runner tests the original Claude matcher
      against the devkit name of each event (https://kiro.dev/docs/hooks/: no matcher
      "Defaults to always-match").
    None: no Kiro form, for example a plain name with no Kiro tool (the guard is reported)."""
    plain = _plain_names(matcher)
    if "mcp__" in matcher:
        if plain is not None and len(plain) == 1:
            return _kiro_mcp_selector(plain[0])
        if plain is None and "|" not in matcher:
            return _kiro_mcp_selector(matcher)
        return None
    if plain and not all(n in KIRO_TOOL_IDS for n in plain):
        return None                         # a Claude name with no Kiro tool: reported
    if plain:
        out = []
        for name in plain:
            for kiro_id in KIRO_TOOL_IDS[name]:
                if kiro_id not in out:
                    out.append(kiro_id)
        return "|".join(out)
    if plain is None and matcher != "*":
        try:
            re.compile(matcher)
        except re.error:
            return None
    return ""


# The Kiro guard runner. Kiro CLI sends a PreToolUse event with the same keys as Claude Code
# but with Kiro tool IDs (execute_bash, fs_write, mcp_<server>_<tool>, ...). A devkit guard
# script checks the devkit (Claude) names, so the hook runs it through this runner: it finds
# every devkit name of the tool ID of the event (KIRO_TOOLS; an MCP ID gives each
# mcp__<server>__<tool> split; an unknown ID stays as it is), tests the Claude matcher against
# each of them, and runs the guard once with each name that the matcher selects ("", "*":
# every name; fail toward blocking: the first run that does not exit 0 decides; for example
# each mcp__<server>__<tool> split of an MCP ID). It copies the Kiro input keys to the Claude
# keys (KIRO_INPUT_KEYS) and makes a relative file_path absolute against the event cwd. The guard's exit
# code, stdout and stderr pass through (exit 2 blocks in both harnesses). rules.py owns this
# file and rewrites it when its text changes.
KIRO_GUARD_RUNNER = "_run_guard.py"
_RUNNER_TEXT = '''#!/usr/bin/env python3
"""devkit: run a devkit guard script on a Kiro CLI PreToolUse event. Written by rules.py.

Usage: _run_guard.py <guard script> <devkit matcher, for example Bash|Write>
Each Kiro tool ID of the event has one or more devkit (Claude Code) names (str_replace: Edit
and MultiEdit; a `code` call with a read-only operation, CODE_READ_OPS: Read only; any other
`code` operation keeps the write names). The devkit matcher is tested as Claude Code does against each name, then
against the ID itself; the guard runs once with each name that the matcher selects ("" and
"*" select every name; the first run that does not exit 0 decides), so a guard that checks tool_name "Bash" also sees
execute_bash. A tool that no name selects is
allowed without running the guard. Kiro names an MCP tool mcp_<server>_<tool>; a server name
can hold "_", so every split mcp__<server>__<tool> is a name. An MCP matcher was already
applied by Kiro (its @ selector), so its guard always runs. Before the runs, the Kiro input
keys are copied to the Claude keys (INPUT_KEYS: text -> content, oldStr -> old_string, ...;
the Kiro keys stay) and a relative file_path is made absolute against the event cwd. Exit
code, stdout and stderr of the guard pass through.
"""
import json
import os
import posixpath
import re
import subprocess
import sys

TOOLS = %(tools)s
INPUT_KEYS = %(input_keys)s
DEFAULT_KEYS = (("path", "file_path"),)
CODE_READ_OPS = %(code_read_ops)r
CODE_APPLY_FLAGS = %(code_apply_flags)r
CODE_READ_NAMES = %(code_read_names)r


def claude_input(kiro_name, tool_input, cwd):
    """Add the Claude keys to a Kiro tool_input (in place) and make file_path absolute."""
    for kiro_key, claude_key in INPUT_KEYS.get(kiro_name, DEFAULT_KEYS):
        if claude_key not in tool_input and isinstance(tool_input.get(kiro_key), str):
            tool_input[claude_key] = tool_input[kiro_key]
    path = tool_input.get("file_path")
    if isinstance(path, str) and path:
        path = os.path.expanduser(path)
        if not os.path.isabs(path) and isinstance(cwd, str) and os.path.isabs(cwd):
            path = os.path.join(cwd, path)
        if os.path.isabs(path):
            tool_input["file_path"] = os.path.normpath(path)


PLAIN = re.compile(r"^[A-Za-z0-9_\\-\\s,|]*$")


def plain_names(matcher):
    if not PLAIN.match(matcher):
        return None
    return [n.strip() for n in re.split(r"[|,]", matcher) if n.strip()]


def mcp_names(kiro_name):
    """mcp_<server>_<tool> (or @<server>/<tool>) -> every mcp__<server>__<tool> form."""
    if kiro_name.startswith("mcp__"):
        return [kiro_name]
    if kiro_name.startswith("@") and "/" in kiro_name:
        server, tool = kiro_name[1:].split("/", 1)
        return ["mcp__%%s__%%s" %% (server, tool)]
    if kiro_name.startswith("mcp_"):
        rest = kiro_name[4:]
        out = ["mcp__%%s__%%s" %% (rest[:i], rest[i + 1:])
               for i, ch in enumerate(rest) if ch == "_" and 0 < i < len(rest) - 1]
        return out or ["mcp__" + rest]
    return []


def code_reads_only(tool_input):
    """True if a Kiro `code` call only reads: a read-only operation (CODE_READ_OPS) and no
    apply flag. An unknown or a missing operation is a write (fail toward blocking)."""
    if not isinstance(tool_input, dict):
        return False
    op = tool_input.get("operation")
    if not isinstance(op, str) or op not in CODE_READ_OPS:
        return False
    for key, value in CODE_APPLY_FLAGS:
        raw = tool_input.get(key)
        flag = flag_value(raw)
        if flag is value or (flag is None and raw is not None):
            return False
    return True


def flag_value(value):
    """A bool, or a string "true"/"1" or "false"/"0" (any case), as a bool; else None."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("true", "1"):
            return True
        if text in ("false", "0"):
            return False
    return None


def candidates(kiro_name, tool_input=None):
    """The devkit names of a Kiro tool ID, then the ID itself. A `code` call that only
    reads has only the read names."""
    names = list(TOOLS.get(kiro_name, ())) or mcp_names(kiro_name)
    if kiro_name == "code" and code_reads_only(tool_input):
        names = list(CODE_READ_NAMES)
    return [n for n in names if n != kiro_name] + [kiro_name]


def selects(matcher, name):
    """Claude Code matcher rules: plain names -> exact names; else a regex tested anywhere
    in the name."""
    names = plain_names(matcher)
    if names is not None:
        return name in names
    try:
        return re.search(matcher, name) is not None
    except re.error:
        return True                        # cannot test: let the guard decide


def devkit_names(kiro_name, matcher, tool_input=None):
    """The names the guard gets (one run each), or [] when the matcher selects no name of
    this tool. Every matcher kind uses the same full candidate list (all devkit aliases,
    every mcp__<server>__<tool> split of an MCP ID, then the raw Kiro ID): "", "*" (and an
    omitted matcher) select all of them, other matchers the names that they select."""
    names = candidates(kiro_name, tool_input)
    if matcher.strip() in ("", "*"):
        return names
    chosen = [name for name in names if selects(matcher, name)]
    if not chosen and "mcp__" in matcher:  # Kiro's @ selector chose this tool
        chosen = names
    return chosen


def main(argv):
    if len(argv) != 3:
        sys.stderr.write("usage: _run_guard.py <guard script> <matcher>\\n")
        return 1
    raw = sys.stdin.buffer.read()
    try:
        event = json.loads(raw.decode("utf-8"))
    except ValueError:
        event = None
    inputs = [raw]
    if isinstance(event, dict):
        tool_input = event.get("tool_input")
        if isinstance(tool_input, dict):
            claude_input(event.get("tool_name"), tool_input, event.get("cwd"))
        names = [None]
        if isinstance(event.get("tool_name"), str):
            names = devkit_names(event["tool_name"], argv[2], event.get("tool_input"))
            if not names:
                return 0                   # the Claude matcher does not select this tool
        inputs = []
        for name in names:
            if name is not None:
                event["tool_name"] = name
            inputs.append(json.dumps(event).encode("utf-8"))
    for data in inputs:
        try:
            code = subprocess.run([argv[1]], input=data).returncode
        except OSError as e:
            sys.stderr.write("devkit guard %%s did not run: %%s\\n" %% (argv[1], e))
            return 1
        if code != 0:
            return code
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
'''


def kiro_guard_runner_text() -> bytes:
    tools = "{%s}" % ", ".join("%r: %r" % (k, v) for k, v in KIRO_TOOLS)
    input_keys = "{%s}" % ", ".join("%r: %r" % (k, v) for k, v in KIRO_INPUT_KEYS)
    return (_RUNNER_TEXT % {"tools": tools, "input_keys": input_keys,
                            "code_read_ops": KIRO_CODE_READ_OPS,
                            "code_apply_flags": KIRO_CODE_APPLY_FLAGS,
                            "code_read_names": KIRO_CODE_READ_NAMES}).encode("utf-8")


def kiro_guard_command(runner: str, script: str, matcher: str) -> str:
    """The hook command: python3 <runner> <script> <devkit matcher>, each part quoted
    (KIRO_HOME may have spaces)."""
    return " ".join(shlex.quote(p) for p in ("python3", runner, script, matcher))


def _kiro_hook_runs(h: dict, matcher: str, commands) -> bool:
    """True if the Kiro hook is an effective blocking guard: an enabled PreToolUse command
    hook with this matcher that runs one of the commands (https://kiro.dev/docs/hooks.md)."""
    action = h.get("action")
    return (h.get("trigger") == "PreToolUse" and h.get("enabled", True) is not False
            and (h.get("matcher") or "") == matcher and isinstance(action, dict)
            and action.get("type") == "command" and action.get("command") in commands)


# -- permissions.yaml -------------------------------------------------------------

_KEY_LINE = re.compile(r"^(\s*)(-\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$")
_DASH_LINE = re.compile(r"^(\s*)-\s*(.*)$")
_RULES_HEAD = re.compile(r"^(?:rules|\"rules\"|'rules')\s*:")
# A plain YAML value that starts with one of these is an anchor, alias, tag, block text or a
# reserved form, not a plain string: the text parser refuses it.
_YAML_SPECIAL = "&*!|>%@`"


def _strip_comment(value: str) -> str:
    out, quote = [], ""
    for i, ch in enumerate(value):
        if quote:
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == "#" and (i == 0 or value[i - 1] in " \t"):
            break
        out.append(ch)
    return "".join(out).strip()


def _scalar(value: str, path: str) -> str:
    value = _strip_comment(value)
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        if value[0] == '"':
            try:
                return json.loads(value)
            except ValueError:
                raise RulesError("%s: bad quoted value %s; nothing was changed" % (path, value))
        return value[1:-1]
    if value[:1] in "\"'[{" + _YAML_SPECIAL or not value:
        raise RulesError("%s: unexpected value %r; nothing was changed" % (path, value))
    return value


def _flow_list(value: str, path: str) -> list:
    value = _strip_comment(value)
    if not (value.startswith("[") and value.endswith("]")):
        raise RulesError("%s: bad list %s; nothing was changed" % (path, value))
    inner, items, i = value[1:-1], [], 0
    while i < len(inner):
        ch = inner[i]
        if ch in " \t,":
            i += 1
        elif ch in "\"'":
            j = i + 1
            while j < len(inner) and (inner[j] != ch or (ch == '"' and inner[j - 1] == "\\")):
                j += 1
            if j >= len(inner):
                raise RulesError("%s: unclosed quote in %s; nothing was changed" % (path, value))
            items.append(_scalar(inner[i:j + 1], path))
            i = j + 1
        else:
            j = i
            while j < len(inner) and inner[j] != ",":
                j += 1
            token = inner[i:j].strip()
            if token[:1] in "[{" + _YAML_SPECIAL:
                raise RulesError("%s: nested list in %s; nothing was changed" % (path, value))
            items.append(token)
            i = j
    return items


_TOP_KEY = re.compile(r"""^("[^"]*"|'[^']*'|[A-Za-z0-9_][A-Za-z0-9_.-]*)\s*:(\s|$)""")


def _yaml_top_check(lines: list, path: str) -> None:
    """Refuse a file whose top level the text parser does not handle safely: indented
    top-level keys, a flow map or list at the top, several documents, anchors, aliases, tags,
    merge keys or complex keys at the top, or a top-level list. Raise RulesError."""
    def refuse(n, why):
        raise RulesError("%s: line %d: %s; devkit does not change this form of file; nothing "
                         "was changed" % (path, n + 1, why))
    first, top = True, None                     # top: the last top-level key
    for n, ln in enumerate(lines):
        stripped = ln.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if first and ln.rstrip() == "---":
            first = False
            continue
        if first and ln[0] in " \t":
            refuse(n, "the top-level keys are indented")
        first = False
        if ln[0] in " \t":
            continue
        if ln.startswith("---") or ln.startswith("..."):
            refuse(n, "more than one YAML document")
        if ln[0] == "-":
            if top is None or not _RULES_HEAD.match(top):
                refuse(n, "a list item outside rules")
            continue
        m = _TOP_KEY.match(ln)
        if not m:
            refuse(n, "not a plain top-level key (flow map, anchor, alias, tag or complex key)")
        if m.group(1).startswith('"') and "\\" in m.group(1):
            # An escape can spell any key ("r\u0075les" is rules): not decoded here.
            refuse(n, "a quoted key with an escape")
        value = ln[m.end():].strip()
        if m.group(1) == "<<" or value[:1] in ("&", "*", "!", "|", ">"):
            refuse(n, "an anchor, alias, tag or block text at the top level")
        top = ln


def _yaml_rules(text: str, path: str) -> dict:
    """Parse the `rules:` list of a Kiro permissions.yaml. Return {"items": [...], "lines",
    "head" (index of the rules: line or None), "end" (index after the last rule line),
    "flow_empty", "indent" (the dash prefix of the items)}. Raise RulesError if the file
    is not in the documented shape."""
    lines = text.split("\n")
    _yaml_top_check(lines, path)
    # A top-level rules key, also quoted ("rules": or 'rules':), which is valid YAML.
    heads = [i for i, ln in enumerate(lines) if _RULES_HEAD.match(ln)]
    if len(heads) > 1:
        raise RulesError("%s: rules appears twice; nothing was changed" % path)
    info = {"items": [], "lines": lines, "head": None, "end": None, "flow_empty": False,
            "indent": "  "}
    if not heads:
        return info
    head = heads[0]
    info["head"] = head
    rest = _strip_comment(lines[head][_RULES_HEAD.match(lines[head]).end():])
    if rest == "[]":
        info["flow_empty"], info["end"] = True, head + 1
        return info
    if rest:
        raise RulesError("%s: rules has an unexpected form; nothing was changed" % path)
    item = None            # current item dict
    block = None           # key (in item) that takes the "- value" lines that follow
    item_indent = None
    last = head
    for n in range(head + 1, len(lines)):
        ln = lines[n]
        stripped = ln.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if ln[0] not in " \t-":
            break                                          # next top-level key
        if "\t" in ln[:len(ln) - len(ln.lstrip())]:
            raise RulesError("%s: line %d uses a tab; nothing was changed" % (path, n + 1))
        indent = len(ln) - len(ln.lstrip())
        dash = _DASH_LINE.match(ln)
        if dash and item is not None and block and indent > item_indent:
            item[block].append(_scalar(dash.group(2), path))
            last = n
            continue
        if dash and (item_indent is None or indent == item_indent):
            item_indent = indent
            info["indent"] = " " * indent
            item = {"capability": None, "match": None, "effect": None, "exclude": False,
                    "exclude_list": None}
            info["items"].append(item)
            km = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$", dash.group(2))
            if not km:
                raise RulesError("%s: line %d is not a rule key; nothing was changed"
                                 % (path, n + 1))
            key, value = km.group(1), km.group(2)
        else:
            km = _KEY_LINE.match(ln)
            if not km or km.group(2) or item is None or indent <= item_indent:
                raise RulesError("%s: line %d is not in the rules shape; nothing was changed"
                                 % (path, n + 1))
            key, value = km.group(3), km.group(4)
        last = n
        block = None
        if key in ("capability", "effect"):
            item[key] = _scalar(value, path)
        elif key in ("match", "exclude"):
            target = "match" if key == "match" else "exclude_list"
            if key == "exclude":
                item["exclude"] = True
            if _strip_comment(value):
                item[target] = _flow_list(value, path)
            else:
                item[target], block = [], target
        # other keys are not ours: ignored
    for it in info["items"]:
        if not it["capability"] or it["effect"] not in KIRO_EFFECTS:
            raise RulesError("%s: a rule needs capability and a valid effect; nothing was "
                             "changed" % path)
    info["end"] = last + 1
    return info


def _yaml_item_text(capability, patterns, effect, indent) -> str:
    out = "%s- capability: %s\n" % (indent, capability)
    pad = " " * (len(indent) + 2)
    if patterns is not None:
        out += "%smatch: [%s]\n" % (pad, ", ".join(json.dumps(p, ensure_ascii=False)
                                                   for p in patterns))
    return out + "%seffect: %s\n" % (pad, effect)


def _yaml_covered(items, capability, pattern, effect) -> bool:
    for it in items:
        if it["capability"] != capability or it["exclude"]:
            continue
        if KIRO_EFFECTS[it["effect"]] < KIRO_EFFECTS[effect]:
            continue
        if it["match"] is None:                    # the rule applies to the whole capability
            return True
        if pattern is not None and pattern in it["match"]:
            return True
    return False


def _yaml_with(text: str, wanted: list, path: str) -> str:
    """Return text with the wanted (capability, patterns or None, effect) rules added.
    Rules that an existing rule already covers (same or stricter) are not added."""
    info = _yaml_rules(text, path)
    groups = {}
    for capability, patterns, effect in wanted:
        for pattern in (patterns if patterns is not None else [None]):
            if _yaml_covered(info["items"], capability, pattern, effect):
                continue
            slot = groups.setdefault((effect, capability), [])
            if pattern is None:
                slot.append(None)
            elif pattern not in slot:
                slot.append(pattern)
    if not groups:
        return text
    order = sorted(groups, key=lambda k: -KIRO_EFFECTS[k[0]])        # deny first, then ask
    block = ""
    for effect, capability in order:
        pats = groups[(effect, capability)]
        block += _yaml_item_text(capability, None if None in pats else pats, effect,
                                 info["indent"])
    lines = info["lines"]
    if info["head"] is None:
        base = text if not text or text.endswith("\n") else text + "\n"
        return base + "rules:\n" + block
    if info["flow_empty"]:
        lines = lines[:info["head"]] + ["rules:"] + lines[info["head"] + 1:]
        end = info["head"] + 1
    else:
        end = info["end"]
    head_part = "\n".join(lines[:end])
    tail = lines[end:]
    new = head_part + "\n" + block
    if tail and any(ln for ln in tail):
        new += "\n".join(tail)
    return new


# -- the renderer ------------------------------------------------------------------

_STEER_BEGIN = "<!-- devkit:rules begin (written by devkit; it only adds lines) -->"
_STEER_END = "<!-- devkit:rules end -->"
_STEER_HEAD = "---\ninclusion: always\n---\n# devkit global rules\n\n"


def _kiro_wanted(records: list, scope: str) -> list:
    wanted = []
    for rec in records:
        if rec["kind"] not in ("deny", "ask"):
            continue                                  # allow rules stay in Claude files
        conv = kiro_permission(rec["match"])
        if conv is None:
            SKIPPED.append((scope, rec["kind"], rec["match"]))
            continue
        wanted.append((conv[0], conv[1], rec["kind"]))
        # Claude Code: "A Read deny rule also blocks the Edit and Write tools on the same
        # path" (https://code.claude.com/docs/en/permissions#read-and-edit). Kiro writes use
        # fs_write, so a path-scoped Read deny also gets an fs_write deny. A bare Read deny
        # only removes the Read tool, and Read ask rules do not cover writes.
        if (rec["kind"] == "deny" and conv[0] == "fs_read" and conv[1] is not None
                and rec["match"].strip().startswith("Read(")):
            wanted.append(("fs_write", conv[1], "deny"))
    return wanted


def _steering_with(old, lines: list, path: str):
    """Return the new steering text, or None when it has all lines already."""
    if old is None:
        body = "".join("- %s\n" % ln for ln in lines)
        return "%s%s\n%s%s\n" % (_STEER_HEAD, _STEER_BEGIN, body, _STEER_END)
    if _STEER_BEGIN not in old or _STEER_END not in old or \
            old.index(_STEER_BEGIN) > old.index(_STEER_END):
        raise RulesError("%s is not a devkit file (no devkit block); nothing was changed. Move "
                         "it away or add the block by hand" % path)
    front = old.split("\n---\n", 1)[0] if old.startswith("---\n") else ""
    if not re.search(r"(?m)^inclusion:\s*always\s*$", front):
        raise RulesError("%s has no 'inclusion: always' front matter; nothing was changed" % path)
    start = old.index(_STEER_BEGIN) + len(_STEER_BEGIN)
    end = old.index(_STEER_END)
    block = old[start:end]
    have = {_norm(ln[2:]) for ln in block.splitlines() if ln.startswith("- ")}
    add = [ln for ln in lines if _norm(ln) not in have]
    if not add:
        return None
    block = block if block.endswith("\n") else block + "\n"
    return old[:start] + block + "".join("- %s\n" % ln for ln in add) + old[end:]


class KiroRenderer:
    """Kiro CLI: permissions.yaml (global, per workspace), guard hooks and steering."""

    name = "kiro"

    def _yaml_change(self, path: str, wanted: list):
        # The backup goes next to the file, below KIRO_HOME (never into the devkit store).
        old = _read(path)
        base = old if old is not None else ""
        new = _yaml_with(base, wanted, path)
        if new == base:
            return None
        return Change(path, None if old is None else old.encode("utf-8"), new.encode("utf-8"),
                      _backup_path(path) if old is not None else None)

    def project_changes(self, checkout: str, folder: str, records: list, previous=None) -> list:
        # previous (a setup rerun) is ignored: Kiro files are add-only.
        path = os.path.join(kiro_home(), "workspace-roots", kiro_workspace_hash(checkout),
                            "permissions.yaml")
        change = self._yaml_change(path, _kiro_wanted(records, "project"))
        return [change] if change else []

    def global_changes(self, records: list) -> list:
        kiro = kiro_home()
        changes = []
        path = os.path.join(kiro, "settings", "permissions.yaml")
        change = self._yaml_change(path, _kiro_wanted(records, "global"))
        if change:
            changes.append(change)
        guards = [r for r in records if r["kind"] == "guard"]
        if guards:
            changes += self._guard_changes(kiro, guards)
        lines = [r["match"] for r in records if r["kind"] == "line"]
        if lines:
            steer = os.path.join(kiro, "steering", "devkit-rules.md")
            if _is_claude_file(steer):
                # A write would go through the link into a Claude file (agent Edit only).
                sys.stderr.write("rules.py: %s resolves to the Claude file %s; devkit does "
                                 "not write it, so Kiro does not get the rule lines\n"
                                 % (steer, os.path.realpath(steer)))
                return changes
            old = _read(steer)
            new = _steering_with(old, lines, steer)
            if new is not None:
                changes.append(Change(steer, None if old is None else old.encode("utf-8"),
                                      new.encode("utf-8"),
                                      _backup_path(steer) if old is not None else None))
        return changes

    def _guard_changes(self, kiro: str, guards: list) -> list:
        path = os.path.join(kiro, "hooks", "devkit-guards.json")
        text, data = _load_json(path)
        hooks = data.get("hooks", [])
        if not isinstance(hooks, list) or not all(isinstance(h, dict) for h in hooks):
            raise RulesError("%s: hooks has an unexpected form; nothing was changed" % path)
        changes, changed, planned = [], False, set()
        runner = os.path.join(kiro, "devkit", "guards", KIRO_GUARD_RUNNER)
        runner_body = kiro_guard_runner_text()
        for g in guards:
            matcher = kiro_matcher(g["match"])
            if matcher is None:                        # reported, not dropped silently
                SKIPPED.append(("global", "guard", g["match"]))
                continue
            src = os.path.join(guards_dir(), g["script"])
            dst = os.path.join(kiro, "devkit", "guards", g["script"])
            body = _read_bytes(src)
            if body is None:
                raise RulesError("guard script not found: %s" % src)
            have = _read_bytes(dst)
            if have is None:
                if dst not in planned:                 # one script, several matchers
                    planned.add(dst)
                    changes.append(Change(dst, None, body, None, executable=True))
            elif have != body:                     # never overwrite a script
                raise RulesError("%s differs from %s; nothing was changed. Compare them "
                                 "and make them the same by hand" % (dst, src))
            if runner not in planned:                  # devkit owns the runner: keep it current
                planned.add(runner)
                old_runner = _read_bytes(runner)
                if old_runner != runner_body:
                    changes.append(Change(runner, old_runner, runner_body, None,
                                          executable=True))
            name = "devkit-guard-" + g["script"]
            command = kiro_guard_command(runner, dst, g["match"])
            direct = (shlex.quote(dst), dst)           # the old form: no runner, Kiro tool IDs
            ours = kiro_guard_command(runner, dst, "")[:-3]     # without " ''" (the matcher)
            same = [h for h in hooks if h.get("name") == name]
            action0 = same[0].get("action") if same else None
            have_cmd = action0.get("command") if isinstance(action0, dict) else None
            # Our name on a command hook that runs something else: a user change; stop.
            if same and isinstance(action0, dict) and action0.get("type", "command") == "command" \
                    and have_cmd not in direct and \
                    not (isinstance(have_cmd, str) and have_cmd.startswith(ours + " ")):
                raise RulesError("%s has a hook %s with another command; nothing was "
                                 "changed" % (path, name))
            # An old devkit hook runs the guard without the runner, so a guard that checks
            # the devkit tool name never blocks: make it run through the runner.
            for h in hooks:
                action = h.get("action")
                if not (str(h.get("name", "")).startswith(name) and isinstance(action, dict)):
                    continue
                # An older devkit gave fewer Kiro IDs (Write: fs_write only, no fs_append):
                # a devkit hook of this guard whose matcher is a part of the new one gets the
                # new matcher.
                old = h.get("matcher")
                if matcher and isinstance(old, str) and old and old != matcher \
                        and action.get("command") in direct + (command,) \
                        and set(old.split("|")) < set(matcher.split("|")):
                    h["matcher"] = matcher
                    changed = True
                if h.get("matcher") == matcher and action.get("command") in direct:
                    action["command"] = command
                    changed = True
                # An older devkit wrote a regex matcher unchanged ((Bash|Write), Bash.*), which
                # matches no Kiro tool ID: give the hook the new matcher.
                if matcher != g["match"] and h.get("matcher") == g["match"] \
                        and action.get("command") in direct + (command,):
                    action["command"] = command
                    if matcher:
                        h["matcher"] = matcher
                    else:
                        h.pop("matcher", None)
                    changed = True
            # A guard is one (script, matcher) pair: one script can guard several matchers.
            # Only an enabled PreToolUse command hook counts.
            if any(_kiro_hook_runs(h, matcher, (command,)) for h in hooks):
                continue
            names = {h.get("name") for h in hooks}
            if name in names:                          # the first matcher keeps the plain name
                name += "-" + hashlib.sha256(matcher.encode("utf-8")).hexdigest()[:8]
            base, n = name, 2
            while name in names:
                name, n = "%s-%d" % (base, n), n + 1
            entry = {"name": name, "trigger": "PreToolUse", "matcher": matcher,
                     "action": {"type": "command", "command": command}, "timeout": 10}
            if not matcher:                            # no matcher: Kiro runs it for every tool
                del entry["matcher"]
            hooks.append(entry)
            changed = True
        if changed:
            data.setdefault("version", "v1")
            data["hooks"] = hooks
            after = _dump(data)
            changes.append(Change(path, None if text is None else text.encode("utf-8"), after,
                                  _backup_path(path) if text is not None else None))
        return changes

    def import_global(self) -> list:
        """Kiro has no devkit rules history: nothing to import."""
        return []


# ---- OpenCode renderer ---------------------------------------------------------
#
# OpenCode v2.4.5 (source: github.com/sst/opencode tag v2.4.5, "S" = packages/). All files are
# below the OpenCode global config dir (opencode_home()):
#   global rules   the config file that loads last (opencode.jsonc if it exists, else
#                  opencode.json): the `permissions` array; checked against the rules of
#                  both files, in load order. The deny items also go to devkit/rules.json
#                  "global", which the plugin enforces (an agent's own allow loads later).
#   rule lines     AGENTS.md: a devkit block between the _STEER_BEGIN/_STEER_END markers
#   project rules  devkit/rules.json (devkit owns it; the devkit OpenCode plugin reads it)
#   guards         devkit/rules.json "guards" + the script in devkit/guards/<script>
# Allow rules stay Claude-only (as for Kiro). A rule with no safe OpenCode form is reported in
# OPENCODE_SKIPPED, never guessed.
#
# Permission rules (S/schema/src/permission.ts:59-63): {"action", "resource", "effect":
# "allow"|"deny"|"ask"}. The LAST matching rule wins (S/core/src/permission/policy.ts:93-103);
# documents load in order and their rules are concatenated (S/core/src/config/plugin/agent.ts:
# 63-71), and a file's legacy `permission` object comes before its `permissions` array
# (S/core/src/config/normalize.ts:191-200). So devkit appends at the END of the array.
# Matching (S/core/src/util/wildcard.ts): "*" is any text (also "/"), "?" one character, a
# trailing " *" also matches nothing ("git push *" matches "git push"); case counts, except
# for path actions on macOS and Windows.
#
# devkit/rules.json (format version 1; the devkit OpenCode plugin, Task 13, implements the
# reader). OpenCode releases have no uncommitted per-project config (the project overlay is
# behind an experimental flag), so project rules live here:
#   {"version": 1,
#    "projects": {"<realpath of the checkout root>":
#                   {"permissions": [{"action", "resource", "effect"}, ...]}},
#    "global": {"permissions": [{"action", "resource", "effect": "deny"}, ...]},
#    "guards": [{"matcher": "<Claude tool matcher, as in global.md>",
#                "script": "<absolute path below devkit/guards/>"}]}
# - permissions: the same items and meaning as the OpenCode `permissions` array (last match
#   wins). The plugin applies the items of each project whose path holds the session
#   directory, the shell workdir or the target file, in its tool `execute.before` hook; a path
#   resource is relative to the project path (also to the git worktree of the file and to the
#   session directory): a "deny" throws (blocks the call), an "ask" blocks (it cannot ask).
# - global: the devkit global deny items (the same items rules.py adds to the OpenCode
#   config). OpenCode adds an agent's own permissions (agents.<id>.permissions, agent files)
#   AFTER the config rules (S/core/src/config/plugin/agent.ts), so an agent that allows
#   "shell *" would override a config deny. The plugin enforces these denies itself, for every
#   session and agent; a path resource is relative to the session folder, else absolute.
#   Global ask items stay in the config only (the plugin cannot ask).
# - guards: the plugin runs the script with a Claude-style PreToolUse event (stdin JSON,
#   devkit tool names) for each tool call that the Claude matcher selects; exit 2 blocks.
# - permissions and global hold only items of the actions in _OC_PLUGIN_ACTIONS.
# - No other keys. rules.py refuses a file with another shape and changes nothing.

OPENCODE_SKIPPED = []   # (scope, kind, rule) that has no OpenCode form; plan() resets it
# (scope, kind, rule) outside the devkit plugin scope (_OC_PLUGIN_ACTIONS); plan() resets it
OPENCODE_NATIVE_ONLY = []
# Scope of devkit/rules.json (user decision 2026-12-08): the devkit plugin enforces project and
# global rules only for the OpenCode tools shell, read, write, edit, patch, grep and glob (the
# actions below; write and patch use "edit"). Every other tool (webfetch, websearch, subagent,
# skill, MCP tools) is left to OpenCode's native permissions: a global rule for it goes to the
# config only, and a project rule for it stays Claude-only (OpenCode has no per-project config).
# Keep in sync with COVERED_TOOLS in adapters/opencode/devkit.js.
_OC_PLUGIN_ACTIONS = frozenset({"shell", "read", "edit", "grep", "glob"})
OPENCODE_RULES_VERSION = 1

# Claude file tools -> the OpenCode action. edit, write and patch share the "edit" action
# (S/core/src/tool/AGENTS.md "Permissions"; write.ts:50, file-write.ts:73-75).
_OC_FILE_ACTIONS = {"Read": "read", "Edit": "edit", "Write": "edit", "MultiEdit": "edit",
                    "NotebookEdit": "edit"}
# Claude tools that map only as a whole tool (no argument). Action = tool name: websearch.ts:59,
# subagent.ts:104 (resource: the agent id), skill.ts:53. Agent and skill names differ between
# the harnesses (Explore vs explore, devkit:plan vs devkit-plan), so a rule with an argument
# is skipped.
_OC_WHOLE = {"WebSearch": "websearch", "Agent": "subagent", "Task": "subagent",
             "Skill": "skill", "Grep": "grep", "Glob": "glob"}   # grep.ts, glob.ts: action = name
_OC_HOST = re.compile(r"^(\*\.)?[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*$")


def opencode_home() -> str:
    """The OpenCode global config dir: OPENCODE_CONFIG_DIR, else $XDG_CONFIG_HOME/opencode,
    else ~/.config/opencode (S/util/src/global.ts:79, S/util/src/global-roots.ts:7).
    OPENCODE_CONFIG_DIR set but empty: RulesError (devkitlib.opencode_config_dir)."""
    folder, error = devkitlib.opencode_config_dir(home())
    if error:
        raise RulesError(error)
    return folder


def opencode_manifest() -> str:
    """The install manifest that tools/install.py writes: OpenCode has devkit when it exists."""
    return os.path.join(opencode_home(), "devkit", "install-manifest.json")


def opencode_rules_file() -> str:
    return os.path.join(opencode_home(), "devkit", "rules.json")


def opencode_global_rules_file() -> str:
    """The file that gets the global rule lines for OpenCode. OpenCode reads the first that
    exists of <config>/AGENTS.md and ~/.claude/CLAUDE.md (S/core/src/config/plugin/
    instruction.ts globalFiles), so devkit never creates AGENTS.md: that would hide the user's
    CLAUDE.md. A user's AGENTS.md gets the devkit block. Else the lines go to the devkit-owned
    devkit/global-rules.md, which the `instructions` key of the config lists (configured files
    load next to the global file: instruction.ts configuredSource). Once devkit uses its own
    file, it keeps it, so the lines never split."""
    own = os.path.join(opencode_home(), "devkit", "global-rules.md")
    agents = os.path.join(opencode_home(), "AGENTS.md")
    if not os.path.isfile(agents) or os.path.exists(own):
        return own
    if _is_claude_file(agents):
        # A write would go through the link into a Claude file, which only an agent Edit may
        # change (project rule). OpenCode reads the link anyway; the lines go to devkit's file.
        sys.stderr.write("rules.py: %s resolves to the Claude file %s; devkit does not write "
                         "it and uses %s (listed in `instructions`)\n"
                         % (agents, os.path.realpath(agents), own))
        return own
    return agents


def _claude_dirs() -> list:
    """The Claude Code config folders to protect: ~/.claude and, when set, CLAUDE_CONFIG_DIR
    ("If you set CLAUDE_CONFIG_DIR, every ~/.claude path ... lives under that directory
    instead", https://code.claude.com/docs/en/claude-directory)."""
    dirs = [os.path.join(home(), ".claude")]
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    if configured:
        configured = os.path.abspath(os.path.expanduser(configured))
        if configured not in dirs:
            dirs.append(configured)
    return dirs


def _claude_known_files() -> list:
    """The Claude Code global files: CLAUDE.md, CLAUDE.local.md, settings.json and
    settings.local.json in each Claude config folder (_claude_dirs)."""
    return [os.path.join(claude, n) for claude in _claude_dirs() for n in
            ("CLAUDE.md", "CLAUDE.local.md", "settings.json", "settings.local.json")]


def _is_claude_file(path: str, extra=()) -> bool:
    """True when path (after symlinks) is a Claude Code file: inside ~/.claude,
    CLAUDE_CONFIG_DIR or their hooks folders (after their own links), the same real file as a known Claude file
    (_claude_known_files, plus `extra`: the Claude files of a plan; a dotfiles file that both
    ~/.claude/CLAUDE.md and AGENTS.md link to is a Claude file), or named CLAUDE.md,
    CLAUDE.local.md, settings.json or settings.local.json in a .claude folder."""
    real = os.path.realpath(path)
    folders = [f for d in _claude_dirs() for f in (d, os.path.join(d, "hooks"))]
    for folder in folders:
        claude = os.path.realpath(folder)
        if real == claude or real.startswith(claude + os.sep):
            return True
    if any(real == os.path.realpath(f) for f in list(_claude_known_files()) + list(extra)):
        return True
    name = os.path.basename(real)
    if name in ("CLAUDE.md", "CLAUDE.local.md"):
        return True
    return (name in ("settings.json", "settings.local.json")
            and os.path.basename(os.path.dirname(real)) == ".claude")


_OC_CONFIG_NAMES = ("opencode.json", "opencode.jsonc")   # S/core/src/config/discovery.ts names


def _oc_config_paths() -> list:
    """The global config files that exist, in the order OpenCode loads them: opencode.json,
    then opencode.jsonc (S/core/src/config/discovery.ts names; config.ts loadDirectory). Their
    permissions are concatenated in that order, so the last file's rules win."""
    return [p for p in (os.path.join(opencode_home(), n) for n in _OC_CONFIG_NAMES)
            if os.path.isfile(p)]


def _oc_config_path() -> str:
    """The file devkit writes: the one that loads last (opencode.jsonc if it exists, else
    opencode.json), so a devkit deny comes after every rule of both files. OpenCode's own
    config writer also picks jsonc first (config.ts:537-539)."""
    paths = _oc_config_paths()
    return paths[-1] if paths else os.path.join(opencode_home(), "opencode.json")


def _oc_parse_config(text, path: str):
    """A parsed OpenCode config file (strict JSON, else JSONC); {} for no or empty text."""
    if text is None or not text.strip():
        return {}
    try:
        return _json_strict(text)
    except ValueError as e:
        if "duplicate key" in str(e):
            raise RulesError("%s: %s; nothing was changed" % (path, e))
        return _jsonc_parse(text, path)


def _oc_wildcard(text: str, pattern: str) -> bool:
    """OpenCode Wildcard.match (S/core/src/util/wildcard.ts), case-sensitive."""
    escaped = re.sub(r"[.+^${}()|\[\]\\]", lambda m: "\\" + m.group(0),
                     pattern.replace("\\", "/"))
    escaped = escaped.replace("*", ".*").replace("?", ".")
    if escaped.endswith(" .*"):
        escaped = escaped[:-3] + "( .*)?"
    return re.match("^" + escaped + "$", text.replace("\\", "/"), re.S) is not None


def _oc_paths(pattern: str):
    """Claude path pattern -> OpenCode resources, or None.
    OpenCode resources (S/core/src/file-access.ts:257-303): a path inside the working
    directory is relative to it ("src/x.py"); any other path is absolute. "~/" in a rule of a
    path action is expanded to the home dir (S/core/src/config/plugin/agent.ts:111-132).
    - //abs -> /abs. Limit: it matches only paths outside the working directory.
    - ~/x -> ~/x (same limit).
    - /x (project root) and ./x, x (current dir) -> x, relative to the working directory.
    - a leading **/ also matches at the top: **/x -> x and */x ("*" crosses "/")."""
    if pattern.startswith("//"):
        return [pattern[1:]] if len(pattern) > 2 else None
    if pattern.startswith("~"):
        return [pattern] if pattern == "~" or pattern.startswith("~/") else None
    rel = pattern[1:] if pattern.startswith("/") else pattern
    if rel.startswith("./"):
        rel = rel[2:]
    if not rel:
        return None
    if rel.startswith("**/") and len(rel) > 3:
        return [rel[3:], "*/" + rel[3:]]
    return ["*"] if rel == "**" else [rel]


def opencode_permission(rule: str):
    """Claude permission rule -> [(OpenCode action, resource)], or None when OpenCode has no
    safe form for it (MCP, Glob, Grep, a named agent or skill, a WebFetch URL rule, ...)."""
    m = _TOOL_RULE.match((rule or "").strip())
    if not m:
        return None
    tool, arg = m.group(1), m.group(2)
    if tool == "Bash":
        # The shell resource is the text of each subcommand (S/core/src/shell/permissions.ts:
        # 53-57). Old Claude form "cmd:*" -> "cmd *".
        if arg is None:
            return [("shell", "*")]
        arg = arg.strip()
        if arg.endswith(":*"):
            arg = arg[:-2] + " *"
        return [("shell", arg)] if arg else None
    if arg is not None and ("(" in arg or ")" in arg):
        return None
    if tool in _OC_FILE_ACTIONS:
        action = _OC_FILE_ACTIONS[tool]
        if arg is None:
            return [(action, "*")]
        paths = _oc_paths(arg.strip())
        return [(action, p) for p in paths] if paths else None
    if tool == "WebFetch":
        # The webfetch resource is the URL as written, without the fragment (webfetch.ts:
        # 141-152). domain:x -> the URL forms of host x.
        if arg is None:
            return [("webfetch", "*")]
        host = arg[7:] if arg.startswith("domain:") else ""
        if not _OC_HOST.match(host):
            return None
        return [("webfetch", "*://" + host), ("webfetch", "*://%s/*" % host),
                ("webfetch", "*://%s:*" % host)]
    if tool in _OC_WHOLE and arg is None:
        return [(_OC_WHOLE[tool], "*")]
    return None


def _oc_native_only(rec) -> bool:
    """True for a deny or ask record whose OpenCode form is outside the plugin scope."""
    if rec["kind"] not in ("deny", "ask"):
        return False
    conv = opencode_permission(rec["match"])
    return conv is not None and any(a not in _OC_PLUGIN_ACTIONS for a, _ in conv)


def _opencode_wanted(records: list, scope: str) -> list:
    """The OpenCode items for the deny and ask records: all ask items, then all deny items
    (each group in record order). OpenCode uses the LAST matching rule
    (https://opencode.ai/docs/permissions/), so a broad ask after a deny would make the
    denied call approvable."""
    wanted = []
    for rec in records:
        if rec["kind"] not in ("deny", "ask"):
            continue                                  # allow rules stay in Claude files
        conv = opencode_permission(rec["match"])
        if conv is None:
            OPENCODE_SKIPPED.append((scope, rec["kind"], rec["match"]))
            continue
        items = [{"action": a, "resource": r, "effect": rec["kind"]} for a, r in conv]
        # Claude Code: a Read deny rule also blocks Edit and Write on the same path
        # (https://code.claude.com/docs/en/permissions#read-and-edit). A bare Read deny only
        # removes the Read tool.
        if rec["kind"] == "deny" and rec["match"].strip().startswith("Read("):
            items += [dict(it, action="edit") for it in items]
        wanted += [it for it in items if it not in wanted]
    return sorted(wanted, key=lambda it: STRICTNESS[it["effect"]])   # stable


def _oc_item_ok(item) -> bool:
    return (isinstance(item, dict) and isinstance(item.get("action"), str)
            and isinstance(item.get("resource"), str) and item.get("effect") in STRICTNESS)


def _oc_intersects(a: str, b: str) -> bool:
    """True when some text matches both OpenCode wildcards a and b ("*" any text, "?" one
    character, a trailing " *" also matches nothing; S/core/src/util/wildcard.ts). Overlap,
    not inclusion: deny ".env*" and allow "*local" share ".env.local"."""
    def forms(p):
        p = p.replace("\\", "/")
        return [p, p[:-2]] if p.endswith(" *") else [p]

    def meet(x, y):
        seen = {}

        def f(i, j):
            key = (i, j)
            if key in seen:
                return seen[key]
            seen[key] = False
            if i == len(x) and j == len(y):
                r = True
            elif i < len(x) and x[i] == "*":
                r = f(i + 1, j) or (j < len(y) and f(i, j + 1))
            elif j < len(y) and y[j] == "*":
                r = f(i, j + 1) or (i < len(x) and f(i + 1, j))
            else:
                r = (i < len(x) and j < len(y)
                     and (x[i] == y[j] or x[i] == "?" or y[j] == "?") and f(i + 1, j + 1))
            seen[key] = r
            return r
        return f(0, 0)
    return any(meet(x, y) for x in forms(a) for y in forms(b))


_OC_PATH_ACTIONS = ("external_directory", "read", "edit")


def _oc_ignores_case(action: str, platform=None) -> bool:
    """OpenCode ignores case for path actions on macOS and Windows and for every action on
    Windows (S/core/src/permission/policy.ts ignoresCase). `action` may be a wildcard: it
    ignores case when it can match a path action."""
    platform = platform or sys.platform
    if platform == "win32":
        return True
    return platform == "darwin" and any(_oc_intersects(action, a) for a in _OC_PATH_ACTIONS)


# -- OpenCode config text -> rule text (copied from OpenCode v2.4.5) ----------------
# Sources, tag v2.4.5: packages/core/src/config/variable.ts (replaceEnv, substituteEnv) and
# packages/core/src/config/plugin/agent.ts (expandPermissions, expandHome), with Node's
# path.posix.join/normalize. Where devkit cannot know the exact text, the item has no forms
# (None) and overlaps every item.

_OC_ENV_REF = re.compile(r"\{env:([^}]+)\}")
_OC_PLAIN_JSON = re.compile(r'[\\"\x00-\x1f]')


def _oc_has_file_ref(item: dict) -> bool:
    """True when the action or resource holds a {file:path} reference. Its text is known only
    when OpenCode loads the config, so the item can match any call."""
    return any(isinstance(item.get(k), str) and "{file:" in item[k] for k in ("action", "resource"))


def _oc_substitute(text, raw=False):
    """The parsed string after OpenCode's {env:VAR} substitution (variable.ts replaceEnv): the
    value of VAR, or "" when it is unset or empty. OpenCode substitutes in the config text
    before it parses the JSON. It inserts the raw value when the whole text still parses
    (raw=True: JSON escapes in the value are decoded, "\\u002a" becomes "*"), else the value
    escaped for JSON (raw=False: the value as it is). Return None when the raw value is not
    a valid JSON string part by itself (a quote, a control character or a broken escape):
    the parsed text is then unknown."""
    if not isinstance(text, str) or "{env:" not in text:
        return text
    unknown = []

    def value(m):
        v = os.environ.get(m.group(1)) or ""
        if not raw or not _OC_PLAIN_JSON.search(v):
            return v
        try:
            return json.loads('"' + v + '"')
        except ValueError:
            unknown.append(v)
            return ""
    out = _OC_ENV_REF.sub(value, text)
    return None if unknown else out


def _node_posix_normalize(p: str) -> str:
    """Node's path.posix.normalize: no "." or empty segments, ".." removes the segment before
    it (not above the root), one leading "/", a trailing "/" stays."""
    if not p:
        return "."
    absolute, trailing = p.startswith("/"), p.endswith("/")
    out = []
    for seg in p.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if out and out[-1] != "..":
                out.pop()
            elif not absolute:
                out.append("..")
            continue
        out.append(seg)
    body = "/".join(out)
    if not body:
        return "/" if absolute else ("./" if trailing else ".")
    if trailing:
        body += "/"
    return "/" + body if absolute else body


def _oc_expand_home(action: str, resource: str):
    """The resource as OpenCode uses it (agent.ts expandHome): for a path action, "~" and
    "$HOME" are the home folder; "~/x", "$HOME/x" and "$HOME\\x" become path.join(home, x),
    which joins with "/" and normalizes ("~//s/*" is <home>/s/*). Other actions keep the
    text. None when home is not a POSIX path (OpenCode then uses path.win32)."""
    if action not in _OC_PATH_ACTIONS or not isinstance(resource, str):
        return resource
    if resource in ("~", "$HOME"):
        return home()
    if resource.startswith("~/"):
        rest = resource[2:]
    elif resource.startswith("$HOME/") or resource.startswith("$HOME\\"):
        rest = resource[6:]
    else:
        return resource
    base = home()
    if not base.startswith("/"):
        return None
    return _node_posix_normalize("/".join(p for p in (base, rest) if p))


def _oc_forms(item: dict):
    """The (action, resource) pairs that OpenCode can match for this config item: {env:VAR}
    substituted (raw or escaped, see _oc_substitute: devkit does not parse the whole text, so
    both forms count), then home expanded. None when the text is unknown: a {file:path}
    reference, a value that is not a JSON string part, or a home that is not a POSIX path."""
    if _oc_has_file_ref(item):
        return None
    forms = []
    for raw in (False, True):
        act = _oc_substitute(item.get("action", ""), raw)
        res = _oc_substitute(item.get("resource", ""), raw)
        if act is None or res is None:
            return None
        res = _oc_expand_home(act, res)
        if res is None:
            return None
        if (act, res) not in forms:
            forms.append((act, res))
    return forms


def _oc_overlap(a: dict, b: dict, platform=None) -> bool:
    """True when items a and b can match the same call (action and resource overlap). Paths
    compare after {env:VAR} substitution and home expansion (~/x is /Users/u/x) and without
    case where OpenCode ignores it: allow ".ENV*" overlaps deny ".env*" on macOS. An item
    whose text devkit cannot know (_oc_forms None) overlaps every item."""
    forms_a, forms_b = _oc_forms(a), _oc_forms(b)
    if forms_a is None or forms_b is None:
        return True
    for act_a, res_a in forms_a:
        for act_b, res_b in forms_b:
            if not _oc_intersects(act_a, act_b):
                continue
            x, y = res_a, res_b
            if _oc_ignores_case(act_a, platform) or _oc_ignores_case(act_b, platform):
                x, y = x.lower(), y.lower()
            if _oc_intersects(x, y):
                return True
    return False


def _oc_covered(items: list, want: dict) -> bool:
    """True if the list already gives want (or something stricter) for its own resource: an
    item with the same action and resource and an equal or stricter effect, and no later
    weaker item that can match any of the same calls (last match wins)."""
    level = STRICTNESS[want["effect"]]
    last = None
    forms = _oc_forms(want)
    for i, it in enumerate(items):
        # An item whose text is unknown is never the same rule.
        if forms is not None and _oc_forms(it) == forms:
            last = i
    if last is None or STRICTNESS.get(items[last].get("effect"), 0) < level:
        return False
    return not any(STRICTNESS.get(it.get("effect"), 0) < level and _oc_overlap(it, want)
                   for it in items[last + 1:])


def _oc_add(items: list, wanted: list) -> list:
    """Append each wanted item that the list does not cover (wanted: asks, then denies). A
    new ask that overlaps an earlier deny would weaken it (last match wins), so that deny is
    appended again after the new items: every deny stays after the asks that could override
    it. Items are only appended, never moved or removed. Return the appended items."""
    start = len(items)
    added = []
    for want in wanted:
        if not _oc_covered(items, want):
            items.append(dict(want))
            added.append(want)
    weaker = [it for it in added if it["effect"] != "deny"]
    for old in list(items[:start]):
        if (old.get("effect") == "deny" and _oc_item_ok(old)
                and any(_oc_overlap(old, w) for w in weaker)
                and not _oc_covered(items, old)):
            again = {"action": old["action"], "resource": old["resource"], "effect": "deny"}
            items.append(again)
            added.append(again)
    return added


# -- JSON with comments (opencode.jsonc) -------------------------------------------

def _jsonc_tokens(text: str, path: str) -> list:
    """Tokens of a JSONC text: (kind, start, end), kind is "string", "comment", "literal" or
    one of { } [ ] : ,. Whitespace is not a token. Raise RulesError on an open string or
    comment or an unexpected character."""
    out, i, n = [], 0, len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n﻿":
            i += 1
        elif ch == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            if j >= n:
                raise RulesError("%s: a string is not closed; nothing was changed" % path)
            out.append(("string", i, j + 1))
            i = j + 1
        elif text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(("comment", i, j))
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            if j < 0:
                raise RulesError("%s: a comment is not closed; nothing was changed" % path)
            out.append(("comment", i, j + 2))
            i = j + 2
        elif ch in "{}[]:,":
            out.append((ch, i, i + 1))
            i += 1
        elif re.match(r"[-0-9A-Za-z+.]", ch):
            j = i
            while j < n and re.match(r"[-0-9A-Za-z+.]", text[j]):
                j += 1
            out.append(("literal", i, j))
            i = j
        else:
            raise RulesError("%s: unexpected character %r; nothing was changed" % (path, ch))
    return out


def _no_duplicates(pairs):
    keys = [k for k, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("duplicate key %r" % sorted(k for k in keys if keys.count(k) > 1)[0])
    return dict(pairs)


def _json_strict(text: str):
    """json.loads with no duplicate keys and no NaN/Infinity. Raise ValueError."""
    return json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constant)


def _jsonc_parse(text: str, path: str):
    """Parse JSONC: comments and trailing commas are dropped first. Raise RulesError."""
    tokens = _jsonc_tokens(text, path)
    chars = list(text)
    sig = [t for t in tokens if t[0] != "comment"]
    for kind, start, end in tokens:
        if kind == "comment":
            chars[start:end] = [" "] * (end - start)
    for k, tok in enumerate(sig):
        if tok[0] == "," and k + 1 < len(sig) and sig[k + 1][0] in ("]", "}"):
            chars[tok[1]] = " "
    try:
        return _json_strict("".join(chars).replace("﻿", " "))
    except ValueError as e:
        raise RulesError("%s is not valid JSON with comments (%s); nothing was changed"
                         % (path, e))


def _oc_check_config(data, path: str) -> list:
    """The permissions list of a parsed OpenCode config. Raise RulesError for a shape that
    devkit does not change."""
    if not isinstance(data, dict):
        raise RulesError("%s: the top level is not an object; nothing was changed" % path)
    perms = data.get("permissions", [])
    if not isinstance(perms, list) or not all(_oc_item_ok(it) for it in perms):
        raise RulesError("%s: permissions is not a list of {action, resource, effect} items; "
                         "nothing was changed" % path)
    instructions = data.get("instructions", [])
    if not isinstance(instructions, list) or not all(isinstance(i, str) for i in instructions):
        raise RulesError("%s: instructions is not a list of strings; nothing was changed" % path)
    return perms


def _oc_action_v1(action: str) -> str:
    """A v1 `permission`/`tools` key as a v2 action (S/core/src/v1/config/migrate.ts
    normalizeAction, renamedTool)."""
    if action in ("write", "patch", "apply_patch"):
        return "edit"
    return {"task": "subagent", "bash": "shell",
            "experimental_image_generate": "generate_image",
            "experimental_video_generate": "generate_video"}.get(action, action)


def _oc_effective(data, path: str) -> list:
    """The rules that OpenCode makes from one parsed config, in its order: the legacy `tools`
    map (true -> allow, false -> deny, resource "*"), then the legacy `permission` value
    (a string for every action, or per action a string or a {resource: effect} map), then
    the native `permissions` list (S/core/src/config/normalize.ts: [...toolRules,
    ...permissionRules, ...nativePermissions]). Raise RulesError for a shape that devkit
    cannot read: it cannot check the add-or-stricter contract against it."""
    perms = _oc_check_config(data, path)
    out = []

    def refuse(key):
        raise RulesError("%s: %s has a form devkit cannot read; nothing was changed"
                         % (path, key))
    tools = data.get("tools")
    if tools is not None:
        if not isinstance(tools, dict) or not all(isinstance(v, bool) for v in tools.values()):
            refuse("tools")
        out += [{"action": _oc_action_v1(k), "resource": "*",
                 "effect": "allow" if v else "deny"} for k, v in tools.items()]
    legacy = data.get("permission")
    if legacy is not None:
        if isinstance(legacy, str):
            if legacy not in STRICTNESS:
                refuse("permission")
            out.append({"action": "*", "resource": "*", "effect": legacy})
        elif isinstance(legacy, dict):
            for k, v in legacy.items():
                if isinstance(v, str) and v in STRICTNESS:
                    out.append({"action": _oc_action_v1(k), "resource": "*", "effect": v})
                elif isinstance(v, dict) and all(e in STRICTNESS for e in v.values()):
                    out += [{"action": _oc_action_v1(k), "resource": r, "effect": e}
                            for r, e in v.items()]
                else:
                    refuse("permission.%s" % k)
        else:
            refuse("permission")
    return out + [dict(it, action=_oc_action_v1(it["action"]))
                  if it["action"].startswith("experimental_") else it for it in perms]


def _match_close(sig: list, k: int) -> int:
    """The index in sig of the bracket that closes sig[k]."""
    depth = 0
    for j in range(k, len(sig)):
        if sig[j][0] in "{[":
            depth += 1
        elif sig[j][0] in "}]":
            depth -= 1
            if depth == 0:
                return j
    return -1


def _line_indent(text: str, pos: int):
    """The indent before pos when only whitespace is between the line start and pos."""
    start = text.rfind("\n", 0, pos) + 1
    head = text[start:pos]
    return head if not head.strip() else None


def _jsonc_insert(text: str, sig: list, open_k: int, close_k: int, entries: list,
                  default_indent: str) -> str:
    """Insert the entry texts before sig[close_k] (the closing bracket of sig[open_k]), with a
    comma after the last old entry when it has none. Only whitespace before the closing
    bracket is replaced, so every comment stays byte for byte."""
    last = sig[close_k - 1]
    close_pos = sig[close_k][1]
    close_indent = _line_indent(text, close_pos)
    first_indent = _line_indent(text, sig[open_k + 1][1]) if close_k - 1 > open_k else None
    indent = first_indent if first_indent else (close_indent or "") + default_indent
    ws = close_pos
    while ws > 0 and text[ws - 1] in " \t\r\n":
        ws -= 1
    body = ",".join("\n" + indent + e for e in entries)
    new = text[:ws] + body + "\n" + (close_indent or "") + text[close_pos:]
    if close_k - 1 > open_k and last[0] != ",":
        new = new[:last[2]] + "," + new[last[2]:]
    return new


def _jsonc_with(text: str, new_items: list, path: str, name: str = "permissions") -> str:
    """Return the JSONC text with new_items appended to the top-level array `name` (made
    when missing). Comments stay byte for byte."""
    tokens = _jsonc_tokens(text, path)
    sig = [t for t in tokens if t[0] != "comment"]
    if not sig or sig[0][0] != "{" or _match_close(sig, 0) != len(sig) - 1:
        raise RulesError("%s: the top level is not one object; nothing was changed" % path)
    top_close = len(sig) - 1
    perm, k = None, 1
    while k < top_close:
        if sig[k][0] != "string" or k + 2 > top_close or sig[k + 1][0] != ":":
            raise RulesError("%s: unexpected form near position %d; nothing was changed"
                             % (path, sig[k][1]))
        key = json.loads(text[sig[k][1]:sig[k][2]])
        v = k + 2
        end = _match_close(sig, v) if sig[v][0] in "{[" else v
        if end < 0 or sig[v][0] in "}]:,":
            raise RulesError("%s: unexpected form near position %d; nothing was changed"
                             % (path, sig[v][1]))
        if key == name:
            if sig[v][0] != "[":
                raise RulesError("%s: %s is not a list; nothing was changed" % (path, name))
            perm = (v, end)
        k = end + 1
        if k < top_close:
            if sig[k][0] != ",":
                raise RulesError("%s: unexpected form near position %d; nothing was changed"
                                 % (path, sig[k][1]))
            k += 1
    entries = [json.dumps(it, ensure_ascii=False) for it in new_items]
    if perm is not None:
        return _jsonc_insert(text, sig, perm[0], perm[1], entries, "  ")
    indent = (_line_indent(text, sig[1][1]) if top_close > 1 else None) or "  "
    member = '%s: [%s\n%s]' % (
        json.dumps(name), ",".join("\n" + indent + "  " + e for e in entries), indent)
    return _jsonc_insert(text, sig, 0, top_close, [member], "  ")


def _oc_config_with(text, wanted: list, path: str, instruction: str = None, prior=(),
                    prior_instructions=()):
    """Return the new text of an OpenCode config with the wanted items (add-or-stricter) and,
    when instruction is set, that file in the `instructions` list; or the same text when
    nothing is missing. `prior` holds the permissions of the config files that load before
    this one: the check runs on the whole list in load order. Strict JSON is rewritten with
    indent 2; JSONC (comments, trailing commas) gets text insertions, then the result must
    parse to the expected data. Raise RulesError and change nothing when anything is
    unclear."""
    if text is None or not text.strip():
        data = {}
        if wanted:
            added = _oc_add(list(prior), wanted)
            if added:
                data["permissions"] = added
        if instruction and instruction not in prior_instructions:
            data["instructions"] = [instruction]
        return _dump(data).decode("utf-8") if data else text
    try:
        data = _json_strict(text)
        strict = True
    except ValueError as e:
        if "duplicate key" in str(e):
            raise RulesError("%s: %s; nothing was changed" % (path, e))
        data = _jsonc_parse(text, path)
        strict = False
    perms = _oc_check_config(data, path)
    added = _oc_add(list(prior) + _oc_effective(data, path), wanted)
    have = data.get("instructions", [])
    new_instr = [instruction] if (instruction and instruction not in have
                                  and instruction not in prior_instructions) else []
    if not added and not new_instr:
        return text
    data = dict(data)
    if added:
        data["permissions"] = list(perms) + added
    if new_instr:
        data["instructions"] = list(have) + new_instr
    if strict:
        return _dump(data).decode("utf-8")
    new = text
    if added:
        new = _jsonc_with(new, added, path)
    if new_instr:
        new = _jsonc_with(new, new_instr, path, "instructions")
    if _jsonc_parse(new, path) != data:
        raise RulesError("%s: devkit could not add the rules safely; nothing was changed. "
                         "Add them by hand: %s" % (path, json.dumps(
                             {"permissions": added, "instructions": new_instr})))
    return new


# -- devkit/rules.json and AGENTS.md -------------------------------------------------

def _oc_rules_data(before, path: str) -> dict:
    """The parsed devkit/rules.json (a new one when before is None). Raise RulesError for
    another shape."""
    if before is None:
        return {"version": OPENCODE_RULES_VERSION, "projects": {}, "guards": []}

    def refuse(why):
        raise RulesError("%s: %s; devkit does not change this file; nothing was changed"
                         % (path, why))
    try:
        data = _json_strict(before.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        refuse("not valid JSON (%s)" % e)
    if not isinstance(data, dict):
        refuse("the top level is not an object")
    extra = sorted(set(data) - {"version", "projects", "global", "guards"})
    if extra:
        refuse("unknown key %s" % extra[0])
    if data.get("version", OPENCODE_RULES_VERSION) != OPENCODE_RULES_VERSION:
        refuse("unknown version %r" % (data.get("version"),))
    projects = data.get("projects", {})
    if not isinstance(projects, dict):
        refuse("projects is not an object")
    def block_ok(block, effects):
        # The plugin checks every field (devkit.js rulesProblem); so does rules.py.
        return (isinstance(block, dict) and not set(block) - {"permissions"}
                and isinstance(block.get("permissions", []), list)
                and all(_oc_item_ok(it) and set(it) == {"action", "resource", "effect"}
                        and it["effect"] in effects for it in block.get("permissions", [])))
    for key, proj in projects.items():
        if not os.path.isabs(key) or not block_ok(proj, ("allow", "deny", "ask")):
            refuse("project %s has an unexpected form" % key)
    glob = data.get("global", {"permissions": []})
    if not block_ok(glob, ("deny",)):
        refuse("global is not {permissions: [deny items]}")
    guards = data.get("guards", [])
    if not isinstance(guards, list) or not all(
            isinstance(g, dict) and set(g) == {"matcher", "script"}
            and isinstance(g["matcher"], str) and isinstance(g["script"], str)
            for g in guards):
        refuse("guards is not a list of {matcher, script} items")
    data["version"] = OPENCODE_RULES_VERSION
    data["projects"], data["guards"] = projects, guards
    if "global" in data:
        data["global"] = glob
    return data


_AGENTS_HEAD = "## devkit global rules\n\n"


def _agents_md_with(old, lines: list, path: str):
    """Return the new AGENTS.md text, or None when it has all lines already. The devkit block
    sits between the marker comments; a file without them gets the block at the end (the
    user text stays); broken markers stop the run."""
    def block(items):
        return "%s\n%s%s%s\n" % (_STEER_BEGIN, _AGENTS_HEAD,
                                 "".join("- %s\n" % ln for ln in items), _STEER_END)
    if old is None:
        return block(lines)
    begins, ends = old.count(_STEER_BEGIN), old.count(_STEER_END)
    if begins == 0 and ends == 0:
        return old + ("" if old.endswith("\n") or not old else "\n") + \
            ("\n" if old.strip() else "") + block(lines)
    if begins != 1 or ends != 1 or old.index(_STEER_BEGIN) > old.index(_STEER_END):
        raise RulesError("%s: the devkit block markers are broken; nothing was changed. Fix "
                         "them by hand" % path)
    start = old.index(_STEER_BEGIN) + len(_STEER_BEGIN)
    end = old.index(_STEER_END)
    body = old[start:end]
    have = {_norm(ln[2:]) for ln in body.splitlines() if ln.startswith("- ")}
    add = [ln for ln in lines if _norm(ln) not in have]
    if not add:
        return None
    body = body if body.endswith("\n") else body + "\n"
    return old[:start] + body + "".join("- %s\n" % ln for ln in add) + old[end:]


class OpenCodeRenderer:
    """OpenCode: opencode.json(c) permissions and instructions, the global rule lines
    (opencode_global_rules_file), devkit/rules.json (project rules and guards)."""

    name = "opencode"

    def __init__(self):
        self._rules = None     # the one planned Change of devkit/rules.json

    def _rules_update(self, update):
        """Plan a change of devkit/rules.json. update(data) changes data in place and returns
        True when it changed something. Project and global rules share one Change (two
        Changes of one file would fail the stale-read check). Return a new Change or None."""
        path = opencode_rules_file()
        if self._rules is None:
            before = _read_bytes(path)
            data = _oc_rules_data(before, path)
        else:
            before = self._rules.before
            data = json.loads(self._rules.after.decode("utf-8"))
        if not update(data):
            return None
        after = _dump(data)
        if self._rules is not None:
            self._rules.after = after                 # already in a list of changes
            return None
        self._rules = Change(path, before, after,
                             _backup_path(path) if before is not None else None)
        return self._rules

    def project_changes(self, checkout: str, folder: str, records: list, previous=None) -> list:
        # previous (a setup rerun) is ignored: OpenCode files are add-only.
        key = os.path.realpath(checkout)
        for rec in records:
            if _oc_native_only(rec):
                OPENCODE_NATIVE_ONLY.append(("project", rec["kind"], rec["match"]))
        wanted = _opencode_wanted([r for r in records if not _oc_native_only(r)], "project")

        def update(data):
            proj = data["projects"].get(key, {})
            perms = list(proj.get("permissions", []))
            if not _oc_add(perms, wanted):
                return False
            data["projects"][key] = dict(proj, permissions=perms)
            return True
        change = self._rules_update(update)
        return [change] if change else []

    def global_changes(self, records: list) -> list:
        oc = opencode_home()
        changes = []
        wanted = _opencode_wanted(records, "global")
        lines = [r["match"] for r in records if r["kind"] == "line"]
        md, instruction = None, None
        if lines:
            md = opencode_global_rules_file()
            if md != os.path.join(oc, "AGENTS.md"):
                instruction = md               # the config must list the devkit file
        if wanted or instruction:
            # Every global config file counts, in load order; devkit writes the last one.
            paths = _oc_config_paths()
            path = paths[-1] if paths else _oc_config_path()
            prior, prior_instr = [], []
            for p in paths[:-1]:
                parsed = _oc_parse_config(_read(p), p)
                prior += _oc_effective(parsed, p)
                prior_instr += parsed.get("instructions", [])
            old = _read(path)
            new = _oc_config_with(old, wanted, path, instruction, prior, prior_instr)
            if new != old:
                changes.append(Change(path, None if old is None else old.encode("utf-8"),
                                      new.encode("utf-8"),
                                      _backup_path(path) if old is not None else None))
        for rec in records:
            if _oc_native_only(rec):
                OPENCODE_NATIVE_ONLY.append(("global", rec["kind"], rec["match"]))
        # rules.json "global" holds only the denies of the tools that the plugin covers.
        denies = [it for it in wanted
                  if it["effect"] == "deny" and it["action"] in _OC_PLUGIN_ACTIONS]
        if denies:
            # The plugin enforces the global denies too: an agent's own allow loads after
            # the config rules and would win (see "global" above).
            def update(data):
                perms = list(data.get("global", {}).get("permissions", []))
                if not _oc_add(perms, denies):
                    return False
                data["global"] = {"permissions": perms}
                return True
            change = self._rules_update(update)
            if change:
                changes.append(change)
        guards = [r for r in records if r["kind"] == "guard"]
        if guards:
            changes += self._guard_changes(oc, guards)
        if lines:
            old = _read(md)
            new = _agents_md_with(old, lines, md)
            if new is not None:
                changes.append(Change(md, None if old is None else old.encode("utf-8"),
                                      new.encode("utf-8"),
                                      _backup_path(md) if old is not None else None))
        return changes

    def _guard_changes(self, oc: str, guards: list) -> list:
        changes, entries, planned = [], [], set()
        for g in guards:
            if not _valid_matcher(g["match"]):
                OPENCODE_SKIPPED.append(("global", "guard", g["match"]))
                continue
            src = os.path.join(guards_dir(), g["script"])
            dst = os.path.join(oc, "devkit", "guards", g["script"])
            body = _read_bytes(src)
            if body is None:
                raise RulesError("guard script not found: %s" % src)
            have = _read_bytes(dst)
            if have is None:
                if dst not in planned:                 # one script, several matchers
                    planned.add(dst)
                    changes.append(Change(dst, None, body, None, executable=True))
            elif have != body:                         # never overwrite a script
                raise RulesError("%s differs from %s; nothing was changed. Compare them "
                                 "and make them the same by hand" % (dst, src))
            entries.append({"matcher": g["match"], "script": dst})

        def update(data):
            new = [e for e in entries if e not in data["guards"]]
            data["guards"] += [e for i, e in enumerate(new) if e not in new[:i]]
            return bool(new)
        change = self._rules_update(update)
        return changes + ([change] if change else [])

    def import_global(self) -> list:
        """OpenCode has no devkit rules history: nothing to import."""
        return []


RENDERERS = {"claude": ClaudeRenderer, "kiro": KiroRenderer, "opencode": OpenCodeRenderer}


def renderer(harness: str):
    if harness not in RENDERERS:
        raise ValueError("unknown or unsupported harness: %r (supported: %s)"
                         % (harness, ", ".join(sorted(RENDERERS))))
    return RENDERERS[harness]()


def _project(project: str):
    folder = devkitlib.project_dir(project)
    if not folder or not os.path.isfile(os.path.join(folder, "project.md")):
        raise RulesError("devkit is not set up for %s (no project.md); run setup first" % project)
    return devkitlib.repo_root(project), folder


def _plan(r, scope: str, project: str, previous, new_project_file: bool = True) -> list:
    changes = []
    if scope in ("project", "all"):
        checkout, folder = _project(project or os.getcwd())
        found = r.project_changes(checkout, folder, strictest(project_records(folder)),
                                  previous)
        # new_project_file False: update the project file of this harness only if it exists
        # (a run from another harness never creates a file in the repository).
        changes += found if new_project_file else [c for c in found if c.before is not None]
    if scope in ("global", "all"):
        changes += r.global_changes(strictest(global_records()))
    return changes


def plan(harness: str, scope: str, project: str = "", previous=None) -> list:
    """Return the changes that apply would write. Raise RulesError before any write."""
    r = renderer(harness)
    del SKIPPED[:], OPENCODE_SKIPPED[:], OPENCODE_NATIVE_ONLY[:]
    return _plan(r, scope, project, previous)


def apply(harness: str, scope: str = "all", project: str = "", previous=None,
          dry_run: bool = False) -> list:
    """Write the changes that rules.py owns (Kiro files) and return all changes. A Claude
    Code change (by_agent) is only planned: the agent makes it with the Edit or Write tool."""
    changes = plan(harness, scope, project, previous)
    if not dry_run:
        _write_all([c for c in changes if not c.by_agent],
                   [c.path for c in changes if c.by_agent])
    return changes


ALL_INSTALLED = "all-installed"


def kiro_manifest() -> str:
    """The install manifest that tools/install.py writes: Kiro has devkit when it exists."""
    return os.path.join(kiro_home(), "devkit", "install-manifest.json")


def installed_harnesses(current=None) -> list:
    """The harnesses that get the rules: the current one (the caller), Claude Code when
    ~/.claude exists, Kiro CLI and OpenCode when their devkit install manifest exists."""
    out = []
    for name in sorted(RENDERERS):
        if name == current or \
                (name == "claude" and os.path.isdir(os.path.join(home(), ".claude"))) or \
                (name == "kiro" and os.path.isfile(kiro_manifest())) or \
                (name == "opencode" and os.path.isfile(opencode_manifest())):
            out.append(name)
    return out


def apply_installed(scope: str = "all", project: str = "", previous=None, dry_run: bool = False,
                    current=None):
    """Bring the rules to every installed harness, so one rule change reaches all of them.
    Plan all first (a bad file stops the run before any write), then write the Kiro files;
    the Claude Code changes are only planned (the agent makes them with the Edit tool). Only
    the current harness may create its project file. Return (harnesses, changes)."""
    harnesses = installed_harnesses(current)
    del SKIPPED[:], OPENCODE_SKIPPED[:], OPENCODE_NATIVE_ONLY[:]
    changes = []
    for name in harnesses:
        changes += _plan(renderer(name), scope, project, previous,
                         new_project_file=(name == current or name != "claude"))
    if not dry_run:
        _write_all([c for c in changes if not c.by_agent],
                   [c.path for c in changes if c.by_agent])
    return harnesses, changes


def migrate(harness: str, dry_run: bool = False) -> list:
    """Import the rules that learn wrote into the harness files into global.md. The harness
    files do not change. Return the added records. Safe to repeat: a record that global.md
    has (or a stricter one) is skipped, so learn runs it on every Claude run, also when a Kiro
    run made global.md first."""
    recs = renderer(harness).import_global()
    path = global_md()
    old = _read(path)
    existing = global_records(old) if old is not None else []
    copies = []
    for rec in recs:
        if rec["kind"] == "guard":
            if _covered(rec, existing):                # imported before: script is there
                continue
            src, dst = rec.pop("cause"), os.path.join(guards_dir(), rec["script"])
            rec["cause"] = None
            have = _read_bytes(dst)
            body = _read_bytes(src)
            if have is None:
                copies.append(Change(dst, None, body, None, executable=True))
            elif have != body:
                raise RulesError("%s differs from %s; nothing was changed" % (dst, src))
    if dry_run:
        return recs
    _write_all(copies)
    text, added = _global_text_with(recs, old)
    if added:
        _write_all([Change(path, None if old is None else old.encode("utf-8"),
                           text.encode("utf-8"), None)])
    return added


# ---- CLI -----------------------------------------------------------------------

def _parser():
    p = argparse.ArgumentParser(prog="rules.py", description="devkit canonical rules")
    sub = p.add_subparsers(dest="cmd")
    a = sub.add_parser("apply")
    a.add_argument("--harness", required=True)
    a.add_argument("--scope", choices=("project", "global", "all"), default="all")
    a.add_argument("--project", default="")
    a.add_argument("--previous-setup-rules", dest="previous", default=None)
    a.add_argument("--dry-run", action="store_true")
    a.add_argument("--current", choices=sorted(RENDERERS), default=None)
    d = sub.add_parser("add")
    d.add_argument("--scope", choices=("project", "global"), required=True)
    d.add_argument("--project", default="")
    d.add_argument("--kind", choices=KINDS, required=True)
    d.add_argument("--match", required=True)
    d.add_argument("--script", default=None)
    d.add_argument("--date", default=None)
    d.add_argument("--cause", default=None)
    m = sub.add_parser("migrate")
    m.add_argument("--harness", required=True)
    m.add_argument("--dry-run", action="store_true")
    ls = sub.add_parser("list")
    ls.add_argument("--project", default="")
    h = sub.add_parser("harnesses")
    h.add_argument("--current", choices=sorted(RENDERERS), default=None)
    return p


def agent_step(c: Change) -> dict:
    """How the agent makes a Claude Code change: {"path", "action": "edit" (Read the file,
    then one Edit call with old_string/new_string) | "create" (Write tool, content) |
    "write" (Read the file, then Write it: the file has no text to anchor an Edit),
    "old_string", "new_string", "content", "executable", "notes"}."""
    after = c.after.decode("utf-8")
    step = {"path": c.path, "executable": c.executable, "notes": list(c.notes),
            "old_string": None, "new_string": None, "content": None}
    if c.before is None:
        return dict(step, action="create", content=after)
    old, new = edit_pair(c.before.decode("utf-8"), after)
    if not old:
        return dict(step, action="write", content=after)
    return dict(step, action="edit", old_string=old, new_string=new)


def _block(name: str, text: str) -> None:
    print("--- %s ---" % name)
    print(text, end="" if text.endswith("\n") else "\n")


def _print_agent_steps(changes: list) -> None:
    steps = [agent_step(c) for c in changes]
    if not steps:
        return
    print("claude plan: %d change(s). rules.py did not write them: make each one with the Edit "
          "tool (Write tool for a new file), then run this command again; it must print no "
          "claude plan." % len(steps))
    for n, st in enumerate(steps, 1):
        print("== claude %s %d/%d: %s ==" % (st["action"], n, len(steps), st["path"]))
        for note in st["notes"]:
            print(note)
        if st["action"] == "edit":
            print("Read the file, then make one Edit call:")
            _block("old_string", st["old_string"])
            _block("new_string", st["new_string"])
        else:
            print("Read the file, then write it with the Write tool:" if st["action"] == "write"
                  else "Create the file with the Write tool:")
            _block("content", st["content"])
        print("--- end ---")
        if st["executable"]:
            print("Then make it executable: chmod +x %s" % shlex.quote(st["path"]))


def _print_changes(changes: list, dry_run: bool) -> None:
    for c in changes:
        if dry_run:
            print("== %s (would %s%s) ==" % (c.path, "change" if c.before else "create",
                                             "; the agent makes it" if c.by_agent else ""))
            print(c.after.decode("utf-8", "replace"), end="")
        elif not c.by_agent:
            print("%s: %s%s" % (c.path, "changed" if c.before else "created",
                                " (backup %s)" % c.backup if c.backup else ""))
    if not dry_run:
        _print_agent_steps([c for c in changes if c.by_agent])


def _print_skipped() -> None:
    for scope, kind, rule in SKIPPED:
        print("kiro rules: no Kiro form for %s rule %s (%s); it stays Claude-only"
              % (kind, rule, scope))
    for scope, kind, rule in OPENCODE_SKIPPED:
        print("opencode rules: no OpenCode form for %s rule %s (%s); it stays Claude-only"
              % (kind, rule, scope))
    for scope, kind, rule in OPENCODE_NATIVE_ONLY:
        if scope == "global":
            print("opencode rules: %s rule %s (global) is outside the devkit plugin scope; only "
                  "OpenCode's native permissions enforce it" % (kind, rule))
        else:
            print("opencode rules: %s rule %s (project) is outside the devkit plugin scope and "
                  "OpenCode has no per-project config; it stays Claude-only" % (kind, rule))


def cli(argv: list) -> int:
    try:
        args = _parser().parse_args(argv)
    except SystemExit as e:                       # argparse printed the message
        return 2 if e.code else 0
    try:
        if not args.cmd:
            raise ValueError("a command is required: apply, add, migrate or list")
        if args.cmd in ("apply", "migrate") and not \
                (args.cmd == "apply" and args.harness == ALL_INSTALLED):
            renderer(args.harness)
    except ValueError as e:
        sys.stderr.write("rules.py: %s\n" % e)
        return 2
    try:
        if args.cmd == "apply":
            label = args.harness
            if args.harness == ALL_INSTALLED:
                harnesses, changes = apply_installed(args.scope, args.project, args.previous,
                                                     args.dry_run, args.current)
                label = "%s (%s)" % (ALL_INSTALLED, ", ".join(harnesses) or "none")
                print("harnesses: %s" % (", ".join(harnesses) or "none"))
            else:
                changes = apply(args.harness, args.scope, args.project, args.previous,
                                args.dry_run)
            _print_changes(changes, args.dry_run)
            if not changes:
                print("%s rules: no change" % label)
            _print_skipped()
        elif args.cmd == "add":
            rec = {"kind": args.kind, "match": args.match, "date": args.date,
                   "cause": args.cause, "script": args.script}
            if args.scope == "global":
                done = add_global(rec)
                where = global_md()
            else:
                _, folder = _project(args.project or os.getcwd())
                done = add_project(folder, rec)
                where = os.path.join(folder, "project.md")
            print("%s: %s" % (where, "added" if done else "already there (or stricter)"))
        elif args.cmd == "migrate":
            added = migrate(args.harness, args.dry_run)
            for rec in added:
                print("%s: %s" % (rec["kind"], rec["match"]))
            print("%d rule(s) %s %s" % (len(added), "found for" if args.dry_run else "added to",
                                        global_md()))
        elif args.cmd == "harnesses":
            print("harnesses: %s" % (", ".join(installed_harnesses(args.current)) or "none"))
        else:
            recs = global_records()
            if args.project:
                recs = project_records(_project(args.project)[1]) + recs
            for rec in strictest(recs):
                print(json.dumps(rec, ensure_ascii=False))
    except RulesError as e:
        sys.stderr.write("rules.py: %s\n" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(cli(sys.argv[1:]))

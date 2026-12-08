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

Renderers write the native config of one harness. They add or make stricter only: they never
delete or weaken a rule, and they keep every rule and key that they do not own. The one
exception is `--previous-setup-rules` (a setup rerun after the user changed the preset): it
removes the old setup rules that the new setup rules line no longer has, as setup did before.
Writes are atomic (temp file + rename); a changed file that existed gets a backup first. A
target file with malformed JSON stops the run before any write.

Claude renderer (the same output that setup and learn wrote before this module):
- project: `<checkout>/.claude/settings.local.json` `permissions.deny` / `permissions.ask`;
  backup in `<store>/backups/` (devkit writes nothing else into the repository).
- global: `~/.claude/settings.json` `permissions.*` and `hooks.PreToolUse` guard entries
  (script copied to `~/.claude/hooks/`); rule lines in `~/.claude/CLAUDE.md`, in the style
  of the file (numbered or bullet list). Backup: `<file>.bak-YYYYMMDD`.

Kiro renderer (Task 8; files below KIRO_HOME, default ~/.kiro; see the section "Kiro
renderer" below): project rules in `workspace-roots/<sha256(project path)[:16]>/permissions.yaml`,
global rules in `settings/permissions.yaml`, guards as PreToolUse hooks in
`hooks/devkit-guards.json` (script in `devkit/guards/`), rule lines in
`steering/devkit-rules.md` with `inclusion: always`. Allow rules stay Claude-only. A rule
that Kiro cannot express is reported, not dropped silently.

CLI (skills run python3 "<devkit root>/hooks/rules.py" <command>):
    apply --harness claude|kiro [--scope project|global|all] [--project DIR]
          [--previous-setup-rules TEXT] [--dry-run]
    add --scope global|project [--project DIR] --kind deny|ask|allow|guard|line --match TEXT
        [--script NAME] [--date YYYY-MM-DD] [--cause TEXT]
    migrate --harness claude|kiro [--dry-run]   import learn's old rules into global.md
    list [--project DIR]                   print the canonical records as JSON lines
Exit 0: done. Exit 1: a rule file or target file is not valid. Exit 2: bad arguments.
Exit 3: the Claude project file has the self-protect deny rule Edit(/.claude/settings.local.json)
and a change is needed: nothing was changed; the message names the rules that the user must
add or remove by hand (--dry-run prints the full new file). The first setup run (no
self-protect rule yet) writes the file.

Writes hold an advisory lock (<devkit home>/rules/.write.lock) from the check to the last write.

Python 3.9, standard library only.
"""
import argparse
import datetime
import hashlib
import json
import os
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
SELF_PROTECT = "Edit(/.claude/settings.local.json)"

RULE_ITEM = re.compile(r"`([^`]+)`\s*\((deny|ask|allow)\)")
PROJECT_LINE = re.compile(r"^\s*[-*]\s+(setup rules|learn rules)\s*:\s*(.*?)\s*$", re.I)
DATE_CAUSE = re.compile(r"\((\d{4}-\d{2}-\d{2}):\s*(.*?)\.?\)\s*$")
PERM_LINE = re.compile(r"^-\s+(deny|ask|allow):\s+`([^`]+)`\s*(.*)$")
GUARD_LINE = re.compile(r"^-\s+guard:\s+`([^`]+)`\s+`([^`]+)`\s*(.*)$")
SCRIPT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
MATCHER = re.compile(r"^[A-Za-z0-9_|*.()-]+$")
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


class ProtectedError(RulesError):
    """A target file carries the self-protect deny rule: only the user changes it."""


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


def project_records(folder: str) -> list:
    """The project rules of the store folder: setup rules, then learn rules."""
    text = _read(os.path.join(folder, "project.md"))
    out = []
    for line in (text or "").splitlines():
        m = PROJECT_LINE.match(line)
        if m:
            cause = m.group(1).lower().split()[0]
            out += [_record("project", k, r, cause=cause) for k, r in parse_rule_items(m.group(2))]
    return out


def global_records() -> list:
    """The records of ~/.devkit/rules/global.md, in file order."""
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


def _validate(rec: dict) -> dict:
    kind, match = rec.get("kind"), (rec.get("match") or "").strip()
    if kind not in KINDS:
        raise RulesError("unknown kind: %r" % (kind,))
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
        if not MATCHER.match(match):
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
    existing = global_records() if text is not None else []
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
    text, added = _global_text_with([rec], _read(path))
    if added:
        _write_all([Change(path, _read_bytes(path), text.encode("utf-8"), backup=None)])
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
    if _covered(rec, project_records(folder)):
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

    def __init__(self, path, before, after, backup, executable=False, protected=None):
        self.path, self.before, self.after = path, before, after
        self.backup, self.executable = backup, executable
        # protected: the text that tells the user what to change by hand. apply() refuses a
        # protected change (the old Write-tool flow was blocked by the same rule).
        self.protected = protected

    def __eq__(self, other):
        return isinstance(other, Change) and vars(self) == vars(other)

    def __repr__(self):
        return "Change(%r)" % self.path


def _backup_path(path: str, folder: str = "") -> str:
    """The base backup name. _write_all reserves a free name from it (never overwrites)."""
    folder = folder or os.path.dirname(path)
    return os.path.join(folder, os.path.basename(path) + ".bak-"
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


def _write_all(changes: list) -> None:
    """Write the changes. Under the lock, first check that no target changed since it was
    read (another process): then stop before any write."""
    if not changes:
        return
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
        if not isinstance(entry, dict) or entry.get("matcher") != matcher:
            continue
        for h in entry.get("hooks") or []:
            if isinstance(h, dict) and h.get("type", "command") == "command" \
                    and not h.get("async") and _command_path(h.get("command", "")) == dst:
                return True
    return False


def _protected_text(path: str, old: dict, new: dict) -> str:
    """The message for a file that the self-protect rule protects: the exact rules to add
    and to remove by hand."""
    out = ["%s has the self-protect deny rule %s, so devkit does not change it; nothing was "
           "changed. Ask the user to make these changes by hand:" % (path, SELF_PROTECT)]
    for kind in PERMISSION_KINDS:
        before, after = old.get(kind, []), new.get(kind, [])
        for rule in after:
            if rule not in before:
                out.append("  add to permissions.%s: %s" % (kind, json.dumps(rule)))
        for rule in before:
            if rule not in after:
                out.append("  remove from permissions.%s: %s" % (kind, json.dumps(rule)))
    out.append("Run the same command with --dry-run to see the full new file.")
    return "\n".join(out)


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
        backup = _backup_path(path, os.path.join(folder, "backups")) if text is not None else None
        protected = None
        if SELF_PROTECT in old.get("deny", []):
            protected = _protected_text(path, old, _permissions(data, path))
        return [Change(path, None if text is None else text.encode("utf-8"), after, backup,
                       protected=protected)]

    def global_changes(self, records: list) -> list:
        claude = os.path.join(home(), ".claude")
        changes = []
        # settings.json: permissions and guard hooks
        path = os.path.join(claude, "settings.json")
        text, data = _load_json(path)
        changed = _add_permissions(data, records, path)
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
                    changes.append(Change(dst, None, body, None, executable=True))
                elif have != body:                     # never overwrite a script
                    raise RulesError("%s differs from %s; nothing was changed. Compare them "
                                     "and make them the same by hand" % (dst, src))
                if not _has_guard(pre, g["match"], dst):
                    pre.append({"matcher": g["match"],
                                "hooks": [{"type": "command", "command": shlex.quote(dst)}]})
                    changed = True
            if pre:
                hooks["PreToolUse"] = pre
                data["hooks"] = hooks
        if changed:
            after = _dump(data)
            if text is None or after != text.encode("utf-8"):
                changes.append(Change(path, None if text is None else text.encode("utf-8"), after,
                                      _backup_path(path) if text is not None else None))
        # CLAUDE.md: rule lines
        lines = [r["match"] for r in records if r["kind"] == "line"]
        if lines:
            md = os.path.join(claude, "CLAUDE.md")
            old = _read(md)
            new = _claude_md_with(old, lines)
            if new is not None:
                changes.append(Change(md, None if old is None else old.encode("utf-8"),
                                      new.encode("utf-8"),
                                      _backup_path(md) if old is not None else None))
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
                if name.startswith("devkit-guard-") and SCRIPT_NAME.match(name) \
                        and isinstance(entry.get("matcher"), str) and os.path.isfile(path):
                    recs.append(_record("global", "guard", entry["matcher"], script=name,
                                        cause=path))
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
# Claude tool name -> Kiro tool ID (hook matcher). Other names pass through.
KIRO_TOOL_IDS = {"Bash": "execute_bash", "Read": "read_file", "Write": "fs_write",
                 "Edit": "str_replace", "MultiEdit": "str_replace", "Agent": "invoke_sub_agent",
                 "Task": "invoke_sub_agent"}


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


def kiro_matcher(matcher: str) -> str:
    """Claude PreToolUse matcher (Bash|Write) -> Kiro tool ID regex (execute_bash|fs_write)."""
    out = []
    for name in matcher.split("|"):
        name = KIRO_TOOL_IDS.get(name, name)
        if name not in out:
            out.append(name)
    return "|".join(out)


# -- permissions.yaml -------------------------------------------------------------

_KEY_LINE = re.compile(r"^(\s*)(-\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$")
_DASH_LINE = re.compile(r"^(\s*)-\s*(.*)$")
_RULES_HEAD = re.compile(r"^(?:rules|\"rules\"|'rules')\s*:")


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
    if value[:1] in "\"'[{" or not value:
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
            if token[:1] in "[{":
                raise RulesError("%s: nested list in %s; nothing was changed" % (path, value))
            items.append(token)
            i = j
    return items


def _yaml_rules(text: str, path: str) -> dict:
    """Parse the `rules:` list of a Kiro permissions.yaml. Return {"items": [...], "lines",
    "head" (index of the rules: line or None), "end" (index after the last rule line),
    "flow_empty", "indent" (the dash prefix of the items)}. Raise RulesError if the file
    is not in the documented shape."""
    lines = text.split("\n")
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

    def _yaml_change(self, path: str, wanted: list, backup_folder: str = ""):
        old = _read(path)
        base = old if old is not None else ""
        new = _yaml_with(base, wanted, path)
        if new == base:
            return None
        return Change(path, None if old is None else old.encode("utf-8"), new.encode("utf-8"),
                      _backup_path(path, backup_folder) if old is not None else None)

    def project_changes(self, checkout: str, folder: str, records: list, previous=None) -> list:
        # previous (a setup rerun) is ignored: Kiro files are add-only.
        path = os.path.join(kiro_home(), "workspace-roots", kiro_workspace_hash(checkout),
                            "permissions.yaml")
        change = self._yaml_change(path, _kiro_wanted(records, "project"),
                                   os.path.join(folder, "backups"))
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
        for g in guards:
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
            name = "devkit-guard-" + g["script"]
            command = shlex.quote(dst)                 # KIRO_HOME may have spaces
            matcher = kiro_matcher(g["match"])
            same = [h for h in hooks if h.get("name") == name]
            if same and same[0].get("action", {}).get("command") not in (command, dst):
                raise RulesError("%s has a hook %s with another command; nothing was "
                                 "changed" % (path, name))
            # A guard is one (script, matcher) pair: one script can guard several matchers.
            if any(h.get("matcher") == matcher and
                   isinstance(h.get("action"), dict) and
                   h["action"].get("command") in (command, dst) for h in hooks):
                continue
            if same:                                   # the first matcher keeps the plain name
                name += "-" + hashlib.sha256(matcher.encode("utf-8")).hexdigest()[:8]
            entry = {"name": name, "trigger": "PreToolUse", "matcher": matcher,
                     "action": {"type": "command", "command": command}, "timeout": 10}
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


RENDERERS = {"claude": ClaudeRenderer, "kiro": KiroRenderer}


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


def plan(harness: str, scope: str, project: str = "", previous=None) -> list:
    """Return the changes that apply would write. Raise RulesError before any write."""
    r = renderer(harness)
    del SKIPPED[:]
    changes = []
    if scope in ("project", "all"):
        checkout, folder = _project(project or os.getcwd())
        changes += r.project_changes(checkout, folder, strictest(project_records(folder)),
                                     previous)
    if scope in ("global", "all"):
        changes += r.global_changes(strictest(global_records()))
    return changes


def apply(harness: str, scope: str = "all", project: str = "", previous=None,
          dry_run: bool = False) -> list:
    changes = plan(harness, scope, project, previous)
    if not dry_run:
        refused = [c.protected for c in changes if c.protected]
        if refused:
            raise ProtectedError("\n".join(refused))
        _write_all(changes)
    return changes


def migrate(harness: str, dry_run: bool = False) -> list:
    """Import the rules that learn wrote into the harness files into global.md. The harness
    files do not change. Return the added records."""
    recs = renderer(harness).import_global()
    path = global_md()
    old = _read(path)
    copies = []
    for rec in recs:
        if rec["kind"] == "guard":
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
    return p


def cli(argv: list) -> int:
    try:
        args = _parser().parse_args(argv)
    except SystemExit as e:                       # argparse printed the message
        return 2 if e.code else 0
    try:
        if not args.cmd:
            raise ValueError("a command is required: apply, add, migrate or list")
        if args.cmd in ("apply", "migrate"):
            renderer(args.harness)
    except ValueError as e:
        sys.stderr.write("rules.py: %s\n" % e)
        return 2
    try:
        if args.cmd == "apply":
            changes = apply(args.harness, args.scope, args.project, args.previous, args.dry_run)
            for c in changes:
                if args.dry_run:
                    print("== %s (would %s) ==" % (c.path, "change" if c.before else "create"))
                    print(c.after.decode("utf-8", "replace"), end="")
                else:
                    print("%s: %s%s" % (c.path, "changed" if c.before else "created",
                                        " (backup %s)" % c.backup if c.backup else ""))
            if not changes:
                print("%s rules: no change" % args.harness)
            for scope, kind, rule in SKIPPED:
                print("%s rules: no Kiro form for %s rule %s (%s); it stays Claude-only"
                      % (args.harness, kind, rule, scope))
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
        else:
            recs = global_records()
            if args.project:
                recs = project_records(_project(args.project)[1]) + recs
            for rec in strictest(recs):
                print(json.dumps(rec, ensure_ascii=False))
    except ProtectedError as e:
        sys.stderr.write("rules.py: %s\n" % e)
        return 3
    except RulesError as e:
        sys.stderr.write("rules.py: %s\n" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(cli(sys.argv[1:]))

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

CLI (skills run python3 "<devkit root>/hooks/rules.py" <command>):
    apply --harness claude [--scope project|global|all] [--project DIR]
          [--previous-setup-rules TEXT] [--dry-run]
    add --scope global|project [--project DIR] --kind deny|ask|allow|guard|line --match TEXT
        [--script NAME] [--date YYYY-MM-DD] [--cause TEXT]
    migrate --harness claude [--dry-run]   import learn's old Claude rules into global.md
    list [--project DIR]                   print the canonical records as JSON lines
Exit 0: done. Exit 1: a rule file or target file is not valid. Exit 2: bad arguments.

Python 3.9, standard library only.
"""
import argparse
import datetime
import json
import os
import re
import shlex
import sys
import tempfile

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

    def __init__(self, path, before, after, backup, executable=False):
        self.path, self.before, self.after = path, before, after
        self.backup, self.executable = backup, executable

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


def _write_all(changes: list) -> None:
    """Write the changes. First check that no target changed since it was read (another
    process): then stop before any write."""
    for c in changes:
        if _read_bytes(c.path) != c.before:
            raise RulesError("%s changed while devkit read it; nothing was changed, run again"
                             % c.path)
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
        if not _add_permissions(data, records, path, retire):
            return []
        after = _dump(data)
        if text is not None and after == text.encode("utf-8"):
            return []
        backup = _backup_path(path, os.path.join(folder, "backups")) if text is not None else None
        return [Change(path, None if text is None else text.encode("utf-8"), after, backup)]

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


RENDERERS = {"claude": ClaudeRenderer}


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
    except RulesError as e:
        sys.stderr.write("rules.py: %s\n" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(cli(sys.argv[1:]))

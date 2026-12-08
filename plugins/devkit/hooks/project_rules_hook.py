#!/usr/bin/env python3
"""devkit Kiro PreToolUse hook: apply the devkit project rules in every folder of the project.

Why: Kiro CLI reads project rules from `workspace-roots/<sha256(launch cwd)[:16]>/
permissions.yaml`, keyed by the folder where Kiro STARTED (kiro-cli 3.9.0, live run
2026-12-08). rules.py writes that file for the project root only, so a Kiro session started in
`<project>/sub` or in a worktree had no project rules. This hook closes that gap; the native
workspace-roots file stays as a second layer.

What it does, for each PreToolUse event (all tools; adapters/kiro/hooks.json):
1. Find the devkit project of the event cwd (devkitlib.project_dir: the git top level, and a
   worktree maps to the store folder of its main checkout). No devkit project: exit 0.
2. Read the canonical project rules from `<store>/project.md` (the `setup rules` and
   `learn rules` lines, rules.project_records), the same source as rules.py. An unreadable
   file or a malformed rules line: exit 2 with the reason (fail toward blocking).
3. Turn the Kiro event into devkit (Claude Code) terms with the Kiro guard runner code of
   rules.py (KIRO_TOOLS names, KIRO_INPUT_KEYS, claude_input: a relative path becomes absolute
   against the event cwd).
4. Test each deny and ask rule in Claude Code permission syntax
   (https://code.claude.com/docs/en/permissions): Bash rules against every subcommand
   (`&&`, `||`, `;`, `|`, `|&`, `&`, newlines, subshells, `$(...)` and backticks, `sh -c`,
   `sh -c --`, `env -S` and `eval` bodies). A rule is tested against every suffix of the words
   that starts after leading assignments, wrappers (timeout, time, nice, ionice, nohup, stdbuf,
   command, builtin, noglob, xargs, env, sudo, doas, exec), their options and the values of
   their options (sudo -u root, timeout -s KILL 5, env -u X, xargs -I {}, stdbuf -o L,
   nice -n 5), with a program path such as /bin/rm also as its base name. Extra suffixes only
   add matches: this fails toward blocking. A command whose name is built at run time (`$X`,
   `"$X"`, `$'\145cho'`, `$(...)` or a backtick in the command word) matches every Bash rule
   with a pattern: devkit cannot see the program. As in bash, a backslash-newline pair is
   removed before the split (not in single quotes), and text in single quotes is literal (no
   substitution scan). Nesting (sh -c, eval, env -S, substitutions) deeper than MAX_NESTING
   levels matches every Bash rule with a pattern too. Read/Edit/Write path rules against the file path: `/x` is
   relative to the git top level of the event cwd and to the main checkout, `//x` is absolute,
   `~/x` is below HOME, any other pattern matches at any depth below those roots. A path-scoped
   Read deny also blocks writes (as the Kiro renderer does). A path-scoped Read rule tests
   every path input of a read-class tool (read_file, list_directory, file_search,
   grep_search, code: folders, files, operations[].path, include globs and the Glob pattern;
   a folder also stands for the files below it, a glob blocks when it can select a file of
   the rule); a read-class call without any path input matches (devkit cannot see the reads).
   The `code` tool is a read for its read-only operations (rules.KIRO_CODE_READ_OPS;
   pattern_rewrite only previews in kiro-cli 3.9.0) and a write for every other operation
   (rename_symbol, format_code, an unknown or a missing one): a rename or format can change
   files beyond its file_path, so every Edit/Write path rule and every path Read deny matches
   it (fail toward blocking). WebFetch(domain:x), bare tool
   names and mcp__ names are supported; other forms are skipped, as the Kiro renderer reports
   them.
5. A deny match: exit 2. An ask match: Kiro hooks cannot ask, so exit 2 with a message that
   tells the user to start Kiro in the project root (the main checkout, also for a worktree;
   Kiro asks there) or to run it by hand; except when the native workspace-roots file of the
   event cwd already has the ask rule (Kiro asks itself there).
6. An unexpected error in the check: exit 2 with the error (fail toward blocking; Kiro treats
   any other non-zero exit as non-blocking).

CLI: python3 project_rules_hook.py --harness kiro   (the event JSON on stdin)
Exit 0: allowed. Exit 2: blocked, the reason on stderr.

Python 3.9, standard library only.
"""
import fnmatch
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import devkitlib  # noqa: E402
import harness_io  # noqa: E402
import rules  # noqa: E402
import shell_analyze  # noqa: E402

PREFIX = "devkit project rules: "
_RUNNER = None


def runner():
    """The functions of the Kiro guard runner that rules.py writes (claude_input,
    candidates): one copy of the Kiro tool map and input mapping."""
    global _RUNNER
    if _RUNNER is None:
        ns = {"__name__": "devkit_kiro_guard_runner"}
        exec(compile(rules.kiro_guard_runner_text(), rules.KIRO_GUARD_RUNNER, "exec"), ns)
        _RUNNER = ns
    return _RUNNER


# ---- project rules ------------------------------------------------------------------

_SEPARATORS = re.compile(r"^[\s,;.]*$")


def read_rules(folder: str):
    """The strictest deny and ask records of project.md. Raise ValueError (the reason) when
    the file cannot be read or a rules line is malformed."""
    path = os.path.join(folder, "project.md")
    try:
        with open(path, "rb") as f:
            text = f.read().decode("utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise ValueError("cannot read %s (%s)" % (path, e))
    for n, line in enumerate(text.splitlines(), 1):
        m = rules.PROJECT_LINE.match(line)
        if not m:
            continue
        rest = rules.RULE_ITEM.sub("", m.group(2))
        if not _SEPARATORS.match(rest) and rest.strip().lower() not in ("none", "-"):
            raise ValueError("%s line %d is malformed (%r is not a `<rule>` (deny|ask|allow) "
                             "item)" % (path, n, rest.strip()))
    records = rules.project_records(folder, text)
    for rec in records:
        try:
            rules._validate(rec)
        except rules.RulesError as e:
            raise ValueError("%s has a malformed rule %r: %s" % (path, rec["match"], e))
    return [r for r in rules.strictest(records) if r["kind"] in ("deny", "ask")]


# ---- Bash -----------------------------------------------------------------------------
# The shell is read by the shared analyzer (shell_analyze.py; also used by the Cloudflare
# guard): one parser for every devkit hook.

MAX_NESTING = shell_analyze.MAX_NESTING
join_continuations = shell_analyze.join_continuations


def command_texts(analysis) -> list:
    """Each command form as text, with a program path such as /bin/rm also as its base name."""
    out = []
    for c in analysis.commands:
        argv = c.argv
        out.append(" ".join(argv))
        if "/" in argv[0]:
            out.append(" ".join([os.path.basename(argv[0])] + argv[1:]))
    return out


def opaque_reason(command: str) -> str:
    """Why devkit cannot see every program of the command, or ""."""
    return shell_analyze.opaque(shell_analyze.analyze(command))


def _bash_regex(rule: str):
    if rule.endswith(":*"):
        rule = rule[:-2] + " *"
    if rule.endswith(" *") and rule.count("*") == 1:
        return re.compile(re.escape(rule[:-2]) + r"(?: .*)?", re.S)
    return re.compile(".*".join(re.escape(p) for p in rule.split("*")), re.S)


def bash_matches(rule: str, command: str) -> bool:
    """True if the Bash rule specifier matches the command or any of its subcommands."""
    rx = _bash_regex(rule.strip())
    analysis = shell_analyze.analyze(command)
    if shell_analyze.opaque(analysis):
        return True                          # devkit cannot see the program: fail closed
    texts = [" ".join(join_continuations(command).split())] + command_texts(analysis)
    return any(rx.fullmatch(t) for t in texts if t)


# ---- paths ----------------------------------------------------------------------------

def _glob_regex(glob: str):
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif glob.startswith("**", i):
            out, i = out + ".*", i + 2
        elif glob[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif glob[i] == "?":
            out, i = out + "[^/]", i + 1
        elif glob[i] == "[" and "]" in glob[i + 2:]:
            end = glob.index("]", i + 2)
            body = glob[i + 1:end]
            body = "^" + body[1:] if body.startswith("!") else body
            out, i = out + "[" + body.replace("\\", "\\\\") + "]", end + 1
        else:
            out, i = out + re.escape(glob[i]), i + 1
    return re.compile(out + r"(?:/.*)?", re.S)       # a folder pattern covers its files


def path_matches(pattern: str, path: str, roots: list) -> bool:
    glob = rules._kiro_path(pattern.strip())
    if glob.startswith("/"):
        globs = [glob]
    elif glob.startswith("~"):
        globs = [os.path.expanduser(glob)]
    else:
        globs = [os.path.join(r, glob) for r in roots]
    paths = {os.path.normpath(path), os.path.realpath(path)}
    return any(_glob_regex(g).fullmatch(p) for g in globs for p in paths)


# Path inputs of the read-class tools (read_file, list_directory, file_search, grep_search,
# code; KIRO_TOOLS in rules.py). Kiro does not publish their input schemas
# (https://kiro.dev/docs/tools/), so devkit reads every common key: folders and files, and
# glob patterns relative to them (grep include patterns; the pattern of a Glob tool).
_PATH_KEYS = ("file_path", "path", "paths", "filePath", "file", "files", "filename", "dir",
              "dir_path", "dirPath", "directory", "folder", "cwd", "root", "target_directory",
              "targetDirectory", "targetFile", "uri")
_GLOB_KEYS = ("include", "includes", "include_pattern", "includePattern", "glob", "globPattern",
              "file_pattern", "filePattern")
_GLOB_TOOL_KEYS = ("pattern", "patterns", "query")    # a path glob for Glob (file_search) only
_WILD = re.compile(r"[*?\[{]")
_PROBE = "\x01devkit-probe"


def _strings(value) -> list:
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, list):
        return [v for v in value if isinstance(v, str) and v]
    return []


def read_targets(names: list, tool_input: dict, cwd: str):
    """[(absolute path or glob, is_glob)] that a read-class call reads, or None when it has
    no path input (it reads below a folder that devkit cannot see)."""
    bases, globs = [], []
    items = [tool_input] + [op for op in (tool_input.get("operations") or [])
                            if isinstance(op, dict)] if isinstance(
        tool_input.get("operations"), list) else [tool_input]
    for item in items:
        for key in _PATH_KEYS:
            bases += _strings(item.get(key))
        for key in _GLOB_KEYS + (_GLOB_TOOL_KEYS if "Glob" in names else ()):
            globs += _strings(item.get(key))
    if not bases and not globs:
        return None
    base = cwd if os.path.isabs(cwd or "") else os.getcwd()

    def absolute(p, root):
        p = os.path.expanduser(p[7:] if p.startswith("file://") else p)
        return os.path.normpath(os.path.join(root, p))

    bases = [absolute(b, base) for b in bases]
    out = []
    for b in bases:
        wild = bool(_WILD.search(b))
        # a folder: the files below it (the probe name matches only a pattern that covers
        # every name below the folder, such as /secret/**)
        out += [(b, wild), (os.path.join(b, _PROBE), wild)]
    for g in globs:
        out += [(absolute(g, b), True) for b in (bases or [base])]
    return out


def _segment_overlap(a: str, b: str) -> bool:
    wa, wb = bool(_WILD.search(a)), bool(_WILD.search(b))
    if not wa and not wb:
        return a == b
    if wa and wb:
        return True                          # two patterns: assume they meet
    return fnmatch.fnmatchcase(b, a) if wa else fnmatch.fnmatchcase(a, b)


def _overlap(deny: tuple, glob: tuple, memo: dict) -> bool:
    """True if a path can match the glob and lie at or below a match of the deny glob."""
    key = (len(deny), len(glob))
    if key in memo:
        return memo[key]
    memo[key] = False
    if not deny:
        result = True                        # the denied folder covers everything below it
    elif deny[0] == "**":
        result = _overlap(deny[1:], glob, memo) or (bool(glob) and _overlap(deny, glob[1:], memo))
    elif not glob:
        result = False
    elif glob[0] == "**":
        result = _overlap(deny, glob[1:], memo) or _overlap(deny[1:], glob, memo)
    else:
        result = _segment_overlap(deny[0], glob[0]) and _overlap(deny[1:], glob[1:], memo)
    memo[key] = result
    return result


def glob_overlaps(pattern: str, glob: str, roots: list) -> bool:
    """True if a file that the path glob selects can match the path rule pattern."""
    rule = rules._kiro_path(pattern.strip())
    if rule.startswith("/"):
        denies = [rule]
    elif rule.startswith("~"):
        denies = [os.path.expanduser(rule)]
    else:
        denies = [os.path.join(r, rule) for r in roots]
    globs = {os.path.normpath(glob), os.path.realpath(glob)}
    return any(_overlap(tuple(d.strip("/").split("/")), tuple(g.strip("/").split("/")), {})
               for d in denies for g in globs)


# ---- one rule -------------------------------------------------------------------------

_READ_NAMES = {"Read", "Glob", "Grep"}
_WRITE_NAMES = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


def _host(url: str) -> str:
    m = re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://(?:[^@/]*@)?([^/:?#]+)", url or "")
    return m.group(1).lower() if m else ""


def code_wide_write(names: list) -> bool:
    """True for a Kiro `code` call that can write (rename_symbol, format_code, an unknown
    operation; the runner keeps the write names for it): a rename or format changes files
    beyond its file_path (https://kiro.dev/docs/tools/code-intelligence/, Permissions)."""
    return "code" in names and bool(_WRITE_NAMES & set(names))


def rule_matches(rec: dict, names: list, tool_input: dict, roots: list, cwd: str = "") -> bool:
    match = rec["match"].strip()
    if "(" not in match and (match.startswith("mcp__") or "*" in match):
        # a tool name glob (deny and ask rules): it matches the full tool name; an MCP server
        # name alone covers every tool of the server
        rx = re.compile(".*".join(re.escape(p) for p in match.split("*")), re.S)
        return any(n == match or n.startswith(match + "__") or rx.fullmatch(n) for n in names)
    m = rules._TOOL_RULE.match(match)
    if not m:
        return False
    tool, arg = m.group(1), m.group(2)
    if arg is not None and arg.strip() in ("", "*"):
        arg = None
    if tool == "Bash":
        if "Bash" not in names:
            return False
        if arg is None:
            return True
        command = tool_input.get("command")
        return isinstance(command, str) and bash_matches(arg, command)
    if tool in ("Read",) or tool in _WRITE_NAMES:
        covered = set(_READ_NAMES) if tool == "Read" else set(_WRITE_NAMES)
        if tool == "Read" and arg is not None and rec["kind"] == "deny":
            covered |= _WRITE_NAMES          # a path Read deny also blocks writes
        if not covered & set(names):
            return False
        if arg is None:
            return True
        if code_wide_write(names) and (tool in _WRITE_NAMES or rec["kind"] == "deny"):
            # a rename or format can touch any file: every Edit/Write path rule and every path
            # Read deny (it blocks writes too) matches (fail toward blocking)
            return True
        if tool == "Read" and covered & _READ_NAMES & set(names):
            # a read-class tool: every path input; none at all = devkit cannot see the reads
            targets = read_targets(names, tool_input, cwd)
            if targets is None:
                return True
            return any(glob_overlaps(arg, t, roots) if is_glob else path_matches(arg, t, roots)
                       for t, is_glob in targets)
        path = tool_input.get("file_path")
        return isinstance(path, str) and os.path.isabs(path) and path_matches(arg, path, roots)
    if tool == "WebFetch":
        if "WebFetch" not in names:
            return False
        if arg is None:
            return True
        if not arg.startswith("domain:"):
            return False
        host, want = _host(tool_input.get("url")), arg[7:].lower().lstrip("*.")
        return bool(host) and (host == want or host.endswith("." + want))
    return arg is None and tool in names


# ---- the native layer -------------------------------------------------------------------

def native_asks(cwd: str, rec: dict) -> bool:
    """True if Kiro's own workspace-roots file of this cwd has the ask rule (Kiro asks)."""
    conv = rules.kiro_permission(rec["match"])
    if conv is None:
        return False
    for path in {cwd, os.path.realpath(cwd)}:
        f = os.path.join(rules.kiro_home(), "workspace-roots", rules.kiro_workspace_hash(path),
                         "permissions.yaml")
        try:
            with open(f, encoding="utf-8") as fh:
                items = rules._yaml_rules(fh.read(), f)["items"]
        except (OSError, UnicodeDecodeError, rules.RulesError):
            continue
        if all(rules._yaml_covered(items, conv[0], p, "ask")
               for p in (conv[1] if conv[1] is not None else [None])):
            return True
    return False


# ---- main -------------------------------------------------------------------------------

def decide(event: dict, cwd: str) -> str:
    """The block reason, or "" to allow."""
    folder = devkitlib.project_dir(cwd)
    if not folder or not os.path.isfile(os.path.join(folder, "project.md")):
        return ""
    if not isinstance(event, dict) or not isinstance(event.get("tool_name"), str):
        return PREFIX + ("cannot read the hook event, so the project rules of %s cannot be "
                         "checked" % folder)
    try:
        records = read_rules(folder)
    except ValueError as e:
        return PREFIX + "%s. Fix the rules line; until then devkit blocks every tool." % e
    if not records:
        return ""
    run = runner()
    tool = event["tool_name"]
    tool_input = event.get("tool_input")
    tool_input = dict(tool_input) if isinstance(tool_input, dict) else {}
    run["claude_input"](tool, tool_input, cwd)
    names = run["candidates"](tool, tool_input)
    main_root = devkitlib.main_worktree_root(cwd)
    roots = [r for r in dict.fromkeys((devkitlib.git_toplevel(cwd), main_root)) if r]
    source = os.path.join(folder, "project.md")
    hits = [r for r in records if rule_matches(r, names, tool_input, roots, cwd)]
    command = tool_input.get("command")
    note = ""
    why = opaque_reason(command) if "Bash" in names and isinstance(command, str) else ""
    if why:
        note = " (%s, so devkit cannot see the program)" % why
    wide = not why and code_wide_write(names)
    op = tool_input.get("operation")

    def note_for(rec):
        if not wide:
            return note
        m = rules._TOOL_RULE.match(rec["match"].strip())
        op_text = op if isinstance(op, str) and op else "(none)"
        if m and m.group(1) == "Read" and rec["kind"] != "deny":
            return (" (the code operation %s matches this path Read %s rule by its file_path; "
                    "use fs_write or str_replace for a file outside the rule)"
                    % (op_text, rec["kind"]))
        kind = ("path Read deny rule (a Read deny also blocks writes)"
                if m and m.group(1) == "Read" else "Edit/Write path rule")
        return (" (the code operation %s can change files beyond its file_path, so every %s "
                "of the project applies; use fs_write or str_replace for a file outside the "
                "rule)" % (op_text, kind))
    for rec in hits:
        if rec["kind"] == "deny":
            return PREFIX + "the rule `%s` (deny) blocks this %s call%s. Source: %s" % (
                rec["match"], tool, note_for(rec), source)
    for rec in hits:
        if wide or note or not native_asks(cwd, rec):    # Kiro cannot see a run-time name either
            return PREFIX + ("the rule `%s` (ask) needs your approval%s, and a Kiro hook cannot "
                             "ask. Start Kiro in the project root %s (Kiro asks there), or "
                             "run it yourself. Source: %s" % (
                                 rec["match"], note_for(rec),
                                 main_root or (roots[0] if roots else cwd),
                                 source))
    return ""


def main(argv=None, stdin=None, err=None) -> int:
    argv = sys.argv if argv is None else argv
    harness = harness_io.harness_from_argv(argv)
    stdin = sys.stdin if stdin is None else stdin
    try:
        event = json.loads(stdin.read())
    except Exception:
        event = None
    cwd = event.get("cwd") if isinstance(event, dict) else None
    if not isinstance(cwd, str) or not os.path.isabs(cwd):
        cwd = os.getcwd()
    try:
        reason = decide(event, cwd)
    except Exception as e:                   # fail toward blocking: exit 1 would not block
        reason = PREFIX + ("the check failed (%s: %s), so devkit blocks this call. Fix the "
                           "project rules or report the error." % (type(e).__name__, e))
    return harness_io.write_result(harness, block=reason, err=err) if reason else 0


if __name__ == "__main__":
    sys.exit(main())

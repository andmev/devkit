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
   Read deny also blocks writes (as the Kiro renderer does). WebFetch(domain:x), bare tool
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
import json
import os
import re
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import devkitlib  # noqa: E402
import harness_io  # noqa: E402
import rules  # noqa: E402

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

_WRAPPERS = {"timeout", "time", "nice", "ionice", "nohup", "stdbuf", "command", "builtin",
             "noglob", "xargs", "env", "sudo", "doas", "exec"}
# Wrapper options that take the next word as their value (when no `=value` is attached).
_WRAPPER_VALUE_OPTIONS = {
    "sudo": {"-u", "-g", "-C", "-h", "-p", "-r", "-t", "-U", "-D", "-R", "-T", "--user",
             "--group", "--close-from", "--host", "--prompt", "--role", "--type",
             "--other-user", "--chdir", "--chroot", "--command-timeout"},
    "doas": {"-u", "-C"},
    "timeout": {"-s", "-k", "--signal", "--kill-after"},
    "env": {"-u", "-C", "-S", "--unset", "--chdir", "--split-string"},
    "xargs": {"-I", "-n", "-P", "-d", "-L", "-s", "-E", "-a", "--max-args", "--max-procs",
              "--delimiter", "--max-lines", "--max-chars", "--eof", "--arg-file",
              "--replace", "--process-slot-var"},
    "stdbuf": {"-i", "-o", "-e", "--input", "--output", "--error"},
    "nice": {"-n", "--adjustment"},
    "ionice": {"-c", "-n", "-p", "-P", "-u", "--class", "--classdata", "--pid", "--pgid",
               "--uid"},
    "exec": {"-a"},
}
_SPLIT_STRING = {"-S", "--split-string"}
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_WRAPPER_ARG = re.compile(r"^(-.*|\d+(\.\d+)?[smhd]?)$")
_OPS = set(";&|()")
_REDIRECT = re.compile(r"^[<>]+&?$")
_RAW_SEP = re.compile(r"\|\||&&|\|&|[;&|\n()`]|\$\(")


MAX_NESTING = 8          # levels of sh -c, eval, env -S and substitution bodies
# A command that devkit cannot resolve: shell nesting deeper than MAX_NESTING.
TOO_DEEP = ["\x00too-deep"]


def join_continuations(text: str) -> str:
    """Remove each backslash-newline pair outside single quotes, as bash does before it splits
    words (https://www.gnu.org/software/bash/manual/html_node/Escape-Character.html; also
    inside double quotes: Double-Quotes). Inside single quotes the pair stays literal."""
    out, i, quote = [], 0, ""
    while i < len(text):
        c = text[i]
        if quote == "'":
            quote = "" if c == "'" else quote
        elif c == "\\":
            if text[i + 1:i + 2] == "\n":
                i += 2
                continue
            out.append(text[i:i + 2])
            i += 2
            continue
        elif c == '"':
            quote = "" if quote == '"' else '"'
        elif c == "'" and not quote:
            quote = "'"
        out.append(c)
        i += 1
    return "".join(out)


def _close(text: str, i: int, stop: str) -> int:
    """The index of the `stop` character (`)` at depth 0, or a backtick) that closes a
    substitution body starting at text[i]; quotes and backslash escapes inside are skipped.
    No close: len(text) (the rest of the text is the body: fail toward blocking)."""
    depth, quote = 0, ""
    while i < len(text):
        c = text[i]
        if quote == "'":
            quote = "" if c == "'" else quote
        elif c == "\\":
            i += 2
            continue
        elif quote == '"':
            quote = "" if c == '"' else quote
        elif c in "'\"" and stop == ")":
            quote = c
        elif c == stop and depth == 0:
            return i
        elif c == "(" and stop == ")":
            depth += 1
        elif c == ")" and stop == ")":
            depth -= 1
        i += 1
    return len(text)


def substitutions(text: str) -> list:
    """The bodies of `$(...)`, backticks and `<(...)`/`>(...)` that the shell runs. Text in
    single quotes (and in `$'...'`) is literal (Single-Quotes in the bash manual), so it is not
    scanned. An unclosed quote or body is scanned as if it were closed (fail toward blocking)."""
    out, i, dquote = [], 0, False
    while i < len(text):
        c, nxt = text[i], text[i + 1:i + 2]
        if c == "\\":
            i += 2
            continue
        if not dquote and (c == "'" or (c == "$" and nxt == "'")):
            start = i + (2 if c == "$" else 1)
            j = start
            while j < len(text) and text[j] != "'":
                j += 2 if (c == "$" and text[j] == "\\") else 1
            if j >= len(text):
                i += 1                       # no closing quote: scan on (fail toward blocking)
                continue
            i = j + 1
            continue
        if c == '"':
            dquote = not dquote
        elif c == "`":
            end = _close(text, i + 1, "`")
            out.append(text[i + 1:end])
            i = end + 1
            continue
        elif nxt == "(" and (c == "$" or (c in "<>" and not dquote)):
            end = _close(text, i + 2, ")")
            out.append(text[i + 2:end])
            i = end + 1
            continue
        i += 1
    return out


def _segments_shlex(text: str) -> list:
    lex = shlex.shlex(text.replace("\n", " ; "), posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""
    out, cur, skip = [], [], False
    for tok in lex:                          # raises ValueError on an open quote
        if skip:
            skip = False
            continue
        if tok and all(c in _OPS for c in tok):
            if cur:
                out.append(cur)
            cur = []
        elif tok and _REDIRECT.match(tok):
            if cur and cur[-1].isdigit():
                cur.pop()                    # 2>file: the fd number
            skip = True                      # the redirect target
        else:
            cur.append(tok)
    if cur:
        out.append(cur)
    return out


def _segments_raw(text: str) -> list:
    out = []
    for part in _RAW_SEP.split(text):
        words = [w.strip("'\"") for w in part.split()]
        words = [w for w in words if w]
        if words:
            out.append(words)
    return out


def _forms(words: list):
    """(forms, bodies). forms: each command form a rule is tested against: the words, then
    each suffix after leading assignments, wrappers, their options and option values, with the
    program also as a base name. bodies: `env -S` strings (a command line of their own)."""
    forms, bodies, k, value_opts = [], [], 0, set()
    while k < len(words):
        forms.append(words[k:])
        w = words[k]
        base = os.path.basename(w)
        if base in _WRAPPERS:
            value_opts = _WRAPPER_VALUE_OPTIONS.get(base, set())
            k += 1
            continue
        if k > 0 and w.startswith("-") and len(w) > 1:
            name, eq, _ = w.partition("=")
            if w == "--":
                value_opts = set()
            elif name in value_opts and not eq and k + 1 < len(words):
                if name in _SPLIT_STRING:
                    bodies.append(words[k + 1])
                k += 1
                forms.append(words[k:])      # the value: a further suffix (fails toward blocking)
            elif eq and name in _SPLIT_STRING:
                bodies.append(w.split("=", 1)[1])
            k += 1
            continue
        if _ASSIGN.match(w) or (k > 0 and _WRAPPER_ARG.match(w)):
            k += 1
            continue
        break
    for f in list(forms):
        if "/" in f[0]:
            forms.append([os.path.basename(f[0])] + f[1:])
    return forms, bodies


def _dynamic(word: str) -> bool:
    """A command word that the shell builds at run time ($X, "$X", $'...', $(...), `...`)."""
    return "$" in word or "`" in word


def opaque(cmds: list) -> str:
    """Why devkit cannot see the program of a command in cmds, or ""."""
    if any(c is TOO_DEEP for c in cmds):
        return "the command nests sh -c, eval or substitutions deeper than %d levels" % MAX_NESTING
    if any(c and _dynamic(c[0]) for c in cmds):
        return "the command name is built at run time"
    return ""


def commands(text: str, depth: int = 0) -> list:
    """Every command (a list of words) that the shell text can run, as far as devkit can see.
    Nesting deeper than MAX_NESTING adds TOO_DEEP (fail toward blocking)."""
    if depth > MAX_NESTING:
        return [TOO_DEEP]
    text = join_continuations(text)
    try:
        segs = _segments_shlex(text)
    except ValueError:
        segs = _segments_raw(text)
    out = []
    for words in segs:
        forms, bodies = _forms(words)
        for body in bodies:
            out += commands(body, depth + 1)
        for form in forms:
            out.append(form)
            name = os.path.basename(form[0])
            if name in _SHELLS:
                for i, w in enumerate(form[1:-1], 1):
                    if re.match(r"^-[A-Za-z]*c[A-Za-z]*$", w):
                        j = i + 2 if form[i + 1] == "--" and i + 2 < len(form) else i + 1
                        out += commands(form[j], depth + 1)
                        break
            elif name == "eval" and len(form) > 1:
                out += commands(" ".join(form[1:]), depth + 1)
    for body in substitutions(text):
        out += commands(body, depth + 1)
    return out


def _bash_regex(rule: str):
    if rule.endswith(":*"):
        rule = rule[:-2] + " *"
    if rule.endswith(" *") and rule.count("*") == 1:
        return re.compile(re.escape(rule[:-2]) + r"(?: .*)?", re.S)
    return re.compile(".*".join(re.escape(p) for p in rule.split("*")), re.S)


def bash_matches(rule: str, command: str) -> bool:
    """True if the Bash rule specifier matches the command or any of its subcommands."""
    rx = _bash_regex(rule.strip())
    cmds = commands(command)
    if opaque(cmds):
        return True                          # devkit cannot see the program: fail closed
    texts = [" ".join(join_continuations(command).split())] + [" ".join(c) for c in cmds]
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


# ---- one rule -------------------------------------------------------------------------

_READ_NAMES = {"Read", "Glob", "Grep"}
_WRITE_NAMES = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


def _host(url: str) -> str:
    m = re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://(?:[^@/]*@)?([^/:?#]+)", url or "")
    return m.group(1).lower() if m else ""


def rule_matches(rec: dict, names: list, tool_input: dict, roots: list) -> bool:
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
    names = run["candidates"](tool)
    main_root = devkitlib.main_worktree_root(cwd)
    roots = [r for r in dict.fromkeys((devkitlib.git_toplevel(cwd), main_root)) if r]
    source = os.path.join(folder, "project.md")
    hits = [r for r in records if rule_matches(r, names, tool_input, roots)]
    command = tool_input.get("command")
    note = ""
    why = opaque(commands(command)) if "Bash" in names and isinstance(command, str) else ""
    if why:
        note = " (%s, so devkit cannot see the program)" % why
    for rec in hits:
        if rec["kind"] == "deny":
            return PREFIX + "the rule `%s` (deny) blocks this %s call%s. Source: %s" % (
                rec["match"], tool, note, source)
    for rec in hits:
        if note or not native_asks(cwd, rec):    # Kiro cannot see a run-time name either
            return PREFIX + ("the rule `%s` (ask) needs your approval%s, and a Kiro hook cannot "
                             "ask. Start Kiro in the project root %s (Kiro asks there), or "
                             "run it yourself. Source: %s" % (
                                 rec["match"], note, main_root or (roots[0] if roots else cwd),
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

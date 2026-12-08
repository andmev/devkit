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
   (`&&`, `||`, `;`, `|`, `|&`, `&`, newlines, subshells, `$(...)` and backticks, `sh -c` and
   `eval` bodies), after leading assignments and wrappers (timeout, time, nice, nohup, stdbuf,
   command, builtin, noglob, bare xargs; also env, sudo, exec, and a program path such as
   /bin/rm: fail toward blocking). Read/Edit/Write path rules against the file path: `/x` is
   relative to the git top level of the event cwd and to the main checkout, `//x` is absolute,
   `~/x` is below HOME, any other pattern matches at any depth below those roots. A path-scoped
   Read deny also blocks writes (as the Kiro renderer does). WebFetch(domain:x), bare tool
   names and mcp__ names are supported; other forms are skipped, as the Kiro renderer reports
   them.
5. A deny match: exit 2. An ask match: Kiro hooks cannot ask, so exit 2 with a message that
   tells the user to start Kiro in the project root (Kiro asks there) or to run it by hand;
   except when the native workspace-roots file of the event cwd already has the ask rule
   (Kiro asks itself there).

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

_WRAPPERS = {"timeout", "time", "nice", "nohup", "stdbuf", "command", "builtin", "noglob",
             "xargs", "env", "sudo", "exec"}
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_WRAPPER_ARG = re.compile(r"^(-.*|\d+(\.\d+)?[smhd]?)$")
_OPS = set(";&|()")
_REDIRECT = re.compile(r"^[<>]+&?$")
_SUBST = re.compile(r"\$\(((?:[^()]|\([^()]*\))*)\)|`([^`]*)`|[<>]\(([^()]*)\)")
_RAW_SEP = re.compile(r"\|\||&&|\|&|[;&|\n()`]|\$\(")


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


def _forms(words: list) -> list:
    """Each command form a rule is tested against: the words, then each suffix after
    leading assignments, wrappers and their options, with the program also as a base name."""
    forms, k = [], 0
    while k < len(words):
        forms.append(words[k:])
        w = words[k]
        if _ASSIGN.match(w) or os.path.basename(w) in _WRAPPERS or (
                k > 0 and _WRAPPER_ARG.match(w)):
            k += 1
            continue
        break
    for f in list(forms):
        if "/" in f[0]:
            forms.append([os.path.basename(f[0])] + f[1:])
    return forms


def commands(text: str, depth: int = 0) -> list:
    """Every command (a list of words) that the shell text can run, as far as devkit can see."""
    if depth > 4:
        return []
    try:
        segs = _segments_shlex(text)
    except ValueError:
        segs = _segments_raw(text)
    out = []
    for words in segs:
        for form in _forms(words):
            out.append(form)
            name = os.path.basename(form[0])
            if name in _SHELLS:
                for i, w in enumerate(form[1:-1], 1):
                    if re.match(r"^-[A-Za-z]*c[A-Za-z]*$", w):
                        out += commands(form[i + 1], depth + 1)
                        break
            elif name == "eval" and len(form) > 1:
                out += commands(" ".join(form[1:]), depth + 1)
    for m in _SUBST.finditer(text):
        body = next(g for g in m.groups() if g is not None)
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
    texts = [" ".join(command.split())] + [" ".join(c) for c in commands(command)]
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
    roots = [r for r in dict.fromkeys((devkitlib.git_toplevel(cwd),
                                       devkitlib.main_worktree_root(cwd))) if r]
    source = os.path.join(folder, "project.md")
    hits = [r for r in records if rule_matches(r, names, tool_input, roots)]
    for rec in hits:
        if rec["kind"] == "deny":
            return PREFIX + "the rule `%s` (deny) blocks this %s call. Source: %s" % (
                rec["match"], tool, source)
    for rec in hits:
        if not native_asks(cwd, rec):
            return PREFIX + ("the rule `%s` (ask) needs your approval, and a Kiro hook cannot "
                             "ask. Start Kiro in the project root %s (Kiro asks there), or "
                             "run it yourself. Source: %s" % (
                                 rec["match"], roots[0] if roots else cwd, source))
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
    reason = decide(event, cwd)
    return harness_io.write_result(harness, block=reason, err=err) if reason else 0


if __name__ == "__main__":
    sys.exit(main())

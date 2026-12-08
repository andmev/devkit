#!/usr/bin/env python3
"""PreToolUse hook on Bash: deny Cloudflare red-list commands.

Source: plugins/cloudflare-stack/hooks/red_list_cf.py in andmev/dev-kit @ 74e6faf (local repo).
Changed: devkit reason text; added wrangler rollback, secret and versions secret changes without
a non-production env, Pages secret changes without --env preview, the Pages deploy aliases and
D1 time-travel restore; the docstring names no other hook. The shell parsing was replaced by a
two-stage, fail-safe check (a blocklist of shell shapes cannot be complete):

1. Trigger (text level, after joining backslash-newlines and removing quotes): the command
   names `wrangler` and a guarded word (deploy, publish, rollback, secret, delete, versions,
   pages, restore, or d1 together with remote). Other commands: print nothing. A command that
   names `wrangler` and has ANSI-C or locale quoting (`$'...'`, `$"..."`) or a backslash escape
   (outside single quotes) is denied: the shell can build any word from it.
2. Safe shape (strict): a triggered command passes only if it has no `$`, backtick, comment or
   quoted operator; exactly one segment runs wrangler, directly or after a plain runner (npx,
   pnpm [exec|dlx], yarn, bunx, bun x, npm exec; options -y, --yes, --); the wrangler options
   before the subcommand are known; and the target is explicitly non-production. A command
   that uses only read-only text tools (echo, printf, grep, cat, head, tail,
   git log|show|diff|commit) passes. Tools that can run a command from their arguments (sed `e`,
   rg --pre, less `!`) are not on that list. Anything else is denied: the hook cannot read it.

Threat model: the guard stops mistakes of the agent in plain commands. It is not a sandbox
against deliberate obfuscation; the hard limits are the permission rules and CI.

The hook prints a "deny" decision or nothing. It never prints "allow". If the hook fails, it
prints nothing (fail open) and exits 0. Python 3 standard library only; each plugin is
installed on its own.
"""
import json
import os
import re
import shlex
import sys

PROTECTED_BRANCHES = {"main", "master"}
PROD_ENVS = {"production", "prod", "prd", "live", "main", "master"}  # some projects name prod "main"
GUARDED_WORDS = {"deploy", "publish", "rollback", "secret", "delete", "versions", "pages", "restore"}
OPS = "();<>|&\n"
SHELL_KEYWORDS = {"if", "then", "else", "elif", "do", "while", "until", "{", "!"}
# Plain package runners: runner -> accepted subcommands. bun and npm need theirs.
RUNNERS = {"npx": (), "pnpm": ("exec", "dlx"), "yarn": (), "bunx": (), "bun": ("x",), "npm": ("exec",)}
RUNNER_OPTIONS = {"-y", "--yes", "--"}
# Read-only text tools. Not here: sed (its `e` command runs a shell command), rg (--pre runs a
# program), less (`!` and +commands run a shell command).
TEXT_TOOLS = {"echo", "printf", "grep", "cat", "head", "tail"}
GIT_READ = {"log", "show", "diff", "commit"}
# Wrangler options that take a value. Other options are boolean; an unknown option followed by
# a word is unclear (value or subcommand?), so the hook cannot read the command.
ALIASES = {"-e": "--env", "-c": "--config"}
VALUE_OPTIONS = {"--env", "--config", "--branch", "--profile", "--name", "--cwd", "--env-file",
                 "--project-name", "--command", "--file", "--binding", "--namespace-id",
                 "--message", "--tag", "--var", "--define", "--route", "--compatibility-date",
                 "--commit-hash", "--commit-message", "--database", "--bookmark", "--timestamp",
                 "--version-id", "--persist-to", "--account-id", "--outdir", "--assets"}
SECRET_ACTIONS = {"put", "delete", "bulk"}
# Deletion commands exist at many depths (kv key delete, r2 bucket cors delete, ...), so any
# `delete` word in the command path denies, except as the value after these paths.
FREE_PATHS = {("deploy",), ("publish",), ("versions", "upload"), ("pages", "deploy"),
              ("pages", "publish"), ("d1", "execute"), ("d1", "export"),
              ("d1", "migrations", "apply"), ("d1", "migrations", "create")}
FALSE_VALUES = {"false", "0", "no", "off"}
WORD = re.compile(r"[A-Za-z0-9_]+")
UNSAFE = re.compile(r"[$`]")
COMMENT = re.compile(r"(^|[\s;&|()<>])#")
UNRESOLVED = re.compile(r"[*?\[\]{}()~\\]")   # a glob or other text the shell still expands

ADVICE = (
    " This command is on the red list and needs the user's yes in chat."
    " Do not run it in another way. Continue with the independent work,"
    " and ask the user once at the end of the run."
)
UNREADABLE = "the guard cannot read this command; run it in a plain form"
UNREADABLE_ADVICE = (
    " Use one `wrangler ...` command, directly or after npx, pnpm, yarn, bunx, bun x or npm exec,"
    " with no comment, `$`, backtick, backslash or redirection before it, and an explicit --env or --branch."
    " A red-list command needs the user's yes in chat; ask once at the end of the run."
)


# ---- stage 1: trigger ----------------------------------------------------

def words_of(text: str) -> set:
    """The words after removing quotes, backslashes and the `$` of `$'...'` / `$"..."`."""
    return set(WORD.findall(re.sub(r"\$(?=['\"])|['\"\\]", "", text)))


def is_guarded(words: set) -> bool:
    return "wrangler" in words and bool(
        words & GUARDED_WORDS or {"d1", "remote"} <= words)


def has_escape(text: str) -> bool:
    """ANSI-C or locale quoting, or a backslash outside single quotes."""
    if "$'" in text or '$"' in text:
        return True
    quote = ""
    for ch in text:
        if quote == "'":
            if ch == "'":
                quote = ""
        elif ch == "\\":
            return True
        elif ch == "'" and not quote:
            quote = "'"
        elif ch == '"':
            quote = "" if quote else '"'
    return False


# ---- stage 2: safe shape -------------------------------------------------

def mask(text: str) -> str:
    """The text with quoted and escaped characters replaced by `x`."""
    out, quote, esc = [], "", False
    for ch in text:
        if esc:
            esc = False
        elif quote:
            if ch == quote:
                quote = ""
            elif ch == "\\" and quote == '"':
                esc = True
        elif ch == "\\":
            esc = True
        elif ch in "'\"":
            quote = ch
        else:
            out.append(ch)
            continue
        out.append("x")
    return "".join(out)


def is_op(tok: str) -> bool:
    return bool(tok) and set(tok) <= set(OPS)


def is_redirect(tok: str) -> bool:
    return is_op(tok) and bool(set(tok) & set("<>"))


def split_segments(text: str):
    """Simple commands (lists of words, redirections kept), or None if unreadable."""
    lex = shlex.shlex(text, posix=True, punctuation_chars=OPS)
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""
    try:
        tokens = list(lex)
    except ValueError:
        return None
    masked = mask(text)
    if sum(len(t) for t in tokens if is_op(t)) != sum(masked.count(c) for c in OPS):
        return None   # a quoted or escaped operator: the words do not show the shell's split
    segs, cur = [], []
    for t in tokens:
        if is_redirect(t) and set(t) & set(";()\n"):
            return None
        if is_op(t) and not is_redirect(t):
            if cur:
                segs.append(cur)
            cur = []
        else:
            cur.append(t)
    if cur:
        segs.append(cur)
    return segs


def prog(word: str) -> str:
    return os.path.basename(word)


def mentions_wrangler(seg: list) -> bool:
    return any("wrangler" in WORD.findall(t) for t in seg)


def is_text_tool(seg: list) -> bool:
    if any(is_redirect(t) for t in seg):
        return False
    name, nxt = prog(seg[0]), (seg[1] if len(seg) > 1 else "")
    return name in TEXT_TOOLS or (name == "git" and nxt in GIT_READ)


def is_wrangler(word: str) -> bool:
    """`wrangler`, a path to it, or `wrangler@<version>`."""
    return re.fullmatch(r"wrangler(@\S*)?", prog(word)) is not None


def wrangler_args(words: list):
    """The wrangler arguments (redirections removed), or None if the shape is not plain."""
    while words and words[0] in SHELL_KEYWORDS:
        words = words[1:]
    i = 0
    name = prog(words[0]) if words else ""
    if name in RUNNERS:
        i = 1
        if i < len(words) and words[i] in RUNNERS[name]:
            i += 1
        elif RUNNERS[name] and name in ("bun", "npm"):
            return None
        while i < len(words) and words[i] in RUNNER_OPTIONS:
            i += 1
    if i >= len(words) or not is_wrangler(words[i]):
        return None
    args, rest, k = [], words[i + 1:], 0
    while k < len(rest):
        if is_redirect(rest[k]):
            k += 2   # the operator and its target
        elif rest[k].isdigit() and k + 1 < len(rest) and is_redirect(rest[k + 1]):
            k += 1   # the descriptor of 2>&1
        else:
            args.append(rest[k])
            k += 1
    return args


def parse_args(args: list):
    """(positionals, option values, remote), or None if an option is unclear.
    A repeated string option is an array in yargs: keep every value. --remote: last wins."""
    pos, values, remote, k = [], {}, False, 0
    while k < len(args):
        a = args[k]
        nxt = args[k + 1] if k + 1 < len(args) else None
        if a == "-" or not a.startswith("-"):
            pos.append(a)
        elif a == "--":
            return None
        else:
            name, eq, val = a.partition("=")
            name = ALIASES.get(name, name)
            if name in VALUE_OPTIONS:
                if not eq:
                    val = ""   # --env "" or --env --name x: no value
                    if nxt is not None and not nxt.startswith("-"):
                        val, k = nxt, k + 1
                values.setdefault(name, []).append(val)
            else:
                if not eq and nxt in ("true", "false"):
                    val, eq, k = nxt, "=", k + 1   # yargs takes true/false after a boolean
                elif not eq and nxt is not None and not nxt.startswith("-"):
                    return None
                if name == "--remote":
                    remote = not eq or val.lower() not in FALSE_VALUES
                elif name == "--no-remote":
                    remote = False
        k += 1
    return pos, values, remote


def is_nonprod_env(env: str) -> bool:
    """An env is production if its name or a part of it (split on - _ .) is a prod name.
    An empty env (top-level config) or an unresolved one counts as production."""
    if not env or UNRESOLVED.search(env):
        return False
    parts = set(re.split(r"[-_.]", env.lower())) | {env.lower()}
    return not (parts & PROD_ENVS)


def red_list_reason(pos: list, values: dict, remote: bool) -> str:
    first, second, third = (pos + ["", "", ""])[:3]
    envs = values.get("--env", [])
    nonprod = bool(envs) and all(is_nonprod_env(v) for v in envs)
    if (first == "secret" and second in SECRET_ACTIONS) or (
            first == "versions" and second == "secret" and third in SECRET_ACTIONS):
        return "" if nonprod else "wrangler secret change without a non-production --env"
    # Pages has only the envs "production" (the default) and "preview".
    if first == "pages" and second == "secret" and third in SECRET_ACTIONS:
        if envs and all(v.lower() == "preview" for v in envs):
            return ""
        return "wrangler pages secret change without --env preview"
    if first == "rollback" and not nonprod:
        return "wrangler rollback without a non-production --env"
    if "delete" in pos and not any(tuple(pos[:len(p)]) == p for p in FREE_PATHS):
        return "wrangler delete of a cloud resource"
    is_deploy = first in ("deploy", "publish") or (first == "versions" and second == "deploy")
    if is_deploy and not nonprod:
        return "production deploy (wrangler %s without a non-production --env)" % first
    # `pages publish` and `pages deployment create` are aliases of `pages deploy`.
    if first == "pages" and (second in ("deploy", "publish") or (
            second == "deployment" and third == "create")):
        branches = values.get("--branch", [])
        if not branches or any(not b or UNRESOLVED.search(b) or b in PROTECTED_BRANCHES
                               or b.lower() in PROD_ENVS for b in branches):
            return "production Pages deploy (no preview --branch)"
    if first == "d1" and second == "time-travel" and third == "restore":
        return "D1 time-travel restore (overwrites the live database)"
    if first == "d1" and remote and not nonprod:
        return "remote D1 command without a non-production --env"
    return ""


def check_command(command: str) -> str:
    """Return the deny reason for a command, or ""."""
    text = command.replace("\\\r\n", "").replace("\\\n", "")
    words = words_of(text)
    if "wrangler" in words and has_escape(text):
        return UNREADABLE
    if not is_guarded(words):
        return ""
    if UNSAFE.search(text) or COMMENT.search(mask(text)):
        return UNREADABLE
    segs = split_segments(text)
    if segs is None:
        return UNREADABLE
    if all(is_text_tool(s) for s in segs):
        return ""
    runs = [s for s in segs if mentions_wrangler(s)]
    args = wrangler_args(runs[0]) if len(runs) == 1 else None
    parsed = parse_args(args) if args is not None else None
    if parsed is None:
        return UNREADABLE
    return red_list_reason(*parsed)


def decide(event: dict) -> dict:
    """Return the hook output for an event, or {} to allow."""
    if event.get("tool_name") != "Bash":
        return {}
    command = (event.get("tool_input") or {}).get("command") or ""
    reason = check_command(command) if command.strip() else ""
    if not reason:
        return {}
    advice = UNREADABLE_ADVICE if reason == UNREADABLE else ADVICE
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "Red list: " + reason + "." + advice,
        }
    }


def read_event() -> dict:
    try:
        data = json.load(sys.stdin)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def main() -> None:
    try:
        out = decide(read_event())
        if out:
            sys.stdout.write(json.dumps(out))
            sys.stdout.flush()
    except Exception:
        pass


if __name__ == "__main__":
    main()
    sys.exit(0)

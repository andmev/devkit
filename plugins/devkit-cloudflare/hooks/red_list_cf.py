#!/usr/bin/env python3
"""PreToolUse hook on Bash: deny Cloudflare red-list commands.

Source: plugins/cloudflare-stack/hooks/red_list_cf.py in andmev/dev-kit @ 74e6faf (local repo).
Changed: devkit reason text; added wrangler rollback, wrangler secret put|delete|bulk and
wrangler versions secret without a non-production env, and wrangler pages secret
put|delete|bulk without --env preview; the docstring names no other hook; the `--profile`
global option; the Pages deploy aliases `pages publish` and `pages deployment create`;
wrangler is found only in a command position (directly, after a prefix such as env or sudo,
after a package-runner wrapper, or after `--`), so `echo wrangler deploy` passes.

Red list of this plugin: a wrangler production deploy, a Pages deploy without a
preview branch, a remote D1 command without a non-production env, a wrangler
delete of a cloud resource, a wrangler rollback and a wrangler secret change
without a non-production env, and a Pages secret change without --env preview.

For a red-list command, the hook prints a "deny" decision. For all other commands,
it prints nothing. It never prints "allow". If the hook fails, it prints nothing
(fail open) and exits 0. Python 3 standard library only; each plugin is installed
on its own.
"""
import json
import os
import re
import shlex
import sys

PROTECTED_BRANCHES = {"main", "master"}
PROD_ENVS = {"production", "prod", "prd", "live", "main", "master"}  # some projects name prod "main"
SEPARATORS = {";", "&", "&&", "|", "||", "|&", "\n", "(", ")", ";;"}
PREFIX_WORDS = {"command", "exec", "time", "nohup", "builtin", "noglob", "cross-env"}
# sudo options that take a value (sudo -u deploy wrangler deploy).
SUDO_VALUE_OPTIONS = {"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U", "-T"}
# Package runners that start wrangler: npx wrangler, pnpm exec wrangler, yarn wrangler,
# bunx wrangler, bun x wrangler, npm exec wrangler, pnpm dlx wrangler@4.
WRAPPERS = {"npx", "pnpx", "pnpm", "yarn", "bunx", "bun", "npm"}
WRAPPER_SUBCOMMANDS = {"exec", "dlx", "x", "run", "--"}
# Wrapper options whose value names a package, not the program (npx -p wrangler@4 wrangler).
PACKAGE_OPTIONS = {"-p", "--package"}
SHELLS = {"sh", "bash", "zsh", "dash"}

ADVICE = (
    " This command is on the red list and needs the user's yes in chat."
    " Do not run it in another way. Continue with the independent work,"
    " and ask the user once at the end of the run."
)


# ---- parsing -------------------------------

def tokenize(command: str) -> list:
    lex = shlex.shlex(command, posix=True, punctuation_chars="();<>|&\n")
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    lex.commenters = ""
    try:
        return list(lex)
    except ValueError:
        return command.replace("\n", " \n ").split(" ")


def segments(command: str) -> list:
    """Split a shell command into simple commands (lists of words)."""
    result, cur, skip_next = [], [], False
    for tok in tokenize(command):
        if skip_next:
            skip_next = False
            continue
        if tok in SEPARATORS or (tok and set(tok) <= set(";&|\n()")):
            if cur:
                result.append(cur)
            cur = []
            continue
        if tok and set(tok) <= set("<>&"):
            skip_next = True   # redirection: drop the target word
            continue
        if tok == "":
            continue
        cur.append(tok)
    if cur:
        result.append(cur)
    return result


def strip_prefix(words: list) -> list:
    i = 0
    while i < len(words):
        w = words[i]
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w) or w in PREFIX_WORDS:
            i += 1
        elif w == "sudo":
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 2 if words[i] in SUDO_VALUE_OPTIONS else 1
        elif w == "env":
            i += 1
            while i < len(words) and (words[i].startswith("-") or "=" in words[i]):
                i += 1
        elif w == "timeout":
            i += 1
            while i < len(words) and words[i].startswith("-"):
                i += 1
            i += 1  # the duration
        else:
            break
    return words[i:]


def prog(word: str) -> str:
    return os.path.basename(word)


def option_value(args: list, names: tuple) -> str:
    for k, a in enumerate(args):
        for n in names:
            if a == n and k + 1 < len(args):
                return args[k + 1]
            if a.startswith(n + "="):
                return a.split("=", 1)[1]
    return ""


def is_nonprod_env(env: str) -> bool:
    """An env is production if its name or any part of it (split on - _ .) is a prod name,
    for example `prod`, `main`, `shop-prod`, `prod-eu`."""
    if not env:
        return False
    parts = set(re.split(r"[-_.]", env.lower())) | {env.lower()}
    return not (parts & PROD_ENVS)


# ---- checks -------------------------------------------------------------

# Wrangler global options that take a value. `--experimental-*` flags are
# mostly boolean; they take the next word only if it is not a known command.
VALUE_OPTIONS = {"--config", "-c", "--env", "-e", "--cwd", "--env-file", "--profile"}
KNOWN_COMMANDS = {"deploy", "publish", "versions", "pages", "d1", "delete", "kv", "r2",
                  "dev", "tail", "secret", "deployments", "rollback", "triggers"}
SECRET_ACTIONS = {"put", "delete", "bulk"}
FALSE_VALUES = {"false", "0", "no", "off"}


def is_wrangler(word: str) -> bool:
    """`wrangler`, a path to it, or `wrangler@<version>` (npx, pnpm dlx, bunx)."""
    return re.fullmatch(r"wrangler(@\S*)?", prog(word)) is not None


def wrangler_args(words: list):
    """The arguments of wrangler when `words` starts wrangler, else None.

    wrangler counts only in a command position: the first word, the program after a package
    runner (npx, pnpm [exec|dlx], yarn, bunx, bun x, npm exec) and its options, or the first
    word after `--` (dotenv -- wrangler, doppler run -- wrangler)."""
    if not words:
        return None
    if is_wrangler(words[0]):
        return words[1:]
    if prog(words[0]) in WRAPPERS:
        prev = ""
        for k in range(1, len(words)):
            w = words[k]
            if prev in PACKAGE_OPTIONS or prev == "workspace":
                pass                       # the value of -p (a package) or of yarn workspace
            elif is_wrangler(w):
                return words[k + 1:]
            elif w.startswith("-") or w in WRAPPER_SUBCOMMANDS or w == "workspace":
                pass
            elif not (prev.startswith("-") and "=" not in prev):
                break                      # a word that is not an option value: another program
            prev = w
    if "--" in words:
        k = words.index("--")
        return wrangler_args(strip_prefix(words[k + 1:]))
    return None


def positionals(args: list) -> list:
    """The words that are not options and not values of known value options."""
    result, k = [], 0
    while k < len(args):
        a = args[k]
        if a.startswith("-"):
            takes_value = a in VALUE_OPTIONS or (
                a.startswith("--experimental-") and "=" not in a
                and k + 1 < len(args) and args[k + 1] not in KNOWN_COMMANDS)
            if takes_value and k + 1 < len(args) and not args[k + 1].startswith("-"):
                k += 1
        else:
            result.append(a)
        k += 1
    return result


def is_remote(args: list) -> bool:
    for a in args:
        if a == "--remote":
            return True
        if a.startswith("--remote="):
            return a.split("=", 1)[1].strip().lower() not in FALSE_VALUES
    return False


def check_wrangler(words: list) -> str:
    args = wrangler_args(words)
    if args is None:
        return ""
    sub = positionals(args)
    env = option_value(args, ("--env", "-e"))
    first = sub[0] if sub else ""
    second = sub[1] if len(sub) > 1 else ""
    third = sub[2] if len(sub) > 2 else ""
    is_secret = (first == "secret" and second in SECRET_ACTIONS) or (
        first == "versions" and second == "secret" and third in SECRET_ACTIONS)
    if is_secret:
        if not is_nonprod_env(env):
            return "wrangler secret change without a non-production --env"
        return ""
    # Pages has only the envs "production" (the default) and "preview".
    if first == "pages" and second == "secret" and third in SECRET_ACTIONS:
        if env.lower() != "preview":
            return "wrangler pages secret change without --env preview"
        return ""
    if first == "rollback" and not is_nonprod_env(env):
        return "wrangler rollback without a non-production --env"
    if "delete" in [a for a in args if not a.startswith("-")]:
        return "wrangler delete of a cloud resource"
    is_deploy = first in ("deploy", "publish") or (first == "versions" and second == "deploy")
    if is_deploy and not is_nonprod_env(env):
        return "production deploy (wrangler %s without a non-production --env)" % first
    # `pages publish` and `pages deployment create` are aliases of `pages deploy`.
    is_pages_deploy = first == "pages" and (second in ("deploy", "publish") or (
        second == "deployment" and third == "create"))
    if is_pages_deploy:
        branch = option_value(args, ("--branch",))
        if not branch or branch in PROTECTED_BRANCHES or branch.lower() in PROD_ENVS:
            return "production Pages deploy (no preview --branch)"
    if first == "d1" and second == "time-travel" and third == "restore":
        return "D1 time-travel restore (overwrites the live database)"
    if first == "d1" and is_remote(args) and not is_nonprod_env(env):
        return "remote D1 command without a non-production --env"
    return ""


def check_command(command: str, depth: int = 0) -> str:
    """Return the deny reason for a command, or ""."""
    for seg in segments(command):
        words = strip_prefix(seg)
        if not words:
            continue
        name = prog(words[0])
        reason = ""
        # `-c`, or a short flag group with c in it (`-lc`, `-ec`, `-xc`).
        k = next((j for j, w in enumerate(words[1:], 1)
                  if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", w)), -1) if name in SHELLS else -1
        if k > 0 and depth < 3:
            rest = [w for w in words[k + 1:] if not w.startswith("-")]
            if rest:
                reason = check_command(rest[0], depth + 1)
        elif name == "eval" and depth < 3:
            reason = check_command(" ".join(words[1:]), depth + 1)
        elif name not in ("git", "rm", "cd"):
            call = option_value(words, ("-c", "--call")) if name in ("npx", "npm") else ""
            reason = check_command(call, depth + 1) if call and depth < 3 else check_wrangler(words)
        if reason:
            return reason
    return ""


def decide(event: dict) -> dict:
    """Return the hook output for an event, or {} to allow."""
    if event.get("tool_name") != "Bash":
        return {}
    command = (event.get("tool_input") or {}).get("command") or ""
    if not command.strip():
        return {}
    reason = check_command(command)
    if not reason:
        return {}
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "Red list: " + reason + "." + ADVICE,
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

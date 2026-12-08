#!/usr/bin/env python3
"""PreToolUse hook on Bash: deny Cloudflare red-list commands.

Source: plugins/cloudflare-stack/hooks/red_list_cf.py in andmev/dev-kit @ 74e6faf (local repo).
Changed: devkit reason text; added wrangler rollback, secret and versions secret changes without
a non-production env, Pages secret changes without --env preview, the Pages deploy aliases and
D1 time-travel restore; the docstring names no other hook. The shell parsing was replaced by a
two-stage, fail-safe check (a blocklist of shell shapes cannot be complete). Shell words are read
by shell_analyze.py, a copy of core/hooks/shell_analyze.py that tools/build.py writes (one shell
analyzer for every devkit hook): quotes, $'...', redirections, if/then/do, subshells,
substitutions, precommands (env, sudo, timeout, nohup, xargs, ... with their options; env -C sets
the folder), and the bodies of sh -c, bash -c, eval and env -S are commands of their own.

1. Trigger (text level, after joining backslash-newlines and removing quotes): the command
   names `wrangler` and a guarded word (deploy, publish, rollback, secret, delete, versions,
   pages, restore, or d1 together with remote). Other commands: print nothing. A command that
   names `wrangler` and has ANSI-C or locale quoting (`$'...'`, `$"..."`) or a backslash escape
   (outside single quotes) is denied: the shell can build any word from it. A command whose
   analyzed words name wrangler while its text does not (quoting built the word) is denied too.
2. Safe shape (strict): a triggered command passes only if it has no `$`, backtick or comment
   and the analyzer resolves all of it; exactly one command runs wrangler (redirections and
   precommands removed), directly or after a plain runner (npx,
   pnpm [exec|dlx], yarn, bunx, bun x, npm exec; options -y, --yes, --); the wrangler options
   before the subcommand are known; and the target is explicitly non-production. Leading
   NAME=value words and the env loaders env, cross-env and dotenv[-cli] (with their options and
   `--`, also after a runner) are skipped; CLOUDFLARE_ENV=<env> counts as `--env <env>` when the
   command has no --env (--env wins: https://developers.cloudflare.com/workers/wrangler/
   system-environment-variables/), and a dotenv -e file or -c env with a production name counts
   as a production env. A command
   that uses only read-only text tools (echo, printf, grep, cat, head, tail,
   git log|show|diff|commit) passes. Tools that can run a command from their arguments (sed `e`,
   rg --pre, less `!`) are not on that list. Anything else is denied: the hook cannot read it.
3. Dynamic command name: a segment whose command name is built at run time (`$W`, `"$W"`,
   `$(...)`, a backtick, `$'\167rangler'`), or a prefix command, shell or eval with such a word.
   If its other words name a Cloudflare action (deploy, publish, rollback, secret
   put|delete|bulk, versions deploy, pages deploy, d1 ... --remote, r2|kv ... delete) with a
   production env or no env, the hook denies. An action with another env, a segment that names
   wrangler, or a segment with a run-time argument in a command that has a guarded word: ask.
   Other segments (`$EDITOR x`, `"$PYTHON" manage.py delete_stale`) pass.
4. Package scripts and script files: `<pm> run <script>` and the shorthand forms of npm, pnpm,
   yarn and bun (npm run|run-script|rum|urn, npm start|test|stop|restart, pnpm|yarn|bun
   <script> unless it is a built-in) resolve the script from package.json (the nearest one
   above the cwd and the git root, a `cd <dir>` before it), with its pre/post scripts and the
   arguments after it. Only the command word of each analyzed command counts (after NAME=value
   words, runners and env loaders): `git status -- npm run x` runs git. A `cd dir` changes the
   folder of the later commands of its subshell; `env -C dir` the folder of its command. An
   explicit target (--prefix/-C/--dir/--cwd, also after the script name
   for npm; a workspace selector -w/--workspace/--filter/yarn workspace that names packages)
   checks only that package's script; a selection of all workspaces, or a selector the guard
   cannot resolve, checks every package. The script body is checked as a command, up to
   MAX_DEPTH levels. A local file run by node, bun, deno, tsx, python, sh, bash and similar
   (also behind NAME=value, env, cross-env, dotenv, npx, bunx, pnpm exec, time, nohup) has one
   decision (file_reason): if its code and helpers name a wrangler deploy-class call, a fixed
   production env anywhere in the file or helper denies, whatever env the caller passes; the
   string literals of each line that names wrangler or a package manager (a call over several
   lines is joined) are checked as a command (a shell file: the line); a deploy-class file with
   no readable passing wrangler call is unresolved (stage 5).
   A JS/TS file that imports a function from a local module (one level) whose code names
   wrangler (for example `runWrangler(args)`) is a wrangler helper: each call line is checked as
   `wrangler <string literals of the call>`, plus a literal `--env X` that the helper adds itself.
   A package script body that the guard cannot read (stage 2) is unresolved (stage 5), not
   denied; an unreadable line in a script file stays a deny.
5. Unresolved: a script whose name has deploy, publish or rollback and that does not resolve to
   a readable non-production wrangler deploy (no readable package.json, no such script, a
   helper call without --env or with a run-time value, an unknown helper), and script calls
   deeper than MAX_DEPTH (also a script file at that depth: never a pass), and parts of a
   command that the analyzer cannot resolve (nesting deeper than its limit, an sh -c or eval body
   built at run time) when the text names wrangler, a guarded word, a package manager or a
   deploy-named word. If the command chain (the package-manager or file command, the script
   bodies) names a production env (PROD_ENVS), or a script file read in this check passes one
   to wrangler (string literals `'--env', 'production'`, `'--env=prod'`, a wrangler command
   string with `--env prod`, or CLOUDFLARE_ENV set to one), the hook denies. Otherwise it asks: the user
   approves by hand. The guard reads no project config, so a project production env with another
   name needs the ask rules that devkit setup writes.

Threat model: the guard stops mistakes of the agent in plain commands. It is not a sandbox
against deliberate obfuscation; the hard limits are the permission rules and CI.

The hook prints a "deny" or "ask" decision, or nothing. It never prints "allow". If the hook fails, it
prints nothing (fail open) and exits 0. Python 3 standard library only; each plugin is
installed on its own.
"""
import fnmatch
import json
import os
import re
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import shell_analyze  # noqa: E402  (generated copy of core/hooks/shell_analyze.py)

PROTECTED_BRANCHES = {"main", "master"}
PROD_ENVS = {"production", "prod", "prd", "live", "main", "master"}  # some projects name prod "main"
GUARDED_WORDS = {"deploy", "publish", "rollback", "secret", "delete", "versions", "pages", "restore"}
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
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=")
# Commands that run their arguments as another command (stage 3).
PREFIX_COMMANDS = {"sudo", "doas", "env", "exec", "command", "builtin", "nohup", "nice", "timeout",
                   "xargs", "eval", "time", "stdbuf", "cross-env", "dotenv", "npx", "bunx"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
# Stage 4. Docs: https://docs.npmjs.com/cli/v11/commands/npm-run (aliases run-script, rum, urn;
# pre/post scripts), https://pnpm.io/cli/run (`pnpm <script>` unless a built-in has the name;
# enablePrePostScripts defaults to true), https://yarnpkg.com/cli/run (`yarn <name>` falls back
# to `yarn run <name>` when no built-in matches), https://bun.com/docs/runtime (`bun <script>`
# unless a built-in has the name; pre/post scripts).
PMS = ("npm", "pnpm", "yarn", "bun")
MAX_DEPTH = 4            # levels of script-to-script and script-to-file calls
MAX_FILE = 512 * 1024    # bytes read from one script file
MAX_WALK, MAX_WALK_DEPTH = 400, 4   # folders visited for a workspace selection
DEPLOY_NAMES = {"deploy", "publish", "rollback"}
RUN_WORDS = {"npm": ("run", "run-script", "rum", "urn"), "pnpm": ("run", "run-script"),
             "yarn": ("run",), "bun": ("run",)}
LIFECYCLE = {"npm": {"start": "start", "test": "test", "t": "test", "tst": "test",
                     "stop": "stop", "restart": "restart"},
             "pnpm": {"start": "start", "test": "test", "t": "test", "tst": "test"},
             "yarn": {"start": "start", "test": "test"}, "bun": {}}
PM_VALUE_OPTIONS = {
    # npm: -C is the shorthand of --prefix (https://github.com/npm/cli/blob/latest/workspaces/
    # config/lib/definitions/definitions.js, `prefix` short 'C').
    "npm": {"-w", "--workspace", "--prefix", "-C", "--loglevel", "--registry", "--userconfig"},
    "pnpm": {"--filter", "-F", "-C", "--dir", "--loglevel", "--reporter"},
    "yarn": {"--cwd", "--mutex", "--modules-folder"},
    "bun": {"--cwd", "--filter", "-F", "--elide-lines", "--shell"},
}
DIR_OPTIONS = {"--prefix", "-C", "--dir", "--cwd"}
WORKSPACE_OPTIONS = {"-w", "--workspace", "--filter", "-F", "--workspaces", "-ws", "-r", "--recursive"}
# Options whose value selects packages (a name, a glob or a path); the others select every package.
SELECT_OPTIONS = {"-w", "--workspace", "--filter", "-F"}
# Built-in commands win over a same-named script in the shorthand form (npm has no shorthand).
_BUILTINS = {"install", "i", "add", "a", "remove", "rm", "uninstall", "update", "up", "upgrade",
             "link", "unlink", "publish", "pack", "init", "create", "exec", "dlx", "x", "why",
             "outdated", "list", "ls", "audit", "config", "cache", "info", "version", "import",
             "patch", "patch-commit", "rebuild", "prune", "login", "logout", "bin", "root", "help",
             "env", "setup", "store", "pm", "set", "constraints", "dedupe", "explain", "node",
             "plugin", "npm", "unplug", "workspace", "workspaces", "global", "licenses", "owner",
             "tag", "team", "search", "stage", "sdks", "autoclean", "check", "policies"}
# pnpm runs a same-named script instead of these built-ins (https://pnpm.io/scripts,
# "Built-in command and script name conflicts"); with no such script the built-in runs.
PNPM_SCRIPT_FIRST = {"clean", "purge", "setup", "deploy", "rebuild", "rb", "tasks"}
BUILTINS = {"npm": set(),
            "pnpm": _BUILTINS | {"deploy", "fetch", "server", "doctor", "approve-builds",
                                 "self-update", "ci", "clean", "cat-file", "cat-index", "find-hash"},
            "yarn": _BUILTINS,
            "bun": _BUILTINS | {"build", "repl", "test", "feedback", "completions"}}
INTERPRETERS = {"node", "bun", "tsx", "ts-node", "zx", "deno", "sh", "bash", "zsh", "dash", "ksh",
                "babel-node", "esno", "vite-node", "jiti", "python", "python3"}
INTERPRETER_VALUE_OPTIONS = {"-r", "--require", "--import", "--loader", "--env-file", "--conditions",
                             "-C", "--tsconfig", "-m", "-c", "-W", "-X"}
SHELL_EXTS = (".sh", ".bash", ".zsh")
SCRIPT_EXTS = (".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".py") + SHELL_EXTS
# Simple prefix commands before a script file (no options read).
FILE_PREFIXES = {"time", "nohup", "exec", "command"}
# Per hook run: the scripts and files being resolved (a cycle adds nothing new) and the count of
# readable non-production deploys seen.
STATE = {"active": set(), "clean_deploys": 0, "clean_calls": 0, "ask": [], "context": [], "files": []}
# Env loaders before wrangler: name -> options that take the next word as their value.
ENV_LOADERS = {"env": {"-u", "--unset", "-C", "--chdir"},
               "cross-env": set(),
               "dotenv": {"-e", "-v", "-p"}, "dotenv-cli": {"-e", "-v", "-p"}}
ENV_LOADER_FLAGS = {"env": {"-i", "-", "--ignore-environment", "-0", "--null", "-v", "--debug"},
                    "cross-env": set(),
                    "dotenv": {"-o", "--override", "--debug", "--no-expand", "--quiet"},
                    "dotenv-cli": {"-o", "--override", "--debug", "--no-expand", "--quiet"}}
LITERAL = re.compile(r"'((?:[^'\\]|\\.)*)'|\"((?:[^\"\\]|\\.)*)\"|`((?:[^`\\]|\\.)*)`")

ADVICE = (
    " This command is on the red list and needs the user's yes in chat."
    " Do not run it in another way. Continue with the independent work,"
    " and ask the user once at the end of the run."
)
UNREADABLE = "the guard cannot read this command; run it in a plain form"
# Docs: https://code.claude.com/docs/en/hooks (PreToolUse decision control: "ask" prompts the
# user; permissionDecisionReason is shown in the prompt).
ASK_TEXT = (
    "Red list check: the guard cannot resolve the target env of %s."
    " Approve only if this is not a production deploy."
)
ENV_FLAG = re.compile(r"(^|\s)(--env|-e)(\s|=|$)")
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


def analysis(text: str):
    """The shared shell analysis (shell_analyze.py) of a text."""
    return shell_analyze.analyze(text)


def primary_commands(an) -> list:
    """The commands as the shell runs them (no guesses after a precommand)."""
    return [c for c in an.commands if c.primary]


def full_words(cmd) -> list:
    """The words of a command with its VAR=value words in front (the shown segment)."""
    return list(cmd.assigns) + cmd.argv


def prog(word: str) -> str:
    return os.path.basename(word)


def mentions_wrangler(cmd) -> bool:
    return any("wrangler" in WORD.findall(t) for t in full_words(cmd))


def is_text_tool(cmd) -> bool:
    """A read-only text tool with no redirection (a redirection can write a file)."""
    if cmd.redirects:
        return False
    seg = cmd.argv
    name, nxt = prog(seg[0]), (seg[1] if len(seg) > 1 else "")
    return name in TEXT_TOOLS or (name == "git" and nxt in GIT_READ)


def is_wrangler(word: str) -> bool:
    """`wrangler`, a path to it, or `wrangler@<version>`."""
    return re.fullmatch(r"wrangler(@\S*)?", prog(word)) is not None


def is_prod_name(value: str) -> bool:
    """True if a name or a part of it (split on - _ .) is a production env name."""
    low = value.lower()
    return bool((set(re.split(r"[-_.]", low)) | {low}) & PROD_ENVS)


def env_loader(name: str, words: list, envs: list):
    """Skip an env loader (env, cross-env, dotenv) at words[0]; return the words after it, or
    None if an option is unclear. CLOUDFLARE_ENV values go to envs; a dotenv file or -c env with
    a production name adds "production"."""
    value_opts, flags, k = ENV_LOADERS[name], ENV_LOADER_FLAGS[name], 1
    while k < len(words):
        w = words[k]
        opt, eq, val = w.partition("=")
        if w == "--":
            return words[k + 1:]
        if ASSIGNMENT.match(w) and name in ("env", "cross-env"):
            if w.split("=", 1)[0].rstrip("+") == "CLOUDFLARE_ENV":
                envs.append(w.split("=", 1)[1])
        elif not w.startswith("-") or (w == "-" and name != "env"):
            return words[k:]
        elif w in flags:
            pass
        elif name.startswith("dotenv") and opt == "-c":
            if not eq:
                nxt = words[k + 1] if k + 1 < len(words) else "-"
                if not nxt.startswith("-") and not is_wrangler(nxt) and prog(nxt) not in RUNNERS:
                    k, val = k + 1, nxt
                else:
                    val = ""
            if val and is_prod_name(val):
                envs.append("production")
        elif opt in value_opts:
            if not eq:
                if k + 1 >= len(words):
                    return None
                k, val = k + 1, words[k + 1]
            if opt == "-e" and is_prod_name(os.path.basename(val)):
                envs.append("production")
            elif opt == "-v" and val.split("=", 1)[0] == "CLOUDFLARE_ENV":
                envs.append(val.split("=", 1)[1] if "=" in val else "")
        else:
            return None   # -S (a split string) or an unknown option
        k += 1
    return []


def strip_prefix(words: list, envs: list, stop=frozenset(), prefixes=frozenset()):
    """The words after leading shell keywords, NAME=value words, plain runners, env loaders
    and the `prefixes` commands, or None if the shape is not plain. A word in `stop` ends the
    scan. CLOUDFLARE_ENV values go to envs."""
    for _ in range(8):
        while words and words[0] in SHELL_KEYWORDS:
            words = words[1:]
        while words and ASSIGNMENT.match(words[0]):
            if words[0].split("=", 1)[0].rstrip("+") == "CLOUDFLARE_ENV":
                envs.append(words[0].split("=", 1)[1])
            words = words[1:]
        name = prog(words[0]) if words else ""
        if name in stop:
            break
        if name in prefixes:
            words = words[1:]
            continue
        if name in RUNNERS:
            i = 1
            if i < len(words) and words[i] in RUNNERS[name]:
                i += 1
            elif RUNNERS[name] and name in ("bun", "npm"):
                return None
            while i < len(words) and words[i] in RUNNER_OPTIONS:
                i += 1
            words = words[i:]
            if words and prog(words[0]) in RUNNERS:
                return None   # a runner of a runner: not a plain shape
            continue
        if name in ENV_LOADERS:
            words = env_loader(name, words, envs)
            if words is None:
                return None
            continue
        break
    return words


def wrangler_args(cmd):
    """The wrangler arguments, or None if the shape is not plain. The analyzer removed
    redirections, env and its options; leading NAME=value words (also those after env), plain
    runners and env loaders are skipped. A CLOUDFLARE_ENV value becomes `--env <value>` when
    the arguments have no --env (--env wins)."""
    envs = []
    words = strip_prefix(full_words(cmd), envs)
    if not words or not is_wrangler(words[0]):
        return None
    args = words[1:]
    if envs and not any(ALIASES.get(a.partition("=")[0], a.partition("=")[0]) == "--env"
                        for a in args):
        args += ["--env", envs[-1]]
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


def check_command(command: str, cwd: str = "", depth: int = 0, skip_wrangler: bool = False,
                  indirect: bool = True) -> str:
    """Return the deny reason for a command, or "". skip_wrangler: stages 1 and 2 were done.
    indirect False: no stage 4 (the caller checks scripts and files of a larger text)."""
    reason = "" if skip_wrangler else check_wrangler(command)
    if reason:
        return reason
    text = command.replace("\\\r\n", "").replace("\\\n", "")
    an = analysis(command)
    if "wrangler" not in words_of(text) and any(mentions_wrangler(c) for c in an.commands):
        return UNREADABLE   # quoting ($'\167rangler') builds the word wrangler
    reason = dynamic_name(an, words_of(text))
    if reason:
        return reason
    reason = unresolved_parts(an, text)
    if reason or not indirect:
        return reason
    return indirect_reason(an, cwd, depth)


def unresolved_parts(an, text: str) -> str:
    """Parts of the text that the analyzer cannot resolve (nesting deeper than its limit, an
    sh -c or eval body built at run time, a command inside arithmetic, ...). If the text names
    wrangler, a guarded word, a package manager or a deploy-named word: unresolved (deny with a
    production name, else ask). An open quote: the shell does not run the command."""
    reasons = [r for r in an.unresolved if not r.startswith(shell_analyze.UNTERMINATED)]
    if not reasons:
        return ""
    words = words_of(text)
    if not (words & ({"wrangler", "d1"} | GUARDED_WORDS | set(PMS)) or any(deploy_named(w) for w in words)):
        return ""
    STATE["context"].append(text)
    try:
        return unresolved("`%s` (%s)" % (text.strip(), reasons[0]))
    finally:
        STATE["context"].pop()


def check_wrangler(command: str) -> str:
    """Stages 1 and 2: a wrangler command in the text."""
    text = command.replace("\\\r\n", "").replace("\\\n", "")
    words = words_of(text)
    if "wrangler" in words and has_escape(text):
        return UNREADABLE
    if not is_guarded(words):
        return ""
    if UNSAFE.search(text) or COMMENT.search(mask(text)):
        return UNREADABLE
    an = analysis(text)
    if an.unresolved:
        return UNREADABLE
    segs = primary_commands(an)
    if all(is_text_tool(s) for s in segs):
        return ""
    runs = [s for s in segs if mentions_wrangler(s)]
    args = wrangler_args(runs[0]) if len(runs) == 1 else None
    parsed = parse_args(args) if args is not None else None
    if parsed is None:
        return UNREADABLE
    reason = red_list_reason(*parsed)
    if not reason:
        STATE["clean_calls"] += 1     # a readable guarded call that passes (see file_reason)
    if not reason and set(parsed[0][:2]) & DEPLOY_NAMES:
        STATE["clean_deploys"] += 1   # a readable non-production deploy (see script_reason)
    return reason


# ---- stage 3: dynamic command names ---------------------------------------

def is_dynamic(word: str) -> bool:
    return "$" in word or "`" in word


def cf_action(words: list) -> bool:
    """True if the words name a Cloudflare action (see stage 3). Words after `--` are
    arguments of the program, not its command path."""
    if "--" in words:
        words = words[:words.index("--")]
    pos = [w.lower() for w in words if not w.startswith("-")]
    if set(pos) & DEPLOY_NAMES or any(":" in w and deploy_named(w) for w in pos):
        return True   # `deploy`, or a script name such as deploy:main
    if any(w == "secret" and k + 1 < len(pos) and pos[k + 1] in SECRET_ACTIONS
           for k, w in enumerate(pos)):
        return True
    if "d1" in pos and any(w.partition("=")[0] == "--remote" for w in words):
        return True
    return bool({"r2", "kv"} & set(pos)) and "delete" in pos


def segment_envs(seg: list) -> list:
    """The --env, -e, --branch and CLOUDFLARE_ENV values in a segment."""
    envs = []
    for k, w in enumerate(seg):
        name, eq, val = w.partition("=")
        if name in ("--env", "-e", "--branch"):
            envs.append(val if eq else (seg[k + 1] if k + 1 < len(seg) else ""))
        elif name == "CLOUDFLARE_ENV" and eq:
            envs.append(val)
        elif ":" in w and not w.startswith("-") and deploy_named(w):
            # a script name such as deploy:main or deploy:dev names its env
            parts = [x for x in re.split(r"[^a-z0-9]+", w.lower()) if x and x not in DEPLOY_NAMES]
            if parts:
                envs.append("-".join(parts))
    return envs


def dynamic_name(an, words: set) -> str:
    """Stage 3: the deny reason for a command with a command name built at run time, or "".
    An unclear case is recorded for "ask" (unresolved)."""
    for cmd in primary_commands(an):
        seg, dyn = full_words(cmd), [False] * len(cmd.assigns) + cmd.dynamic
        i = len(cmd.assigns)
        if dyn[i]:
            rest = seg[i + 1:]
        elif prog(seg[i]) in PREFIX_COMMANDS | SHELLS and any(dyn[i + 1:]):
            rest = seg[i + 1:]
        else:
            continue
        rest = [x for t in rest for x in t.split()]   # eval "$W publish": the words of the string
        shown = " ".join(seg)
        if cf_action(rest):
            envs = segment_envs(seg)
            if not envs or any(v and not is_dynamic(v) and is_prod_name(v) for v in envs):
                return UNREADABLE + " (a command name built at run time runs a Cloudflare action %s)" % (
                    "for a production env" if envs else "without --env")
        elif not ("wrangler" in words_of(" ".join(rest)) or (
                any(is_dynamic(t) for t in rest) and words & (GUARDED_WORDS | {"d1"}))):
            continue   # does not look like wrangler: `$EDITOR x`, `"$PYTHON" manage.py ...`
        STATE["context"].append(shown)
        try:
            reason = unresolved("`%s` (a command name built at run time)" % shown)
        finally:
            STATE["context"].pop()
        if reason:
            return reason
    return ""


# ---- stage 4: package scripts and script files ------------------------------

def read_json(path: str):
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def read_text(path: str) -> str:
    try:
        with open(path, errors="replace") as f:
            return f.read(MAX_FILE)
    except Exception:
        return ""


def git_root(cwd: str) -> str:
    d = cwd
    while True:
        if os.path.exists(os.path.join(d, ".git")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return ""
        d = parent


def all_packages(top: str) -> list:
    """Folders with a package.json under top (no node_modules or hidden folders; bounded)."""
    found, seen = [], 0
    for base, subdirs, files in os.walk(top):
        seen += 1
        if seen > MAX_WALK:
            break
        deep = base[len(top):].count(os.sep) >= MAX_WALK_DEPTH
        subdirs[:] = [] if deep else [s for s in subdirs if s != "node_modules" and not s.startswith(".")]
        if "package.json" in files:
            found.append(base)
    return found


def select_packages(top: str, cwd: str, selectors: list):
    """The package folders that workspace selectors name (npm -w <name|path>, pnpm/bun --filter
    <name glob|./path|{path}>, yarn workspace <name>), or None if a selector is not plain (a
    dependency selector `...`/`^`, an exclusion `!`, a run-time value) or names no package."""
    pkgs, out = all_packages(top), []
    for sel in selectors:
        if not sel or is_dynamic(sel) or "..." in sel or "^" in sel or sel.startswith("!"):
            return None
        if sel.startswith("{") and sel.endswith("}"):
            sel = sel[1:-1]
        found = []
        if sel.startswith((".", "/")) or "/" in sel and not sel.startswith("@"):
            for base in (cwd, top):
                pat = os.path.normpath(os.path.join(base, sel))
                found += [d for d in pkgs if fnmatch.fnmatchcase(d, pat)]
        else:
            for d in pkgs:
                name = (read_json(os.path.join(d, "package.json")) or {}).get("name")
                if (isinstance(name, str) and fnmatch.fnmatchcase(name, sel)) or (
                        fnmatch.fnmatchcase(os.path.basename(d), sel)):
                    found.append(d)
        if not found:
            return None
        out += [d for d in found if d not in out]
    return out


def package_dirs(cwd: str, call) -> list:
    """Folders whose package.json can hold the script. An explicit target (a --prefix/-C/--dir/
    --cwd folder, a workspace selector that names packages) gives only those packages. Else:
    the nearest package above the cwd and the git root, plus every package for a selection of
    all workspaces or a selector that the guard cannot resolve."""
    _, _, extra, selectors, every = call[:5]
    if not cwd or not os.path.isabs(cwd):
        return []
    root = git_root(cwd)
    if any(is_dynamic(d) for d in extra):
        extra, every = [], True
    bases = [os.path.normpath(os.path.join(cwd, d)) for d in extra]
    if selectors:
        picked = select_packages(bases[-1] if bases else (root or cwd), cwd, selectors)
        if picked is not None:
            return picked
        every = True
    elif bases and not every:
        return bases
    dirs = list(bases)
    d = cwd
    while True:
        if os.path.isfile(os.path.join(d, "package.json")):
            dirs.append(d)
            break
        parent = os.path.dirname(d)
        if parent == d or d == root:
            break
        d = parent
    if root:
        dirs.append(root)
    if every:
        dirs.extend(all_packages(root or cwd))
    out = []
    for d in dirs:
        if d not in out:
            out.append(d)
    return out


def looks_like_file(word: str) -> bool:
    return "/" in word or word.endswith(SCRIPT_EXTS)


def pm_option(words: list, j: int, value_opts: set, dirs: list, selectors: list):
    """Read the package-manager option at words[j]; return (next index, every package)."""
    name, eq, val = words[j].partition("=")
    if name in value_opts and not eq and j + 1 < len(words):
        val = words[j + 1]
        j += 1
    if name in DIR_OPTIONS:
        dirs.append(val)
    elif name in SELECT_OPTIONS and name in value_opts:
        selectors.append(val)
    return j + 1, name in WORKSPACE_OPTIONS and name not in value_opts


def pm_options(words: list, j: int, value_opts: set, dirs: list, selectors: list):
    """Skip the options at words[j:]; return (next index, every package)."""
    every = False
    while j < len(words) and words[j].startswith("-") and words[j] != "--":
        j, more = pm_option(words, j, value_opts, dirs, selectors)
        every = every or more
    return j, every


def pm_call(words: list):
    """(script, args, dirs, selectors, every) for a package-manager script run, or None.
    npm reads its own options anywhere before `--`, also after the script name (npm-run docs:
    https://docs.npmjs.com/cli/v11/commands/npm-run, "Use -- to pass --prefixed flags ... which
    would otherwise be parsed by npm"). pnpm, yarn and bun pass options after the script name to
    the script (https://pnpm.io/cli/run "Options"; https://bun.com/docs/cli/run "bun [bun flags]
    run <script> [script flags]"; https://yarnpkg.com/cli/run)."""
    pm = prog(words[0])
    value_opts = PM_VALUE_OPTIONS[pm]
    dirs, selectors, builtin = [], [], False
    i, every = pm_options(words, 1, value_opts, dirs, selectors)
    if i >= len(words):
        return None
    first, after = words[i], words[i + 1:]
    if pm == "yarn" and first == "workspace":
        if len(after) < 2:
            return None
        selectors.append(after[0])
        first, after = after[1], after[2:]
    elif pm == "yarn" and first == "workspaces":
        if "run" not in after:
            return None
        every, first, after = True, "run", after[after.index("run") + 1:]
    if first in RUN_WORDS[pm]:
        j, more = pm_options(after, 0, value_opts, dirs, selectors)
        every = every or more
        if j >= len(after):
            return None
        script, args = after[j], after[j + 1:]
    elif first in LIFECYCLE[pm]:
        script, args = LIFECYCLE[pm][first], after
    elif pm == "pnpm" and first in PNPM_SCRIPT_FIRST:
        script, args, builtin = first, after, True
    elif pm != "npm" and first not in BUILTINS[pm] and not first.startswith("-"):
        script, args = first, after
    else:
        return None
    if looks_like_file(script) and pm in ("bun", "yarn"):
        return None   # bun runs a file; yarn changes folder
    if pm == "npm":
        # npm passes positional words and the words after `--`; options before `--` are npm's.
        kept, k = [], 0
        while k < len(args):
            a = args[k]
            if a == "--":
                kept.extend(args[k + 1:])
                break
            if a.startswith("-"):
                k, more = pm_option(args, k, value_opts, dirs, selectors)
                every = every or more
                continue
            kept.append(a)
            k += 1
        args = kept
    elif args and args[0] == "--":
        args = args[1:]
    return script, args, dirs, selectors, every, builtin


def _nearest(d: str, find):
    """The first non-None find(folder) from d up to its git root (or the file system root)."""
    root = git_root(d)
    while True:
        found = find(d)
        if found is not None:
            return found
        parent = os.path.dirname(d)
        if parent == d or d == root:
            return None
        d = parent


PNPM_PRE_POST_NPMRC = re.compile(r"^\s*enable-pre-post-scripts\s*=\s*(\S+)", re.M)
PNPM_PRE_POST_YAML = re.compile(r"^enablePrePostScripts\s*:\s*(\S+)", re.M)


def runs_pre_post(pm: str, d: str) -> bool:
    """True if the package manager runs pre<script> and post<script> for a script in d.
    npm: yes (https://docs.npmjs.com/cli/v11/using-npm/scripts#pre--post-scripts). bun: yes
    (https://bun.com/docs/cli/run, "bun run clean runs preclean and postclean"). pnpm: yes
    unless enablePrePostScripts is false (default true, https://pnpm.io/settings/other#
    enableprepostscripts; .npmrc enable-pre-post-scripts or pnpm-workspace.yaml). Yarn 2+
    (Berry): no (https://yarnpkg.com/advanced/lifecycle-scripts); Yarn 1: yes
    (https://classic.yarnpkg.com/lang/en/docs/cli/run/). Yarn is Berry when packageManager
    names yarn@2 or later or a .yarnrc.yml exists; an unknown version counts as Yarn 1
    (fail toward blocking)."""
    if pm == "pnpm":
        def setting(folder):
            for name, rx in ((".npmrc", PNPM_PRE_POST_NPMRC), ("pnpm-workspace.yaml", PNPM_PRE_POST_YAML)):
                m = rx.search(read_text(os.path.join(folder, name)))
                if m:
                    return m.group(1).strip("'\"").lower() not in FALSE_VALUES
            return None
        found = _nearest(d, setting)
        return True if found is None else found
    if pm == "yarn":
        def berry(folder):
            manager = (read_json(os.path.join(folder, "package.json")) or {}).get("packageManager")
            m = re.match(r"yarn@(\d+)", manager) if isinstance(manager, str) else None
            if m:
                return int(m.group(1)) >= 2
            return True if os.path.isfile(os.path.join(folder, ".yarnrc.yml")) else None
        return not _nearest(d, berry)
    return True


def script_names(pm: str, script: str, d: str) -> list:
    if runs_pre_post(pm, d):
        return ["pre" + script, script, "post" + script]
    return [script]


def find_scripts(call, cwd: str):
    """(folder, scripts dict) for each package.json that has the script."""
    script = call[0]
    for d in package_dirs(cwd, call):
        scripts = (read_json(os.path.join(d, "package.json")) or {}).get("scripts")
        if isinstance(scripts, dict) and isinstance(scripts.get(script), str):
            yield d, scripts


def script_reason(pm: str, call, cwd: str, depth: int) -> str:
    script, args = call[0], call[1]
    label = "%s script `%s`" % (pm, script)
    if depth >= MAX_DEPTH:
        return unresolved("%s (script calls nest deeper than %d levels)" % (label, MAX_DEPTH))
    found, before = False, STATE["clean_deploys"]
    for d, scripts in find_scripts(call, cwd):
        found = True
        key = ("script", d, script)
        if key in STATE["active"]:
            continue   # a cycle: this script is already being checked
        STATE["active"].add(key)
        try:
            for name in script_names(pm, script, d):
                body = scripts.get(name)
                if not isinstance(body, str):
                    continue
                if name == script and args:
                    body += " " + " ".join(shlex.quote(a) for a in args)
                reason = check_wrangler(body)
                if reason == UNREADABLE:
                    # a body the guard cannot read: ask, or deny if it names a production env
                    STATE["context"].append(body)
                    try:
                        reason = unresolved("%s (the guard cannot read `%s`)" % (label, body))
                    finally:
                        STATE["context"].pop()
                    if reason:
                        return reason
                reason = reason or check_command(body, d, depth + 1, skip_wrangler=True)
                if reason:
                    return "%s via %s" % (reason, label)
        finally:
            STATE["active"].discard(key)
    if not found and call[5]:
        return ""     # pnpm: no script of this name, so the built-in command runs
    if deploy_named(script) and STATE["clean_deploys"] == before:
        why = ("it does not run a non-production wrangler deploy that the guard can read" if found
               else "no readable package.json has this script")
        return unresolved("%s (%s)" % (label, why))
    return ""


def unresolved(why: str) -> str:
    """A command the guard cannot resolve: deny if the command chain names a production env,
    else record it for an "ask" decision and return ""."""
    words = set()
    for text in STATE["context"]:
        words |= set(re.split(r"[^a-z0-9]+", text.lower()))
    if words & PROD_ENVS:
        return UNREADABLE + " (%s; the command names a production env)" % why
    for path in STATE["files"]:
        if file_prod_env(path):
            return UNREADABLE + " (%s; %s passes a production env to wrangler)" % (
                why, os.path.basename(path))
    if why not in STATE["ask"]:
        STATE["ask"].append(why)
    return ""


ENV_IN_TEXT = re.compile(r"(?:^|\s)--env(?:=|\s+)([^\s'\"`]+)")
CF_ENV_SET = re.compile(r"CLOUDFLARE_ENV['\"]?\s*[:=]\s*['\"`]?([\w.-]+)")


def hash_comments(path: str) -> bool:
    """True for a file whose comments start with `#` (shell, Python)."""
    return path.endswith(SHELL_EXTS + (".py",))


def file_prod_env(path: str) -> bool:
    """True if a script file read in this check passes a production env to wrangler: string
    literals `'--env', 'prod'` or `'--env=prod'`, a literal wrangler command with `--env prod`,
    or CLOUDFLARE_ENV set to a production name (comments removed)."""
    return text_prod_env(read_text(path), path.endswith(SHELL_EXTS), hash_comments(path))


def text_prod_env(text: str, shell: bool = False, hashes: bool = False) -> bool:
    """file_prod_env for a text (a file or a helper body)."""
    code = "\n".join(code_lines(text, shell or hashes))
    lits = literals(code)
    for k, lit in enumerate(lits):
        if lit == "--env" and k + 1 < len(lits) and is_prod_name(lits[k + 1]):
            return True
        if lit.startswith("--env=") and is_prod_name(lit[len("--env="):]):
            return True
        if "wrangler" in WORD.findall(lit) and any(is_prod_name(v) for v in ENV_IN_TEXT.findall(lit)):
            return True
    if shell and any("wrangler" in WORD.findall(line) and any(is_prod_name(v) for v in ENV_IN_TEXT.findall(line))
                     for line in code.splitlines()):
        return True
    return any(is_prod_name(v) for v in CF_ENV_SET.findall(code))


# ---- wrangler helpers in local modules (one import level) -------------------

JS_EXTS = (".js", ".mjs", ".cjs", ".ts", ".mts", ".cts", ".jsx", ".tsx")
IMPORT_NAMED = re.compile(r"\bimport\s+(?:type\s+)?(?:[A-Za-z_$][\w$]*\s*,\s*)?\{([^}]*)\}\s*from\s*['\"](\.{1,2}/[^'\"]+)['\"]")
REQUIRE_NAMED = re.compile(r"\b(?:const|let|var)\s*\{([^}]*)\}\s*=\s*require\(\s*['\"](\.{1,2}/[^'\"]+)['\"]\s*\)")
TOP_LEVEL = re.compile(r"^(export\s|function\s|async\s|const\s|let\s|var\s|class\s|import\s)")


def module_path(base: str, spec: str) -> str:
    """The file of a relative import, or ""."""
    path = os.path.normpath(os.path.join(os.path.dirname(base), spec))
    stem, ext = os.path.splitext(path)
    cands = [path] + [path + e for e in JS_EXTS] + [os.path.join(path, "index" + e) for e in JS_EXTS]
    if ext in JS_EXTS:
        cands += [stem + e for e in JS_EXTS]   # TS: './x.js' is x.ts
    return next((c for c in cands if os.path.isfile(c)), "")


def helper_body(text: str, name: str) -> str:
    """The code of a top-level function `name` (to the next top-level statement), or ""."""
    lines = text.splitlines()
    start = re.compile(r"^(export\s+)?(default\s+)?(async\s+)?(function\s*\*?\s*%s\s*\(|(const|let|var)\s+%s\s*=)"
                       % (re.escape(name), re.escape(name)))
    for i, line in enumerate(lines):
        if start.match(line):
            end = next((j for j in range(i + 1, len(lines)) if TOP_LEVEL.match(lines[j])), len(lines))
            return "\n".join(code_lines("\n".join(lines[i:end]), False))
    return ""


def literals(text: str) -> list:
    return [next(g for g in m.groups() if g is not None) for m in LITERAL.finditer(text)]


def wrangler_helpers(path: str, text: str) -> dict:
    """Local names of imported functions whose code names wrangler -> (the env that the helper
    adds itself ("" if none), the helper code)."""
    helpers = {}
    code = "\n".join(code_lines(text, False))
    for pattern in (IMPORT_NAMED, REQUIRE_NAMED):
        for m in pattern.finditer(code):
            target = module_path(path, m.group(2))
            if not target or target == path:
                continue
            mod = read_text(target)
            for item in m.group(1).split(","):
                parts = re.split(r"\s+as\s+|\s*:\s*", item.strip())
                orig, local = parts[0].strip(), parts[-1].strip()
                if not re.fullmatch(r"[A-Za-z_$][\w$]*", orig or "-") or orig == "type":
                    continue
                body = helper_body(mod, orig)
                if "wrangler" not in WORD.findall(body):
                    continue
                lits, env = literals(body), ""
                for k, lit in enumerate(lits):
                    if lit in ("--env", "-e") and k + 1 < len(lits):
                        env = lits[k + 1]
                    elif lit.startswith("--env="):
                        env = lit[len("--env="):]
                helpers[local] = (env, body)
    return helpers


def helper_reason(line: str, helpers: dict, label: str) -> str:
    """Check each helper call on a line as `wrangler <string literals after the call>`."""
    for name, (env, _) in helpers.items():
        m = re.search(r"(?<![\w$.])%s\s*\(" % re.escape(name), line)
        if not m:
            continue
        cmd = "wrangler " + " ".join(literals(line[m.end():]))
        # a production env that the helper adds itself wins over the caller's env
        if env and (not ENV_FLAG.search(cmd) or is_prod_name(env)):
            cmd += " --env " + shlex.quote(env)
        reason = check_wrangler(cmd)
        if not reason:
            continue
        if reason == UNREADABLE or not ENV_FLAG.search(cmd):
            reason = unresolved("%s: %s(...) without a readable --env" % (label, name))
        if reason:
            return "%s in %s" % (reason, label)
    return ""


def deploy_named(name: str) -> bool:
    return bool(set(re.split(r"[^a-z0-9]+", name.lower())) & DEPLOY_NAMES)


def script_file(words: list, cwd: str) -> str:
    """The local file that the command runs (node x.mjs, bash x.sh, python x.py, ./x.sh), also
    behind the wrappers that the guard strips (NAME=value, env, cross-env, dotenv, npx, bunx,
    pnpm exec, time, nohup, exec, command), or "". If the wrappers are not plain, the first
    interpreter word starts the command (fail toward checking the file)."""
    tries = [strip_prefix(words, [], stop=INTERPRETERS, prefixes=FILE_PREFIXES)]
    k = next((k for k, w in enumerate(words) if prog(w) in INTERPRETERS), None)
    if tries[0] is None and k is not None:
        tries.append(words[k:])
    for t in tries:
        path = script_file_of(t, cwd) if t else ""
        if path:
            return path
    return ""


def script_file_of(words: list, cwd: str) -> str:
    """script_file for words that start with the interpreter or the file."""
    target = ""
    if prog(words[0]) in INTERPRETERS:
        rest = words[1:]
        k = 0
        while k < len(rest):
            w = rest[k]
            if w in ("run",) and prog(words[0]) in ("bun", "deno") and k == 0:
                k += 1
                continue
            if w.startswith("-"):
                if w in INTERPRETER_VALUE_OPTIONS:
                    k += 1
                k += 1
                continue
            target = w
            break
    elif words[0].endswith(SCRIPT_EXTS) or words[0].startswith(("./", "../")):
        target = words[0]
    if not target or not cwd or is_dynamic(target):
        return ""
    path = os.path.normpath(os.path.join(cwd, target))
    if not os.path.isfile(path):
        return ""
    if prog(words[0]) not in INTERPRETERS and not path.endswith(SCRIPT_EXTS) and not os.access(path, os.X_OK):
        return ""
    return path


def code_lines(text: str, shell: bool):
    """The lines of a script file without comment lines."""
    in_block = False
    for line in text.splitlines():
        s = line.strip()
        if shell:
            if not s.startswith("#"):
                yield line
            continue
        if in_block:
            if "*/" in s:
                in_block = False
            continue
        if s.startswith("/*"):
            in_block = "*/" not in s
            continue
        if not s.startswith(("//", "*", "#!")):
            yield line


ENV_NO_VALUE = re.compile(r"(^|\s)(--env|-e)\s*($|\s-)")
SHELL_WRANGLER = re.compile(r"(^|[\s;&|(])(\S*/)?wrangler(@\S*)?(\s|$)")


def is_deploy_class(code: str, shell: bool, helpers: dict) -> bool:
    """True if code (no comments) calls wrangler with a guarded word (is_guarded): a shell line
    that runs wrangler; in other code, a string literal with a `wrangler` command word (not
    `wrangler.json`) or a call of a wrangler helper, and a guarded word in the string literals
    of the code or the helpers. Messages and file names alone do not count."""
    if shell:
        return any(SHELL_WRANGLER.search(line) and is_guarded(words_of(line))
                   for line in code.splitlines())
    lits = literals(code)
    called = any(re.search(r"(?<![\w$.])%s\s*\(" % re.escape(n), code) for n in helpers)
    if not called and not any(is_wrangler(t) for lit in lits for t in lit.split()):
        return False
    words = {"wrangler"}
    for lit in lits + [x for _, body in helpers.items() for x in literals(body[1])]:
        words |= set(WORD.findall(lit))
    return is_guarded(words)


def paren_balance(line: str) -> int:
    """Open minus closed parentheses outside string literals."""
    code = LITERAL.sub("", line)
    return code.count("(") - code.count(")")


def file_reason(path: str, cwd: str, depth: int) -> str:
    """The one decision for a local script file, however it is started (see stage 4). The
    commands run in the cwd of the command that started the file.
    1. Deploy class: the code (no comments) and its wrangler helpers name wrangler and a guarded
       word (is_guarded). Then a fixed production env anywhere in the file or a helper
       (file_prod_env) denies, whatever env the caller passes.
    2. Each line (a call that spans lines is joined until its parentheses close) is checked:
       string literals as a command, helper calls as `wrangler <literals>`.
    3. A deploy-class or deploy-named file with no readable passing wrangler call is
       unresolved: ask (deny if the chain names a production env)."""
    key = ("file", path)
    if key in STATE["active"]:
        return ""   # a cycle: this file is already being checked
    if path not in STATE["files"]:
        STATE["files"].append(path)   # unresolved() reads it for a production env
    if depth >= MAX_DEPTH:
        return unresolved("%s (script calls nest deeper than %d levels)" % (
            os.path.basename(path), MAX_DEPTH))
    text = read_text(path)
    watch = {"wrangler"} | set(PMS)
    first = text.split("\n", 1)[0]
    shell = path.endswith(SHELL_EXTS) or (
        first.startswith("#!") and re.search(r"\b(ba|z|da|k)?sh\b", first) is not None)
    hashes = shell or hash_comments(path) or (first.startswith("#!") and "python" in first)
    helpers = {} if hashes else wrangler_helpers(path, text)
    label = os.path.basename(path)
    if shell:
        text = text.replace("\\\r\n", " ").replace("\\\n", " ")
    lines = list(code_lines(text, hashes))
    code = "\n".join(lines)
    scope = words_of(code)
    for _, body in helpers.values():
        scope |= words_of(body)
    deploy_class = is_deploy_class(code, shell, helpers)
    if deploy_class and (text_prod_env(text, shell, hashes) or any(
            (env and is_prod_name(env)) or text_prod_env(body) for env, body in helpers.values())):
        return "production deploy (%s passes a production env to wrangler)" % label
    if not scope & watch and not helpers and not deploy_named(label):
        return ""
    before, calls = STATE["clean_deploys"], STATE["clean_calls"]
    STATE["active"].add(key)
    try:
        i = 0
        while i < len(lines):
            line = lines[i]
            i += 1
            calls_helper = any(re.search(r"(?<![\w$.])%s\s*\(" % re.escape(n), line) for n in helpers)
            if not shell and ("wrangler" in WORD.findall(line) or calls_helper):
                bal, n = paren_balance(line), 0
                while bal > 0 and i < len(lines) and n < 40:
                    line += "\n" + lines[i]
                    bal += paren_balance(lines[i])
                    i, n = i + 1, n + 1
            if helpers:
                reason = helper_reason(line, helpers, label)
                if reason:
                    return reason
            if not set(WORD.findall(line)) & watch:
                continue
            if shell:
                cmd = line
            else:
                cmd = " ".join(next(g for g in m.groups() if g is not None) for m in LITERAL.finditer(line))
            if not cmd.strip():
                continue
            reason = check_command(cmd, cwd, depth + 1, indirect=not shell)
            if reason and not shell and ENV_NO_VALUE.search(cmd):
                # `--env` without a literal value: the code sets the env at run time
                reason = unresolved("%s: a wrangler call whose --env is set at run time" % label)
            if reason:
                return "%s in %s" % (reason, label)
        if shell:
            # package scripts and files of the whole file: a `cd` changes later lines
            reason = indirect_reason(analysis(code), cwd, depth + 1)
            if reason:
                return "%s in %s" % (reason, label)
    finally:
        STATE["active"].discard(key)
    if (deploy_named(label) and STATE["clean_deploys"] == before) or (
            deploy_class and STATE["clean_calls"] == calls):
        return unresolved("%s (it does not run a non-production wrangler call that the guard can read)" % label)
    return ""


def command_cwd(cwds: dict, cmd, cwd: str) -> str:
    """The folder of a command: the cwd that the last `cd` of its scope (or an enclosing scope)
    set, then the `env -C` folders of its wrappers. "" when a folder is built at run time."""
    scope = cmd.scope
    while scope not in cwds:
        scope = scope[:-1]
    base = cwds[scope]
    for d in cmd.chdir:
        base = "" if d is None or not base else os.path.normpath(
            os.path.join(base, os.path.expanduser(d)))
    return base


def indirect_reason(an, cwd: str, depth: int) -> str:
    """Package scripts and script files in the analyzed commands (sh -c, bash -c, eval and
    env -S bodies are commands of the analysis too). A `cd` changes the folder of the later
    commands of its scope; `env -C dir` the folder of its command."""
    cwds = {(): cwd}
    for cmd in an.commands:
        if is_text_tool(cmd):
            continue
        here = command_cwd(cwds, cmd, cwd)
        words = cmd.argv
        if cmd.primary and prog(words[0]) == "cd":
            target = words[1] if len(words) > 1 else "~"
            cwds[cmd.scope] = "" if cmd.dynamic[1:2] == [True] or not here else os.path.normpath(
                os.path.join(here, os.path.expanduser(target)))
            continue
        STATE["context"].append(" ".join(full_words(cmd)))
        try:
            reason = run_reason(words, here, depth)
        finally:
            STATE["context"].pop()
        if reason:
            return reason
    return ""


def run_reason(words: list, cwd: str, depth: int) -> str:
    """A package-manager script run or a local script file in one command. Only the command
    word counts (after NAME=value words, runners and env loaders): `git status -- npm run x`
    runs git."""
    plain = strip_prefix(words, [], stop=set(PMS))
    if plain and prog(plain[0]) in PMS:
        call = pm_call(plain)
        if call:
            reason = script_reason(prog(plain[0]), call, cwd, depth)
            if reason:
                return reason
    path = script_file(words, cwd)
    if path:
        return file_reason(path, cwd, depth)
    return ""


def decide(event: dict) -> dict:
    """Return the hook output for an event, or {} to allow."""
    if event.get("tool_name") != "Bash":
        return {}
    command = (event.get("tool_input") or {}).get("command") or ""
    cwd = event.get("cwd")
    STATE.update(active=set(), clean_deploys=0, clean_calls=0, ask=[], context=[], files=[])
    reason = check_command(command, cwd if isinstance(cwd, str) else "") if command.strip() else ""
    if not reason and STATE["ask"]:
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "ask",
                "permissionDecisionReason": ASK_TEXT % "; ".join(STATE["ask"]),
            }
        }
    if not reason:
        return {}
    advice = UNREADABLE_ADVICE if reason.startswith(UNREADABLE) else ADVICE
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

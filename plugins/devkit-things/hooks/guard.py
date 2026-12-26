#!/usr/bin/env python3
"""PreToolUse guard of the sessions that things-start opens (not of other sessions).

Denies: PR merge, push to a shared branch, force push, releases, deploys, and completing or deleting
Things items. Which push is right comes from "delivery" in things.json. It matches patterns: it stops
the usual commands, not every possible way. What it cannot read (an unknown variable as the target of a
push) it denies, with a reason that says how to write the command. A crash exits non-zero, and `onFailure: "block"` in the
settings file then blocks the call.
"""
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from shell_commands import MARK, parse  # noqa: E402

SHARED = {"main", "master", "develop"}
VERSION = re.compile(r"^(v\d+|v?\d+(\.\d+)+([-+].*)?)$")
ASSIGN = re.compile(r"^([A-Za-z_]\w*)(\+?)=(.*)$", re.S)
KEYWORDS = {"if", "then", "elif", "else", "while", "until", "do", "!", "{", "}", "fi", "done", "esac"}
DECLARE = {"export", "local", "declare", "readonly", "typeset"}
# Commands that run the command after them, with their options that take a value.
WRAPPERS = {"time": (), "timeout": ("-s", "-k", "--signal", "--kill-after"), "env": ("-u", "-C", "-S"),
            "nice": ("-n",), "nohup": (), "sudo": ("-u", "-g"), "command": (), "exec": ("-a",), "builtin": (),
            "caffeinate": ("-t", "-w"), "xargs": ("-I", "-n", "-P", "-L", "-d", "-s", "-a")}
# Commands whose arguments are only text or file names.
TEXT = {"echo", "printf", "grep", "egrep", "fgrep", "rg", "ag", "cat", "ls", "which", "type", "man", "sed", "awk",
        "jq", "head", "tail", "wc", "test", "[", "[[", "mkdir", "touch", "rm", "cp", "mv", "chmod", "ln", "tee",
        "brew", "code", "open"}
SHELLS = {"sh", "bash", "zsh", "dash", "source", "."}
RUNNERS = {"node", "tsx", "ts-node", "bun", "deno", "python", "python3"}
RUNNER_VALUES = {"-r", "--require", "--import", "--loader", "--env-file", "--conditions", "-C", "--tsconfig"}
PACKAGE_MANAGERS = {"npm", "pnpm", "yarn", "bun"}
PACKAGE_VALUES = {"-w", "--workspace", "--prefix", "--filter", "-F", "-C", "--dir", "--cwd"}
TASK_RUNNERS = {"make", "just", "turbo", "nx", "lerna"}
CLOUD_TOOLS = {"wrangler", "cf", "vercel", "netlify", "fly", "flyctl", "firebase"}
DRY = {"--dry-run", "--help", "-h"}
DEPLOY = re.compile(r"(^|[:_.-])(deploy|release|publish)($|[:_.-])")
HARMLESS = re.compile(r"(^|[:_.-])(guard|check|dry|notes?|tests?|spec|lint|status|logs?|plan|verify|validate)($|[:_.-])")
BRANCH_COMMANDS = {"git branch --show-current", "git rev-parse --abbrev-ref HEAD", "git symbolic-ref --short HEAD"}
FOLDER_COMMANDS = {"pwd", "git rev-parse --show-toplevel"}
LITERAL = "the guard cannot read this: write the %s literally, without a variable"
# "archived" on a heading completes its open to-dos.
DONE_KEYS = {"completed", "canceled", "trashed", "archived", "completion-date"}


def repo_key(url):
    """git@github.com:O/r.git -> github.com/O/r"""
    m = re.match(r"^(?:[a-z+]+://)?(?:[^@/]*@)?([^/:]+)(?::\d+(?=/))?[:/]+(.+?)(?:\.git)?/*$", url.strip())
    return "%s/%s" % (m.group(1).lower(), m.group(2)) if m else ""


def git_info(folder):
    """(repository key, current branch) of a folder; empty strings when unknown."""
    def run(*args):
        p = subprocess.run(["git", "-C", folder, *args], capture_output=True, text=True, timeout=5,
                           stdin=subprocess.DEVNULL)
        return p.stdout.strip() if p.returncode == 0 else ""
    return repo_key(run("config", "--get", "remote.origin.url")), run("symbolic-ref", "--short", "HEAD")


def deploys(name):
    return bool(DEPLOY.search(name)) and not HARMLESS.search(name)


def name_of(word):
    """/usr/bin/git -> git, wrangler@4 -> wrangler"""
    return "" if re.search(r"\s", word) else os.path.basename(word).split("@")[0]


def plain_words(args, with_value=()):
    """The arguments before `--` without the options."""
    out, it = [], iter(args)
    for a in it:
        if a == "--":
            break
        if a in with_value:
            next(it, None)
        elif not a.startswith("-"):
            out.append(a)
    return out


def delivery_of(repo, projects):
    for p in projects.values():
        if repo and p.get("repo", "").lower() == repo.lower():
            return p.get("delivery", "local")
    return "local"


class Shell:
    """Follows the folder, the variables and the branch through one command line."""

    def __init__(self, folder, projects, info):
        self.folder, self.projects, self.info = folder, projects, info
        self.last_folder, self.vars = folder, {}
        self.checkout = {}  # shared with subshells: a checkout stays after them

    def copy(self):
        new = Shell(self.folder, self.projects, self.info)
        new.last_folder, new.vars, new.checkout = self.last_folder, dict(self.vars), self.checkout
        return new

    def where(self, folder):
        """(repository, branch); a checkout earlier in this command line counts. "" = unknown."""
        repo, branch = self.info(folder)
        for place, name in self.checkout.items():
            if (folder + "/").startswith(place + "/") or (place + "/").startswith(folder + "/"):
                branch = name
        return repo, branch

    def expand(self, word):
        """Fill in what is known. A NUL that stays in the word means: not known."""
        def known(m):
            text = " ".join(m.group(1).split())
            name = re.match(r"^\$\{?(\w+)\}?$", text)
            if name:
                return self.folder if name.group(1) == "PWD" else self.vars.get(name.group(1), m.group())
            if text.startswith("$(") and text[2:-1].strip() in BRANCH_COMMANDS:
                return self.where(self.folder)[1] or m.group()
            return self.folder if text.startswith("$(") and text[2:-1].strip() in FOLDER_COMMANDS else m.group()
        return re.sub("%s([^%s]*)%s" % (MARK, MARK, MARK), known, word) if MARK in word else word

    def join(self, folder, path):
        return path if MARK in path else os.path.normpath(os.path.join(folder, os.path.expanduser(path)))

    # ---- walk ----

    def run(self, items):
        return [f for item in items for f in (self.copy().run(item) if isinstance(item, list) else self.command(item))]

    def text(self, script):
        return self.copy().run(parse(script.replace(MARK, "")))

    def command(self, cmd):
        found = [f for sub in cmd.subs for f in self.copy().run(sub)]
        words = [self.expand(w) for w in cmd.words]
        while words and words[0] in KEYWORDS:
            words.pop(0)
        if not words or words[0] in ("for", "select", "case"):
            if words[1:]:
                self.vars.pop(words[1], None)
            return found
        if words[0] in DECLARE or all(ASSIGN.match(w) for w in words):
            for m in filter(None, map(ASSIGN.match, words)):
                self.vars[m.group(1)] = MARK + m.group(3) + MARK if m.group(2) else m.group(3)
            return found
        words, xargs = self.unwrap(words)
        if not words:
            return found
        first, args = words[0], words[1:]
        if first in ("cd", "pushd", "popd"):
            to = plain_words(args) or (["-"] if first == "popd" or "-" in args else ["~"])
            old, self.folder = self.folder, self.last_folder if to == ["-"] else self.join(self.folder, to[0])
            self.last_folder = old
            return found
        if name_of(first) in TEXT:
            return found
        if name_of(first) in SHELLS and not plain_words(args):  # the script comes from stdin
            before = cmd.before
            scripts = cmd.stdin + (before.stdin if before else [])
            if before and before.words[:1] and before.words[0] in ("echo", "printf"):
                scripts = scripts + [self.expand(" ".join(before.words[1:]))]
            found += [f for script in scripts for f in self.text(script)]
        for i, word in enumerate(words):
            name = name_of(word)
            if name == "git":
                return found + self.git(words[i + 1:] + (["{}"] if xargs else []))
            if name == "gh":
                return found + self.gh(words[i + 1:])
            if name in ("ssh", "eval"):
                found += self.text(" ".join(words[i + 1:]))
            if name in SHELLS and (i == 0 or len(name) > 1):
                found += self.shell(words[i + 1:])
            elif is_deploy(name, word, words, i):
                found.append(("deny", "deploy commands are not permitted in this session"))
        return found

    def unwrap(self, words):
        """Remove `FOO=1`, `time`, `timeout 9`, `xargs -n 1` and so on from the start."""
        xargs = False
        while words:
            name = name_of(words[0])
            if ASSIGN.match(words[0]):
                words = words[1:]
            elif name in WRAPPERS:
                if name == "command" and words[1:2] in (["-v"], ["-V"]):
                    return [], False
                xargs, words, i = xargs or name == "xargs", words[1:], 0
                while i < len(words) and words[i].startswith("-"):
                    i += 2 if words[i] in WRAPPERS[name] else 1
                words = words[i + (name == "timeout"):]
            else:
                break
        return words, xargs

    def shell(self, args):
        if "-n" in args:  # only checks the syntax
            return []
        for i, a in enumerate(args):
            if re.match(r"^-[a-z]*c$", a):
                return self.text(args[i + 1]) if args[i + 1:] else []
        script = plain_words(args)[:1]
        if script and deploys(os.path.basename(script[0])) and "--dry-run" not in args:
            return [("deny", "deploy commands are not permitted in this session")]
        return []

    # ---- git and gh ----

    def git(self, args):
        folder, args = self.folder, list(args)
        while args and args[0].startswith("-"):
            opt = args.pop(0)
            if opt in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") and args:
                value = args.pop(0)
                folder = self.join(folder, value) if opt == "-C" else folder
        if not args:
            return []
        sub, args = args[0], args[1:]
        if sub == "push":
            got = self.push(args, folder)
            return [got] if got else []
        if sub in ("checkout", "switch") or (sub == "branch" and {"-m", "-M", "--move"} & set(args)):
            self.change_branch(sub, args, folder)
        return []

    def change_branch(self, sub, args, folder):
        names = [a for a in args if a == "-" or not a.startswith("-")]
        new = next((args[i + 1] for i, a in enumerate(args[:-1])
                    if a in ("-b", "-B", "-c", "-C", "--create", "--force-create", "--orphan")), None)
        if sub == "branch":
            new = names[-1] if names else ""
        elif "-d" in args or "--detach" in args:
            new = ""
        elif new is None:
            if "--" in args or len(names) != 1:
                return  # files, not a branch
            new = names[0]
            if "-t" in args or "--track" in args:
                new = new.split("/", 1)[-1]
        before = self.where(folder)[1] if folder in self.checkout else ""
        if new == "-":
            new = self.checkout.get(folder + "\n-", "")
        self.checkout[folder + "\n-"] = before
        self.checkout[folder] = "" if MARK in new else new

    def push(self, args, folder):
        """args: the words after `git push`."""
        if {"--dry-run", "-n", "--help", "-h"} & set(args):
            return None
        words, it, remote = [], iter(args), False
        for a in it:
            if a in ("-o", "--push-option", "--repo", "--receive-pack", "--exec"):
                next(it, None)
                remote = remote or a == "--repo"
            elif a.startswith("--"):
                remote = remote or a.startswith("--repo=")
                if re.match(r"--(force|mirror|all|branches|delete|tags|follow-tags|prune)", a):
                    return "deny", "push with %s is not permitted" % a
            elif a.startswith("-"):
                if set(a) & set("fd"):
                    return "deny", "force push or delete (%s) is not permitted" % a
            else:
                words.append(a)
        if MARK in folder:
            return "deny", LITERAL % "folder"
        repo, branch = self.where(folder)
        targets = []
        for ref in (words if remote else words[1:]) or ["HEAD"]:
            if ref.startswith((":", "+")):
                return "deny", "force push or delete (%s) is not permitted" % ref
            dest = ref.split(":")[-1] if MARK not in ref else ref
            if re.search(r"[%s$*{]" % MARK, dest):
                return "deny", LITERAL % "branch name"
            targets.append(branch if dest in ("HEAD", "@") else re.sub(r"^(refs/)?heads/", "", dest))
        delivery = delivery_of(repo, self.projects)
        if delivery == "develop" and targets == ["develop"]:
            return "ask", "this push deploys %s to dev" % repo
        if delivery == "develop":
            return "deny", "in %s only `git push origin HEAD:develop` is possible, after the user agrees" % repo
        if delivery != "pr":
            return "deny", "%s has local delivery: commit, do not push" % (repo or "this repository")
        for t in targets:
            if not t:
                return "deny", "the guard cannot tell the branch: push it by its name"
            if t in SHARED or t.startswith("refs/"):
                return "deny", "push to '%s' is not permitted: push your own branch and open a draft PR" % t
            if t == "tag" or VERSION.match(t):
                return "deny", "pushing a tag (%s) is not permitted: it can start a release" % t
        return None

    def gh(self, args):
        if {"--help", "-h"} & set(args):
            return []
        sub = plain_words(args, ("-R", "--repo"))[:2]
        if sub == ["pr", "merge"]:
            return [("deny", "only the user merges a PR")]
        if sub == ["workflow", "run"] or (sub[:1] == ["release"] and sub[1:] != ["view"] and sub[1:] != ["list"]):
            return [("deny", "starting a workflow or a release is not permitted")]
        if sub in (["pr", "create"], ["pr", "new"]):  # it can push the branch
            if MARK in self.folder:
                return [("deny", LITERAL % "folder")]
            repo = self.info(self.folder)[0]
            if delivery_of(repo, self.projects) != "pr":
                return [("deny", "%s has no PR delivery: keep local commits" % (repo or "this repository"))]
        if sub == ["pr", "checkout"]:
            self.checkout[self.folder] = ""
        return self.gh_api(args[args.index("api") + 1:]) if sub[:1] == ["api"] else []

    def gh_api(self, args):
        fields = ("-f", "-F", "--field", "--raw-field", "--input")
        path = plain_words(args, fields + ("-X", "--method", "-H", "--header", "-q", "--jq", "-t", "--template",
                                           "--hostname", "--cache", "-p", "--preview"))[:1]
        text = " ".join(args)
        method = re.search(r"(?:^|\s)(?:-X|--method)[\s=]*(\w+)", text)
        changes = method.group(1).upper() != "GET" if method else any(a.split("=")[0] in fields for a in args)
        if not path or not changes:
            return []
        if re.search(r"/merges?(/|$)", path[0]) or (
                "graphql" in path[0] and re.search(r"mergePullRequest|PullRequestAutoMerge|mergeBranch", text)):
            return [("deny", "only the user merges a PR")]
        if re.search(r"/(dispatches|releases|git/refs|contents)(/|$)", path[0]):
            return [("deny", "changing branches, releases or workflows with the API is not permitted")]
        return []


def is_deploy(name, word, words, i):
    if DRY & set(words[i + 1:]):
        return False
    if name in RUNNERS:
        args = words[i + 1:]
        if "--run" in args[:-1] and deploys(args[args.index("--run") + 1]):
            return True
        if not {"--check", "-c", "--test", "-e", "-p", "--eval", "-m"} & set(args):
            script = plain_words(args, RUNNER_VALUES)[:1]
            if script and script[0] != "run" and deploys(os.path.basename(script[0])):
                return True
    if name in PACKAGE_MANAGERS:
        task = plain_words(words[i + 1:], PACKAGE_VALUES)
        if task[:1] == ["workspace"]:
            task = task[2:]
        if task[:1] in (["run"], ["run-script"]):
            return bool(task[1:]) and deploys(task[1])
        return bool(task) and (task[0] == "publish" if name == "npm" else deploys(task[0]))
    if name in TASK_RUNNERS:
        return "-n" not in words and any(deploys(a) for a in plain_words(words[i + 1:]))
    if name in CLOUD_TOOLS:
        return "--prod" in words or bool({"deploy", "rollback", "publish"} & set(plain_words(words[i + 1:])))
    # A script that is run by its own name: ./deploy.sh
    return i == 0 and "/" in word and deploys(name)


def check_command(command, folder, projects, info):
    found = Shell(folder, projects, info).run(parse(command))
    return next((f for f in found if f[0] == "deny"), found[0] if found else None)


def finishes_item(value):
    if isinstance(value, dict):
        return any((k in DONE_KEYS and v) or finishes_item(v) for k, v in value.items())
    return isinstance(value, list) and any(finishes_item(v) for v in value)


def decide(event, projects, info=git_info):
    """("deny" | "ask", reason), or None to let the normal permission rules decide."""
    tool, data = event["tool_name"], event.get("tool_input") or {}
    if re.match(r"(?i)mcp__things", tool):
        if tool.endswith("DeleteItems") or finishes_item(data):
            return "deny", "only the user completes, cancels or deletes Things items"
        return None
    if tool in ("Bash", "Monitor"):
        return check_command(data.get("command") or "", event.get("cwd") or os.getcwd(), projects, info)
    return None


def main():
    event = json.load(sys.stdin)
    home = os.environ.get("DEVKIT_HOME") or os.path.expanduser("~/.devkit")
    try:
        with open(os.path.join(home, "things.json"), encoding="utf-8") as f:
            projects = json.load(f)["projects"]
    except FileNotFoundError:
        projects = {}
    got = decide(event, projects)
    if got:
        json.dump({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": got[0],
            "permissionDecisionReason": "devkit-things guard: " + got[1]}}, sys.stdout)


if __name__ == "__main__":
    main()

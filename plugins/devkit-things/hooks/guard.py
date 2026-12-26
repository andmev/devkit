#!/usr/bin/env python3
"""PreToolUse guard of the sessions that things-start opens (not of other sessions).

Denies: PR merge, push to a shared branch, force push, releases, deploys, and completing or deleting
Things items. Which push is right comes from "delivery" in things.json. It matches patterns: it stops
the usual commands, not every possible way. A crash exits non-zero, and `onFailure: "block"` in the
settings file then blocks the call.
"""
import json
import os
import re
import shlex
import subprocess
import sys

SHARED = {"main", "master", "develop"}
SHELLS = {"sh", "bash", "zsh", "dash", "eval", "ssh"}
RUNNERS = {"node", "tsx", "ts-node", "bun", "deno", "python", "python3"} | SHELLS
PACKAGE_MANAGERS = {"npm", "pnpm", "yarn", "bun"}
OPERATORS = ";&|()<>\n"
DEPLOY_SCRIPT = re.compile(r"^deploy([-_.].*)?\.(mjs|cjs|js|ts|sh|py)$")
DEPLOY_TASK = re.compile(r"^(deploy|release|publish)([:-]|$)")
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


def segments(command):
    """Split a command line into simple commands: lists of words, without redirections."""
    lex = shlex.shlex(command.replace("\\\n", " "), posix=True, punctuation_chars=OPERATORS)
    lex.whitespace, lex.whitespace_split, lex.commenters = " \t\r", True, ""
    try:
        tokens = list(lex)
    except ValueError:  # for example an apostrophe in a here-document
        tokens = re.findall(r"[;&|()<>\n]+|[^\s;&|()<>]+", re.sub(r"[\"']", " ", command))
    out, words, skip = [], [], False
    for tok in tokens:
        if tok and not set(tok) - set(OPERATORS):
            if set(tok) & set("<>"):
                if words and words[-1].isdigit():
                    words.pop()  # 2>&1
                skip = True
            else:
                out.append(words)
                words, skip = [], False
        elif skip:
            skip = False
        else:
            words.append(tok)
    return [w for w in out + [words] if w]


def name_of(word):
    return os.path.basename(word.strip("`")).split("@")[0]


def has_pair(args, first, *second):
    return any(a == first and b in second for a, b in zip(args, args[1:]))


def delivery_of(repo, projects):
    for p in projects.values():
        if repo and p.get("repo", "").lower() == repo.lower():
            return p.get("delivery", "local")
    return "local"


def check_push(args, folder, projects, info):
    """args: the words after `git push`."""
    words, it = [], iter(args)
    for a in it:
        if a in ("-o", "--push-option", "--repo", "--receive-pack", "--exec"):
            next(it, None)
        elif a.startswith("--"):
            if re.match(r"--(force|mirror|all|branches|delete|tags|prune)", a):
                return "deny", "push with %s is not permitted" % a
        elif a.startswith("-"):
            if set(a) & set("fd"):
                return "deny", "force push or delete (%s) is not permitted" % a
        else:
            words.append(a.strip("`"))
    repo, branch = info(folder)
    targets = []
    for ref in words[1:] or ["HEAD"]:
        if ref.startswith((":", "+")):
            return "deny", "force push or delete (%s) is not permitted" % ref
        dest = ref.split(":")[-1]
        targets.append(branch if dest in ("HEAD", "@") else re.sub(r"^refs/heads/", "", dest))
    delivery = delivery_of(repo, projects)
    if delivery == "develop" and targets == ["develop"]:
        return "ask", "this push deploys %s to dev" % repo
    if delivery == "develop":
        return "deny", "in %s only `git push origin HEAD:develop` is possible, after the user agrees" % repo
    if delivery != "pr":
        return "deny", "%s has local delivery: commit, do not push" % (repo or "this repository")
    for t in targets:
        if not t or t in SHARED or t.startswith("refs/"):
            return "deny", "push to '%s' is not permitted: push your own branch and open a draft PR" % t
    return None


def check_gh(args, folder, projects, info):
    if has_pair(args, "pr", "merge") or ("api" in args and any(
            re.search(r"/merges?\b|mergePullRequest|PullRequestAutoMerge", a) for a in args)):
        return "deny", "only the user merges a PR"
    if has_pair(args, "workflow", "run") or has_pair(args, "release", "create", "edit", "upload"):
        return "deny", "starting a workflow or a release is not permitted"
    if has_pair(args, "pr", "create", "new"):  # it can push the branch
        repo = info(folder)[0]
        if delivery_of(repo, projects) != "pr":
            return "deny", "%s has no PR delivery: keep local commits" % (repo or "this repository")
    return None


def is_deploy(name, args, first):
    plain = [a for a in args if not a.startswith("-")]
    if name in ("wrangler", "cf"):
        return bool({"deploy", "rollback", "publish"} & set(plain)) and "--dry-run" not in args
    if name in PACKAGE_MANAGERS:
        task = plain[plain.index("run") + 1:] if "run" in plain else plain
        if task and DEPLOY_TASK.match(task[0]):
            return True
    if name == "make" and any(DEPLOY_TASK.match(a) for a in plain):
        return True
    if name in RUNNERS and any(DEPLOY_SCRIPT.match(os.path.basename(a)) for a in plain):
        return True
    return first and bool(DEPLOY_SCRIPT.match(name))


def check_command(command, folder, projects, info):
    found = []
    for words in segments(command):
        for w in words:  # command substitution inside a quoted word
            for m in re.finditer(r"\$\(|`", w):
                if w[m.end():]:
                    found.append(check_command(w[m.end():].rstrip("`"), folder, projects, info))
        if words[0] == "cd" and len(words) > 1:
            folder = os.path.normpath(os.path.join(folder, os.path.expanduser(words[1])))
            continue
        start = next((i for i, w in enumerate(words) if not re.match(r"^\w+=", w)), 0)
        for i, word in enumerate(words):
            name, args = name_of(word), words[i + 1:]
            if name in SHELLS:
                found += [check_command(a, folder, projects, info) for a in args if re.search(r"\s", a)]
            if name == "git":
                where, rest = folder, list(args)
                while rest and rest[0].startswith("-"):
                    opt = rest.pop(0)
                    if opt in ("-C", "-c", "--git-dir", "--work-tree", "--namespace") and rest:
                        value = rest.pop(0)
                        where = os.path.join(where, os.path.expanduser(value)) if opt == "-C" else where
                if rest and rest[0] == "push":
                    found.append(check_push(rest[1:], where, projects, info))
            elif name == "gh":
                found.append(check_gh(args, folder, projects, info))
            if is_deploy(name, args, i == start):
                found.append(("deny", "deploy commands are not permitted in this session"))
    found = [f for f in found if f]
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

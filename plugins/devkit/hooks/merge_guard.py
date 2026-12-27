#!/usr/bin/env python3
"""PreToolUse hook (Claude Code, Bash): deny `gh pr merge` of a large pull request unless two independent
reviews (Codex, fresh Opus agent) of THIS pull request finished in this session. A review counts for a pull
request only if its own text names it (URL, owner/repo#N, #N, PR N): the Agent prompt, or the Codex command
with its brief file. Every merge in the command is checked. A merge that the hook cannot read (variable,
substitution, no parse, no lookup) is denied: write it with a literal pull request URL.
Overrides in front of the command: DEVKIT_REVIEWS_ELSEWHERE=1 (the reviews ran in another session, name it to
the user), DEVKIT_USER_APPROVED=1 (the user decided to merge without review). Reads the state of ready.py,
never writes it. A bug of the hook itself means: allow. Always exits 0.
"""
import json
import os
import re
import shlex
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402
import ready  # noqa: E402

PUNCT = "();<>|&"
CONTROL = {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "time", "exec", "nohup", "command"}
SKIP = {"--help", "-h", "--disable-auto"}
WITH_VALUE = {"-b", "--body", "-F", "--body-file", "-t", "--subject", "--match-head-commit", "-A",
              "--author-email", "-R", "--repo"}
OVERRIDES = ("DEVKIT_REVIEWS_ELSEWHERE", "DEVKIT_USER_APPROVED")
DYNAMIC = re.compile(r"[$`(]")
BLOCKED = (
    "devkit: this merge needs two independent reviews of this pull request, run in this session: Codex and a "
    "fresh Opus agent, each with a text that names the pull request. %s. Start them, check the findings, then "
    "merge. If they ran in another session, tell the user which one and put DEVKIT_REVIEWS_ELSEWHERE=1 in front "
    "of the command. If the user decided to merge without review, put DEVKIT_USER_APPROVED=1 in front. "
    "Never merge without one of these.")
UNREAD = (
    "devkit: I cannot read which pull request this merge is for (%s). Write the merge with a literal pull "
    "request URL: gh pr merge https://github.com/<owner>/<repo>/pull/<n>. Offline: DEVKIT_USER_APPROVED=1 "
    "in front, only if the user decided it.")


def split(command: str) -> list:
    """The words of the command, in segments: heredoc bodies and quoted text are not commands."""
    lines, skip = [], None
    for line in command.replace("\\\n", " ").split("\n"):
        if skip is not None:
            skip = None if line.strip() == skip else skip
            continue
        lines.append(line)
        m = re.search(r"(?<!<)<<(?!<)-?\s*(['\"]?)([\w-]+)\1", line)
        skip = m.group(2) if m else None
    text, quote = [], ""
    for ch in "\n".join(lines):
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "\n":
            ch = " ; "
        text.append(ch)
    lex = shlex.shlex("".join(text), posix=True, punctuation_chars=True)
    lex.whitespace_split, lex.commenters = True, ""
    segments, seg = [], []
    for w in lex:
        if all(c in PUNCT for c in w):
            segments, seg = segments + ([seg] if seg else []), []
        else:
            seg.append(w)
    return segments + ([seg] if seg else [])


def merges(command: str, cwd: str, depth: int = 0) -> list:
    """[{name, repo, cwd, env}] of each `gh pr merge` in command position; {"bad": why} if unreadable."""
    try:
        segments = split(command)
    except ValueError:
        return [{"bad": "the command does not parse"}] if re.search(r"gh\b.*\bmerge", command) else []
    found = []
    for seg in segments:
        env = set()
        while seg and (seg[0] in CONTROL or re.match(r"\w+=", seg[0])):
            env.update(w for w in OVERRIDES if seg[0] == w + "=1")
            seg = seg[1:]
        if not seg:
            continue
        if seg[0] == "cd" and len(seg) > 1:
            cwd = os.path.join(cwd, os.path.expanduser(seg[1])) if not DYNAMIC.search(seg[1]) else None
        elif seg[0] in ("bash", "sh", "zsh", "eval") and depth < 3:
            for w in seg[1:]:
                found += merges(w, cwd, depth + 1) if re.search(r"gh\b.*\bmerge", w) else []
        elif seg[0] == "gh":
            i, repo = 1, ""
            while i < len(seg) and seg[i].startswith("-"):
                if seg[i] in ("-R", "--repo"):
                    repo, i = seg[i + 1] if i + 1 < len(seg) else "", i + 1
                elif seg[i].startswith("--repo="):
                    repo = seg[i][7:]
                i += 1
            if seg[i:i + 2] != ["pr", "merge"] or SKIP & set(seg):
                continue
            args, name, skip = seg[i + 2:], "", False
            for n, w in enumerate(args):
                if skip:
                    repo, skip = (w if args[n - 1] in ("-R", "--repo") else repo), False
                elif w in WITH_VALUE:
                    skip = True
                elif w.startswith("--repo="):
                    repo = w[7:]
                elif not w.startswith("-") and not name:
                    name = w
            found.append({"name": name, "repo": repo, "cwd": cwd, "env": env})
    return found


def view(name: str, repo: str, cwd) -> dict:
    cmd = ["gh", "pr", "view"] + ([name] if name else []) + (["-R", repo] if repo else []) + \
        ["--json", "url,state,additions,deletions,files"]
    out = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=8, stdin=subprocess.DEVNULL)
    return json.loads(out.stdout) if out.returncode == 0 else None


def large(pr: dict):
    """True = large, "maybe" = few lines but many files or shared rules, False = small (as ready.py)."""
    shared = len(pr["files"]) > 5 or any(ready.RISKY_RE.search(f["path"]) for f in pr["files"])
    return pr["additions"] + pr["deletions"] > 200 or (shared and "maybe")


def text_of(call: dict, cwd: str) -> str:
    """The text of a review: the Agent prompt, or the Codex command and the brief files that it names."""
    i = call["input"]
    if call["name"] != "Bash":
        return "%s %s" % (i.get("description"), i.get("prompt"))
    command, text = str(i.get("command")), str(i.get("command"))
    names = dict(re.findall(r"(\w+)=(\S+)", command))
    for path in re.findall(r"[\w$./~{}-]+\.md\b", command):
        path = re.sub(r"\$\{?(\w+)\}?", lambda m: names.get(m[1], m[0]), path)
        try:
            with open(os.path.join(cwd or "", os.path.expanduser(path)), encoding="utf-8", errors="replace") as f:
                text += "\n" + f.read(200000)
        except OSError:
            pass
    return text


def names(text: str, url: str) -> bool:
    owner, repo, n = re.match(r"https://github\.com/([^/]+)/([^/]+)/pull/(\d+)", url).groups()
    return url in text or "%s/%s#%s" % (owner, repo, n) in text or bool(
        re.search(r"(?:(?<![\w/&])#|\bPRs?\s*#?|\bpull requests?\s*#?)%s\b" % n, text, re.I))


def check_merge(m: dict, event: dict) -> str:
    """The reason to deny this merge, or ""."""
    if m.get("bad"):
        return UNREAD % m["bad"]
    if m["env"]:
        return ""
    if m["cwd"] is None or DYNAMIC.search(m["name"] + m["repo"]):
        return UNREAD % "a variable or a substitution"
    try:
        pr = view(m["name"], m["repo"], m["cwd"])
    except Exception:
        pr = None
    if pr is None:
        return UNREAD % "the lookup of the pull request failed"
    if pr["state"] != "OPEN" or not large(pr):
        return ""
    path, url = event.get("transcript_path"), pr["url"]
    try:
        with open(os.path.join(lib.feedback_dir(), "ready", re.sub(r"[^\w-]", "_", str(event.get("session_id"))) + ".json"),
                  encoding="utf-8") as f:
            why = (json.load(f).get("explained") or {}).get(url)
    except Exception:
        why = None
    if why == "elsewhere" or why and large(pr) == "maybe":
        return ""
    found, calls = ready.reviews(path), {c["id"]: c for c in ready.history(path) or []}
    lacks = [k for k in ready.KINDS if not any(names(text_of(calls[i], event.get("cwd")), url)
                                                for i in (found or {}).get(k, []) if i in calls)]
    return BLOCKED % ("Missing for %s: %s" % (url, ", ".join(lacks))) if lacks else ""


def handle(event: dict) -> None:
    """Never raises."""
    try:
        command = str((event.get("tool_input") or {}).get("command") or "")
        if lib.harness() != "claude" or not re.search(r"\bmerge\b", command):
            return
        reasons = [r for r in (check_merge(m, event) for m in merges(command, event.get("cwd") or os.getcwd())) if r]
        if reasons:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                      "permissionDecisionReason": reasons[0]}}))
    except Exception:
        pass


if __name__ == "__main__":
    handle(lib.read_event())

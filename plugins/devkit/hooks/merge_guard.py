#!/usr/bin/env python3
"""PreToolUse hook (Claude Code, Bash): deny `gh pr merge` of a large pull request unless two independent
reviews (Codex, fresh Opus agent) of THIS pull request finished in this session. A review counts for a pull
request only if its own text names it (URL, owner/repo#N, #N, PR N, "PRs 7 and 8") for the same owner/repo:
the Agent prompt, or the Codex command with its brief file (not the file after -o).
Strict rule: every merge in the command must name a literal https://github.com/<owner>/<repo>/pull/<n> URL, so
the current folder, -R, GH_REPO, cd and variables do not matter. Any other form is denied with the safe form.
Plain mentions (echo, grep, commit messages, heredocs, comments) pass. `--help` and `--disable-auto` pass.
Overrides in front of the command: DEVKIT_REVIEWS_ELSEWHERE=1 (the reviews ran in another session, name it to
the user), DEVKIT_USER_APPROVED=1 (the user decided to merge without review). Reads the state of ready.py,
never writes it. A bug of the hook itself means: allow. Always exits 0.
"""
import concurrent.futures
import json
import os
import re
import shlex
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

PUNCT = "();<>|&"
CONTROL = {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "time", "exec", "nohup", "command",
           "env", "sudo", "nice", "timeout"}
SHELLS = {"bash", "sh", "zsh", "eval"}
SKIP = {"--help", "-h", "--disable-auto"}
WITH_VALUE = {"-b", "--body", "-F", "--body-file", "-t", "--subject", "--match-head-commit", "-A",
              "--author-email", "-R", "--repo"}
OVERRIDES = ("DEVKIT_REVIEWS_ELSEWHERE", "DEVKIT_USER_APPROVED")
QUICK = re.compile(r"\bgh\b.*\bpr\b.*\bmerge\b", re.S)
URL = re.compile(r"https://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)/?")
LOOKUP_SECONDS = 3
BLOCKED = (
    "devkit: this merge needs two independent reviews of this pull request, run in this session: Codex and a "
    "fresh Opus agent, each with a text that names the pull request. %s. Start them, check the findings, then "
    "merge. If they ran in another session, tell the user which one and put DEVKIT_REVIEWS_ELSEWHERE=1 in front "
    "of the command. If the user decided to merge without review, put DEVKIT_USER_APPROVED=1 in front. "
    "Never merge without one of these.")
UNSAFE = (
    "devkit: this merge is not in the safe form (%s). Name each pull request with its literal URL: "
    "gh pr merge https://github.com/<owner>/<repo>/pull/<n>. The current folder, -R, GH_REPO, cd and variables "
    "do not count. If the user decided to merge without review: DEVKIT_USER_APPROVED=1 in front.")


def split(command: str) -> list:
    """The words of the command, in segments: heredoc bodies and comments are dropped."""
    lines, skip = [], None
    for line in command.replace("\\\n", " ").split("\n"):
        if skip is not None:
            skip = None if line.strip() == skip else skip
            continue
        lines.append(line)
        m = re.search(r"(?<!<)<<(?!<)-?\s*(['\"]?)([\w-]+)\1", line)
        skip = m.group(2) if m else None
    text, quote, comment = [], "", False
    for ch in "\n".join(lines):
        if comment:
            comment = ch != "\n"
            if comment:
                continue
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and (not text or text[-1] in " \t\n;&|("):
            comment = True
            continue
        if ch == "\n" and not quote:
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


def merges(command: str, depth: int = 0) -> list:
    """[{urls, env}] of each possible `gh pr merge`; {"bad": why} if it is not in the safe form."""
    if depth > 3 or not QUICK.search(command):
        return []
    try:
        segments = split(command)
    except ValueError:
        return [{"bad": "the command does not parse", "env": set()}]
    found = []
    for seg in segments:
        env, i, wrapped, duration = set(), 0, False, False
        while i < len(seg):
            w = seg[i]
            if re.match(r"[A-Za-z_]\w*=", w):
                env.update(o for o in OVERRIDES if w == o + "=1")
                wrapped = False
            elif w in CONTROL:
                wrapped, duration = True, w == "timeout"
            elif duration and not w.startswith("-"):
                duration = False
            elif not (wrapped and w.startswith("-")):
                break
            i += 1
        seg = seg[i:]
        for w in seg:  # substitutions run commands, also inside double quotes
            if "$(" in w:
                found += merges(w, depth + 1)
        if any("`" in w for w in seg):
            found += merges(" ".join(seg).replace("`", " ; "), depth + 1)
        if not seg:
            continue
        if os.path.basename(seg[0]) in SHELLS:
            for w in seg[1:]:
                found += merges(w, depth + 1)
        elif os.path.basename(seg[0]) == "gh":
            args, skip = [], False
            for w in seg[1:]:
                if skip:
                    skip = False
                elif w in WITH_VALUE:
                    skip = True
                elif not w.startswith("-"):
                    args.append(w)
            if args[:2] != ["pr", "merge"] or SKIP & set(seg):
                continue
            if len(args) != 3 or not URL.fullmatch(args[2]):
                found.append({"bad": "not exactly one literal pull request URL", "env": env})
            else:
                found.append({"urls": [args[2]], "env": env})
    return found


def view(url: str):
    cmd = ["gh", "pr", "view", url, "--json", "url,state,additions,deletions,files"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=LOOKUP_SECONDS, stdin=subprocess.DEVNULL)
        return json.loads(out.stdout) if out.returncode == 0 else None
    except Exception:
        return None


def lookups(urls: list) -> dict:
    """{url: pull request or None}: all lookups run together, so the total is one timeout, not a sum."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(urls))) as pool:
        return dict(zip(urls, pool.map(view, urls)))


def large(pr: dict, ready):
    """True = large, "maybe" = few lines but many files or shared rules, False = small (as ready.py)."""
    shared = len(pr["files"]) > 5 or any(ready.RISKY_RE.search(f["path"]) for f in pr["files"])
    return pr["additions"] + pr["deletions"] > 200 or (shared and "maybe")


def text_of(call: dict, cwd: str) -> str:
    """The text of a review: the Agent prompt, or the Codex command and its brief file (not the -o file)."""
    i = call["input"]
    if call["name"] != "Bash":
        return "%s %s" % (i.get("description"), i.get("prompt"))
    command = str(i.get("command"))
    text = command
    names = {k: v for k, _, v in re.findall(r"\b(\w+)=([\"']?)([^\s\"';]+)\2", command)}
    for out, path in re.findall(r"(-o\s+|--output-last-message[\s=]+)?[\"']?([\w$./~{}-]+\.md)\b", command):
        if out:
            continue
        path = re.sub(r"\$\{?(\w+)\}?", lambda m: names.get(m[1], m[0]), path)
        try:
            with open(os.path.join(cwd or "", os.path.expanduser(path)), encoding="utf-8", errors="replace") as f:
                text += "\n" + f.read(200000)
        except OSError:
            pass
    return text


def names(text: str, url: str) -> bool:
    """The text names this pull request: exact number, same owner/repo for URL and owner/repo#N."""
    owner, repo, n = URL.match(url).groups()
    if re.search(r"https://github\.com/%s/%s/pull/%s(?!\d)" % (re.escape(owner), re.escape(repo), n), text, re.I) \
            or re.search(r"(?<![\w./-])%s/%s#%s(?!\d)" % (re.escape(owner), re.escape(repo), n), text, re.I):
        return True
    if re.search(r"(?<![\w/&])#%s(?!\d)" % n, text):
        return True
    lists = re.findall(r"\b(?:PRs?|pull requests?)\s*#?\d+(?:\s*(?:,|and|&|/)\s*(?:PRs?\s*)?#?\d+)*", text, re.I)
    return any(n == d for item in lists for d in re.findall(r"\d+", item))


def check_merge(m: dict, pr: dict, event: dict, ready) -> str:
    """The reason to deny this merge (its pull request is known), or ""."""
    if pr is None:
        return UNSAFE % "the lookup of the pull request failed or was too slow"
    if pr["state"] != "OPEN" or not large(pr, ready):
        return ""
    path, url = event.get("transcript_path"), pr["url"]
    try:
        with open(os.path.join(lib.feedback_dir(), "ready", re.sub(r"[^\w-]", "_", str(event.get("session_id"))) + ".json"),
                  encoding="utf-8") as f:
            why = (json.load(f).get("explained") or {}).get(url)
    except Exception:
        why = None
    if why == "elsewhere" or why and large(pr, ready) == "maybe":
        return ""
    found, calls = ready.reviews(path), {c["id"]: c for c in ready.history(path) or []}
    lacks = [k for k in ready.KINDS if not any(names(text_of(calls[i], event.get("cwd")), url)
                                                for i in (found or {}).get(k, []) if i in calls)]
    return BLOCKED % ("Missing for %s: %s" % (url, ", ".join(lacks))) if lacks else ""


def handle(event: dict) -> None:
    """Never raises."""
    try:
        command = str((event.get("tool_input") or {}).get("command") or "")
        if lib.harness() != "claude" or not QUICK.search(command):
            return
        todo = [m for m in merges(command) if not m["env"]]
        reason = next((UNSAFE % m["bad"] for m in todo if m.get("bad")), "")
        if not reason and todo:
            import ready  # only now: the hook runs before every Bash command
            prs = lookups(sorted({u for m in todo for u in m["urls"]}))
            reason = next((r for r in (check_merge(m, prs[u], event, ready) for m in todo for u in m["urls"]) if r), "")
        if reason:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                      "permissionDecisionReason": reason}}))
    except Exception:
        pass


if __name__ == "__main__":
    handle(lib.read_event())

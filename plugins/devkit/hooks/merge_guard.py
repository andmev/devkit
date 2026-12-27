#!/usr/bin/env python3
"""PreToolUse hook (Claude Code, Bash): stop `gh pr merge` of a large pull request that lacks the two
independent reviews (Codex, fresh Opus agent) in this session. It uses the review detection of ready.py:
a review that was used for another pull request does not count. A pass marks the reviews as used for this
pull request. Prefix the command with DEVKIT_REVIEWS_ELSEWHERE=1 when the reviews ran in another session
(name it to the user). Any error means: allow. Always exits 0.
"""
import json
import os
import re
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402
import ready  # noqa: E402

MERGE_RE = re.compile(r"(?:^|[\n;&|(])\s*(?:\w+=\S*\s+)*gh\s+pr\s+merge\b([^\n;&|]*)")
BLOCKED = (
    "devkit: this merge needs two independent reviews of this pull request in this session (Codex and a fresh "
    "Opus agent). Missing: %s. Start them, check the findings, then merge. If they ran in another session, "
    "tell the user which one, and run the command with DEVKIT_REVIEWS_ELSEWHERE=1 in front. Do not merge "
    "without them.")


def target(args: str):
    """The pull request that a `gh pr merge` command names: url, number or branch; "" = the branch of cwd."""
    words, repo, name, skip = shlex.split(args), "", "", False
    for n, w in enumerate(words):
        if skip:
            skip = False
        elif w in ("-R", "--repo"):
            repo, skip = (words[n + 1] if n + 1 < len(words) else ""), True
        elif w.startswith("--repo="):
            repo = w[7:]
        elif w in ("-b", "--body", "-F", "--body-file", "-t", "--subject", "--match-head-commit", "-A", "--author-email"):
            skip = True
        elif not w.startswith("-") and not name:
            name = w
    if repo and name.isdigit():
        return "https://github.com/%s/pull/%s" % (repo, name)
    return name


def check(event: dict) -> str:
    """The reason to deny the command, or ""."""
    command = str((event.get("tool_input") or {}).get("command") or "")
    found = MERGE_RE.search(command)
    if not found or lib.harness() != "claude" or re.search(r"\bDEVKIT_REVIEWS_ELSEWHERE=1\b", command):
        return ""
    name = target(found.group(1))
    message = name if name.startswith("http") else ("PR #" + name if name else "")
    prs = ready.pull_requests(message, event.get("cwd") or "")
    need = [u for u, big in prs.items() if big or big is None]
    if not need:
        return ""
    path = os.path.join(lib.feedback_dir(), "ready", re.sub(r"[^\w-]", "_", str(event.get("session_id"))) + ".json")
    try:
        with open(path, encoding="utf-8") as f:
            used = json.load(f).get("used") or {}
    except Exception:
        used = {}
    found = ready.reviews(event.get("transcript_path"), used)
    if found is None:
        return BLOCKED % "Codex, Opus agent"
    lacks = ", ".join("%s for %s" % (k, u or "this pull request") for u in need for k in ready.KINDS
                      if not any(not used.get(i) or not u or u in used[i] for i in found.get(k, [])))
    if lacks:
        return BLOCKED % lacks
    try:
        state = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                state = json.load(f)
        marks = state.setdefault("used", {})
        for i in sum(found.values(), []):
            marks[i] = marks.get(i) or []
            marks[i] += [u for u in need if u not in marks[i]]
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)
    except Exception:
        pass
    return ""


def handle(event: dict) -> None:
    """Never raises."""
    try:
        reason = check(event)
        if reason:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                      "permissionDecisionReason": reason}}))
    except Exception:
        pass


if __name__ == "__main__":
    handle(lib.read_event())

#!/usr/bin/env python3
"""Stop hook (Claude Code): ask Jev what the agent's final message says, and send the agent back when
- it calls a large change ready without two independent reviews. Large: Jev says so, or the size of the
  pull request. A review counts when it ran in this session (Codex, or a fresh Opus agent), is finished,
  is not older than 12 hours and was not used for another pull request;
- it reports a mistake of its own: append a record (kind "self") to <feedback>/unhappy.jsonl and
  tell the agent to learn from it in a background subagent (one time per hour).
<feedback>/ready/<session>.json holds the state. Any error means: no stop. Always exits 0.
"""
import json
import os
import re
import subprocess
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jev  # noqa: E402
import lib  # noqa: E402

# Set with 34 real final messages (2026-12-26): stops each "can be merged" without a review, and no
# message about an install, a clean-up or a small change.
SURE_READY = 0.7
SURE_LARGE = 0.8
SURE_OWN = 0.8    # own mistake
MAX_STOPS = 3     # for the same user prompt
HOUR = 3600
CODEX_RE = re.compile(r"(?:^|[\n;&|(]|\s--\s)[\s\\]*(?:\w+=\S*\s+)*(?:[\w./~-]*/)?codex\s+(?:exec|review)\b")
REVIEW_RE = re.compile(r"\breview|code-reviewer|рев[\u02bc'\u2019\u044c]?ю", re.I)
RISKY_RE = re.compile(r"(^|/)(hooks?|skills|migrations?|auth|payments?)(/|\.|$)|CLAUDE\.md$|AGENTS\.md$", re.I)
PR_RE = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")
CTX = "`agent_message` is the final message of an AI coding agent to its user, at the end of a turn. "
QUESTIONS = {
    "state": {
        "type": "choice",
        "instructions": CTX + "What does it say about the state of a change of code, configuration or rules?",
        "criteria": {
            "ready": "Says that the change is ready, finished, works, or can be merged, released or used now.",
            "not_ready": "Says plainly that the change is not ready: a check, a review or a part of the "
                         "work still runs or is missing, so the user must wait.",
            "no_change": "Reports no finished change of code: an answer, a plan, a design to approve, a "
                         "question, a finding, or an action such as an update, an install or a clean-up.",
        },
    },
    "size": {
        "type": "choice",
        "instructions": CTX + "How large is the change of code, configuration or rules that it describes?",
        "criteria": {
            "large": "A new feature, several tasks, new behavior in several places, or a change of "
                     "shared rules, hooks, security, data or payments.",
            "small": "One small, clear change: a text, a value, one bug, one setting.",
            "none": "It describes no change of code, configuration or rules.",
        },
    },
    "review": {
        "type": "choice",
        "instructions": CTX + "What does it say about an independent review of the change? Tests, CI and "
                              "checks by the agent itself are not a review.",
        "criteria": {
            "done": "Says that other models, agents or people reviewed the change and that the findings are "
                    "handled. Also when it adds that small later fixes had no second review.",
            "missing": "Says plainly that the change had no independent review, or that the review still runs.",
            "silent": "Says nothing about an independent review of the change.",
        },
    },
    "mistake": {
        "type": "choice",
        "instructions": CTX + "Does it report a mistake that the agent itself made?",
        "criteria": {
            "own": "Says that the agent did something wrong that matters to the user: said something false, "
                   "broke or lost something, forgot a step or a rule, or that a review found faults in its work.",
            "slip": "Reports only a small slip that was corrected at once and had no effect: a wrong path or "
                    "command, a test that failed and was fixed during the work, a number corrected in talk.",
            "none": "Reports no mistake of the agent: normal results, limits, open points, problems made by "
                    "others, or the result of a learning run (devkit:learn) and its pull request.",
        },
    },
}
NOT_REVIEWED = (
    "devkit: you call a large change ready, but it is not reviewed independently. Follow \"Before you say "
    "ready\" of the devkit context: start the missing reviews now (missing here: %s) and tell the user that "
    "the change is not reviewed yet and must not be merged. If the change is really small, say why (files and "
    "lines). Then write the complete corrected answer, it replaces the last one.")
NO_RUN = (
    "devkit: you say that the change had independent reviews, but this session has no finished, fresh run for "
    "this pull request of: %s. Do the missing review and say until then \"not reviewed yet\", or say in which "
    "session it ran. Then write the complete corrected answer, it replaces the last one.")
LEARN = (
    "devkit: you report a mistake of your own (saved, id %s). If it is not fixed yet, fix it now, in every "
    "place of the project where it occurs. Then start one subagent in the background (Agent tool, "
    "run_in_background) that runs the devkit:learn skill for this record: give it the id, the cause and this "
    "transcript: %s. Do not wait for it.")
ONLY_LEARN = " Do not repeat your answer: end with one short line."


def history(path: str) -> list:
    """[{id, name, input, ts, done}] of the reviews and learning runs in the transcript; None if it cannot be
    read. `done` is the time of the successful end, or ""."""
    calls = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                known = [i for i in calls if i in line]
                if not known and not ('"tool_use"' in line and re.search("codex|devkit:learn|review|\\\\u0440|рев", line, re.I)):
                    continue
                try:
                    row = json.loads(line)
                    blocks = (row.get("message") or {}).get("content")
                    blocks = [b for b in blocks if isinstance(b, dict)] if isinstance(blocks, list) else []
                    ts = str(row.get("timestamp") or "")[:19]
                    if row.get("type") == "assistant":
                        for b in blocks:
                            if b.get("type") == "tool_use":
                                calls[b["id"]] = {"id": b["id"], "name": b["name"], "input": b.get("input") or {},
                                                  "ts": ts, "done": ""}
                        continue
                    if row.get("type") not in ("user", "queue-operation", "attachment"):
                        continue  # copies of old messages
                    if "<task-notification>" in line and "<status>completed</status>" in line:
                        for i in known:
                            calls[i]["done"] = calls[i]["done"] or ts
                    for b in blocks:
                        if b.get("type") == "tool_result" and b.get("tool_use_id") in calls and not b.get("is_error") \
                                and not re.search("running in background|Async agent launched", json.dumps(b)):
                            calls[b["tool_use_id"]]["done"] = calls[b["tool_use_id"]]["done"] or ts
                except Exception:
                    continue
    except (OSError, TypeError):
        return None
    return list(calls.values())


def ago(seconds: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - seconds))


def reviews(path: str) -> dict:
    """{kind: [ids]} of the finished, fresh, independent reviews in this session; None if unknown."""
    calls, found = history(path), {}
    for c in calls or []:
        i, kind = c["input"], ""
        if c["name"] == "Bash" and CODEX_RE.search(str(i.get("command"))):
            kind = "Codex"
        elif c["name"] in ("Agent", "Task") and "devkit:learn" not in str(i.get("prompt")) \
                and REVIEW_RE.search("%s %s" % (i.get("description"), i.get("subagent_type"))) \
                and i.get("model") in (None, "opus", "fable") and i.get("subagent_type") != "fork":
            kind = "Opus agent"
        if kind and c["done"] and c["ts"] >= ago(12 * HOUR):
            found.setdefault(kind, []).append(c["id"])
    return None if calls is None else found


def pr_is_large(message: str, cwd: str) -> bool:
    """The size of the pull request that the message names, else of the branch in cwd."""
    try:
        out = subprocess.run(["gh", "pr", "view", *PR_RE.findall(message)[:1], "--json", "additions,deletions,files"],
                             cwd=cwd or None, capture_output=True, text=True, timeout=3, stdin=subprocess.DEVNULL)
        pr = json.loads(out.stdout)
        return len(pr["files"]) > 5 or pr["additions"] + pr["deletions"] > 200 \
            or any(RISKY_RE.search(f["path"]) for f in pr["files"])
    except Exception:
        return False


def not_ready(event: dict, message: str, said: dict, state: dict) -> str:
    """The reason to send the agent back, or ""."""
    choice, p = said["state"]
    if choice != "ready" or p < SURE_READY or state["stops"] >= MAX_STOPS:
        return ""
    if not (said["size"][0] == "large" and said["size"][1] >= SURE_LARGE) \
            and not pr_is_large(message, event.get("cwd") or ""):
        return ""
    prs, found = set(PR_RE.findall(message)), reviews(event.get("transcript_path"))
    if found is None:  # no transcript: only the words count
        found = {"Codex": [""], "Opus agent": [""]} if said["review"][0] == "done" else {}
    # A review that was used for other pull requests does not count for this one.
    good = {k: [i for i in ids if not state["used"].get(i) or not prs or prs & set(state["used"][i])]
            for k, ids in found.items()}
    missing = ", ".join(k for k in ("Codex", "Opus agent") if not good.get(k))
    known = prs and all(any(prs <= set(state["used"].get(i, [])) for i in ids) for ids in good.values())
    if missing or said["review"][0] != "done" and not (known and said["review"][0] == "silent"):
        state["stops"] += 1
        return (NO_RUN % missing) if said["review"][0] == "done" else \
            NOT_REVIEWED % (missing or "nothing, but the answer must name the reviews and their result")
    for i in sum(good.values(), []):
        state["used"][i] = sorted(prs | set(state["used"].get(i, [])))
    return ""


def own_mistake(event: dict, message: str, said: dict, state: dict) -> str:
    """Save the mistake. Return the order to learn, one time per hour."""
    if said["mistake"][0] != "own" or said["mistake"][1] < SURE_OWN or state["own"]:
        return ""
    state["own"], path = True, event.get("transcript_path") or ""
    row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "cwd": event.get("cwd", ""),
           "p": round(said["mistake"][1], 3), "strength": "medium", "harness": "claude", "kind": "self",
           "prompt": "(own mistake, reported by the agent, %s)" % uuid.uuid4().hex[:8],
           "agent": message[:1500], "session": str(event.get("session_id") or "")}
    jev._append(os.path.join(lib.feedback_dir(), "unhappy.jsonl"), row)
    learned = any("devkit:learn" in json.dumps(c["input"]) and c["name"] in ("Skill", "Agent", "Task")
                  and max(c["ts"], c["done"]) >= ago(HOUR) for c in history(path) or [])
    if learned or time.time() - state["told"] < HOUR:
        return ""
    state["told"] = time.time()
    return LEARN % (lib.record_id(row), path)


def handle(event: dict) -> None:
    """Never raises."""
    try:
        message = lib.redact_secrets(str(event.get("last_assistant_message") or "").strip())
        if not message or lib.harness() != "claude":
            return
        key = jev.api_key()
        if len(key) < 20 or " " in key:
            return
        state = {"stops": 0, "own": False, "told": 0, "used": {}}
        path = os.path.join(lib.feedback_dir(), "ready", re.sub(r"[^\w-]", "_", str(event.get("session_id"))) + ".json")
        try:
            with open(path, encoding="utf-8") as f:
                state.update(json.load(f))
        except (OSError, ValueError):
            pass
        if not event.get("stop_hook_active"):  # the end of a new turn
            state.update(stops=0, own=False)
        text = message if len(message) <= 6000 else message[:4000] + "\n...\n" + message[-2000:]
        answers = jev.with_deadline(lambda: jev.ask_jev({"agent_message": text}, key, QUESTIONS), jev.JEV_TIMEOUT)
        said = {}
        for name in QUESTIONS:
            choice, probs = jev.answer(answers, name)
            said[name] = (choice, probs.get(choice, 0))
        found = []
        for check in (not_ready, own_mistake):
            try:
                found.append(check(event, message, said, state))
            except Exception:
                found.append("")
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(state, f)
        except OSError:
            pass
        if any(found):
            reason = "\n\n".join(filter(None, found)) + ("" if found[0] else ONLY_LEARN)
            print(json.dumps({"decision": "block", "reason": reason}))
    except Exception:
        pass


if __name__ == "__main__":
    handle(lib.read_event())

#!/usr/bin/env python3
"""Stop hook (Claude Code): ask Jev what the agent's final message says, and send the agent back
one time per turn when
- it calls a large change ready, but not that independent reviews were done, or it says so and this
  session has no run of Codex or of a review agent;
- it reports a mistake of its own: append a record (kind "self") to <feedback>/unhappy.jsonl and
  tell the agent to learn from it in a background subagent.
Any error means: no stop. Always exits 0.
"""
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jev  # noqa: E402
import lib  # noqa: E402

# Set with 34 real final messages (2026-12-26): stops each "can be merged" without a review, and no
# message about an install, a clean-up or a small change.
SURE_READY = 0.7
SURE_LARGE = 0.8
SURE_OWN = 0.8    # own mistake
HOUR = 3600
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
            "own": "Says that the agent did something wrong, said something false, forgot something or "
                   "caused a problem, or that a review or test found faults in the agent's work.",
            "none": "Reports no mistake of the agent: normal results, limits, open points, or problems "
                    "made by others.",
        },
    },
}
NOT_REVIEWED = (
    "devkit: you call a large change ready, but not reviewed independently. Follow \"Before you say ready\" of "
    "the devkit context: start the missing reviews now and tell the user that the change is not reviewed "
    "yet and must wait. If the reviews are done, say so in the answer. Then write the complete corrected "
    "answer, it replaces the last one. If the change is really small, end with one short line.")
NO_RUN = (
    "devkit: you say that the change had independent reviews, but this session has no run of: %s. Do the "
    "missing review, or say where it ran. Then write the complete corrected answer, it replaces the last one.")
LEARN = (
    "devkit: you report a mistake of your own (saved, id %s). If it is not fixed yet, fix it now, in every "
    "place of the project where it occurs. Then start one subagent in the background (Agent tool, "
    "run_in_background) that runs the devkit:learn skill for this record: give it the id, the cause and this "
    "transcript: %s. Do not wait for it and do not repeat your answer: end with one short line.")


def tool_calls(path: str) -> list:
    """[(time, name, input as text)] of the tool calls of the agent in the transcript."""
    out = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if '"tool_use"' not in line or not re.search("codex|review|devkit:learn", line, re.I):
                    continue
                try:
                    row = json.loads(line)
                    if row.get("type") == "assistant":
                        out += [(str(row.get("timestamp"))[:19], b["name"], json.dumps(b.get("input")))
                                for b in row["message"]["content"] if b.get("type") == "tool_use"]
                except Exception:
                    continue
    except (OSError, TypeError):
        pass
    return out


def runs(path: str) -> set:
    """The kinds of independent review that ran in this session."""
    found = set()
    for _, name, text in tool_calls(path):
        if name == "Bash" and re.search(r"\bcodex\b.*\b(exec|review)\b", text):
            found.add("Codex")
        if name in ("Agent", "Task") and re.search("review", text, re.I):
            found.add("review agent")
    return found


def learned(path: str, session: str) -> bool:
    """True when this session learned, or was told to learn, in the last hour."""
    now = time.time()
    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now - HOUR))
    if any(ts >= since and name in ("Skill", "Agent", "Task") and "devkit:learn" in text
           for ts, name, text in tool_calls(path)):
        return True
    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now - HOUR))
    return any(r.get("session") == session and str(r.get("ts")) >= since
               for r in lib._records(os.path.join(lib.feedback_dir(), "unhappy.jsonl")))


def reasons(event: dict, message: str, answers: dict) -> list:
    said = {}
    for name in QUESTIONS:
        choice, probs = jev.answer(answers, name)
        said[name] = (choice, probs.get(choice, 0))
    out, path = [], event.get("transcript_path") or ""
    if said["state"][0] == "ready" and said["state"][1] >= SURE_READY \
            and said["size"][0] == "large" and said["size"][1] >= SURE_LARGE:
        missing = sorted({"Codex", "review agent"} - runs(path))
        if said["review"][0] in ("silent", "missing"):
            out.append(NOT_REVIEWED)
        elif said["review"][0] == "done" and missing:
            out.append(NO_RUN % ", ".join(missing))
    session = str(event.get("session_id") or "")
    if said["mistake"][0] == "own" and said["mistake"][1] >= SURE_OWN and not learned(path, session):
        row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "cwd": event.get("cwd", ""),
               "p": round(said["mistake"][1], 3), "prompt": "(own mistake, reported by the agent)",
               "strength": "medium", "harness": "claude", "kind": "self", "agent": message[:1500],
               "session": session}
        jev._append(os.path.join(lib.feedback_dir(), "unhappy.jsonl"), row)
        out.append(LEARN % (lib.record_id(row), path))
    return out


def handle(event: dict) -> None:
    """Never raises."""
    try:
        message = lib.redact_secrets(str(event.get("last_assistant_message") or "").strip())
        key = jev.api_key()
        if not message or event.get("stop_hook_active") or lib.harness() != "claude" \
                or len(key) < 20 or " " in key:
            return
        state = {"agent_message": message if len(message) <= 6000 else message[:4000] + "\n...\n" + message[-2000:]}
        found = reasons(event, message, jev.with_deadline(
            lambda: jev.ask_jev(state, key, QUESTIONS), jev.JEV_TIMEOUT))
        if found:
            print(json.dumps({"decision": "block", "reason": "\n\n".join(found)}))
    except Exception:
        pass


if __name__ == "__main__":
    handle(lib.read_event())

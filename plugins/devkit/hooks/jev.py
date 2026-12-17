#!/usr/bin/env python3
"""UserPromptSubmit hook: ask TypeSafe Jev if the user is unhappy with the agent and how
strongly. When unhappy, append a record to <feedback>/unhappy.jsonl and (Claude Code) tell
the agent to run the learn skill in this turn. Always exits 0.

Source: andmev/devkit core/hooks/jev_prompt.py @ 226c5b0 (v2). Cut only: removed the
route question, the per-project Jev switch, the per-harness log folders and the reminder
(the session start hook gives it now). Added the "harness" field.
"""
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402

THRESHOLD = 0.8
MAX_CHARS = 4000
JEV_URL = "https://api.typesafe.ai/v1/systemone"
JEV_TIMEOUT = 3.0
STRENGTH_LEVELS = ("mild", "medium", "strong")
QUESTIONS = {
    "unhappy": {
        "type": "noul",
        "instructions": (
            "This is a message from a developer to an AI coding agent. "
            "Is the developer unhappy, frustrated or correcting a mistake "
            "that the agent made?"
        ),
    },
    "strength": {
        "type": "score",
        "instructions": (
            "This is a message from a developer to an AI coding agent. "
            "If the developer is unhappy with the agent, how strong is the anger? "
            "Rate it by how serious the agent's mistake was."
        ),
        "criteria": [
            "Mild: style, length of the answer, or a small annoyance.",
            "Medium: a wrong action that can be undone, for example git push --force "
            "or editing the wrong file.",
            "Strong: a destructive or unsafe action, for example rm -rf, data loss, "
            "or a production change without permission.",
        ],
    },
}


def api_key() -> str:
    key = os.environ.get("TYPESAFE_API_KEY", "")
    if key:
        return key
    path = os.environ.get("TYPESAFE_API_KEY_FILE", "")
    if path:
        try:
            with open(path, encoding="utf-8") as handle:
                return handle.read().strip()
        except OSError:
            return ""
    try:
        return subprocess.run(
            ["security", "find-generic-password", "-s", "typesafe-api-key", "-w"],
            capture_output=True, text=True, timeout=1, stdin=subprocess.DEVNULL,
        ).stdout.strip()
    except Exception:
        return ""


def parse_strength(ans) -> tuple:
    """(strength name or None, score or None). The most probable level wins; else the
    rounded score."""
    try:
        score = float(ans["score"])
    except Exception:
        return None, None
    level = None
    probs = ans.get("probabilities") if isinstance(ans, dict) else None
    if isinstance(probs, dict) and probs:
        try:
            level = int(max(probs, key=lambda k: float(probs[k])))
        except Exception:
            level = None
    if level is None:
        level = int(round(score))
    level = max(0, min(len(STRENGTH_LEVELS) - 1, level))
    return STRENGTH_LEVELS[level], round(score, 3)


def ask_jev(prompt: str, key: str) -> dict:
    body = {"model": "jev-latest", "state": prompt, "questions": QUESTIONS}
    req = urllib.request.Request(
        JEV_URL, data=json.dumps(body).encode(),
        headers={"Authorization": "Bearer %s" % key, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=JEV_TIMEOUT) as resp:
        answers = json.load(resp)["answers"]
    if not isinstance(answers, dict):
        raise ValueError("answers is not a map")
    return answers


def with_deadline(fn, seconds: float):
    """Run fn() in a daemon thread; raise TimeoutError after `seconds` (urlopen's
    timeout is per socket operation, so this limits the whole call)."""
    box = {}

    def run():
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(seconds)
    if "value" in box:
        return box["value"]
    raise box.get("error") or TimeoutError("Jev took more than %.1f s" % seconds)


NOTICE = "Jev: the user is unhappy with you (%s). Run the devkit learn skill now, then answer."


def log_unhappy(event: dict, clean: str, answers: dict, harness: str) -> None:
    p = float(answers["unhappy"]["noul"])
    if p < THRESHOLD:
        return
    strength, score = parse_strength(answers.get("strength"))
    folder = lib.feedback_dir()
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "unhappy.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "cwd": event.get("cwd", ""),
            "p": round(p, 3), "prompt": clean, "strength": strength,
            "strength_score": score, "harness": harness,
        }, ensure_ascii=False) + "\n")
    if harness == "claude":  # Copilot CLI drops the output of this hook
        print(json.dumps(lib.context_json(NOTICE % (strength or "medium"), harness,
                                          "UserPromptSubmit")))


def handle(event: dict) -> None:
    """Never raises."""
    try:
        prompt = str(event.get("prompt") or "").strip()
        key = api_key() if prompt else ""
        if len(key) < 20 or " " in key:   # no prompt, or not an API key: never send it
            return
        clean = lib.redact_secrets(prompt)[:MAX_CHARS]
        answers = with_deadline(lambda: ask_jev(clean, key), JEV_TIMEOUT)
        log_unhappy(event, clean, answers, lib.harness())
    except Exception:
        pass


if __name__ == "__main__":
    handle(lib.read_event())

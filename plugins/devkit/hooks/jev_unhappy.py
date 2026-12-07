#!/usr/bin/env python3
"""UserPromptSubmit hook: ask TypeSafe Jev if the user is unhappy with the agent, and how strongly.

Ported from andmev/dev-kit v1 plugins/kit/hooks/jev_unhappy.py; changes:
- added a strength question (TypeSafe "score" type, an ordered rubric) to the same
  request as the "unhappy" question. Levels: 0 mild, 1 medium, 2 strong. Each record
  gets two new fields: "strength" (mild|medium|strong, or null if Jev gave no usable
  answer) and "strength_score" (the expected level, 0.0 to 2.0). Score type docs:
  https://docs.typesafe.ai/primitives/score
- removed the KIT_CODEX_REVIEW guard (v1 kit-codex only).
- sends nothing when the "Permissions" section of the project's AGENTS.md or CLAUDE.local.md
  answers "deny" or "ask" for Jev (devkit D19), the same switch as jev_router.py
  (devkitlib.jev_denied). A hook cannot ask, so "ask" sends nothing.
- the secret patterns are in devkitlib.SECRET_PATTERNS (shared with jev_router.py).
- the child sets its stdin, stdout and stderr to /dev/null right after the fork, so that
  Claude Code does not wait for the network call
  (https://code.claude.com/docs/en/hooks#hooks-that-start-a-background-process).
- before the fork, prints a reminder when unhandled records exist, so that Claude runs the
  devkit learn skill (D25). Plain stdout of this hook is added as context.
- the work after the fork is in handle(), so that tests can call it without a fork.

Positive results go to ~/.claude/feedback/unhappy.jsonl for the `learn` skill. The file and
the fields ts, cwd, p, prompt are the same as in v1, so old records stay readable.
The hook never blocks the prompt: it forks, the parent exits 0 at once, and all errors are silent.
The API key comes from $TYPESAFE_API_KEY or from the macOS Keychain item "typesafe-api-key".
"""
import hashlib, json, os, subprocess, sys, time, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import devkitlib  # noqa: E402

THRESHOLD = 0.8
LOG_DIR = os.path.expanduser("~/.claude/feedback")
MAX_CHARS = 4000
JEV_URL = "https://api.typesafe.ai/v1/systemone"

STRENGTH_LEVELS = ("mild", "medium", "strong")   # index = score level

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


def redact(text: str) -> str:
    return devkitlib.redact_secrets(text)[:MAX_CHARS]


def api_key() -> str:
    key = os.environ.get("TYPESAFE_API_KEY", "")
    if key:
        return key
    try:
        return subprocess.run(
            ["security", "find-generic-password", "-s", "typesafe-api-key", "-w"],
            capture_output=True, text=True, timeout=2,
        ).stdout.strip()
    except Exception:
        return ""


def parse_strength(ans) -> tuple:
    """Return (strength name or None, score or None) from a Jev score answer.

    The level with the highest probability gives the name. Without usable
    probabilities, the rounded score gives it.
    """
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


def classify(prompt: str, key: str) -> tuple:
    """Return (p_unhappy, strength, strength_score). Raise on network or format errors
    of the "unhappy" answer; a bad "strength" answer gives (p, None, None)."""
    body = {"model": "jev-latest", "state": prompt, "questions": QUESTIONS}
    req = urllib.request.Request(
        JEV_URL,
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        answers = json.load(resp)["answers"]
    p = float(answers["unhappy"]["noul"])
    strength, score = parse_strength(answers.get("strength"))
    return p, strength, score


def handle(event: dict) -> None:
    """The work of the forked child. May raise; the caller is silent."""
    if devkitlib.jev_denied(event.get("cwd") or os.getcwd()):
        return                          # project denies Jev (D19): send nothing
    key = api_key()
    if len(key) < 20 or " " in key:   # not an API key: never send it
        return
    clean = redact((event.get("prompt") or "").strip())
    p, strength, score = classify(clean, key)
    if p >= THRESHOLD:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(os.path.join(LOG_DIR, "unhappy.jsonl"), "a") as f:
            f.write(json.dumps({
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "cwd": event.get("cwd", ""),
                "p": round(p, 3),
                "prompt": clean,
                "strength": strength,
                "strength_score": score,
            }, ensure_ascii=False) + "\n")


def record_id(r: dict) -> str:
    """Same id as the learn skill: <ts>-<first 12 hex chars of sha256(prompt)>."""
    return r.get("ts", "") + "-" + hashlib.sha256(r.get("prompt", "").encode()).hexdigest()[:12]


def unhandled_count() -> int:
    """Count logged unhappy records that the learn skill has not handled yet. Local files only."""
    done = set()
    hp = os.path.join(LOG_DIR, "handled.jsonl")
    if os.path.exists(hp):
        with open(hp) as f:
            for line in f:
                try:
                    done.add(json.loads(line)["id"])
                except Exception:
                    pass
    n = 0
    up = os.path.join(LOG_DIR, "unhappy.jsonl")
    if os.path.exists(up):
        with open(up) as f:
            for line in f:
                try:
                    if record_id(json.loads(line)) not in done:
                        n += 1
                except Exception:
                    pass
    return n


def remind() -> None:
    """Plain stdout of a UserPromptSubmit hook becomes context for Claude
    (https://code.claude.com/docs/en/hooks). Tell Claude to run the learn skill (D25)."""
    try:
        n = unhandled_count()
    except Exception:
        return
    if n:
        print(f"devkit: {n} unhandled unhappy-user event(s) in ~/.claude/feedback/unhappy.jsonl. "
              "Before other work, run the devkit learn skill on them: find what went wrong and add "
              "the rule by strength (strong = deny/hook, medium = dated rule, mild = memory).")


def detach_stdio() -> None:
    """Point fds 0, 1 and 2 to /dev/null. Else the child keeps the hook's pipes open
    and Claude Code waits for it (docs: hooks#hooks-that-start-a-background-process)."""
    null = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(null, fd)
    if null > 2:
        os.close(null)


def main() -> None:
    try:
        event = json.load(sys.stdin)
    except Exception:
        return
    if not isinstance(event, dict):
        return
    prompt = (event.get("prompt") or "").strip()
    if len(prompt) < 4 or prompt.startswith("/"):
        return
    remind()                    # events logged by earlier prompts (one prompt later than the event)
    sys.stdout.flush()
    if os.fork() != 0:          # parent returns at once; the child does the work
        return
    try:
        detach_stdio()
        os.setsid()
        handle(event)
    except Exception:
        pass
    finally:
        os._exit(0)


if __name__ == "__main__":
    main()

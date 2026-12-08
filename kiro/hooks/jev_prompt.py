#!/usr/bin/env python3
"""UserPromptSubmit hook: one TypeSafe Jev request per prompt gives the route of the prompt
and tells if the user is unhappy with the agent, and how strongly.

Was jev_unhappy.py (devkit v0.1, ported from andmev/dev-kit v1). Changes for D28 / D31:
- a third question, "route" (TypeSafe "choice" type: one option from a set,
  https://docs.typesafe.ai/primitives/choice), is in the same request as "unhappy" and
  "strength". Options: question, simple, medium, complex, risky.
- the call is synchronous, because Claude must see the route before it handles the
  prompt. The hook prints one line to stdout, which Claude Code adds as context
  (https://code.claude.com/docs/en/hooks):
      devkit route: <class> (p=<probability of the class, 0.00>)
  It prints "devkit route: unknown" when Jev fails, takes more than JEV_TIMEOUT seconds,
  gives no usable route, has no key, or when the project denies or asks for Jev
  (devkitlib.jev_denied, D19). Claude then picks the class by references/routing.md.
- no fork: the unhappy log is written in the same process, after the route line.
- Keychain timeout 1 s and Jev deadline 3 s, so that the hook ends in its 5 s limit.

Kept from jev_unhappy.py:
- the "strength" question (TypeSafe "score" type, https://docs.typesafe.ai/primitives/score).
  Levels: 0 mild, 1 medium, 2 strong. Each record has "strength" (mild|medium|strong, or
  null if Jev gave no usable answer) and "strength_score" (the expected level, 0.0 to 2.0).
- secret redaction before sending (devkitlib.SECRET_PATTERNS).
- the reminder line for the learn skill when unhandled records exist (D25).
- the log ~/.claude/feedback/unhappy.jsonl with the fields ts, cwd, p, prompt, strength,
  strength_score, and the record id <ts>-<sha256(prompt)[:12]> of the learn skill.

Slash commands (prompts that start with "/") get no route line and no Jev call: they are a
manual override. All errors are silent; the hook always exits 0.
The API key comes from $TYPESAFE_API_KEY, from the file named by $TYPESAFE_API_KEY_FILE, or
from the macOS Keychain item "typesafe-api-key".
"""
import hashlib, json, os, subprocess, sys, threading, time, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import devkitlib  # noqa: E402
import harness_io  # noqa: E402

THRESHOLD = 0.8
LOG_DIR = os.path.expanduser("~/.claude/feedback")
# The log path as the learn skill of each harness names it (main() sets LOG_DIR per harness).
LOG_SHOWN = {"claude": "~/.claude/feedback", "kiro": "~/.kiro/feedback",
             "opencode": "~/.config/opencode/devkit/feedback"}
MAX_CHARS = 4000
JEV_URL = "https://api.typesafe.ai/v1/systemone"
JEV_TIMEOUT = 3.0          # seconds for the whole Jev call; the hook limit is 5 s

STRENGTH_LEVELS = ("mild", "medium", "strong")   # index = score level
ROUTES = ("question", "simple", "medium", "complex", "risky")
UNKNOWN = "devkit route: unknown"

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
    "route": {
        "type": "choice",
        "instructions": (
            "This is a message from a developer to an AI coding agent. "
            "What kind of work does the message ask the agent to do?"
        ),
        "criteria": {
            "question": "A question or talk. The agent answers; no code changes.",
            "simple": "A small, clear code change, for example a typo, one value or one function.",
            "medium": "A clear code change over several files.",
            "complex": "A new feature, design work, or a task with an unclear scope.",
            "risky": "A change to database migrations, auth, payments or money, deletes "
                     "of data or files, or production.",
        },
    },
}


def redact(text: str) -> str:
    return devkitlib.redact_secrets(text)[:MAX_CHARS]


def api_key() -> str:
    key = os.environ.get("TYPESAFE_API_KEY", "")
    if key:
        return key
    # A file that holds only the key (for example a 0600 file of the Kiro smoke test), so
    # that the key is not in the env of the agent and its shell commands.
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
            capture_output=True, text=True, timeout=1,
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


def parse_route(ans) -> tuple:
    """Return (class, probability) from a Jev choice answer, or (None, None).
    The probability is that of the chosen option; without it, the confidence."""
    try:
        choice = str(ans["choice"])
    except Exception:
        return None, None
    if choice not in ROUTES:
        return None, None
    try:
        p = float(ans["probabilities"][choice])
    except Exception:
        try:
            p = float(ans["confidence"])
        except Exception:
            return None, None
    return choice, max(0.0, min(1.0, p))


def ask_jev(prompt: str, key: str) -> dict:
    """Send one request with all questions. Return the "answers" map. Raise on errors."""
    body = {"model": "jev-latest", "state": prompt, "questions": QUESTIONS}
    req = urllib.request.Request(
        JEV_URL,
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=JEV_TIMEOUT) as resp:
        answers = json.load(resp)["answers"]
    if not isinstance(answers, dict):
        raise ValueError("answers is not a map")
    return answers


def with_deadline(fn, seconds: float):
    """Run fn() in a daemon thread. Return its value, or raise its error, or raise
    TimeoutError after `seconds`. The urlopen timeout is per socket operation (DNS is not
    in it), so this gives a limit for the whole call."""
    box = {}

    def run():
        try:
            box["value"] = fn()
        except BaseException as exc:      # noqa: BLE001 - give it to the caller
            box["error"] = exc

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(seconds)
    if "value" in box:
        return box["value"]
    raise box.get("error") or TimeoutError("Jev took more than %.1f s" % seconds)


def log_dir(harness: str) -> str:
    """Folder of unhappy.jsonl and handled.jsonl: below the harness home (Kiro: KIRO_HOME;
    OpenCode: the devkit folder of its config folder)."""
    if harness == "kiro":
        return os.path.join(os.environ.get("KIRO_HOME") or os.path.expanduser("~/.kiro"),
                            "feedback")
    if harness == "opencode":       # OpenCode config folder, as rules.opencode_home()
        config, error = devkitlib.opencode_config_dir()
        if error:
            raise ValueError(error)
        return os.path.join(config, "devkit", "feedback")
    return os.path.expanduser("~/.claude/feedback")


def log_unhappy(event: dict, clean: str, answers: dict) -> None:
    """Append a record when the "unhappy" answer is THRESHOLD or more. May raise."""
    p = float(answers["unhappy"]["noul"])
    if p < THRESHOLD:
        return
    strength, score = parse_strength(answers.get("strength"))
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


def handle(event: dict, out=None) -> None:
    """Print the route line to `out` (default stdout), then write the unhappy record.
    Never raises."""
    out = out or sys.stdout
    answers = None
    clean = ""
    try:
        if not devkitlib.jev_denied(event.get("cwd") or os.getcwd()):   # D19
            key = api_key()
            if len(key) >= 20 and " " not in key:     # else not an API key: never send it
                clean = redact((event.get("prompt") or "").strip())
                answers = with_deadline(lambda: ask_jev(clean, key), JEV_TIMEOUT)
    except Exception:
        answers = None
    line = UNKNOWN
    if answers is not None:
        cls, p = parse_route(answers.get("route"))
        if cls:
            line = "devkit route: %s (p=%.2f)" % (cls, p)
    try:
        print(line, file=out)
        out.flush()
    except Exception:
        pass
    if answers is not None:
        try:
            log_unhappy(event, clean, answers)
        except Exception:
            pass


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


def remind(harness: str = "claude") -> None:
    """Plain stdout of a UserPromptSubmit hook becomes context for Claude
    (https://code.claude.com/docs/en/hooks). Tell Claude to run the learn skill (D25)."""
    try:
        n = unhandled_count()
    except Exception:
        return
    if n:
        shown = LOG_SHOWN.get(harness, LOG_SHOWN["claude"])
        if (harness == "kiro" and os.environ.get("KIRO_HOME")) or \
                (harness == "opencode" and (os.environ.get("XDG_CONFIG_HOME")
                                            or os.environ.get("OPENCODE_CONFIG_DIR"))):
            shown = LOG_DIR                 # a custom profile folder: name its real folder
        mild = "memory" if harness == "claude" else "note"
        print(f"devkit: {n} unhandled unhappy-user event(s) in {shown}/unhappy.jsonl. "
              "Before other work, run the devkit learn skill on them: find what went wrong and add "
              f"the rule by strength (strong = deny/hook, medium = dated rule, mild = {mild}).")


def main() -> None:
    # Claude and Kiro both send the prompt in the stdin field "prompt" and take plain stdout
    # as context, so the printed lines are the same (harness_io.py).
    global LOG_DIR
    harness = harness_io.harness_from_argv()
    if harness != "claude":
        try:
            LOG_DIR = log_dir(harness)
        except ValueError as e:     # OPENCODE_CONFIG_DIR set but empty: warn, then fail open
            sys.stderr.write("devkit: %s jev_prompt.py does nothing.\n" % e)
            return
    event = harness_io.read_event(harness)
    if not event:
        return
    if not devkitlib.devkit_active(event.get("cwd") or os.getcwd()):
        return                  # devkit is not set up in this project (D27)
    prompt = (event.get("prompt") or "").strip()
    if not prompt or prompt.startswith("/"):
        return                  # slash command: a manual override, no route
    if harness == "opencode" and prompt.startswith("@devkit-"):
        return                  # an OpenCode skill mention: the same manual override
    remind(harness)            # events logged by earlier prompts (one prompt later than the event)
    if len(prompt) < 4:
        print(UNKNOWN)          # too short to classify, for example "ok"
        return
    handle(event)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)

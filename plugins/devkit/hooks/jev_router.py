#!/usr/bin/env python3
"""PreToolUse hook: TypeSafe Jev picks the model of a Claude Code subagent.

Ported from andmev/dev-kit v1 plugins/kit/hooks/jev_router.py; changes:
- the switch is no longer "router: on" in .claude/conveyor.md (that file is gone). The
  router is ON unless the project's AGENTS.md "Permissions" section denies Jev
  ("May task text go to Jev (TypeSafe)? deny"). See devkitlib.jev_denied().
- removed the Codex spawn_agent path: it needed the v1 kit Codex role files
  (plugins/kit/codex/agents, install-agents), which devkit does not have.
- ALLOWLIST: removed "kit:implementer" (no such agent in devkit).
- imports devkitlib instead of kitlib; log in ~/.claude/devkit/router.log.

The hook runs only when all of these are true:
- tool Agent (alias Task);
- subagent_type is in ALLOWLIST (no subagent_type means general-purpose);
- the call does not set "model";
- AGENTS.md does not deny Jev.

The hook sends a redacted excerpt of description + prompt to Jev. If the
confidence is 0.6 or more, it returns "allow" with updatedInput, which is the
full original input with "model" set. In all other cases, and on all errors,
it prints nothing and the input stays unchanged.

Each decision goes to ~/.claude/devkit/router.log, without prompt text.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import devkitlib  # noqa: E402

ALLOWLIST = {"general-purpose", "Explore"}
MODELS = ("haiku", "sonnet", "opus")
THRESHOLD = 0.6
MAX_CHARS = 3000
JEV_URL = "https://api.typesafe.ai/v1/systemone"
JEV_TIMEOUT = 3.0

# Same patterns as jev_unhappy.py.
SECRET_PATTERNS = [
    r"sk-[A-Za-z0-9_\-]{16,}",
    r"gh[pousr]_[A-Za-z0-9]{20,}", r"github_pat_[A-Za-z0-9_]{20,}",
    r"AKIA[0-9A-Z]{16}", r"xox[abprs]-[A-Za-z0-9\-]{10,}",
    r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}",
    r"(?i)bearer\s+[A-Za-z0-9._\-]{16,}",
    r"(?i)(password|passwd|pwd|secret|token|api[_-]?key)\s*[:=]\s*\S+",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----",
    r"[A-Za-z0-9+/_\-]{40,}",
    r"[\w.+\-]+@[\w\-]+\.[\w.\-]+",
]

QUESTION = {
    "type": "choice",
    "instructions": (
        "This is a task brief for an AI coding subagent. Which model size does the task need?"
    ),
    "criteria": {
        "haiku": "Search, read or list files, or a trivial mechanical edit.",
        "sonnet": "Normal implementation, tests, docs, refactors or plain features.",
        "opus": "Design, security, payments or money, data migrations, or hard debugging.",
    },
}


def redact(text: str) -> str:
    text = text[: MAX_CHARS * 2]
    for pat in SECRET_PATTERNS:
        text = re.sub(pat, "[REDACTED]", text)
    return text[:MAX_CHARS]


def api_key() -> str:
    key = os.environ.get("TYPESAFE_API_KEY", "")
    if not key:
        try:
            key = subprocess.run(
                ["security", "find-generic-password", "-s", "typesafe-api-key", "-w"],
                capture_output=True, text=True, timeout=1,
            ).stdout.strip()
        except Exception:
            key = ""
    if len(key) < 20 or " " in key:   # not an API key: never send it
        return ""
    return key


def ask_jev(state: str, key: str) -> tuple:
    """Return (choice, confidence). Raise on network or format errors."""
    body = {"model": "jev-latest", "state": state, "questions": {"model": QUESTION}}
    req = urllib.request.Request(
        JEV_URL,
        data=json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=JEV_TIMEOUT) as resp:
        ans = json.load(resp)["answers"]["model"]
    return str(ans["choice"]), float(ans["confidence"])


def log(entry: dict) -> None:
    try:
        d = devkitlib.state_dir()
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "router.log"), "a") as f:
            f.write(json.dumps(entry) + "\n")
    except Exception:
        pass


def decide(event: dict, ask=None) -> dict:
    """Return the hook output for an event, or {} to change nothing."""
    if event.get("tool_name") not in ("Agent", "Task"):
        return {}
    tool_input = event.get("tool_input")
    if not isinstance(tool_input, dict):
        return {}
    if tool_input.get("model"):
        return {}
    stype = tool_input.get("subagent_type") or "general-purpose"
    if stype not in ALLOWLIST:
        return {}
    if devkitlib.jev_denied(event.get("cwd") or os.getcwd()):
        return {}
    entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "type": stype}
    try:
        key = api_key()
        if not key:
            return {}
        text = "%s\n\n%s" % (tool_input.get("description") or "", tool_input.get("prompt") or "")
        choice, conf = (ask or ask_jev)(redact(text), key)
    except Exception as exc:
        entry.update({"choice": None, "error": type(exc).__name__})
        log(entry)
        return {}
    entry.update({"choice": choice, "confidence": round(conf, 3)})
    if choice not in MODELS or conf < THRESHOLD:
        entry["applied"] = False
        log(entry)
        return {}
    entry["applied"] = True
    log(entry)
    updated = dict(tool_input)
    updated["model"] = choice
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
            "permissionDecisionReason": "devkit Jev router set model=%s" % choice,
            "updatedInput": updated,
            "additionalContext": (
                "The devkit Jev router set model=%s for this %s subagent (confidence %.2f)."
                % (choice, stype, conf)
            ),
        }
    }


def main() -> int:
    """Return the exit code. Errors give exit 0 and no output (fail open)."""
    try:
        out = decide(devkitlib.read_event())
        if out:
            devkitlib.emit(out)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())

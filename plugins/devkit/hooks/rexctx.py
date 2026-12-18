"""Rex location block for Copilot CLI; "" whenever Rex is not usable."""
# Claude Code gets the location from Rex's own SessionStart hook (`rex skill setup`); Rex
# installs no hook for Copilot CLI.
import json
import subprocess

SKILL_LINE = "Use the rex skill for Rex commands; if it is not loaded, run `rex skill show`."
UNSURE = "Rex cannot tell which pane you are in: pass explicit -s and -b."


def rex_context(env: dict, harness: str, run=subprocess.run) -> str:
    own = env.get("REX_BLOCK")
    if not own or harness != "copilot":
        return ""
    try:  # --autostart=false: a hook must not start a Rex server
        p = run(["rex", "--autostart=false", "whoami", "--json"], capture_output=True,
                text=True, timeout=2)
        if p.returncode != 0:
            return ""
        who = json.loads(p.stdout)
        session, block = who.get("session_id"), who.get("block_id")  # list JSON raises here
    except Exception:
        return ""
    lines = ["## Rex location", "", "You run inside a Rex terminal.", SKILL_LINE]
    if session and block:
        lines[3:3] = ["- session: %s" % session, "- block: %s" % block]
    if not (session and block) or block != own:  # REX_BLOCK is stale or names another pane
        lines.append(UNSURE)
    return "\n".join(lines)

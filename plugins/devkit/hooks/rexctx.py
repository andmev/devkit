"""Optional Rex block for the SessionStart context; "" whenever Rex is not usable."""
import json
import subprocess

SKILL_LINE = "Load the devkit:rex skill before you use the rex command."
UNSURE = "Rex cannot tell which pane you are in: pass explicit -s and -b."


def rex_context(env: dict, run=subprocess.run) -> str:
    own = env.get("REX_BLOCK")
    if not own:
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
    lines = ["## Rex", "", "You run inside a Rex terminal.", SKILL_LINE]
    if session and block:
        lines[3:3] = ["- session: %s" % session, "- block: %s" % block]
    if not (session and block) or block != own:  # REX_BLOCK is stale or names another pane
        lines.append(UNSURE)
    return "\n".join(lines)

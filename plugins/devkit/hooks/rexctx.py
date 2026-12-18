"""Optional Rex block for the SessionStart context. Python 3.9 standard library only.

Returns "" whenever Rex is not usable: the hook must never fail or slow down a session.
"""
import json
import subprocess

SKILL_LINE = "Load the devkit:rex skill before you use the rex command."
UNSURE = "Rex cannot tell which pane you are in: pass explicit -s and -b."


def rex_context(env: dict, run=subprocess.run) -> str:
    own = env.get("REX_BLOCK")
    if not own:
        return ""
    try:
        p = run(["rex", "whoami", "--json"], capture_output=True, text=True, timeout=2)
        if p.returncode != 0:
            return ""
        who = json.loads(p.stdout)
        session, block = who["session_id"], who["block_id"]
    except Exception:
        return ""
    lines = ["## Rex", "", "You run inside a Rex terminal.", "- session: %s" % session,
             "- block: %s" % block, SKILL_LINE]
    if block != own:
        lines.append(UNSURE)
    return "\n".join(lines)

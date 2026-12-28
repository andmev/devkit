#!/usr/bin/env python3
"""SessionStart hook: give the agent the devkit text, the project rules, the user rules
(Copilot CLI only), the Rex location (Copilot CLI in Rex only), Jev and issue-inbox notes
and a learn reminder (only the reminder on a Claude Code resume or fork,
which keeps its old context). Prints one JSON object. Always exits 0."""
import glob
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib  # noqa: E402
import rexctx  # noqa: E402

CAP = 40000
CLAUDE_CAP = 10000  # UTF-16 units; over it Claude Code keeps only a preview: https://code.claude.com/docs/en/hooks.md
TEXT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "devkit-context.md")
REX_RUN = os.path.normpath(os.path.join(TEXT, "..", "..", "bin", "devkit-rex-run"))


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def build_context(cwd: str, harness: str, home: str, env=None) -> str:
    env = os.environ if env is None else env
    store = lib.store_dir(cwd, create=True) if cwd else ""
    drop = set() if store else {"## Store"}  # drop whole sections, not only their lines
    if not (env.get("REX_BLOCK") and shutil.which("rex", path=env.get("PATH"))):
        drop.add("## Rex")
    keep, skip = [], False
    for line in _read(TEXT).splitlines():
        if line.startswith("## "):
            skip = line.strip() in drop
        if not skip:
            keep.append(line)
    text = "\n".join(keep).replace("{store}", store).replace("{rex_run}", REX_RUN).replace(
        "{rex_servers}", os.path.join(os.path.dirname(TEXT), "rex-servers.md"))
    path = os.path.join(store, "rules.md")
    rules = _read(path).strip() if store else ""
    parts = [text.strip()] + (["## Project rules (%s)\n\n%s" % (path, rules)] if rules else [])
    if harness == "copilot":
        user = _read(os.path.join(home, ".claude", "CLAUDE.md"))
        if user.strip():
            note = "\n[devkit: cut at %d characters]" % CAP if len(user) > CAP else ""
            parts.append("## User rules (~/.claude/CLAUDE.md)\n\n%s%s" % (user[:CAP], note))
    parts += [rexctx.rex_context(env, harness), jev_status(), inbox_reminder(store), learn_reminder()]
    if rules and harness == "claude" and len("\n\n".join(parts).strip().encode("utf-16-le")) // 2 >= CLAUDE_CAP:
        parts[1] = "## Project rules\n\nThey are too long for this text: read all of %s now, before other work." % path
    return "\n\n".join(parts).strip()


def jev_status() -> str:
    try:
        with open(os.path.join(lib.feedback_dir(), "jev-status.json"), encoding="utf-8") as f:
            st = json.load(f)
        if st.get("state") == "no_key":
            return ("devkit: Jev is off on this machine: no TypeSafe API key (README, Jev key). "
                    "Tell the user.")
        if st.get("state") == "error" and int(st.get("fails", 0)) >= 3:
            return "devkit: Jev failed on the last %d prompts (%s). Tell the user." % (
                int(st["fails"]), st.get("error", ""))
    except Exception:
        pass
    return ""


def inbox_reminder(store: str) -> str:
    path = os.path.join(store, "backlog", "inbox.jsonl") if store else ""
    n = sum(bool(s.strip()) for p in glob.glob(path.replace(".jsonl", "*.jsonl")) for s in _read(p).splitlines())
    return ("devkit: %d problem(s) that the user reported wait in %s. Sort them with the "
            "devkit:backlog skill (inbox)." % (n, path)) if n else ""


def learn_reminder() -> str:
    try:  # a bad feedback file must not remove the rest of the context
        n = lib.unhandled_count(lib.feedback_dir())
    except Exception:
        n = 0
    return ("devkit: %d unhandled unhappy record(s) in %s. Before other work, run the devkit "
            "learn skill." % (n, os.path.join(lib.feedback_dir(), "unhappy.jsonl"))) if n else ""


def main() -> None:
    h = "claude"
    try:
        h = lib.harness()
        event = lib.read_event()
        cwd = str(event.get("cwd") or os.getcwd())
        if h == "claude" and event.get("source") in ("resume", "fork"):  # old context stays
            text = "\n\n".join(filter(None, (jev_status(), inbox_reminder(lib.store_dir(cwd)), learn_reminder())))
        else:
            text = build_context(cwd, h, os.path.expanduser("~"))
    except Exception:
        text = ""
    sys.stdout.write(json.dumps(lib.context_json(text, h)))
    sys.stdout.flush()


if __name__ == "__main__":
    main()

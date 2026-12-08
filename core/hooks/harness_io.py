"""Hook I/O layer: one place that knows how a harness sends a hook event and takes a result.

The hook scripts (session_guide.py, jev_prompt.py, jev_router.py) take `--harness <name>`
(default `claude`). They read the event with read_event() and give the result to
write_result().

Claude Code: the event is JSON on stdin; plain stdout of SessionStart and UserPromptSubmit
hooks goes into the context; a JSON object on stdout can carry a decision
(https://code.claude.com/docs/en/hooks); exit 2 blocks a tool, stderr goes to the model.

Kiro CLI 3.8.2 (V3): the same stdin keys (`session_id`, `hook_event_name`, `cwd`, plus `prompt`
for UserPromptSubmit or `tool_name` and `tool_input` for PreToolUse). The prompt comes in the
stdin field `prompt`; the CLI does not set USER_PROMPT. Plain stdout of SessionStart and
UserPromptSubmit goes into the agent context; exit 2 blocks a tool. A Kiro PreToolUse hook can
replace a tool input with `hookSpecificOutput.updatedInput` (Kiro CLI 3.4.0+), but the
`invoke_sub_agent` input has no model field, so the devkit hooks (which only set a subagent
model in Claude Code) write no JSON output for Kiro
(https://kiro.dev/docs/hooks/types/).

OpenCode 2.4.5: there are no hook scripts. The devkit plugin (adapters/opencode/devkit.js) runs
the scripts with `--harness opencode` and sends the same stdin keys as Kiro (`session_id`,
`hook_event_name`, `cwd`, `prompt` or `tool_name` and `tool_input`). For a tool event the plugin
sends the OpenCode tool name and input (`shell`, `edit`, ...); read_event() turns it into the
first devkit (Claude) event (OPENCODE_TOOLS, OPENCODE_INPUT_KEYS). Plain stdout is context for
the plugin; a JSON object on stdout carries the router decision (the plugin reads
`hookSpecificOutput.updatedInput.model`); exit 2 blocks (the plugin throws, stderr is the reason).
`python3 harness_io.py guard <script> <matcher>` is the OpenCode guard runner (see guard_main).

This module uses only the standard library and works on Python 3.9.
"""
import json
import os
import re
import subprocess
import sys

HARNESSES = ("claude", "kiro", "opencode")
DEFAULT = "claude"
BLOCK_CODE = 2


def check(harness: str) -> str:
    if harness not in HARNESSES:
        raise ValueError("unknown harness: %r" % (harness,))
    return harness


def harness_from_argv(argv=None) -> str:
    """Return the harness of `--harness <name>` or `--harness=<name>`. Default and any
    unknown or missing value give "claude" (a hook must not fail on its arguments)."""
    argv = list(sys.argv if argv is None else argv)
    for i, arg in enumerate(argv[1:], start=1):
        value = None
        if arg == "--harness":
            value = argv[i + 1] if i + 1 < len(argv) else None
        elif arg.startswith("--harness="):
            value = arg.split("=", 1)[1]
        else:
            continue
        return value if value in HARNESSES else DEFAULT
    return DEFAULT


def read_event(harness: str = DEFAULT, stream=None) -> dict:
    """Return the hook event as a dict, or {} when stdin is a terminal, empty or not a JSON
    object. Keys are the same for all harnesses: cwd, session_id, hook_event_name, prompt,
    tool_name, tool_input (a key is missing when the harness did not send it)."""
    check(harness)
    stream = sys.stdin if stream is None else stream
    try:
        if stream.isatty():             # never wait for input from a terminal
            return {}
        data = json.load(stream)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    if harness == "opencode" and isinstance(data.get("tool_name"), str):
        events = opencode_events(data)
        return events[0] if events else data
    return data


def write_result(harness: str = DEFAULT, text: str = "", output=None, block: str = "",
                 out=None, err=None) -> int:
    """Give a hook result to the harness. Return the exit code for sys.exit().

    block:  a reason; the tool is blocked (exit 2, the reason on stderr). Nothing else is written.
    output: a JSON object for stdout. Written for Claude and OpenCode (devkit's only output
            sets a subagent model, which Kiro's invoke_sub_agent input does not have).
    text:   plain text for stdout (it becomes agent context) and a newline.
    """
    check(harness)
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    if block:
        err.write(block.rstrip("\n") + "\n")
        err.flush()
        return BLOCK_CODE
    if output is not None and harness in ("claude", "opencode"):
        out.write(json.dumps(output))
    if text:
        out.write(text.rstrip("\n") + "\n")
    out.flush()
    return 0


# ---- OpenCode tool events -----------------------------------------------------------
# OpenCode 2.4.5 tool IDs (packages/core/src/tool/plugin/*.ts) -> devkit (Claude Code) tool
# names, in the order that the guard runner tries them. A tool that is not here gets its raw
# name, and when the name has a "_" also each mcp__<server>__<tool> split (OpenCode names an MCP
# tool <server>_<tool>, packages/core/src/tool/runtime.ts:350-352; a server name can hold "_").
OPENCODE_TOOLS = (
    ("shell", ("Bash",)),
    ("read", ("Read",)),
    ("edit", ("Edit", "MultiEdit")),
    ("write", ("Write",)),
    ("patch", ("Write", "Edit", "MultiEdit")),      # one event set per file of the patch
    ("glob", ("Glob",)),
    ("grep", ("Grep",)),
    ("webfetch", ("WebFetch",)),
    ("websearch", ("WebSearch",)),
    ("subagent", ("Agent", "Task")),
    ("skill", ("Skill",)),
    ("todowrite", ("TodoWrite",)),
)
# OpenCode tool -> (OpenCode input key, Claude input key) pairs. The OpenCode keys stay in the
# input; a Claude key that is already there wins. Other keys (command, pattern, url, ...) have
# the same name in both harnesses.
OPENCODE_INPUT_KEYS = {
    "shell": (("background", "run_in_background"),),
    "read": (("path", "file_path"),),
    "edit": (("path", "file_path"), ("oldString", "old_string"), ("newString", "new_string"),
             ("replaceAll", "replace_all")),
    "write": (("path", "file_path"),),
    "skill": (("id", "skill"),),
    "subagent": (("agent", "subagent_type"),),
}
# OpenCode agent -> the devkit subagent type that jev_router.py knows.
OPENCODE_AGENTS = {"general": "general-purpose", "explore": "Explore"}


def mcp_names(name: str) -> list:
    """<server>_<tool> -> every mcp__<server>__<tool> split."""
    if name.startswith("mcp__"):
        return [name]
    return ["mcp__%s__%s" % (name[:i], name[i + 1:])
            for i, ch in enumerate(name) if ch == "_" and 0 < i < len(name) - 1]


def opencode_names(tool: str) -> list:
    """The devkit names of an OpenCode tool; for an unknown tool its MCP splits, then its name."""
    for known, names in OPENCODE_TOOLS:
        if tool == known:
            return list(names)
    return [n for n in mcp_names(tool) if n != tool] + [tool]


def _abs_path(path, cwd):
    path = os.path.expanduser(path)
    if not os.path.isabs(path) and isinstance(cwd, str) and os.path.isabs(cwd):
        path = os.path.join(cwd, path)
    return os.path.normpath(path) if os.path.isabs(path) else path


_PATCH_FILE = re.compile(r"^\*\*\* (Add|Update|Delete) File: (.+)$")


def parse_patch(text: str) -> list:
    """The files of an OpenCode patch text (packages/core/src/tool/patch-grammar.txt) as
    [{"path", "old", "new"}]: one item for a file and one more for each "Move to" target. An
    added file has old "" and its lines as new; a deleted file has both ""; an updated file has
    the context and "-" lines as old and the context and "+" lines as new. [] when the text
    has no file operation."""
    ops, cur = [], None
    for line in text.splitlines():
        m = _PATCH_FILE.match(line)
        if m:
            cur = {"kind": m.group(1), "path": m.group(2).strip(), "old": [], "new": [], "moves": []}
            ops.append(cur)
        elif cur is None:
            continue
        elif line.startswith("*** Move to: "):
            cur["moves"].append(line[len("*** Move to: "):].strip())
        elif line.startswith("@@") or line.startswith("***"):
            continue
        elif cur["kind"] == "Add":
            cur["new"].append(line[1:] if line.startswith("+") else line)
        elif cur["kind"] == "Update":
            if line.startswith("+"):
                cur["new"].append(line[1:])
            elif line.startswith("-"):
                cur["old"].append(line[1:])
            elif line.startswith(" "):
                cur["old"].append(line[1:])
                cur["new"].append(line[1:])
    out = []
    for op in ops:
        old, new = "\n".join(op["old"]), "\n".join(op["new"])
        out.append({"path": op["path"], "old": old, "new": new})
        out += [{"path": dest, "old": old, "new": new} for dest in op["moves"]]
    return out


def opencode_events(event: dict) -> list:
    """Turn an OpenCode tool event ({tool_name, tool_input, cwd, session_id}) into devkit events
    (Claude PreToolUse shape): one per devkit name of the tool, and for a patch one set of names
    per file. [] when the event has no tool name. The OpenCode input is not changed."""
    tool = event.get("tool_name")
    if not isinstance(tool, str) or not tool:
        return []
    tool_input = event.get("tool_input")
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    cwd = event.get("cwd")
    base = {k: v for k, v in event.items() if k not in ("tool_name", "tool_input")}
    base["hook_event_name"] = "PreToolUse"
    inputs = [dict(tool_input)]
    if tool == "patch" and isinstance(tool_input.get("patchText"), str):
        files = parse_patch(tool_input["patchText"])
        inputs = [dict(tool_input, file_path=f["path"], content=f["new"], old_string=f["old"],
                       new_string=f["new"]) for f in files] or inputs
    names = opencode_names(tool)
    out = []
    for data in inputs:
        for oc_key, claude_key in OPENCODE_INPUT_KEYS.get(tool, ()):
            if claude_key not in data and oc_key in data:
                data[claude_key] = data[oc_key]
        if tool == "subagent" and isinstance(data.get("agent"), str):
            data["subagent_type"] = OPENCODE_AGENTS.get(data["agent"], data["agent"])
        if isinstance(data.get("file_path"), str) and data["file_path"]:
            data["file_path"] = _abs_path(data["file_path"], cwd)
        for name in names:
            out.append(dict(base, tool_name=name, tool_input=dict(data)))
    return out


# ---- OpenCode guard runner ----------------------------------------------------------
# The devkit plugin runs `python3 harness_io.py guard <script> <devkit matcher>` for each guard
# of devkit/rules.json, with the OpenCode tool event on stdin. The runner makes the devkit
# events (opencode_events), keeps the names that the Claude matcher selects ("" and "*" select
# all; plain names, "|" and "," lists are exact names; anything else is a regex tested anywhere
# in the name), and runs the guard script once per kept event (stdin: the event as JSON). The
# first run that does not exit 0 decides: its exit code and stderr pass through. A guard that
# cannot start gives exit 1. Fail toward blocking: the plugin blocks on any non-zero exit.
_PLAIN = re.compile(r"^[A-Za-z0-9_\-\s,|]*$")


def selects(matcher: str, name: str) -> bool:
    if matcher.strip() in ("", "*"):
        return True
    if _PLAIN.match(matcher):
        return name in [n.strip() for n in re.split(r"[|,]", matcher) if n.strip()]
    try:
        return re.search(matcher, name) is not None
    except re.error:
        return True                       # cannot test the matcher: let the guard decide


def guard_main(argv, stdin=None, err=None) -> int:
    err = sys.stderr if err is None else err
    if len(argv) != 2:
        err.write("usage: harness_io.py guard <guard script> <devkit matcher>\n")
        return 1
    script, matcher = argv
    raw = (sys.stdin if stdin is None else stdin).read()
    try:
        event = json.loads(raw)
    except ValueError:
        event = None
    inputs = [raw.encode("utf-8")]
    if isinstance(event, dict):
        events = opencode_events(event)
        if events:
            inputs = [json.dumps(e).encode("utf-8") for e in events
                      if selects(matcher, e["tool_name"])]
    for data in inputs:
        try:
            proc = subprocess.run([script], input=data, stderr=subprocess.PIPE)
        except OSError as e:
            err.write("devkit guard %s did not run: %s\n" % (script, e))
            return 1
        if proc.returncode != 0:
            err.write(proc.stderr.decode("utf-8", "replace"))
            return proc.returncode
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "guard":
        sys.exit(guard_main(sys.argv[2:]))
    sys.stderr.write("usage: harness_io.py guard <guard script> <devkit matcher>\n")
    sys.exit(1)

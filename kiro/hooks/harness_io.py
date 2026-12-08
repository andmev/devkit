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

This module uses only the standard library and works on Python 3.9.
"""
import json
import sys

HARNESSES = ("claude", "kiro")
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
    return data if isinstance(data, dict) else {}


def write_result(harness: str = DEFAULT, text: str = "", output=None, block: str = "",
                 out=None, err=None) -> int:
    """Give a hook result to the harness. Return the exit code for sys.exit().

    block:  a reason; the tool is blocked (exit 2, the reason on stderr). Nothing else is written.
    output: a JSON object for stdout. Only written for Claude (devkit's only output sets a
            subagent model, which Kiro's invoke_sub_agent input does not have).
    text:   plain text for stdout (it becomes agent context) and a newline.
    """
    check(harness)
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    if block:
        err.write(block.rstrip("\n") + "\n")
        err.flush()
        return BLOCK_CODE
    if output is not None and harness == "claude":
        out.write(json.dumps(output))
    if text:
        out.write(text.rstrip("\n") + "\n")
    out.flush()
    return 0

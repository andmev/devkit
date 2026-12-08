#!/usr/bin/env python3
"""One reader for the session logs of every harness.

Skills (learn, the exec stats prompt) must not know where a harness keeps its logs or how a
log line looks. They call this script and get one common record.

Logs that it reads (read only; it never writes):
- claude: `<CLAUDE_CONFIG_DIR or ~/.claude>/projects/<encoded cwd>/<session>.jsonl`; subagent logs in
  `<session>/subagents/agent-*.jsonl` with `agent-*.meta.json` (`agentType`, `description`).
  Usage: token counts of the assistant messages (each API message once).
- kiro: `<KIRO_HOME or ~/.kiro>/sessions/<sha256(cwd)[:16]>/sess_<id>/messages.jsonl`; subagent logs
  in `sub-executions/<id>.jsonl`. Line: `{"id","timestamp","payload":{"type":...}}`.
  Usage: credits from `usage_summary` (Kiro has no token counts). A subagent log is matched
  to its spawn in the session log - a `sub_agent_start` record (`subSessionId` = the log name,
  `subAgentName`, `explanation`) or an `invoke_sub_agent` tool call (`toolCallId`,
  `{name, prompt, explanation}`) - by that ID or else by the same first prompt: `agent_type` is the
  agent `name`, `description` is the `explanation` (the phase label that exec gives), else
  the agent name. A log without a matching call keeps the old form (no agent type, the
  first 120 characters of its prompt).

Common record (a harness or a log without usage data gives `"usage": null`, not an error):
    {"harness", "session_id", "path", "cwd", "started", "ended",
     "prompts": [{"ts", "text"}], "actions": [{"ts", "tool", "input"}], "tool_uses": N,
     "replies": [{"ts", "text"}],                           assistant text
     "results": [{"ts", "id", "tool", "error", "text"}],    tool results (error: bool or null)
     "usage": null
              | {"input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens",
                 "output_tokens", "total_tokens"}          (claude)
              | {"credits", "unit": "credit"}               (kiro)}
A subagent record has the same keys plus `agent_type` and `description`.
Reply and result texts longer than REPLY_CHARS (4,000) are cut and end with
"… [cut: N more characters]". `--prompts-only` leaves out actions, replies and results.

CLI (skills run python3 "<devkit root>/hooks/sessions.py" <command>); output is JSON lines:
    list      --harness H [--cwd DIR] [--limit N]    sessions of a project, newest first
    show      --harness H SELECT [--prompts-only] [--max-chars N]
    subagents --harness H SELECT                    one line per subagent
SELECT is one of:
    --latest [--cwd DIR]       the newest session log by modification time
    --session ID [--cwd DIR]   the session with this exact ID (Kiro: sess_<uuid>, the
                               session_id of a hook event); other projects too if not in DIR
    --match TEXT [--cwd DIR]   the one session log that contains TEXT (for example the
                               worktree path of a run); two or more give "ambiguous"
    --file PATH                this log file
`--cwd` defaults to the current folder. Exit 0: done. Exit 1: no session or file not readable.
Exit 2: bad arguments. Exit 3: ambiguous (--match found more than one session).

Python 3.9, standard library only.
"""
import argparse
import glob
import hashlib
import json
import os
import re
import sys

HARNESSES = ("claude", "kiro")
MAX_CHARS = 2000
ACTION_CHARS = 300
REPLY_CHARS = 4000


def _check(harness):
    if harness not in HARNESSES:
        raise ValueError("unknown harness: %r (known: %s)" % (harness, ", ".join(HARNESSES)))


def claude_home():
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")


def kiro_home():
    return os.environ.get("KIRO_HOME") or os.path.expanduser("~/.kiro")


def _cut(text, limit):
    text = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit] + "…"


def _cut_marked(text, limit=REPLY_CHARS):
    """text cut at limit, with a mark that says how much was cut."""
    text = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)
    if len(text) <= limit:
        return text
    return text[:limit] + "… [cut: %d more characters]" % (len(text) - limit)


def _block_text(content):
    """The text of a message or tool result content: a string, or text blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for b in content:
            if isinstance(b, str):
                parts.append(b)
            elif isinstance(b, dict) and isinstance(b.get("text"), str):
                parts.append(b["text"])
            elif isinstance(b, dict) and b.get("type") not in ("tool_use", "thinking",
                                                               "redacted_thinking"):
                parts.append(json.dumps(b, ensure_ascii=False))
        return "\n".join(p for p in parts if p)
    if content is None:
        return ""
    return json.dumps(content, ensure_ascii=False)


def _lines(path):
    """Yield the JSON objects of a JSONL file. A line that is not valid JSON is skipped."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                yield obj


def _record(harness, path, session_id):
    return {"harness": harness, "session_id": session_id, "path": path, "cwd": None,
            "started": None, "ended": None, "prompts": [], "actions": [], "tool_uses": 0,
            "replies": [], "results": [], "usage": None}


def _stamp(rec, ts):
    if isinstance(ts, str) and ts:
        rec["started"] = rec["started"] or ts
        rec["ended"] = ts


# ---------------------------------------------------------------- claude

CLAUDE_USAGE_KEYS = ("input_tokens", "cache_creation_input_tokens",
                     "cache_read_input_tokens", "output_tokens")


def _claude_prompt_text(message):
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return None
        parts = [b.get("text", "") for b in content
                 if isinstance(b, dict) and b.get("type") == "text"]
        return "\n".join(p for p in parts if p) or None
    return None


def _read_claude(path, max_chars, session_id=None):
    rec = _record("claude", path, session_id or os.path.basename(path)[:-len(".jsonl")])
    usage_by_message = {}
    tool_names = {}
    for obj in _lines(path):
        _stamp(rec, obj.get("timestamp"))
        rec["cwd"] = rec["cwd"] or obj.get("cwd")
        kind = obj.get("type")
        message = obj.get("message")
        ts = obj.get("timestamp")
        if kind == "user" and not obj.get("isMeta"):
            text = _claude_prompt_text(message)
            if text:
                rec["prompts"].append({"ts": ts, "text": _cut(text, max_chars)})
            content = message.get("content") if isinstance(message, dict) else None
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    ident = block.get("tool_use_id")
                    rec["results"].append({
                        "ts": ts, "id": ident, "tool": tool_names.get(ident),
                        "error": bool(block.get("is_error")),
                        "text": _cut_marked(_block_text(block.get("content")))})
        elif kind == "assistant" and isinstance(message, dict):
            content = message.get("content")
            text = content if isinstance(content, str) else "\n".join(
                b["text"] for b in content or []
                if isinstance(b, dict) and b.get("type") == "text"
                and isinstance(b.get("text"), str) and b["text"])
            if text:
                rec["replies"].append({"ts": ts, "text": _cut_marked(text)})
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    rec["tool_uses"] += 1
                    tool_names[block.get("id")] = block.get("name")
                    rec["actions"].append({"ts": ts, "tool": block.get("name"),
                                           "input": _cut(block.get("input", {}), ACTION_CHARS)})
            usage = message.get("usage")
            if isinstance(usage, dict):
                usage_by_message[message.get("id") or obj.get("uuid") or len(usage_by_message)] = usage
    if usage_by_message:
        total = {k: 0 for k in CLAUDE_USAGE_KEYS}
        for usage in usage_by_message.values():
            for k in CLAUDE_USAGE_KEYS:
                value = usage.get(k)
                total[k] += value if isinstance(value, int) else 0
        total["total_tokens"] = sum(total.values())
        rec["usage"] = total
    return rec


def _claude_subagents(path, max_chars):
    folder = os.path.join(path[:-len(".jsonl")], "subagents")
    out = []
    for log in sorted(glob.glob(os.path.join(folder, "*.jsonl"))):
        rec = _read_claude(log, max_chars)
        meta = {}
        try:
            with open(log[:-len(".jsonl")] + ".meta.json", encoding="utf-8") as fh:
                meta = json.load(fh)
        except (OSError, ValueError):
            pass
        rec["agent_type"] = meta.get("agentType")
        rec["description"] = meta.get("description")
        out.append(rec)
    return out


def _claude_dirs(cwd):
    root = os.path.join(claude_home(), "projects")
    if cwd is None:
        return sorted(glob.glob(os.path.join(root, "*")))
    names = [re.sub(r"[^A-Za-z0-9]", "-", cwd), "-" + cwd.strip("/").replace("/", "-")]
    return [os.path.join(root, n) for n in dict.fromkeys(names) if os.path.isdir(os.path.join(root, n))][:1]


def _find_claude(cwd):
    paths = []
    for d in _claude_dirs(cwd):
        paths += glob.glob(os.path.join(d, "*.jsonl"))
    return paths, lambda p: os.path.basename(p)[:-len(".jsonl")]


# ---------------------------------------------------------------- kiro

def _kiro_usage(credits):
    return {"credits": round(credits, 6), "unit": "credit"}


def _read_kiro(path, max_chars, session_id=None):
    rec = _record("kiro", path, session_id or os.path.basename(os.path.dirname(path)))
    credits, has_usage = 0.0, False
    tool_names = {}
    for obj in _lines(path):
        _stamp(rec, obj.get("timestamp"))
        payload = obj.get("payload")
        if not isinstance(payload, dict):
            continue
        kind = payload.get("type")
        ts = obj.get("timestamp")
        if kind == "user" and isinstance(payload.get("content"), str):
            rec["prompts"].append({"ts": ts, "text": _cut(payload["content"], max_chars)})
        elif kind == "assistant":
            text = _block_text(payload.get("content"))
            if text:
                rec["replies"].append({"ts": ts, "text": _cut_marked(text)})
        elif kind == "tool_call":
            rec["tool_uses"] += 1
            tool_names[payload.get("toolCallId")] = payload.get("toolName")
            rec["actions"].append({"ts": ts, "tool": payload.get("toolName"),
                                   "input": _cut(payload.get("args", {}), ACTION_CHARS)})
        elif kind == "tool_result":
            ident = payload.get("toolCallId")
            success = payload.get("success")
            rec["results"].append({
                "ts": ts, "id": ident, "tool": tool_names.get(ident),
                "error": (not success) if isinstance(success, bool) else None,
                "text": _cut_marked(_block_text(payload.get("content")))})
        elif kind == "usage_summary":
            for turn in payload.get("promptTurnSummaries") or []:
                value = turn.get("usage") if isinstance(turn, dict) else None
                if isinstance(value, (int, float)):
                    credits += value
                    has_usage = True
    if has_usage:
        rec["usage"] = _kiro_usage(credits)
    return rec


def _kiro_str(d, *keys):
    for key in keys:
        if isinstance(d.get(key), str) and d.get(key):
            return d[key]
    return None


def _kiro_calls(path, max_chars):
    """The sub-agent spawns of a session log: [{id, name, prompt, explanation}].
    Two record forms: a `sub_agent_start` record (its `subSessionId`, else its record id, is
    the name of the child log; agent `subAgentName`; `explanation`; documented at
    https://skywalking.apache.org/docs/skywalking-ai-sessionizer/latest/en/adapters/kiro/),
    and an `invoke_sub_agent` tool call (`toolCallId`, args `{name, prompt, explanation}`)."""
    calls = []
    try:
        for obj in _lines(path):
            payload = obj.get("payload")
            if not isinstance(payload, dict):
                continue
            if payload.get("type") == "sub_agent_start":
                args = payload
                ident = _kiro_str(payload, "subSessionId", "subExecutionId") \
                    or (obj.get("id") if isinstance(obj.get("id"), str) else None)
                name = _kiro_str(payload, "subAgentName", "agentName", "name")
            elif payload.get("type") == "tool_call" \
                    and payload.get("toolName") == "invoke_sub_agent":
                args = payload.get("args") if isinstance(payload.get("args"), dict) else {}
                ident = payload.get("toolCallId")
                name = _kiro_str(args, "name")
            else:
                continue
            prompt = _kiro_str(args, "prompt")
            calls.append({"id": ident, "name": name,
                          "prompt": _cut(prompt, max_chars) if prompt is not None else None,
                          "explanation": _kiro_str(args, "explanation")})
    except OSError:
        pass
    return calls


def _kiro_subagents(path, max_chars):
    calls = _kiro_calls(path, max_chars)
    used = set()
    out = []
    for log in sorted(glob.glob(os.path.join(os.path.dirname(path), "sub-executions", "*.jsonl"))):
        rec = _read_kiro(log, max_chars, session_id=os.path.basename(log)[:-len(".jsonl")])
        first = rec["prompts"][0]["text"] if rec["prompts"] else None
        call = next((c for i, c in enumerate(calls) if i not in used
                     and c["id"] == rec["session_id"]), None)
        if call is None and first is not None:
            # Prompts are cut to max_chars: two briefs with one prefix are ambiguous, so the
            # fallback takes only a single match (no label rather than a wrong label).
            same = [c for i, c in enumerate(calls) if i not in used and c["prompt"] == first]
            call = same[0] if len(same) == 1 else None
        if call is not None:
            used.add(calls.index(call))
            rec["agent_type"] = call["name"]
            rec["description"] = call["explanation"] or call["name"]
        else:
            rec["agent_type"] = None
            rec["description"] = first[:120] if first else None
        out.append(rec)
    return out


def _find_kiro(cwd):
    root = os.path.join(kiro_home(), "sessions")
    folders = ([os.path.join(root, hashlib.sha256(cwd.encode("utf-8")).hexdigest()[:16])]
               if cwd is not None else glob.glob(os.path.join(root, "*")))
    paths = []
    for d in folders:
        paths += glob.glob(os.path.join(d, "sess_*", "messages.jsonl"))
    return paths, lambda p: os.path.basename(os.path.dirname(p))


# ---------------------------------------------------------------- public API

def find_sessions(harness, cwd=None):
    """Sessions of a project (all projects if cwd is None): [{session_id, path, mtime}],
    newest first."""
    _check(harness)
    paths, ident = (_find_claude if harness == "claude" else _find_kiro)(cwd)
    rows = []
    for p in paths:
        try:
            rows.append({"session_id": ident(p), "path": p, "mtime": os.path.getmtime(p)})
        except OSError:
            continue
    return sorted(rows, key=lambda r: r["mtime"], reverse=True)


def read_session(harness, path, max_chars=MAX_CHARS):
    """The common record of one session log. Raises OSError if the file cannot be read."""
    _check(harness)
    return (_read_claude if harness == "claude" else _read_kiro)(path, max_chars)


def read_subagents(harness, path, max_chars=MAX_CHARS):
    """The common records of the subagent logs that belong to a session log."""
    _check(harness)
    return (_claude_subagents if harness == "claude" else _kiro_subagents)(path, max_chars)


# ---------------------------------------------------------------- CLI

def _emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")


AMBIGUOUS = 3


def _contains(path, text):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return any(text in line for line in f)
    except OSError:
        return False


def _resolve(args):
    """The session log path from --file, --session, --match or --latest, or an exit code
    (int) after a message on stderr: 1 not found, AMBIGUOUS for more than one --match."""
    if args.file:
        return args.file
    found = find_sessions(args.harness, args.cwd)
    if args.session:
        rows = [r for r in found if r["session_id"] == args.session] or \
            [r for r in find_sessions(args.harness) if r["session_id"] == args.session]
        if not rows:
            sys.stderr.write("no %s session with ID %s\n" % (args.harness, args.session))
            return 1
        return rows[0]["path"]
    if args.match:
        rows = [r for r in found if _contains(r["path"], args.match)]
        if len(rows) > 1:
            sys.stderr.write("ambiguous: %d %s sessions in %s contain %r: %s\n" % (
                len(rows), args.harness, args.cwd, args.match,
                ", ".join(r["session_id"] for r in rows)))
            return AMBIGUOUS
        found = rows
    if not found:
        sys.stderr.write("no %s session found for %s\n" % (args.harness, args.cwd))
        return 1
    return found[0]["path"]


def main(argv=None):
    parser = argparse.ArgumentParser(prog="sessions.py", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("list", "show", "subagents"):
        p = sub.add_parser(name)
        p.add_argument("--harness", required=True, choices=HARNESSES)
        p.add_argument("--cwd", default=os.getcwd())
        if name == "list":
            p.add_argument("--limit", type=int, default=20)
        else:
            group = p.add_mutually_exclusive_group(required=True)
            group.add_argument("--latest", action="store_true")
            group.add_argument("--session")
            group.add_argument("--match")
            group.add_argument("--file")
            p.add_argument("--max-chars", type=int, default=MAX_CHARS)
        if name == "show":
            p.add_argument("--prompts-only", action="store_true")
    args = parser.parse_args(argv)

    if args.command == "list":
        for row in find_sessions(args.harness, args.cwd)[:args.limit]:
            _emit(row)
        return 0
    path = _resolve(args)
    if isinstance(path, int):
        return path
    try:
        if args.command == "show":
            rec = read_session(args.harness, path, args.max_chars)
            if args.prompts_only:
                rec = {k: rec[k] for k in ("harness", "session_id", "path", "cwd", "started",
                                           "ended", "prompts", "usage")}
            _emit(rec)
        else:
            for rec in read_subagents(args.harness, path, args.max_chars):
                _emit(rec)
    except OSError as exc:
        sys.stderr.write("cannot read %s: %s\n" % (path, exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

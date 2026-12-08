#!/usr/bin/env python3
"""One reader for the session logs of every harness.

Skills (learn, the exec stats prompt) must not know where a harness keeps its logs or how a
log line looks. They call this script and get one common record.

Logs that it reads (read only; it never writes):
- claude: `<CLAUDE_CONFIG_DIR or ~/.claude>/projects/<encoded cwd>/<session>.jsonl`; subagent logs in
  `<session>/subagents/agent-*.jsonl` with `agent-*.meta.json` (`agentType`, `description`).
  Usage: token counts of the assistant messages (each API message once).
- kiro: `<KIRO_HOME or ~/.kiro>/sessions/<sha256(launch cwd)[:16]>/sess_<id>/messages.jsonl`; a
  project's sessions are the bucket of `--cwd` plus every session whose `session.json`
  `workspacePaths` is inside the project (a subfolder or any worktree); subagent logs
  in `sub-executions/<id>.jsonl`. Line: `{"id","timestamp","payload":{"type":...}}`.
  Usage: credits from `usage_summary` (Kiro has no token counts). Kiro 3.9.0 writes a turn's
  `usage_summary` only at the turn end: when the last `turn_start` of a main log has no
  `usage_summary` yet (the run is live), usage is the credits of the completed turns plus
  `completed_turns` and `pending` (KIRO_PENDING). When that turn already has `creditSplit`
  records (`session_metadata`, live), it gets `current_turn_credits` (main + delegated, see
  _kiro_split) and `current_turn_source: "creditSplit"` in place of `pending`. A sub-execution log has no usage_summary
  (`usage: null`) and never gets `pending`. A subagent log is matched
  to its spawn in the session log - a `sub_agent_start` record (`subSessionId` = the log name,
  `subAgentName`, `explanation`) or an `invoke_sub_agent` tool call (`toolCallId`,
  `{name, prompt, explanation}`) - by that ID or else by the same first prompt: `agent_type` is the
  agent `name`, `description` is the `explanation` (the phase label that exec gives), else
  the agent name. A log without a matching call keeps the old form (no agent type, the
  first 120 characters of its prompt).
- opencode (v2.4.5): one SQLite database, `<XDG_DATA_HOME or ~/.local/share>/opencode/opencode.db`
  (OPENCODE_DB: another file name), opened read-only. Tables `session_v2` (a session; `directory`
  is its cwd, `parent_id` marks a subagent session), `session_message` (user and assistant rows,
  JSON `data`) and `session_part` (assistant text and tool parts). A session "path" is
  `<database>#<session id>`. Usage: the sum of `tokens` and `cost` of the assistant rows (else
  the session totals). Subagents: the child sessions; `agent_type` is the child's agent,
  `description` the `description` input of the subagent tool call (else the child title).
  A database without the expected columns gives a clear error (exit 1), not a traceback.

Common record (a harness or a log without usage data gives `"usage": null`, not an error):
    {"harness", "session_id", "path", "cwd", "started", "ended",
     "prompts": [{"ts", "text"}], "actions": [{"ts", "tool", "input"}], "tool_uses": N,
     "replies": [{"ts", "text"}],                           assistant text
     "results": [{"ts", "id", "tool", "error", "text"}],    tool results (error: bool or null)
     "usage": null
              | {"input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens",
                 "output_tokens", "total_tokens"}          (claude)
              | {"credits", "unit": "credit"}               (kiro; a live turn adds
                 "completed_turns" and "pending", or "current_turn_credits" and
                 "current_turn_source")
              | {"input_tokens", "output_tokens", "reasoning_tokens",
                 "cache_read_input_tokens", "cache_creation_input_tokens", "total_tokens",
                 "cost" (USD, when OpenCode stored it)}      (opencode)}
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
                               session_id of a hook event; OpenCode: ses_..., also a subagent
                               session); other projects too if not in DIR
    --match TEXT [--cwd DIR]   the one session log that contains TEXT (for example the
                               worktree path of a run); two or more give "ambiguous"
    --file PATH                this log file (OpenCode: <database>#<session id>)
`--cwd` defaults to the current folder. Exit 0: done. Exit 1: no session or file not readable.
Exit 2: bad arguments. Exit 3: ambiguous (--match found more than one session).

Python 3.9, standard library only.
"""
import argparse
import datetime
import glob
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import urllib.parse

HARNESSES = ("claude", "kiro", "opencode")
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

KIRO_PENDING = "credits: pending (Kiro writes usage at turn end)"


def _kiro_usage(credits):
    return {"credits": round(credits, 6), "unit": "credit"}


def _kiro_turn(payload):
    for key in ("turnId", "executionId"):
        if isinstance(payload.get(key), str) and payload[key]:
            return payload[key]
    return None


def _kiro_split(payload):
    """main + delegated credits of a `creditSplit` record, else None. Real shape (kiro-cli
    3.9.0, notes/20261208-harness-fixtures/kiro/v3-messages.sample.jsonl): `{"type":
    "session_metadata", "key": "creditSplit", "value": {"main", "delegated", "auxiliary"},
    "executionId": ""}`, written after each model call. The values are CUMULATIVE, not per
    message: in that log `main` only grows (0, 0.036, ..., 0.1853) and its last value equals
    the turn's usage_summary credits (0.1853); VulcanBench saw the same (docs/DECISIONS.md:
    usage_summary equals the main share of creditSplit). `auxiliary` (session titles) is not
    in usage_summary, so it is left out; `delegated` is sub-agent work, so it counts.
    Whether the sum restarts per turn or runs over the session is not proven (one-turn
    log): _read_kiro handles both."""
    if payload.get("key") != "creditSplit" or not isinstance(payload.get("value"), dict):
        return None
    parts = [payload["value"].get(k) for k in ("main", "delegated")]
    nums = [v for v in parts if isinstance(v, (int, float)) and not isinstance(v, bool)]
    return float(sum(nums)) if nums else None


def _read_kiro(path, max_chars, session_id=None):
    """session_id is given for a sub-execution log (no pending note for it)."""
    rec = _record("kiro", path, session_id or os.path.basename(os.path.dirname(path)))
    credits, has_usage = 0.0, False
    completed = 0
    open_turn = None          # the last turn_start without its usage_summary (True: no ID)
    split_last = None         # the last creditSplit sum of the log
    split_base = None         # creditSplit sum at the start of the open turn
    turn_splits = []          # creditSplit sums inside the open turn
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
        elif kind == "turn_start":
            open_turn = _kiro_turn(payload) or True
            split_base, turn_splits = split_last, []
        elif kind == "session_metadata":
            value = _kiro_split(payload)
            if value is not None:
                split_last = value
                if open_turn is not None:
                    turn_splits.append(value)
        elif kind == "usage_summary":
            for turn in payload.get("promptTurnSummaries") or []:
                value = turn.get("usage") if isinstance(turn, dict) else None
                if isinstance(value, (int, float)):
                    credits += value
                    has_usage = True
            completed += 1
            ident = _kiro_turn(payload)
            if open_turn is True or ident is None or ident == open_turn:
                open_turn = None
    if open_turn is not None and session_id is None:
        rec["usage"] = dict(_kiro_usage(credits), completed_turns=completed)
        if turn_splits:
            # Session-cumulative: subtract the sum at the turn start. A value below that start
            # means the sum restarted in this turn (per-turn): then the last value is the turn.
            base = split_base or 0.0
            now = turn_splits[-1]
            current = now if any(v < base for v in turn_splits) else now - base
            rec["usage"].update(current_turn_credits=round(current, 6),
                                current_turn_source="creditSplit")
        else:
            rec["usage"]["pending"] = KIRO_PENDING
    elif has_usage:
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


def _project_roots(cwd):
    """The roots of the project that contains cwd: every worktree of its repository (main
    checkout first), or [cwd] when cwd is not in a git repository."""
    roots, at = [], cwd
    while at and not os.path.isdir(at) and os.path.dirname(at) != at:
        at = os.path.dirname(at)                   # git needs an existing folder
    try:
        out = subprocess.run(["git", "-C", at or cwd, "worktree", "list", "--porcelain"],
                             capture_output=True, text=True, timeout=3)
        if out.returncode == 0:
            roots = [os.path.realpath(line[len("worktree "):])
                     for line in out.stdout.splitlines() if line.startswith("worktree ")]
    except (OSError, subprocess.SubprocessError):
        pass
    return roots or [cwd]


def _inside(path, roots):
    return any(path == r or path.startswith(r.rstrip(os.sep) + os.sep) for r in roots)


def _kiro_workspaces(session_dir):
    """`workspacePaths` of session.json (the launch folder; Kiro V3 schema 1.0.0,
    https://github.com/rimio-ai/rimz/blob/main/docs/externals/agent-adapter/kiro-reference.md),
    or []."""
    try:
        with open(os.path.join(session_dir, "session.json"), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    paths = data.get("workspacePaths") if isinstance(data, dict) else None
    return [p for p in paths if isinstance(p, str)] if isinstance(paths, list) else []


def _find_kiro(cwd):
    """Kiro hashes the LAUNCH folder (kiro-cli 3.9.0): a session started in a subfolder or a
    worktree of the project is in another bucket. So: the bucket of cwd, plus every session
    whose session.json workspace path is inside the project (any of its worktrees)."""
    root = os.path.join(kiro_home(), "sessions")
    if cwd is None:
        folders = glob.glob(os.path.join(root, "*"))
    else:
        folders = [os.path.join(root, hashlib.sha256(cwd.encode("utf-8")).hexdigest()[:16])]
    paths = []
    for d in folders:
        paths += glob.glob(os.path.join(d, "sess_*", "messages.jsonl"))
    if cwd is not None:
        roots = [os.path.realpath(r) for r in _project_roots(cwd)] + [cwd]
        seen = set(paths)
        for p in glob.glob(os.path.join(root, "*", "sess_*", "messages.jsonl")):
            if p in seen:
                continue
            ws = _kiro_workspaces(os.path.dirname(p))
            if any(_inside(w, roots) or _inside(os.path.realpath(w), roots) for w in ws):
                paths.append(p)
    return paths, lambda p: os.path.basename(os.path.dirname(p))


# ---------------------------------------------------------------- opencode
#
# OpenCode v2.4.5 keeps every session in one SQLite database (source: github.com/sst/opencode
# tag v2.4.5, "S" = packages/). Path: $XDG_DATA_HOME/opencode/opencode.db, else
# ~/.local/share/opencode/opencode.db (S/util/src/global-roots.ts:5; S/cli/src/database-path.ts:
# OPENCODE_DB replaces the file name, a relative name is below the data dir). Tables (S/core/
# src/session/sql.ts):
#   session_v2       id, parent_id (a subagent session), directory (the session cwd), title,
#                    agent, time_created, time_updated (ms) + cost, tokens_* (session totals)
#   session_message  id, session_id, type (user, assistant, synthetic, ...), seq,
#                    time_created (ms), data (JSON: user {text}; assistant {tokens {input,
#                    output, reasoning, cache {read, write}}, cost, content})
#   session_part     message_id, session_id, ordinal, data: the assistant content parts
#                    (text, reasoning, tool {id, name, state {status, input, content, error,
#                    metadata}}); a message row keeps "content": [] then (projector.ts:818-842)
# A subagent tool call creates a child session: parent_id = the caller, agent = the agent id,
# title = the description input (S/core/src/tool/plugin/subagent.ts:141-150).
# The database is opened read-only (mode=ro); this module never writes it.

OPENCODE_COLUMNS = {
    "session_v2": ("id", "parent_id", "directory", "title", "agent", "time_created",
                   "time_updated"),
    "session_message": ("id", "session_id", "type", "seq", "time_created", "data"),
    "session_part": ("message_id", "session_id", "ordinal", "data"),       # optional table
}
OPENCODE_TOTALS = ("tokens_input", "tokens_output", "tokens_reasoning", "tokens_cache_read",
                   "tokens_cache_write", "cost")


class OpenCodeStoreError(OSError):
    """The OpenCode database has not the expected tables or columns."""


def opencode_db():
    data = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local",
                                                            "share")
    folder = os.path.join(data, "opencode")
    return os.path.join(folder, os.environ.get("OPENCODE_DB") or "opencode.db")


def _oc_split(path):
    """"<database>#<session id>" -> (database, session id)."""
    db, sep, sid = path.rpartition("#")
    if not sep or not db or not sid:
        raise FileNotFoundError("not an OpenCode session path (<database>#<session id>): %s"
                                % path)
    return db, sid


def _oc_connect(db):
    if not os.path.isfile(db):
        raise FileNotFoundError("no OpenCode database: %s" % db)
    try:
        return sqlite3.connect("file:%s?mode=ro" % urllib.parse.quote(db), uri=True)
    except sqlite3.Error as e:
        raise OSError("cannot open %s: %s" % (db, e))


def _oc_tables(con, db):
    """{table: set of columns}. Raise OpenCodeStoreError when a needed column is missing."""
    have = {}
    try:
        for table in OPENCODE_COLUMNS:
            cols = {row[1] for row in con.execute("pragma table_info(%s)" % table)}
            if cols:
                have[table] = cols
    except sqlite3.Error as e:
        raise OSError("cannot read %s: %s" % (db, e))
    for table in ("session_v2", "session_message"):
        missing = [c for c in OPENCODE_COLUMNS[table] if c not in have.get(table, ())]
        if missing:
            raise OpenCodeStoreError(
                "OpenCode database %s: table %s has no column %s; this OpenCode version is "
                "not supported (devkit reads v2.4.5)" % (db, table, ", ".join(missing)))
    if "session_part" in have and any(c not in have["session_part"]
                                      for c in OPENCODE_COLUMNS["session_part"]):
        raise OpenCodeStoreError("OpenCode database %s: table session_part has not the "
                                 "expected columns" % db)
    return have


def _oc_query(con, db, sql, args=()):
    try:
        return con.execute(sql, args).fetchall()
    except sqlite3.Error as e:
        raise OSError("cannot read %s: %s" % (db, e))


def _oc_ts(ms):
    if not isinstance(ms, (int, float)):
        return None
    dt = datetime.datetime.fromtimestamp(int(ms) // 1000, tz=datetime.timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (int(ms) % 1000)


def _oc_json(text):
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _find_opencode(cwd):
    """[{session_id, path, mtime}] of the top-level sessions (subagent sessions have a
    parent) whose directory is cwd (all sessions if cwd is None)."""
    db = opencode_db()
    if not os.path.isfile(db):
        return []
    con = _oc_connect(db)
    try:
        _oc_tables(con, db)
        sql = "select id, time_updated from session_v2 where parent_id is null"
        args = ()
        if cwd is not None:
            sql += " and directory in (?, ?)"
            args = (cwd, os.path.realpath(cwd))
        rows = _oc_query(con, db, sql, args)
    finally:
        con.close()
    return [{"session_id": sid, "path": "%s#%s" % (db, sid),
             "mtime": (t or 0) / 1000.0} for sid, t in rows]


def _oc_messages(con, db, have, sid):
    """[(type, time_created, data, parts)] of a session in seq order. parts: the content
    parts from session_part, else the inline data.content (older rows)."""
    parts = {}
    if "session_part" in have:
        for mid, data in _oc_query(con, db, "select message_id, data from session_part where "
                                   "session_id = ? order by message_id, ordinal", (sid,)):
            parts.setdefault(mid, []).append(_oc_json(data))
    out = []
    for mid, kind, ts, data in _oc_query(con, db, "select id, type, time_created, data from "
                                         "session_message where session_id = ? order by seq",
                                         (sid,)):
        data = _oc_json(data)
        content = data.get("content")
        inline = [c for c in content if isinstance(c, dict)] if isinstance(content, list) else []
        out.append((kind, ts, data, parts.get(mid) or inline))
    return out


def _oc_usage(totals, cost, has_cost):
    usage = {"input_tokens": totals[0], "output_tokens": totals[1],
             "reasoning_tokens": totals[2], "cache_read_input_tokens": totals[3],
             "cache_creation_input_tokens": totals[4], "total_tokens": sum(totals)}
    if has_cost:
        usage["cost"] = round(cost, 6)
    return usage


def _oc_int(value):
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def _read_opencode_session(con, db, have, sid, max_chars):
    rows = _oc_query(con, db, "select directory from session_v2 where id = ?", (sid,))
    if not rows:
        raise FileNotFoundError("no OpenCode session %s in %s" % (sid, db))
    rec = _record("opencode", "%s#%s" % (db, sid), sid)
    rec["cwd"] = rows[0][0]
    totals, cost, has_tokens, has_cost = [0] * 5, 0.0, False, False
    calls = []
    for kind, ms, data, parts in _oc_messages(con, db, have, sid):
        ts = _oc_ts(ms)
        _stamp(rec, ts)
        if kind == "user" and isinstance(data.get("text"), str) and data["text"]:
            rec["prompts"].append({"ts": ts, "text": _cut(data["text"], max_chars)})
        if kind == "assistant":
            texts = [p["text"] for p in parts if p.get("type") == "text"
                     and isinstance(p.get("text"), str) and p["text"]]
            if texts:
                rec["replies"].append({"ts": ts, "text": _cut_marked("\n".join(texts))})
            for p in parts:
                if p.get("type") != "tool":
                    continue
                state = p.get("state") if isinstance(p.get("state"), dict) else {}
                tool_input = state.get("input", {})
                rec["tool_uses"] += 1
                rec["actions"].append({"ts": ts, "tool": p.get("name"),
                                       "input": _cut(tool_input, ACTION_CHARS)})
                calls.append((p.get("name"), tool_input, state.get("metadata")))
                status = state.get("status")
                if status in ("completed", "error"):
                    text = _block_text(state.get("content"))
                    error = state.get("error")
                    if not text and isinstance(error, dict):
                        text = error.get("message") or ""
                    rec["results"].append({"ts": ts, "id": p.get("id"), "tool": p.get("name"),
                                           "error": status == "error",
                                           "text": _cut_marked(text)})
        if kind in ("assistant", "compaction") and isinstance(data.get("tokens"), dict):
            t = data["tokens"]
            cache = t.get("cache") if isinstance(t.get("cache"), dict) else {}
            for n, value in enumerate((t.get("input"), t.get("output"), t.get("reasoning"),
                                       cache.get("read"), cache.get("write"))):
                totals[n] += _oc_int(value)
            has_tokens = True
        if kind in ("assistant", "compaction") and isinstance(data.get("cost"), (int, float)):
            cost += data["cost"]
            has_cost = True
    if has_tokens or has_cost:
        rec["usage"] = _oc_usage(totals, cost, has_cost)
    elif all(c in have["session_v2"] for c in OPENCODE_TOTALS):
        # No per-message usage: the session totals, when they are not all zero.
        row = _oc_query(con, db, "select %s from session_v2 where id = ?"
                        % ", ".join(OPENCODE_TOTALS), (sid,))[0]
        if any(row):
            rec["usage"] = _oc_usage([_oc_int(v) for v in row[:5]], row[5] or 0.0, True)
    rec["_calls"] = calls
    return rec


def _read_opencode(path, max_chars, session_id=None):
    db, sid = _oc_split(path)
    con = _oc_connect(db)
    try:
        rec = _read_opencode_session(con, db, _oc_tables(con, db), session_id or sid, max_chars)
    finally:
        con.close()
    rec.pop("_calls", None)
    return rec


def _opencode_subagents(path, max_chars):
    """The child sessions of a session. agent_type: the child's agent; description: the
    description input of the subagent tool call that started it (its metadata.sessionID),
    else the child title (OpenCode sets it to that description)."""
    db, sid = _oc_split(path)
    con = _oc_connect(db)
    try:
        have = _oc_tables(con, db)
        parent = _read_opencode_session(con, db, have, sid, max_chars)
        described = {}
        for name, tool_input, metadata in parent["_calls"]:
            if name == "subagent" and isinstance(metadata, dict) and \
                    isinstance(tool_input, dict) and isinstance(metadata.get("sessionID"), str):
                described[metadata["sessionID"]] = tool_input
        out = []
        for child, agent, title in _oc_query(
                con, db, "select id, agent, title from session_v2 where parent_id = ? "
                "order by time_created, id", (sid,)):
            rec = _read_opencode_session(con, db, have, child, max_chars)
            rec.pop("_calls", None)
            call = described.get(child, {})
            rec["agent_type"] = agent or call.get("agent")
            desc = call.get("description")
            rec["description"] = desc if isinstance(desc, str) and desc else title
            out.append(rec)
    finally:
        con.close()
    return out


def _opencode_any_session(sid):
    """[{session_id, path, mtime}] of the session with this ID in any project, also a
    subagent session ([] when there is none)."""
    db = opencode_db()
    if not os.path.isfile(db):
        return []
    con = _oc_connect(db)
    try:
        _oc_tables(con, db)
        rows = _oc_query(con, db, "select id, time_updated from session_v2 where id = ?", (sid,))
    finally:
        con.close()
    return [{"session_id": i, "path": "%s#%s" % (db, i), "mtime": (t or 0) / 1000.0}
            for i, t in rows]


def _opencode_contains(path, text):
    """True if a message or content part of the session holds text (in its JSON data)."""
    try:
        db, sid = _oc_split(path)
        con = _oc_connect(db)
    except OSError:
        return False
    try:
        have = _oc_tables(con, db)
        sql = "select 1 from session_message where session_id = ? and instr(data, ?) > 0"
        if "session_part" in have:
            sql += " union all select 1 from session_part where session_id = ? and " \
                   "instr(data, ?) > 0"
        # data is JSON text: a quote, a backslash or a control character is escaped there.
        for needle in dict.fromkeys((text, json.dumps(text, ensure_ascii=False)[1:-1])):
            args = (sid, needle, sid, needle) if "session_part" in have else (sid, needle)
            if _oc_query(con, db, sql + " limit 1", args):
                return True
        return False
    except OSError:
        return False
    finally:
        con.close()


# ---------------------------------------------------------------- public API

def find_sessions(harness, cwd=None):
    """Sessions of a project (all projects if cwd is None): [{session_id, path, mtime}],
    newest first."""
    _check(harness)
    if harness == "opencode":
        rows = _find_opencode(cwd)
        return sorted(rows, key=lambda r: r["mtime"], reverse=True)
    paths, ident = (_find_claude if harness == "claude" else _find_kiro)(cwd)
    rows = []
    for p in paths:
        try:
            rows.append({"session_id": ident(p), "path": p, "mtime": os.path.getmtime(p)})
        except OSError:
            continue
    return sorted(rows, key=lambda r: r["mtime"], reverse=True)


def read_session(harness, path, max_chars=MAX_CHARS):
    """The common record of one session log (OpenCode: "<database>#<session id>"). Raises
    OSError if it cannot be read."""
    _check(harness)
    reader = {"claude": _read_claude, "kiro": _read_kiro, "opencode": _read_opencode}[harness]
    return reader(path, max_chars)


def read_subagents(harness, path, max_chars=MAX_CHARS):
    """The common records of the subagent logs that belong to a session log."""
    _check(harness)
    reader = {"claude": _claude_subagents, "kiro": _kiro_subagents,
              "opencode": _opencode_subagents}[harness]
    return reader(path, max_chars)


# ---------------------------------------------------------------- CLI

def _emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")


AMBIGUOUS = 3


def _contains(harness, path, text):
    if harness == "opencode":
        return _opencode_contains(path, text)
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
        if not rows and args.harness == "opencode":
            rows = _opencode_any_session(args.session)        # also a subagent session
        if not rows:
            sys.stderr.write("no %s session with ID %s\n" % (args.harness, args.session))
            return 1
        return rows[0]["path"]
    if args.match:
        rows = [r for r in found if _contains(args.harness, r["path"], args.match)]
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

    try:
        if args.command == "list":
            for row in find_sessions(args.harness, args.cwd)[:args.limit]:
                _emit(row)
            return 0
        path = _resolve(args)
    except OSError as exc:                    # an OpenCode database that devkit cannot read
        sys.stderr.write("sessions.py: %s\n" % exc)
        return 1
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

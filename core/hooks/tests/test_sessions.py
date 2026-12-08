"""Tests for sessions.py: one reader for the session logs of every harness.

The fixtures in fixtures/sessions are small synthetic files in the real formats (Claude
JSONL, Kiro V3 messages.jsonl). OpenCode tests build a small synthetic SQLite database. No test
reads the real ~/.claude, ~/.kiro or OpenCode database: every test uses temporary
CLAUDE_CONFIG_DIR, KIRO_HOME and XDG_DATA_HOME folders.
"""
import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from _util import HOOKS
import sessions

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "sessions")
CWD = "/work/proj"
PENDING = "current turn: credits: pending (Kiro writes usage at turn end)"
SCRIPT = os.path.join(HOOKS, "sessions.py")


def kiro_hash(path):
    return hashlib.sha256(path.encode()).hexdigest()[:16]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="devkit-sessions-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.claude = os.path.join(self.tmp, "claude")
        self.kiro = os.path.join(self.tmp, "kiro")
        shutil.copytree(os.path.join(FIX, "claude"), os.path.join(self.claude, "projects"))
        ws = os.path.join(self.kiro, "sessions", kiro_hash(CWD))
        os.makedirs(ws)
        for name in ("sess_abc", "sess_nousage"):
            shutil.copytree(os.path.join(FIX, "kiro", name), os.path.join(ws, name))
        # sess_abc is the newest session of the workspace
        os.utime(os.path.join(ws, "sess_nousage", "messages.jsonl"), (1000, 1000))
        env = mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": self.claude, "KIRO_HOME": self.kiro})
        env.start()
        self.addCleanup(env.stop)
        self.cpath = os.path.join(self.claude, "projects", "-work-proj", "sess-1.jsonl")
        self.kpath = os.path.join(ws, "sess_abc", "messages.jsonl")


class ClaudeReader(Base):
    def test_common_record(self):
        r = sessions.read_session("claude", self.cpath)
        self.assertEqual(r["harness"], "claude")
        self.assertEqual(r["session_id"], "sess-1")
        self.assertEqual(r["cwd"], CWD)
        self.assertEqual(r["started"], "2026-01-01T10:00:00.000Z")
        self.assertEqual(r["ended"], "2026-01-01T10:05:00.000Z")

    def test_prompts_skip_meta_and_tool_results(self):
        r = sessions.read_session("claude", self.cpath)
        self.assertEqual([p["text"] for p in r["prompts"]], ["first prompt", "second prompt"])
        self.assertEqual(r["prompts"][0]["ts"], "2026-01-01T10:00:00.000Z")

    def test_actions(self):
        r = sessions.read_session("claude", self.cpath)
        self.assertEqual(len(r["actions"]), 1)
        self.assertEqual(r["actions"][0]["tool"], "Bash")
        self.assertIn("echo hi", r["actions"][0]["input"])
        self.assertEqual(r["tool_uses"], 1)

    def test_usage_counts_each_api_message_once(self):
        u = sessions.read_session("claude", self.cpath)["usage"]
        self.assertEqual(u["input_tokens"], 5)
        self.assertEqual(u["cache_creation_input_tokens"], 100)
        self.assertEqual(u["cache_read_input_tokens"], 200)
        self.assertEqual(u["output_tokens"], 30)
        self.assertEqual(u["total_tokens"], 335)

    def test_bad_line_is_skipped(self):
        self.assertEqual(len(sessions.read_session("claude", self.cpath)["prompts"]), 2)

    def test_find_by_cwd_newest_first(self):
        found = sessions.find_sessions("claude", CWD)
        self.assertEqual([f["session_id"] for f in found], ["sess-1"])
        self.assertEqual(found[0]["path"], self.cpath)

    def test_find_other_cwd_is_empty(self):
        self.assertEqual(sessions.find_sessions("claude", "/other"), [])

    def test_subagents(self):
        subs = sessions.read_subagents("claude", self.cpath)
        self.assertEqual(len(subs), 1)
        s = subs[0]
        self.assertEqual(s["agent_type"], "general-purpose")
        self.assertEqual(s["description"], "Execute task 1")
        self.assertEqual(s["started"], "2026-01-01T10:01:00.000Z")
        self.assertEqual(s["ended"], "2026-01-01T10:01:09.000Z")
        self.assertEqual(s["tool_uses"], 1)
        self.assertEqual(s["usage"]["total_tokens"], 2 + 10 + 50 + 12)

    def test_no_assistant_records_gives_null_usage(self):
        p = os.path.join(self.tmp, "x.jsonl")
        with open(p, "w") as f:
            f.write(json.dumps({"type": "user", "cwd": CWD, "timestamp": "t",
                                "message": {"content": "hi"}}) + "\n")
        r = sessions.read_session("claude", p)
        self.assertIsNone(r["usage"])
        self.assertEqual(len(r["prompts"]), 1)


class KiroReader(Base):
    def test_common_record(self):
        r = sessions.read_session("kiro", self.kpath)
        self.assertEqual(r["harness"], "kiro")
        self.assertEqual(r["session_id"], "sess_abc")
        self.assertEqual(r["started"], "2026-01-01T10:00:00.000Z")
        self.assertEqual(r["ended"], "2026-01-01T10:01:05.000Z")

    def test_prompts_and_actions(self):
        r = sessions.read_session("kiro", self.kpath)
        self.assertEqual([p["text"] for p in r["prompts"]], ["kiro prompt", "second kiro prompt"])
        self.assertEqual(r["actions"][0]["tool"], "execute_bash")
        self.assertIn("echo hi", r["actions"][0]["input"])
        self.assertEqual(r["tool_uses"], 1)

    def test_usage_in_credits(self):
        u = sessions.read_session("kiro", self.kpath)["usage"]
        self.assertEqual(u, {"credits": 0.75, "unit": "credit", "lines": [
            "turn 1: usage_summary 0.25 (Kiro)", "turn 2: usage_summary 0.5 (Kiro)"]})

    def test_no_usage_summary_gives_null_usage_not_error(self):
        p = os.path.join(os.path.dirname(self.kpath), "..", "sess_nousage", "messages.jsonl")
        r = sessions.read_session("kiro", os.path.normpath(p))
        self.assertIsNone(r["usage"])
        self.assertEqual(r["prompts"][0]["text"], "no usage prompt")

    def kiro_live(self, turns):
        """A Kiro 3.9.0 session in the record shape of runs/kiro-recheck-4.log: turn_start,
        usage_summary {promptTurnSummaries, turnId, executionId} only at the turn end; one
        sub-execution with no usage_summary (Kiro writes `usage: null` for it).
        turns: [(turn id, credits or None for the current turn[, creditSplit values])]. A
        creditSplit value is (main, delegated): a session_metadata record in the real shape of
        notes/20261208-harness-fixtures/kiro/v3-messages.sample.jsonl (`executionId` "")."""
        sess = os.path.join(self.tmp, "kiro-live", "sess_live")
        os.makedirs(os.path.join(sess, "sub-executions"))

        def line(i, payload):
            return json.dumps({"id": i, "timestamp": "2026-01-01T10:00:%02dZ" % len(rows),
                               "payload": payload}) + "\n"
        rows = []
        for turn in turns:
            tid, credits, splits = (tuple(turn) + ((),))[:3]
            rows.append(line(tid + "-turn-start", {"type": "turn_start", "executionId": tid,
                                                   "turnId": tid}))
            rows.append(line(tid + "-u", {"type": "user", "content": "prompt " + tid}))
            for n, (main, delegated) in enumerate(splits):
                rows.append(line("%s-split-%d" % (tid, n), {
                    "type": "session_metadata", "key": "creditSplit",
                    "value": {"main": main, "delegated": delegated, "auxiliary": 0.005},
                    "executionId": ""}))
            rows.append(line(tid + "-c", {"type": "tool_call", "toolCallId": "call-" + tid,
                                          "toolName": "invoke_sub_agent",
                                          "args": {"name": "devkit-worker", "prompt": "brief",
                                                   "explanation": "Stats"},
                                          "executionId": tid, "turnId": tid}))
            if credits is not None:
                rows.append(line(tid + "-usage", {
                    "type": "usage_summary", "promptTurnSummaries": [
                        {"unit": "credit", "unitPlural": "credits", "usage": credits,
                         "usedTools": ["invoke_sub_agent"]}],
                    "elapsedTime": 8504, "status": "success", "executionId": tid,
                    "turnId": tid}))
                rows.append(line(tid + "-turn-end", {"type": "turn_end", "stopReason": "end_turn",
                                                     "executionId": tid, "turnId": tid}))
        with open(os.path.join(sess, "messages.jsonl"), "w") as f:
            f.writelines(rows)
        with open(os.path.join(sess, "sub-executions", "call-t1.jsonl"), "w") as f:
            f.write(line("s1", {"type": "turn_start", "executionId": "s", "turnId": "s"}))
            f.write(line("s2", {"type": "user", "content": "brief"}))
        return os.path.join(sess, "messages.jsonl")

    def test_kiro_credits_of_completed_turns_and_pending_current_turn(self):
        path = self.kiro_live([("t1", 3.22), ("t2", None)])
        u = sessions.read_session("kiro", path)["usage"]
        self.assertEqual(u, {"credits": 3.22, "unit": "credit", "lines": [
            "turn 1: usage_summary 3.22 (Kiro)", PENDING]})
        subs = sessions.read_subagents("kiro", path)
        self.assertEqual(len(subs), 1)
        self.assertIsNone(subs[0]["usage"])           # a sub-execution never gets "pending"

    def test_kiro_only_the_current_turn_is_pending(self):
        u = sessions.read_session("kiro", self.kiro_live([("t1", None)]))["usage"]
        self.assertEqual(u, {"credits": 0.0, "unit": "credit", "lines": [PENDING]})

    def test_kiro_completed_turn_shows_its_last_credit_split_as_written(self):
        """No sums across turns and no reset detection: each value is copied as Kiro wrote it."""
        path = self.kiro_live([("t1", 0.1, [(0.05, 0), (0.1, 2.0)]),
                               ("t2", None, [(0.5, 0), (1.0, 0)])])
        u = sessions.read_session("kiro", path)["usage"]
        self.assertEqual(u["lines"], [
            "turn 1: usage_summary 0.1 (Kiro); creditSplit main 0.1, delegated 2 (Kiro)",
            "current turn: creditSplit main 1, delegated 0 (Kiro, live)"])
        self.assertNotIn("current_turn_credits", u)

    def test_kiro_current_turn_split_without_completed_turns(self):
        u = sessions.read_session("kiro", self.kiro_live(
            [("t1", None, [(0, 0), (0.2, 0.05)])]))["usage"]
        self.assertEqual(u, {"credits": 0.0, "unit": "credit", "lines": [
            "current turn: creditSplit main 0.2, delegated 0.05 (Kiro, live)"]})

    def test_kiro_split_only_in_a_completed_turn_keeps_pending(self):
        path = self.kiro_live([("t1", 3.22, [(3.22, 0)]), ("t2", None)])
        u = sessions.read_session("kiro", path)["usage"]
        self.assertEqual(u["lines"], [
            "turn 1: usage_summary 3.22 (Kiro); creditSplit main 3.22, delegated 0 (Kiro)",
            PENDING])

    def test_kiro_all_turns_complete_has_no_pending_note(self):
        u = sessions.read_session("kiro", self.kiro_live([("t1", 1.5), ("t2", 0.25)]))["usage"]
        self.assertEqual(u, {"credits": 1.75, "unit": "credit", "lines": [
            "turn 1: usage_summary 1.5 (Kiro)", "turn 2: usage_summary 0.25 (Kiro)"]})

    def real_kiro(self, keep=None, name="sess_v3_real"):
        """fixtures/sessions/kiro/sess_v3_real: a kiro-cli 3.9.0 log (one turn, cut of hook
        records and signatures). keep: the number of lines to keep (a turn still running)."""
        with open(os.path.join(FIX, "kiro", "sess_v3_real", "messages.jsonl")) as f:
            rows = f.readlines()
        d = os.path.join(self.tmp, "kiro-real", name)
        os.makedirs(d)
        with open(os.path.join(d, "messages.jsonl"), "w") as f:
            f.writelines(rows if keep is None else rows[:keep])
        return os.path.join(d, "messages.jsonl"), rows

    def test_kiro_real_v3_record_shape(self):
        """Pins the real shape: creditSplit records have executionId "", come after
        turn_start, the first has main 0 with auxiliary set, and the last main value equals
        the usage_summary value."""
        path, rows = self.real_kiro()
        payloads = [json.loads(r)["payload"] for r in rows]
        kinds = [p["type"] for p in payloads]
        splits = [p for p in payloads if p.get("key") == "creditSplit"]
        self.assertTrue(splits)
        self.assertTrue(all(p["executionId"] == "" for p in splits))
        self.assertLess(kinds.index("turn_start"), payloads.index(splits[0]))
        self.assertEqual(splits[0]["value"]["main"], 0)
        self.assertGreater(splits[0]["value"]["auxiliary"], 0)
        summary = next(p for p in payloads if p["type"] == "usage_summary")
        self.assertEqual(splits[-1]["value"]["main"],
                         summary["promptTurnSummaries"][0]["usage"])
        u = sessions.read_session("kiro", path)["usage"]
        self.assertEqual(u["lines"], ["turn 1: usage_summary 0.185302 (Kiro); "
                                      "creditSplit main 0.185302, delegated 0 (Kiro)"])

    def test_kiro_real_v3_turn_still_running(self):
        """The same log cut before its usage_summary: the last creditSplit is the live line."""
        _, rows = self.real_kiro()
        cut = next(i for i, r in enumerate(rows) if '"usage_summary"' in r)
        path, _ = self.real_kiro(keep=cut, name="sess_v3_live")
        u = sessions.read_session("kiro", path)["usage"]
        self.assertEqual(u["lines"], [
            "current turn: creditSplit main 0.185302, delegated 0 (Kiro, live)"])

    def test_find_by_cwd_newest_first(self):
        found = sessions.find_sessions("kiro", CWD)
        self.assertEqual([f["session_id"] for f in found], ["sess_abc", "sess_nousage"])

    def kiro_session(self, launch, name, workspace=None):
        """A Kiro V3 session started in launch: sessions/<sha256(launch)[:16]>/<name>/ with
        session.json `workspacePaths` (https://zenn.dev/zenogawa/articles/kiro-cli-credit)."""
        d = os.path.join(self.kiro, "sessions", kiro_hash(launch), name)
        os.makedirs(d)
        with open(os.path.join(d, "session.json"), "w") as f:
            json.dump({"schemaVersion": "1.0.0", "id": name,
                       "workspacePaths": [workspace or launch]}, f)
        shutil.copy(os.path.join(FIX, "kiro", "sess_abc", "messages.jsonl"), d)
        return os.path.join(d, "messages.jsonl")

    def test_find_sessions_started_in_subfolders_and_worktrees(self):
        from _util import git, make_repo
        repo = make_repo(remote="https://github.com/acme/app.git")
        self.addCleanup(shutil.rmtree, repo, True)
        wt = os.path.join(self.tmp, "wt")
        git(repo, "worktree", "add", "-q", wt, "-b", "feat")
        self.kiro_session(repo, "sess_root")
        self.kiro_session(os.path.join(repo, "sub"), "sess_sub")
        self.kiro_session(os.path.join(wt, "deep"), "sess_wt")
        self.kiro_session(repo + "-other", "sess_other")       # a sibling folder, not inside
        self.kiro_session(os.path.join(self.tmp, "x"), "sess_bad")  # not in the project
        want = {"sess_root", "sess_sub", "sess_wt"}
        for cwd in (repo, os.path.join(repo, "sub"), wt):
            with self.subTest(cwd=cwd):
                found = {f["session_id"] for f in sessions.find_sessions("kiro", cwd)}
                self.assertEqual(found, want)

    def test_find_outside_a_repo_keeps_the_exact_folder(self):
        self.kiro_session(os.path.join(CWD, "sub"), "sess_sub")
        found = [f["session_id"] for f in sessions.find_sessions("kiro", CWD)]
        self.assertEqual(sorted(found), ["sess_abc", "sess_nousage", "sess_sub"])

    def test_subagents_from_sub_executions(self):
        subs = sessions.read_subagents("kiro", self.kpath)
        self.assertEqual(len(subs), 1)
        self.assertEqual(subs[0]["session_id"], "x1")
        self.assertEqual(subs[0]["usage"], {"credits": 0.1, "unit": "credit",
                                            "lines": ["turn 1: usage_summary 0.1 (Kiro)"]})
        self.assertEqual(subs[0]["tool_uses"], 1)

    def test_subagent_identity_from_the_tool_call(self):
        sess = os.path.join(self.tmp, "kiro-ident", "sess_x")
        os.makedirs(os.path.join(sess, "sub-executions"))
        brief = "First read RULES_FILE and PERMISSIONS_FILE (if they exist) and obey them. "

        def line(i, payload):
            return json.dumps({"id": i, "timestamp": "2026-01-01T10:00:0%sZ" % i,
                               "payload": payload}) + "\n"
        with open(os.path.join(sess, "messages.jsonl"), "w") as f:
            f.write(line(1, {"type": "tool_call", "toolCallId": "call-1",
                             "toolName": "invoke_sub_agent",
                             "args": {"name": "devkit-worker", "prompt": brief + "task 1",
                                      "explanation": "Execute task 1"}}))
            f.write(line(2, {"type": "tool_call", "toolCallId": "call-2",
                             "toolName": "invoke_sub_agent",
                             "args": {"name": "devkit-worker", "prompt": brief + "review"}}))
        # one log has the tool call ID as its name, the other one only the same prompt
        with open(os.path.join(sess, "sub-executions", "call-1.jsonl"), "w") as f:
            f.write(line(3, {"type": "user", "content": "other text"}))
        with open(os.path.join(sess, "sub-executions", "zz.jsonl"), "w") as f:
            f.write(line(4, {"type": "user", "content": brief + "review"}))
        with open(os.path.join(sess, "sub-executions", "zzz.jsonl"), "w") as f:
            f.write(line(5, {"type": "user", "content": brief + "unknown"}))
        subs = sessions.read_subagents("kiro", os.path.join(sess, "messages.jsonl"))
        got = [(s["session_id"], s["agent_type"], s["description"]) for s in subs]
        self.assertEqual(got, [("call-1", "devkit-worker", "Execute task 1"),
                               ("zz", "devkit-worker", "devkit-worker"),
                               ("zzz", None, (brief + "unknown")[:120])])

    def test_subagent_prompt_fallback_skips_an_ambiguous_prefix(self):
        """Two briefs with the same first MAX_CHARS characters: no label, never a swap."""
        sess = os.path.join(self.tmp, "kiro-prefix", "sess_y")
        os.makedirs(os.path.join(sess, "sub-executions"))
        head = "x" * sessions.MAX_CHARS

        def line(i, payload):
            return json.dumps({"id": i, "timestamp": "2026-01-01T10:00:0%sZ" % i,
                               "payload": payload}) + "\n"
        with open(os.path.join(sess, "messages.jsonl"), "w") as f:
            for i, label in ((1, "execution"), (2, "review")):
                f.write(line(i, {"type": "tool_call", "toolCallId": "c%d" % i,
                                 "toolName": "invoke_sub_agent",
                                 "args": {"name": "w", "prompt": head + label,
                                          "explanation": label}}))
        for name, label in (("a", "review"), ("b", "execution")):
            with open(os.path.join(sess, "sub-executions", name + ".jsonl"), "w") as f:
                f.write(line(3, {"type": "user", "content": head + label}))
        subs = sessions.read_subagents("kiro", os.path.join(sess, "messages.jsonl"))
        self.assertEqual([s["agent_type"] for s in subs], [None, None])

    def test_subagent_identity_from_sub_agent_start(self):
        # Synthetic: record form from
        # https://skywalking.apache.org/docs/skywalking-ai-sessionizer/latest/en/adapters/kiro/
        # (sub_agent_start in the parent, child log sub-executions/<subSessionId>.jsonl).
        sess = os.path.join(self.tmp, "kiro-start", "sess_y")
        os.makedirs(os.path.join(sess, "sub-executions"))

        def line(i, payload):
            return json.dumps({"id": i, "timestamp": "2026-01-01T10:00:0%sZ" % i,
                               "payload": payload}) + "\n"
        with open(os.path.join(sess, "messages.jsonl"), "w") as f:
            f.write(line("call-a", {"type": "tool_call", "toolCallId": "call-a",
                                    "toolName": "invoke_sub_agent",
                                    "args": {"name": "devkit-worker", "prompt": "do it"}}))
            f.write(line("sub-1", {"type": "sub_agent_start", "subSessionId": "sub-1",
                                   "subAgentName": "devkit-reviewer",
                                   "explanation": "Review task 2"}))
            f.write(line("sub-2", {"type": "sub_agent_start", "subAgentName": "devkit-worker"}))
            f.write(line("sub-1-done", {"type": "sub_agent_complete"}))
        with open(os.path.join(sess, "sub-executions", "sub-1.jsonl"), "w") as f:
            f.write(line(3, {"type": "user", "content": "review brief"}))
        with open(os.path.join(sess, "sub-executions", "sub-2.jsonl"), "w") as f:
            f.write(line(4, {"type": "user", "content": "other brief"}))
        subs = sessions.read_subagents("kiro", os.path.join(sess, "messages.jsonl"))
        got = [(s["session_id"], s["agent_type"], s["description"]) for s in subs]
        self.assertEqual(got, [("sub-1", "devkit-reviewer", "Review task 2"),
                               ("sub-2", "devkit-worker", "devkit-worker")])

    def test_session_without_sub_executions(self):
        p = os.path.join(os.path.dirname(self.kpath), "..", "sess_nousage", "messages.jsonl")
        self.assertEqual(sessions.read_subagents("kiro", os.path.normpath(p)), [])


class General(Base):
    def test_unknown_harness(self):
        with self.assertRaises(ValueError):
            sessions.find_sessions("nope", CWD)
        with self.assertRaises(ValueError):
            sessions.read_session("nope", self.cpath)

    def test_missing_file_is_an_error_for_the_caller(self):
        with self.assertRaises(OSError):
            sessions.read_session("claude", os.path.join(self.tmp, "none.jsonl"))

    def test_long_text_is_cut(self):
        p = os.path.join(self.tmp, "long.jsonl")
        with open(p, "w") as f:
            f.write(json.dumps({"type": "user", "timestamp": "t",
                                "message": {"content": "x" * 5000}}) + "\n")
        r = sessions.read_session("claude", p, max_chars=100)
        self.assertLessEqual(len(r["prompts"][0]["text"]), 101)


class RepliesAndResults(Base):
    """learn checks complaints about wrong answers and false success claims: the record
    keeps the assistant text and the tool results."""

    def test_claude_replies_and_results(self):
        r = sessions.read_session("claude", self.cpath)
        self.assertEqual([x["text"] for x in r["replies"]], ["streamed twin of m1", "done"])
        self.assertEqual(r["results"], [{"ts": "2026-01-01T10:00:03.000Z", "id": "t1",
                                         "tool": "Bash", "error": False, "text": "hi"}])

    def test_kiro_replies_and_results(self):
        r = sessions.read_session("kiro", self.kpath)
        self.assertEqual([x["text"] for x in r["replies"]], ["answer"])
        self.assertEqual(r["results"], [{"ts": "2026-01-01T10:00:03.000Z", "id": "t1",
                                         "tool": "execute_bash", "error": False, "text": "hi"}])

    def test_error_results_and_block_content(self):
        p = os.path.join(self.tmp, "err.jsonl")
        with open(p, "w") as f:
            f.write(json.dumps({"type": "assistant", "timestamp": "t1", "message": {
                "content": [{"type": "tool_use", "id": "u", "name": "Edit", "input": {}}]}}) + "\n")
            f.write(json.dumps({"type": "user", "timestamp": "t2", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "u", "is_error": True,
                 "content": [{"type": "text", "text": "no such file"}]}]}}) + "\n")
        r = sessions.read_session("claude", p)
        self.assertEqual(r["results"][0]["tool"], "Edit")
        self.assertTrue(r["results"][0]["error"])
        self.assertEqual(r["results"][0]["text"], "no such file")
        k = os.path.join(self.tmp, "messages.jsonl")
        with open(k, "w") as f:
            f.write(json.dumps({"timestamp": "t", "payload": {
                "type": "tool_result", "toolCallId": "x", "content": {"err": 1},
                "success": False}}) + "\n")
        r = sessions.read_session("kiro", k)
        self.assertEqual(r["results"][0]["error"], True)
        self.assertIsNone(r["results"][0]["tool"])
        self.assertEqual(json.loads(r["results"][0]["text"]), {"err": 1})

    def test_long_reply_and_result_are_cut_and_marked(self):
        p = os.path.join(self.tmp, "long.jsonl")
        with open(p, "w") as f:
            f.write(json.dumps({"type": "assistant", "timestamp": "t", "message": {
                "content": [{"type": "text", "text": "r" * 5000}]}}) + "\n")
            f.write(json.dumps({"type": "user", "timestamp": "t", "message": {"content": [
                {"type": "tool_result", "tool_use_id": "u", "content": "o" * 4500}]}}) + "\n")
        r = sessions.read_session("claude", p)
        self.assertEqual(r["replies"][0]["text"],
                         "r" * 4000 + "… [cut: 1000 more characters]")
        self.assertEqual(r["results"][0]["text"], "o" * 4000 + "… [cut: 500 more characters]")

    def test_prompts_only_leaves_them_out(self):
        out = io.StringIO()
        with redirect_stdout(out):
            sessions.main(["show", "--harness", "claude", "--file", self.cpath])
        rec = json.loads(out.getvalue())
        self.assertIn("replies", rec)
        self.assertIn("results", rec)
        out = io.StringIO()
        with redirect_stdout(out):
            sessions.main(["show", "--harness", "claude", "--file", self.cpath, "--prompts-only"])
        rec = json.loads(out.getvalue())
        self.assertNotIn("replies", rec)
        self.assertNotIn("results", rec)


class Cli(Base):
    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = sessions.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_list(self):
        code, out, _ = self.run_cli("list", "--harness", "kiro", "--cwd", CWD)
        self.assertEqual(code, 0)
        rows = [json.loads(x) for x in out.splitlines()]
        self.assertEqual(rows[0]["session_id"], "sess_abc")

    def test_show_latest(self):
        code, out, _ = self.run_cli("show", "--harness", "claude", "--cwd", CWD, "--latest")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["session_id"], "sess-1")

    def test_show_file_and_prompts_only(self):
        code, out, _ = self.run_cli("show", "--harness", "kiro", "--file", self.kpath,
                                    "--prompts-only")
        rec = json.loads(out)
        self.assertEqual(code, 0)
        self.assertNotIn("actions", rec)
        self.assertEqual(len(rec["prompts"]), 2)

    def test_subagents_command(self):
        code, out, _ = self.run_cli("subagents", "--harness", "claude", "--cwd", CWD, "--latest")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.splitlines()[0])["agent_type"], "general-purpose")

    def test_no_session_exits_1(self):
        code, out, err = self.run_cli("show", "--harness", "claude", "--cwd", "/other", "--latest")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertTrue(err)

    def test_show_by_session_id(self):
        code, out, _ = self.run_cli("show", "--harness", "kiro", "--cwd", CWD,
                                    "--session", "sess_nousage", "--prompts-only")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["session_id"], "sess_nousage")    # not the newest
        code, out, _ = self.run_cli("show", "--harness", "kiro", "--cwd", "/other",
                                    "--session", "sess_nousage")
        self.assertEqual((code, json.loads(out)["session_id"]), (0, "sess_nousage"))
        code, out, err = self.run_cli("subagents", "--harness", "kiro", "--cwd", CWD,
                                      "--session", "sess_missing")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("sess_missing", err)

    def test_match_picks_the_one_session_or_reports_ambiguous(self):
        ws = os.path.dirname(os.path.dirname(self.kpath))
        marker = "/wt/run-a"
        with open(os.path.join(ws, "sess_nousage", "messages.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"id": "m", "timestamp": "2026-12-08T00:00:00Z",
                                "payload": {"type": "user", "content": "cd %s" % marker}}) + "\n")
        os.utime(os.path.join(ws, "sess_nousage", "messages.jsonl"), (1000, 1000))
        code, out, _ = self.run_cli("show", "--harness", "kiro", "--cwd", CWD,
                                    "--match", marker, "--prompts-only")
        self.assertEqual((code, json.loads(out)["session_id"]), (0, "sess_nousage"))
        with open(self.kpath, "a", encoding="utf-8") as f:              # a second run names it too
            f.write(json.dumps({"id": "n", "timestamp": "2026-12-08T00:00:01Z",
                                "payload": {"type": "user", "content": "cd %s" % marker}}) + "\n")
        for cmd in ("show", "subagents"):
            code, out, err = self.run_cli(cmd, "--harness", "kiro", "--cwd", CWD, "--match", marker)
            self.assertEqual((code, out), (3, ""), cmd)
            self.assertIn("ambiguous", err)
        code, out, _ = self.run_cli("show", "--harness", "kiro", "--cwd", CWD, "--match", "nowhere")
        self.assertEqual((code, out), (1, ""))

    def test_bad_harness_exits_2(self):
        with self.assertRaises(SystemExit) as cm, redirect_stderr(io.StringIO()):
            sessions.main(["list", "--harness", "nope", "--cwd", CWD])
        self.assertEqual(cm.exception.code, 2)

    def test_script_runs_with_python3(self):
        r = subprocess.run([sys.executable, SCRIPT, "list", "--harness", "claude", "--cwd", CWD],
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout.splitlines()[0])["session_id"], "sess-1")


# ---------------------------------------------------------------- opencode

# The OpenCode v2.4.5 tables, with the real column names (packages/core/src/session/sql.ts
# and the migrations of github.com/sst/opencode at tag v2.4.5). Only a synthetic database in a
# temporary XDG_DATA_HOME is used, never the real one.
OC_SCHEMA = """
CREATE TABLE `session_v2` (
  `id` text PRIMARY KEY, `project_id` text NOT NULL, `workspace_id` text, `parent_id` text,
  `fork_session_id` text, `fork_boundary` text, `slug` text NOT NULL, `directory` text NOT NULL,
  `path` text, `title` text, `version` text NOT NULL, `share_url` text,
  `summary_additions` integer, `summary_deletions` integer, `summary_files` integer,
  `summary_diffs` text, `metadata` text, `cost` real DEFAULT 0 NOT NULL,
  `tokens_input` integer DEFAULT 0 NOT NULL, `tokens_output` integer DEFAULT 0 NOT NULL,
  `tokens_reasoning` integer DEFAULT 0 NOT NULL, `tokens_cache_read` integer DEFAULT 0 NOT NULL,
  `tokens_cache_write` integer DEFAULT 0 NOT NULL, `revert` text, `permission` text,
  `agent` text, `model` text, `time_created` integer NOT NULL, `time_updated` integer NOT NULL,
  `time_compacting` integer, `time_archived` integer);
CREATE TABLE `session_message` (
  `id` text PRIMARY KEY, `session_id` text NOT NULL, `type` text NOT NULL,
  `seq` integer NOT NULL, `time_created` integer NOT NULL, `time_updated` integer NOT NULL,
  `data` text NOT NULL);
CREATE TABLE `session_part` (
  `message_id` text NOT NULL, `session_id` text NOT NULL, `ordinal` integer NOT NULL,
  `type` text NOT NULL, `call_id` text, `time_created` integer NOT NULL,
  `time_updated` integer NOT NULL, `data` text NOT NULL,
  PRIMARY KEY(`message_id`, `ordinal`));
"""
T0 = 1767261600000            # 2026-01-01T10:00:00.000Z in ms


def oc_tokens(i, o, r=0, cr=0, cw=0):
    return {"input": i, "output": o, "reasoning": r, "cache": {"read": cr, "write": cw}}


class OpenCodeBase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="devkit-sessions-oc-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        env = mock.patch.dict(os.environ, {"XDG_DATA_HOME": os.path.join(self.tmp, "data")})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("OPENCODE_DB", None)
        self.db = os.path.join(self.tmp, "data", "opencode", "opencode.db")
        os.makedirs(os.path.dirname(self.db))
        self.make_db(OC_SCHEMA)

    def make_db(self, schema):
        con = sqlite3.connect(self.db)
        con.executescript(schema)
        self.con = con
        self.parts = "session_part" in schema         # older databases keep content inline
        self.seq = 0
        self.session("ses_old", CWD, t=T0 - 100000, title="old run")
        self.user("ses_old", "old prompt", T0 - 100000)
        self.session("ses_main", CWD, t=T0, updated=T0 + 300000, title="main")
        self.session("ses_other", "/other", t=T0)
        self.user("ses_main", "first prompt", T0)
        self.assistant("ses_main", T0 + 1000, [
            {"type": "reasoning", "text": "hmm"},
            {"type": "text", "text": "I will run it"},
            {"type": "tool", "id": "call_1", "name": "shell",
             "state": {"status": "completed", "input": {"command": "echo hi"},
                       "content": [{"type": "text", "text": "hi"}]},
             "time": {"created": T0 + 1000}},
            {"type": "tool", "id": "call_2", "name": "edit",
             "state": {"status": "error", "input": {"path": "x"},
                       "error": {"type": "unknown", "message": "no such file"}},
             "time": {"created": T0 + 1500}},
            {"type": "tool", "id": "call_3", "name": "subagent",
             "state": {"status": "completed",
                       "input": {"agent": "devkit-worker", "description": "Execute task 1",
                                 "prompt": "do task 1"},
                       "content": [{"type": "text", "text": "started"}],
                       "metadata": {"sessionID": "ses_child1", "status": "running"}},
             "time": {"created": T0 + 2000}},
        ], tokens=oc_tokens(10, 20, 5, 100, 50), cost=0.25)
        self.message("ses_main", "synthetic", T0 + 2500, {"text": "injected"})
        self.user("ses_main", "second prompt", T0 + 3000)
        self.assistant("ses_main", T0 + 300000, [{"type": "text", "text": "done"}],
                       tokens=oc_tokens(1, 2), cost=0.05, inline=True)
        self.session("ses_child1", CWD, t=T0 + 2000, parent="ses_main", agent="devkit-worker",
                     title="Execute task 1")
        self.user("ses_child1", "You are a subagent spawned by another session.\ndo task 1",
                  T0 + 2000)
        self.assistant("ses_child1", T0 + 2100, [{"type": "text", "text": "task done"}],
                       tokens=oc_tokens(3, 4), cost=0.01)
        self.session("ses_child2", CWD, t=T0 + 4000, parent="ses_main", agent="explore",
                     title="Review")
        con.commit()
        con.close()
        os.utime(self.db, (1000, 1000))

    def session(self, sid, directory, t, updated=None, parent=None, agent="build", title=None):
        self.con.execute(
            "insert into session_v2 (id, project_id, parent_id, slug, directory, title, version, "
            "agent, time_created, time_updated) values (?, 'prj', ?, ?, ?, ?, '2.4.5', ?, ?, ?)",
            (sid, parent, sid, directory, title, agent, t, updated or t))

    def message(self, sid, kind, t, data):
        self.seq += 1
        mid = "msg_%d" % self.seq
        data = dict(data, time={"created": t})
        self.con.execute("insert into session_message values (?, ?, ?, ?, ?, ?, ?)",
                         (mid, sid, kind, self.seq, t, t, json.dumps(data)))
        return mid

    def user(self, sid, text, t):
        return self.message(sid, "user", t, {"text": text, "files": [], "agents": [],
                                             "skills": []})

    def assistant(self, sid, t, content, tokens=None, cost=None, inline=False):
        data = {"agent": "build", "model": {"id": "m", "providerID": "p"},
                "content": content if inline or not self.parts else []}
        if tokens is not None:
            data["tokens"] = tokens
        if cost is not None:
            data["cost"] = cost
        mid = self.message(sid, "assistant", t, data)
        if not inline and self.parts:
            for n, part in enumerate(content):
                self.con.execute("insert into session_part values (?, ?, ?, ?, ?, ?, ?, ?)",
                                 (mid, sid, n, part["type"], part.get("id"), t, t,
                                  json.dumps(part)))
        return mid

    def path(self, sid):
        return "%s#%s" % (self.db, sid)

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = sessions.main(list(args))
        return code, out.getvalue(), err.getvalue()


class OpenCodeReader(OpenCodeBase):
    def test_db_path(self):
        self.assertEqual(sessions.opencode_db(), self.db)
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": ""}):
            self.assertEqual(sessions.opencode_db(), os.path.expanduser(
                "~/.local/share/opencode/opencode.db"))
        with mock.patch.dict(os.environ, {"OPENCODE_DB": "/x/y.db"}):
            self.assertEqual(sessions.opencode_db(), "/x/y.db")

    def test_find_by_cwd_newest_first_top_level_only(self):
        rows = sessions.find_sessions("opencode", CWD)
        self.assertEqual([r["session_id"] for r in rows], ["ses_main", "ses_old"])
        self.assertEqual(rows[0]["path"], self.path("ses_main"))
        self.assertEqual(rows[0]["mtime"], (T0 + 300000) / 1000.0)
        self.assertEqual([r["session_id"] for r in sessions.find_sessions("opencode", "/none")],
                         [])
        self.assertEqual(len(sessions.find_sessions("opencode")), 3)

    def test_common_record(self):
        r = sessions.read_session("opencode", self.path("ses_main"))
        self.assertEqual(r["harness"], "opencode")
        self.assertEqual(r["session_id"], "ses_main")
        self.assertEqual(r["cwd"], CWD)
        self.assertEqual(r["started"], "2026-01-01T10:00:00.000Z")
        self.assertEqual(r["ended"], "2026-01-01T10:05:00.000Z")
        self.assertEqual([p["text"] for p in r["prompts"]], ["first prompt", "second prompt"])
        self.assertEqual([x["text"] for x in r["replies"]], ["I will run it", "done"])
        self.assertEqual(r["tool_uses"], 3)
        self.assertEqual([a["tool"] for a in r["actions"]], ["shell", "edit", "subagent"])
        self.assertIn("echo hi", r["actions"][0]["input"])
        self.assertEqual(r["results"][0], {"ts": "2026-01-01T10:00:01.000Z", "id": "call_1",
                                           "tool": "shell", "error": False, "text": "hi"})
        self.assertEqual(r["results"][1]["error"], True)
        self.assertEqual(r["results"][1]["text"], "no such file")

    def test_usage_from_assistant_rows(self):
        u = sessions.read_session("opencode", self.path("ses_main"))["usage"]
        self.assertEqual(u, {"input_tokens": 11, "output_tokens": 22, "reasoning_tokens": 5,
                             "cache_read_input_tokens": 100, "cache_creation_input_tokens": 50,
                             "total_tokens": 188, "cost": 0.3})

    def test_no_usage_gives_null(self):
        self.assertIsNone(sessions.read_session("opencode", self.path("ses_old"))["usage"])

    def test_subagents(self):
        subs = sessions.read_subagents("opencode", self.path("ses_main"))
        self.assertEqual([s["session_id"] for s in subs], ["ses_child1", "ses_child2"])
        self.assertEqual(subs[0]["agent_type"], "devkit-worker")
        self.assertEqual(subs[0]["description"], "Execute task 1")
        self.assertEqual(subs[0]["usage"]["total_tokens"], 7)
        self.assertEqual([x["text"] for x in subs[0]["replies"]], ["task done"])
        self.assertEqual(subs[1]["agent_type"], "explore")
        self.assertEqual(subs[1]["description"], "Review")             # child title
        self.assertEqual(sessions.read_subagents("opencode", self.path("ses_old")), [])

    def test_missing_session_and_db_are_os_errors(self):
        with self.assertRaises(OSError):
            sessions.read_session("opencode", self.path("ses_none"))
        with self.assertRaises(OSError):
            sessions.read_session("opencode", os.path.join(self.tmp, "no.db") + "#ses_main")
        os.remove(self.db)
        self.assertEqual(sessions.find_sessions("opencode", CWD), [])

    def test_read_only_and_db_unchanged(self):
        with open(self.db, "rb") as f:
            before = f.read()
        sessions.read_session("opencode", self.path("ses_main"))
        sessions.read_subagents("opencode", self.path("ses_main"))
        sessions.find_sessions("opencode", CWD)
        with open(self.db, "rb") as f:
            self.assertEqual(f.read(), before)
        self.assertEqual(os.path.getmtime(self.db), 1000)
        self.assertFalse(os.path.exists(self.db + "-journal"))

    def test_path_with_special_characters(self):
        folder = os.path.join(self.tmp, "a dir#?%")
        os.makedirs(folder)
        shutil.copy(self.db, os.path.join(folder, "opencode.db"))
        r = sessions.read_session("opencode", os.path.join(folder, "opencode.db") + "#ses_main")
        self.assertEqual(r["session_id"], "ses_main")

    def test_missing_column_gives_a_clear_message(self):
        os.remove(self.db)
        con = sqlite3.connect(self.db)
        con.executescript(OC_SCHEMA.replace("`directory` text NOT NULL,", ""))
        con.close()
        with self.assertRaises(OSError) as cm:
            sessions.find_sessions("opencode", CWD)
        self.assertIn("directory", str(cm.exception))
        code, out, err = self.run_cli("list", "--harness", "opencode", "--cwd", CWD)
        self.assertEqual((code, out), (1, ""))
        self.assertIn("directory", err)
        self.assertNotIn("Traceback", err)

    def test_without_session_part_table_reads_inline_content(self):
        os.remove(self.db)
        self.make_db(OC_SCHEMA.split("CREATE TABLE `session_part`")[0])
        r = sessions.read_session("opencode", self.path("ses_main"))
        self.assertEqual([x["text"] for x in r["replies"]], ["I will run it", "done"])
        self.assertEqual(r["tool_uses"], 3)
        self.assertEqual(sessions.read_subagents("opencode", self.path("ses_main"))[0]
                         ["description"], "Execute task 1")


class OpenCodeCli(OpenCodeBase):
    def test_list_show_subagents(self):
        code, out, _ = self.run_cli("list", "--harness", "opencode", "--cwd", CWD)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.splitlines()[0])["session_id"], "ses_main")
        code, out, _ = self.run_cli("show", "--harness", "opencode", "--cwd", CWD, "--latest",
                                    "--prompts-only")
        rec = json.loads(out)
        self.assertEqual((code, rec["session_id"]), (0, "ses_main"))
        self.assertNotIn("replies", rec)
        self.assertEqual(rec["usage"]["cost"], 0.3)
        code, out, _ = self.run_cli("subagents", "--harness", "opencode", "--cwd", CWD,
                                    "--session", "ses_main")
        lines = [json.loads(x) for x in out.splitlines()]
        self.assertEqual((code, [x["description"] for x in lines]),
                         (0, ["Execute task 1", "Review"]))

    def test_session_from_another_cwd(self):
        code, out, _ = self.run_cli("show", "--harness", "opencode", "--cwd", "/x",
                                    "--session", "ses_old", "--prompts-only")
        self.assertEqual((code, json.loads(out)["session_id"]), (0, "ses_old"))
        code, out, _ = self.run_cli("show", "--harness", "opencode", "--cwd", CWD,
                                    "--session", "ses_child1", "--prompts-only")  # a subagent
        self.assertEqual((code, json.loads(out)["session_id"]), (0, "ses_child1"))
        code, out, err = self.run_cli("show", "--harness", "opencode", "--cwd", CWD,
                                      "--session", "ses_missing")
        self.assertEqual((code, out), (1, ""))

    def test_match(self):
        code, out, _ = self.run_cli("show", "--harness", "opencode", "--cwd", CWD,
                                    "--match", "old prompt", "--prompts-only")
        self.assertEqual((code, json.loads(out)["session_id"]), (0, "ses_old"))
        code, out, _ = self.run_cli("show", "--harness", "opencode", "--cwd", CWD,
                                    "--match", "echo hi", "--prompts-only")   # in a part row
        self.assertEqual((code, json.loads(out)["session_id"]), (0, "ses_main"))
        code, out, err = self.run_cli("show", "--harness", "opencode", "--cwd", CWD,
                                      "--match", "prompt")
        self.assertEqual((code, out), (3, ""))
        self.assertIn("ambiguous", err)

    def test_file_form(self):
        code, out, _ = self.run_cli("show", "--harness", "opencode", "--file",
                                    self.path("ses_child1"), "--prompts-only")
        self.assertEqual((code, json.loads(out)["session_id"]), (0, "ses_child1"))


if __name__ == "__main__":
    unittest.main()

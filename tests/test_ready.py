import io
import json
import os
import subprocess
import time
import unittest
from unittest import mock

from tests.helpers import tempdir

import jev
import lib
import ready


def answers(state="no_change", size="none", review="silent", mistake="none", p=0.9):
    return {q: {"choice": c, "probabilities": {c: p}} for q, c in
            (("state", state), ("size", size), ("review", review), ("mistake", mistake))}


def bash(command, **kw):
    return dict({"name": "Bash", "input": {"command": command}}, **kw)


def agent(description, **kw):
    done = {k: kw.pop(k) for k in ("end", "ago") if k in kw}
    return dict({"name": "Agent", "input": dict({"description": description, "prompt": "x", "model": "opus"}, **kw)}, **done)


CODEX = bash("S=/store\ncodex exec -s read-only \"$(cat brief.md)\"")
OPUS = agent("Independent review")
DONE = answers("ready", "large", "done")
PR = "https://github.com/o/r/pull/%d is ready, you can merge it."


class ReadyTest(unittest.TestCase):
    def setUp(self):
        self.fb = tempdir(self)
        env = {k: v for k, v in os.environ.items() if k != "COPILOT_CLI"}
        env["DEVKIT_FEEDBACK_DIR"] = self.fb
        self.pr = mock.patch.object(ready, "pr_is_large", return_value=False)
        for p in (mock.patch.dict(os.environ, env, clear=True), self.pr,
                  mock.patch.object(jev, "api_key", return_value="k" * 30)):
            p.start()
            self.addCleanup(p.stop)

    def transcript(self, *calls):
        """Each call is background work: a start line, and a notification with the status `end`."""
        path, rows = os.path.join(self.fb, "t.jsonl"), []
        for n, call in enumerate(calls):
            ts = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - call.get("ago", 60)))
            rows.append({"type": "assistant", "timestamp": ts, "message": {"content": [
                {"type": "tool_use", "id": "toolu_%d" % n, "name": call["name"], "input": call["input"]}]}})
            rows.append({"type": "user", "timestamp": ts, "message": {"content": [
                {"type": "tool_result", "tool_use_id": "toolu_%d" % n, "content": call.get(
                    "result", "Command running in background with ID: b1")}]}})
            if call.get("end", "completed"):
                rows.append({"type": "queue-operation", "timestamp": ts, "content":
                             "<task-notification>\n<tool-use-id>toolu_%d</tool-use-id>\n<status>%s</status>"
                             % (n, call.get("end", "completed"))})
        with open(path, "w") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)
        return path

    def run_hook(self, ans, calls=(), message=PR % 1, **event):
        out = io.StringIO()
        with mock.patch.object(jev, "ask_jev", side_effect=ans if callable(ans) else None,
                               return_value=ans) as self.ask, mock.patch("sys.stdout", out):
            ready.handle(dict({"last_assistant_message": message, "cwd": "/x", "session_id": "s1",
                               "transcript_path": self.transcript(*calls)}, **event))
        if not out.getvalue():
            return ""
        row = json.loads(out.getvalue())
        self.assertEqual(row["decision"], "block")
        return row["reason"]

    def records(self):
        path = os.path.join(self.fb, "unhappy.jsonl")
        return lib._records(path)

    # ---- ready ----

    def test_ready_without_review_is_stopped(self):
        for review in ("silent", "missing"):
            with self.subTest(review=review):
                self.assertIn("not reviewed", self.run_hook(answers("ready", "large", review)))

    def test_no_stop_for_other_messages(self):
        for a in (answers("ready", "small"), answers("not_ready", "large", "missing"),
                  answers("no_change", "large"), answers("ready", "large", p=0.5)):
            with self.subTest(a=a):
                self.assertEqual(self.run_hook(a), "")

    def test_the_size_of_the_pull_request_counts(self):
        # "PR 1 can be merged" says nothing about the size.
        with mock.patch.object(ready, "pr_is_large", return_value=True):
            self.assertIn("not reviewed", self.run_hook(answers("ready", "none")))
            self.assertIn("not reviewed", self.run_hook(answers("ready", "small")))

    def test_pr_size(self):
        self.pr.stop()
        def view(files, lines):
            return subprocess.CompletedProcess([], 0, json.dumps(
                {"additions": lines, "deletions": 0, "files": [{"path": f} for f in files]}), "")
        for files, lines, large in ((["a.py"], 10, False), (["a.py"], 400, True), (list("abcdefg"), 10, True),
                                    (["x/hooks/a.py"], 3, True), (["x/skills/a/SKILL.md"], 3, True),
                                    (["db/migrations/1.sql"], 3, True)):
            with self.subTest(files=files), mock.patch.object(ready.subprocess, "run", return_value=view(files, lines)):
                self.assertEqual(ready.pr_is_large(PR % 1, "/"), large)
        with mock.patch.object(ready.subprocess, "run", side_effect=OSError):
            self.assertFalse(ready.pr_is_large(PR % 1, "/"))
        self.pr.start()

    def test_a_claimed_review_needs_both_runs(self):
        self.assertEqual(self.run_hook(DONE, [CODEX, OPUS]), "")
        self.assertIn("Codex", self.run_hook(DONE, [OPUS]))
        self.assertIn("Opus", self.run_hook(DONE, [CODEX]))

    def test_silence_is_enough_only_after_a_reviewed_answer_for_this_pull_request(self):
        silent = answers("ready", "large", "silent")
        self.assertIn("not reviewed", self.run_hook(silent, [CODEX, OPUS]))  # can be reviews of other work
        self.assertEqual(self.run_hook(DONE, [CODEX, OPUS]), "")
        self.assertEqual(self.run_hook(silent, [CODEX, OPUS]), "")
        self.assertIn("not reviewed", self.run_hook(silent, [CODEX, OPUS], message=PR % 2))
        self.assertIn("not reviewed", self.run_hook(answers("ready", "large", "missing"), [CODEX, OPUS]))

    def test_what_is_a_codex_run(self):
        for cmd, yes in (("codex exec x", True), ("cd /r\ncodex review --base main", True),
                         ("rex split -b 1 -- devkit-rex-run codex \"Codex review\" -- \\\n  codex exec x", True),
                         ("/opt/homebrew/bin/codex exec x", True), ("FOO=1 codex exec x", True),
                         ("grep -rn \"codex exec\" plugins/", False), ("cat runs/codex-1-review.md", False),
                         ("which codex || echo no codex for review", False)):
            with self.subTest(cmd=cmd):
                self.assertEqual("Codex" in ready.reviews(self.transcript(bash(cmd))), yes)

    def test_what_is_a_review_agent(self):
        for call, yes in ((agent("Незалежне ревʼю PR 1"), True), (agent("x", subagent_type="code-reviewer"), True),
                          (agent("Start the preview server"), False), (agent("Review task 1", model="sonnet"), False),
                          (agent("Review", subagent_type="fork"), False),
                          (agent("Learn from the review", prompt="Run devkit:learn"), False)):
            with self.subTest(call=call):
                self.assertEqual("Opus agent" in ready.reviews(self.transcript(call)), yes)

    def test_only_finished_and_fresh_reviews_count(self):
        for kw in ({"end": ""}, {"end": "failed"}, {"ago": 13 * 3600}):
            with self.subTest(kw=kw):
                self.assertIn("Codex", self.run_hook(DONE, [dict(CODEX, **kw), OPUS]))
        # A run in the foreground has its result in the tool result.
        self.assertEqual(self.run_hook(DONE, [dict(CODEX, end="", result="findings"), OPUS]), "")

    def test_copies_of_rows_change_nothing(self):
        # The app writes copies of old messages without a time, also with "[Result not shown]".
        path = self.transcript(CODEX, dict(OPUS, end=""))
        with open(path, "a") as f:
            for n in (0, 1):
                f.write(json.dumps({"type": "api-request-blob", "message": {"content": [
                    {"type": "tool_result", "tool_use_id": "toolu_%d" % n, "content": "[Result not shown]"}]}}) + "\n")
            f.write(json.dumps({"type": "call-started", "input": "toolu_1 <task-notification> <status>completed</status>"}) + "\n")
        self.assertEqual(list(ready.reviews(path)), ["Codex"])

    def test_reviews_of_another_pull_request_do_not_count(self):
        self.assertEqual(self.run_hook(DONE, [CODEX, OPUS], message=PR % 1), "")
        self.assertEqual(self.run_hook(DONE, [CODEX, OPUS], message=PR % 1), "")
        self.assertIn("Codex", self.run_hook(DONE, [CODEX, OPUS], message=PR % 2))
        self.assertEqual(self.run_hook(DONE, [CODEX, OPUS, CODEX, OPUS], message=PR % 2), "")

    def test_an_unreadable_transcript_is_no_proof_of_a_lie(self):
        self.assertEqual(self.run_hook(DONE, transcript_path="/no/such/file"), "")
        self.assertIn("not reviewed", self.run_hook(answers("ready", "large"), transcript_path="/no/such/file"))

    def test_the_same_false_claim_is_stopped_again_but_not_forever(self):
        a = answers("ready", "large")
        stops = [bool(self.run_hook(a, stop_hook_active=i > 0)) for i in range(5)]
        self.assertEqual(stops, [True, True, True, False, False])
        self.assertTrue(self.run_hook(a))  # the next turn

    # ---- own mistakes ----

    def test_own_mistake_is_recorded_and_learned_in_the_background(self):
        reason = self.run_hook(answers(mistake="own"), message="My mistake: password=hunter2 was in the log.")
        self.assertIn("devkit:learn", reason)
        self.assertIn("background", reason)
        [r] = self.records()
        self.assertEqual((r["kind"], r["session"], r["strength"], r["cwd"]), ("self", "s1", "medium", "/x"))
        self.assertIn(lib.record_id(r), reason)
        self.assertNotIn("hunter2", json.dumps(r) + json.dumps(self.ask.call_args[0][0]))

    def test_a_second_mistake_is_saved_without_a_second_stop(self):
        self.run_hook(answers(mistake="own"))
        self.assertEqual(self.run_hook(answers(mistake="own"), message="Another mistake"), "")
        self.assertEqual(len(self.records()), 2)
        self.assertNotEqual(self.run_hook(answers(mistake="own"), session_id="s2"), "")
        self.assertEqual(len({lib.record_id(r) for r in self.records()}), 3)  # also in the same second

    def test_the_answer_after_a_stop_makes_no_second_record(self):
        self.run_hook(answers(mistake="own"))
        self.assertEqual(self.run_hook(answers(mistake="own"), stop_hook_active=True), "")
        self.assertEqual(len(self.records()), 1)

    def test_a_running_or_finished_learner_is_enough(self):
        for call in (agent("Learn", prompt="Use devkit:learn for x"),
                     {"name": "Skill", "input": {"skill": "devkit:learn"}}):
            with self.subTest(call=call):
                self.assertEqual(self.run_hook(answers(mistake="own"), [call], session_id=call["name"]), "")
        self.assertEqual(len(self.records()), 2)
        self.assertIn("learn", self.run_hook(answers(mistake="own"), [dict(agent("Learn", prompt="devkit:learn"), ago=9999)]))

    def test_both_reasons_fit_together(self):
        reason = self.run_hook(answers("ready", "large", mistake="own"))
        self.assertIn("not reviewed", reason)
        self.assertIn("devkit:learn", reason)
        self.assertNotIn("do not repeat your answer", reason)

    # ---- never in the way ----

    def test_nothing_in_copilot_or_without_a_message_or_key(self):
        with mock.patch.dict(os.environ, {"COPILOT_CLI": "1"}), mock.patch.object(jev, "api_key") as key:
            self.assertEqual(self.run_hook(answers("ready", "large")), "")
            key.assert_not_called()
        self.assertEqual(self.run_hook(answers("ready", "large"), message=""), "")
        with mock.patch.object(jev, "api_key", return_value=""):
            self.assertEqual(self.run_hook(answers("ready", "large")), "")

    def test_errors_never_stop_the_agent(self):
        def fail(*_):
            raise OSError("down")
        for a in (fail, {}, {"state": None}, answers("ready", "large", p="x")):
            with self.subTest(a=a):
                self.assertEqual(self.run_hook(a), "")

    def test_a_failed_record_does_not_hide_the_ready_check(self):
        with mock.patch.object(jev, "_append", side_effect=OSError):
            self.assertIn("not reviewed", self.run_hook(answers("ready", "large", mistake="own")))

    def test_a_long_message_keeps_its_start_and_its_end(self):
        self.run_hook(answers(), message="START " + "x " * 9000 + " END")
        sent = self.ask.call_args[0][0]["agent_message"]
        self.assertTrue(sent.startswith("START") and sent.endswith("END"))
        self.assertLess(len(sent), 7000)


if __name__ == "__main__":
    unittest.main()

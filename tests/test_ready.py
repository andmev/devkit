import io
import json
import os
import time
import unittest
from unittest import mock

from tests.helpers import tempdir

import jev
import ready


def answers(state="no_change", size="none", review="silent", mistake="none", p=0.9):
    return {q: {"choice": c, "probabilities": {c: p}} for q, c in
            (("state", state), ("size", size), ("review", review), ("mistake", mistake))}


CODEX = ("Bash", {"command": "codex exec -s read-only \"$(cat brief.md)\""})
OPUS = ("Agent", {"description": "Independent review", "prompt": "Review the diff", "model": "opus"})


class ReadyTest(unittest.TestCase):
    def setUp(self):
        self.fb = tempdir(self)
        env = {k: v for k, v in os.environ.items() if k != "COPILOT_CLI"}
        env["DEVKIT_FEEDBACK_DIR"] = self.fb
        for p in (mock.patch.dict(os.environ, env, clear=True),
                  mock.patch.object(jev, "api_key", return_value="k" * 30)):
            p.start()
            self.addCleanup(p.stop)

    def transcript(self, *calls, ts=None):
        path = os.path.join(self.fb, "t.jsonl")
        with open(path, "w") as f:
            for name, inp in calls:
                f.write(json.dumps({"type": "assistant", "timestamp": ts or time.strftime(
                    "%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()), "message": {"content": [
                        {"type": "tool_use", "name": name, "input": inp}]}}) + "\n")
        return path

    def run_hook(self, ans, calls=(), message="The change is ready, you can merge it.", ts=None, **event):
        out = io.StringIO()
        with mock.patch.object(jev, "ask_jev", side_effect=ans if callable(ans) else None,
                               return_value=ans) as self.ask, mock.patch("sys.stdout", out):
            ready.handle(dict({"last_assistant_message": message, "cwd": "/x", "session_id": "s1",
                               "transcript_path": self.transcript(*calls, ts=ts)}, **event))
        text = out.getvalue()
        if not text:
            return ""
        row = json.loads(text)
        self.assertEqual(row["decision"], "block")
        return row["reason"]

    def records(self):
        path = os.path.join(self.fb, "unhappy.jsonl")
        return [json.loads(l) for l in open(path)] if os.path.exists(path) else []

    def test_ready_without_review_is_stopped(self):
        for review in ("silent", "missing"):
            with self.subTest(review=review):
                self.assertIn("not reviewed", self.run_hook(answers("ready", "large", review)))

    def test_no_stop_for_other_messages(self):
        for a in (answers("ready", "small"), answers("not_ready", "large", "missing"),
                  answers("no_change", "large"), answers("ready", "large", p=0.5)):
            with self.subTest(a=a):
                self.assertEqual(self.run_hook(a), "")

    def test_a_claimed_review_needs_both_runs(self):
        done = answers("ready", "large", "done")
        self.assertEqual(self.run_hook(done, [CODEX, OPUS]), "")
        self.assertIn("Codex", self.run_hook(done, [OPUS]))
        self.assertIn("review agent", self.run_hook(done, [CODEX]))
        self.assertIn("Codex", self.run_hook(done, [("Bash", {"command": "ls"}), ("Agent", {"prompt": "find a file"})]))

    def test_text_about_codex_is_not_a_run(self):
        # The loaded ask-codex skill has the command in its text.
        path = self.transcript(OPUS)
        with open(path, "a") as f:
            f.write(json.dumps({"type": "user", "message": {"content": "run codex exec \"tool_use\""}}) + "\n")
        self.assertEqual(ready.runs(path), {"review agent"})

    def test_own_mistake_is_recorded_and_learned_in_the_background(self):
        reason = self.run_hook(answers(mistake="own"), message="My mistake: password=hunter2 was in the log.")
        self.assertIn("devkit:learn", reason)
        self.assertIn("background", reason)
        [r] = self.records()
        self.assertEqual((r["kind"], r["session"], r["strength"], r["cwd"]), ("self", "s1", "medium", "/x"))
        self.assertNotIn("hunter2", json.dumps(r) + json.dumps(self.ask.call_args[0][0]))

    def test_own_mistake_one_time_per_hour_and_session(self):
        self.run_hook(answers(mistake="own"))
        self.assertEqual(self.run_hook(answers(mistake="own")), "")
        self.assertEqual(len(self.records()), 1)
        self.run_hook(answers(mistake="own"), session_id="s2")
        self.assertEqual(len(self.records()), 2)

    def test_no_record_when_learn_ran_already(self):
        for call in (("Skill", {"skill": "devkit:learn"}), ("Agent", {"prompt": "Use devkit:learn for ..."})):
            with self.subTest(call=call):
                self.assertEqual(self.run_hook(answers(mistake="own"), [call]), "")
        self.assertEqual(self.records(), [])
        self.assertIn("learn", self.run_hook(answers(mistake="own"), [("Skill", {"skill": "devkit:learn"})],
                                             ts="2026-01-01T00:00:00.000Z"))

    def test_both_reasons_in_one_stop(self):
        reason = self.run_hook(answers("ready", "large", mistake="own"))
        self.assertIn("not reviewed", reason)
        self.assertIn("devkit:learn", reason)

    def test_only_one_stop_per_turn(self):
        self.assertEqual(self.run_hook(answers("ready", "large"), stop_hook_active=True), "")
        self.ask.assert_not_called()

    def test_nothing_in_copilot_or_without_a_message_or_key(self):
        with mock.patch.dict(os.environ, {"COPILOT_CLI": "1"}):
            self.assertEqual(self.run_hook(answers("ready", "large")), "")
        self.assertEqual(self.run_hook(answers("ready", "large"), message=""), "")
        with mock.patch.object(jev, "api_key", return_value=""):
            self.assertEqual(self.run_hook(answers("ready", "large")), "")

    def test_errors_never_stop_the_agent(self):
        def fail(*_):
            raise OSError("down")
        for a in (fail, {}, {"state": None}, answers("ready", "large", p="x")):
            with self.subTest(a=a):
                self.assertEqual(self.run_hook(a), "")

    def test_a_long_message_keeps_its_start_and_its_end(self):
        self.run_hook(answers(), message="START " + "x " * 9000 + " END")
        sent = self.ask.call_args[0][0]["agent_message"]
        self.assertTrue(sent.startswith("START") and sent.endswith("END"))
        self.assertLess(len(sent), 7000)


if __name__ == "__main__":
    unittest.main()

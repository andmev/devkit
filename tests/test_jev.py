import io
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

from tests import helpers
from tests.helpers import tempdir

import jev

UNHAPPY = {"unhappy": {"noul": 0.9},
           "strength": {"score": 1.2, "probabilities": {"0": 0.1, "1": 0.8, "2": 0.1}}}


class JevTest(unittest.TestCase):
    def setUp(self):
        self.fb = tempdir(self)
        env = {k: v for k, v in os.environ.items() if k != "COPILOT_CLI"}
        env["DEVKIT_FEEDBACK_DIR"] = self.fb
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        k = mock.patch.object(jev, "api_key", return_value="k" * 30)
        k.start()
        self.addCleanup(k.stop)
        o = mock.patch("sys.stdout", io.StringIO())
        o.start()
        self.addCleanup(o.stop)

    def records(self):
        path = os.path.join(self.fb, "unhappy.jsonl")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return [json.loads(l) for l in f]

    def test_unhappy_writes_record(self):
        with mock.patch.object(jev, "ask_jev", return_value=UNHAPPY):
            jev.handle({"prompt": "wrong again", "cwd": "/x"})
        [r] = self.records()
        self.assertEqual(set(r), {"ts", "cwd", "p", "prompt", "strength", "strength_score",
                                  "harness"})
        self.assertEqual((r["strength"], r["p"], r["harness"], r["cwd"]),
                         ("medium", 0.9, "claude", "/x"))

    def test_happy_writes_nothing(self):
        with mock.patch.object(jev, "ask_jev", return_value={"unhappy": {"noul": 0.5}}):
            jev.handle({"prompt": "thanks", "cwd": "/x"})
        self.assertEqual(self.records(), [])

    def test_prompt_redacted(self):
        with mock.patch.object(jev, "ask_jev", return_value=UNHAPPY) as ask:
            jev.handle({"prompt": "password=hunter2 why", "cwd": "/x"})
        self.assertNotIn("hunter2", ask.call_args[0][0])
        self.assertNotIn("hunter2", self.records()[0]["prompt"])

    def test_no_key_no_request(self):
        with mock.patch.object(jev, "api_key", return_value=""), \
                mock.patch.object(jev, "ask_jev") as ask:
            jev.handle({"prompt": "wrong", "cwd": "/x"})
        ask.assert_not_called()

    def test_timeout_writes_nothing(self):
        def slow(*_):
            time.sleep(5)
            return UNHAPPY
        with mock.patch.object(jev, "ask_jev", side_effect=slow):
            t = time.time()
            jev.handle({"prompt": "wrong", "cwd": "/x"})
            self.assertLess(time.time() - t, 3.5)
        self.assertEqual(self.records(), [])

    def test_copilot_harness_field(self):
        with mock.patch.dict(os.environ, {"COPILOT_CLI": "1"}), \
                mock.patch.object(jev, "ask_jev", return_value=UNHAPPY):
            jev.handle({"prompt": "wrong", "cwd": "/x"})
        self.assertEqual(self.records()[0]["harness"], "copilot")

    def run_handle(self, answers, copilot=False):
        env = {"COPILOT_CLI": "1"} if copilot else {}
        out = io.StringIO()
        with mock.patch.dict(os.environ, env), mock.patch.object(jev, "ask_jev", return_value=answers), \
                mock.patch("sys.stdout", out):
            jev.handle({"prompt": "wrong again", "cwd": "/x"})
        return out.getvalue()

    def test_unhappy_tells_agent_now(self):
        out = json.loads(self.run_handle(UNHAPPY))
        hso = out["hookSpecificOutput"]
        self.assertEqual(hso["hookEventName"], "UserPromptSubmit")
        self.assertIn("learn", hso["additionalContext"])
        self.assertIn("medium", hso["additionalContext"])
        self.assertNotIn("additionalContext", out)

    def test_happy_prints_nothing(self):
        self.assertEqual(self.run_handle({"unhappy": {"noul": 0.5}}), "")

    def test_copilot_prints_nothing(self):
        # Copilot CLI drops the output of command userPromptSubmitted hooks.
        self.assertEqual(self.run_handle(UNHAPPY, copilot=True), "")
        self.assertEqual(len(self.records()), 1)

    def test_bad_stdin(self):
        env = dict(os.environ, TYPESAFE_API_KEY="")
        p = subprocess.run([sys.executable, os.path.join(helpers.HOOKS, "jev.py")],
                           input="x", capture_output=True, text=True, env=env, timeout=20)
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))


if __name__ == "__main__":
    unittest.main()

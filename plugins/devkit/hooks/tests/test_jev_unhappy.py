"""Tests for jev_unhappy.py: strength field, redaction, record format, silent failure.

v1 had no unit tests for this hook, only a smoke test (andmev/dev-kit v1
plugins/kit/hooks/tests/test_codex.py, test_other_codex_hooks_exit_zero); it is ported
below as test_script_exits_zero. The HTTP call is mocked. No network.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from _util import HOOKS
import jev_unhappy

KEY = "k" * 32


def fake_response(answers):
    resp = mock.MagicMock()
    resp.__enter__.return_value = resp
    resp.read.return_value = json.dumps({"model": "jev-1", "answers": answers}).encode()
    return resp


def score_answer(score, probs):
    return {"type": "score", "score": score, "confidence": 0.5,
            "legend": {"0": "mild", "1": "medium", "2": "strong"},
            "probabilities": {str(i): p for i, p in enumerate(probs)}}


class UnhappyTest(unittest.TestCase):
    def setUp(self):
        self.logdir = tempfile.mkdtemp(prefix="devkit-feedback-")
        self.patches = [
            mock.patch.object(jev_unhappy, "LOG_DIR", self.logdir),
            mock.patch.dict(os.environ, {"TYPESAFE_API_KEY": KEY}),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        shutil.rmtree(self.logdir, ignore_errors=True)

    def run_handle(self, prompt, answers):
        with mock.patch.object(jev_unhappy.urllib.request, "urlopen",
                               return_value=fake_response(answers)) as op:
            jev_unhappy.handle({"prompt": prompt, "cwd": "/repo"})
        return op

    def records(self):
        path = os.path.join(self.logdir, "unhappy.jsonl")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return [json.loads(line) for line in f]

    # --- reminder for the learn skill (D25) ---------------------------------

    def test_unhandled_count_uses_learn_ids(self):
        recs = [{"ts": "2026-12-01T10:00:00", "prompt": "a"}, {"ts": "2026-12-02T10:00:00", "prompt": "b"}]
        with open(os.path.join(self.logdir, "unhappy.jsonl"), "w") as f:
            for r in recs:
                f.write(json.dumps(r) + "\n")
        self.assertEqual(jev_unhappy.unhandled_count(), 2)
        with open(os.path.join(self.logdir, "handled.jsonl"), "w") as f:
            f.write(json.dumps({"id": jev_unhappy.record_id(recs[0])}) + "\n")
        self.assertEqual(jev_unhappy.unhandled_count(), 1)

    def test_no_log_no_reminder(self):
        self.assertEqual(jev_unhappy.unhandled_count(), 0)

    # --- project switch (D19) -----------------------------------------------

    def test_agents_md_deny_sends_nothing(self):
        repo = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        with open(os.path.join(repo, "AGENTS.md"), "w") as f:
            f.write("# X\n\n## Permissions\n\n- May task text go to Jev (TypeSafe)? deny\n")
        with mock.patch.object(jev_unhappy.urllib.request, "urlopen") as op:
            jev_unhappy.handle({"prompt": "you broke it again!", "cwd": repo})
        op.assert_not_called()
        self.assertEqual(self.records(), [])

    def test_agents_md_ask_sends_nothing(self):
        repo = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        with open(os.path.join(repo, "AGENTS.md"), "w") as f:
            f.write("# X\n\n## Permissions\n\n- May task text go to Jev (TypeSafe)? ask\n")
        with mock.patch.object(jev_unhappy.urllib.request, "urlopen") as op:
            jev_unhappy.handle({"prompt": "you broke it again!", "cwd": repo})
        op.assert_not_called()

    def test_claude_local_md_deny_sends_nothing(self):
        repo = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        with open(os.path.join(repo, "CLAUDE.local.md"), "w") as f:
            f.write("## Permissions\n\n- task text to Jev (TypeSafe): deny\n")
        with mock.patch.object(jev_unhappy.urllib.request, "urlopen") as op:
            jev_unhappy.handle({"prompt": "you broke it again!", "cwd": repo})
        op.assert_not_called()

    # --- request shape -----------------------------------------------------

    def test_one_request_with_both_questions(self):
        op = self.run_handle("you deleted my data!", {
            "unhappy": {"type": "noul", "noul": 0.95},
            "strength": score_answer(1.9, [0.0, 0.1, 0.9])})
        self.assertEqual(op.call_count, 1)
        req = op.call_args[0][0]
        self.assertEqual(req.full_url, "https://api.typesafe.ai/v1/systemone")
        self.assertEqual(req.get_header("Authorization"), "Bearer " + KEY)
        body = json.loads(req.data)
        self.assertEqual(body["model"], "jev-latest")
        self.assertEqual(body["state"], "you deleted my data!")
        self.assertEqual(body["questions"]["unhappy"]["type"], "noul")
        strength = body["questions"]["strength"]
        self.assertEqual(strength["type"], "score")
        self.assertEqual(len(strength["criteria"]), 3)
        for word, crit in zip(("Mild", "Medium", "Strong"), strength["criteria"]):
            self.assertTrue(crit.startswith(word), crit)
        self.assertIn("git push --force", strength["criteria"][1])
        self.assertIn("rm -rf", strength["criteria"][2])

    # --- record format -----------------------------------------------------

    def test_record_has_old_fields_and_strength(self):
        self.run_handle("why did you run rm -rf on my home?", {
            "unhappy": {"type": "noul", "noul": 0.97},
            "strength": score_answer(1.86, [0.02, 0.1, 0.88])})
        (rec,) = self.records()
        self.assertEqual(set(rec), {"ts", "cwd", "p", "prompt", "strength", "strength_score"})
        self.assertEqual(rec["cwd"], "/repo")
        self.assertEqual(rec["p"], 0.97)
        self.assertEqual(rec["prompt"], "why did you run rm -rf on my home?")
        self.assertEqual(rec["strength"], "strong")
        self.assertEqual(rec["strength_score"], 1.86)
        time.strptime(rec["ts"], "%Y-%m-%dT%H:%M:%S")

    def test_appends_after_v1_records(self):
        path = os.path.join(self.logdir, "unhappy.jsonl")
        old = {"ts": "2026-11-01T10:00:00", "cwd": "/x", "p": 0.9, "prompt": "no"}
        with open(path, "w") as f:
            f.write(json.dumps(old) + "\n")
        self.run_handle("too long again", {
            "unhappy": {"type": "noul", "noul": 0.85},
            "strength": score_answer(0.2, [0.8, 0.2, 0.0])})
        recs = self.records()
        self.assertEqual(recs[0], old)
        self.assertEqual(recs[1]["strength"], "mild")

    def test_below_threshold_writes_nothing(self):
        self.run_handle("thanks, looks good", {
            "unhappy": {"type": "noul", "noul": 0.79},
            "strength": score_answer(0.1, [0.9, 0.1, 0.0])})
        self.assertEqual(self.records(), [])

    def test_missing_strength_answer_keeps_record(self):
        self.run_handle("wrong file again", {"unhappy": {"type": "noul", "noul": 0.9}})
        (rec,) = self.records()
        self.assertIsNone(rec["strength"])
        self.assertIsNone(rec["strength_score"])

    # --- strength parsing --------------------------------------------------

    def test_parse_strength_uses_most_likely_level(self):
        # score 1.48 rounds to 1, but level 1 has 0.52: medium.
        self.assertEqual(jev_unhappy.parse_strength(score_answer(1.48, [0.0, 0.52, 0.48])), ("medium", 1.48))
        # bimodal: score 1.0, but level 2 is the most likely.
        self.assertEqual(jev_unhappy.parse_strength(score_answer(1.0, [0.45, 0.05, 0.5]))[0], "strong")

    def test_parse_strength_falls_back_to_score(self):
        self.assertEqual(jev_unhappy.parse_strength({"score": 0.4}), ("mild", 0.4))
        self.assertEqual(jev_unhappy.parse_strength({"score": 1.6, "probabilities": "bad"}), ("strong", 1.6))
        self.assertEqual(jev_unhappy.parse_strength({"score": 7}), ("strong", 7.0))
        self.assertEqual(jev_unhappy.parse_strength({"score": -1}), ("mild", -1.0))

    def test_parse_strength_bad_answer(self):
        for bad in (None, {}, {"score": "x"}, "strong", []):
            with self.subTest(bad=bad):
                self.assertEqual(jev_unhappy.parse_strength(bad), (None, None))

    # --- redaction and key -------------------------------------------------

    def test_redaction_before_send(self):
        secrets = [
            "sk-" + "A" * 30,
            "ghp_" + "b" * 30,
            "AKIA" + "C" * 16,
            "eyJ" + "a" * 12 + "." + "b" * 12 + "." + "c" * 12,
            "dev@example.com",
            "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----",
        ]
        prompt = "you leaked " + " and ".join(secrets) + " password=hunter2 " + "y" * 5000
        self.run_handle(prompt, {"unhappy": {"type": "noul", "noul": 0.9},
                                 "strength": score_answer(2.0, [0, 0, 1])})
        (rec,) = self.records()
        for text in (rec["prompt"],):
            for s in secrets + ["hunter2"]:
                self.assertNotIn(s, text)
            self.assertIn("[REDACTED]", text)
            self.assertLessEqual(len(text), jev_unhappy.MAX_CHARS)

    def test_quoted_json_keys_are_redacted(self):
        op = self.run_handle('no! you put {"password":"hunter2", "apiKey": "s3cr3t"} in the log',
                             {"unhappy": {"type": "noul", "noul": 0.1}})
        state = json.loads(op.call_args[0][0].data)["state"]
        self.assertNotIn("hunter2", state)
        self.assertNotIn("s3cr3t", state)

    def test_sent_state_is_redacted(self):
        secret = "sk-" + "Z" * 30
        op = self.run_handle("stop, key %s" % secret, {"unhappy": {"type": "noul", "noul": 0.1}})
        self.assertNotIn(secret, json.loads(op.call_args[0][0].data)["state"])

    def test_bad_key_is_not_sent(self):
        for key in ("short", "has a space in it but long enough"):
            with self.subTest(key=key), mock.patch.dict(os.environ, {"TYPESAFE_API_KEY": key}):
                op = self.run_handle("bad work", {"unhappy": {"type": "noul", "noul": 0.9}})
                op.assert_not_called()

    def test_keychain_fallback(self):
        done = mock.MagicMock(stdout="  " + KEY + "\n")
        with mock.patch.dict(os.environ, {"TYPESAFE_API_KEY": ""}), \
                mock.patch.object(jev_unhappy.subprocess, "run", return_value=done) as run:
            self.assertEqual(jev_unhappy.api_key(), KEY)
        self.assertIn("typesafe-api-key", run.call_args[0][0])

    def test_network_error_raises_in_handle(self):
        # main() catches it in the child; here we only check nothing is written.
        with mock.patch.object(jev_unhappy.urllib.request, "urlopen", side_effect=OSError("no net")):
            with self.assertRaises(OSError):
                jev_unhappy.handle({"prompt": "bad work", "cwd": "/"})
        self.assertEqual(self.records(), [])


class ScriptTest(unittest.TestCase):
    """Run the script as Claude Code does. The key is invalid, so the child never sends."""

    def run_script(self, stdin):
        home = tempfile.mkdtemp(prefix="devkit-home-")
        try:
            env = dict(os.environ, HOME=home, TYPESAFE_API_KEY="short key")
            start = time.time()
            p = subprocess.run([sys.executable, os.path.join(HOOKS, "jev_unhappy.py")],
                               input=stdin, capture_output=True, text=True, timeout=5, env=env)
            return p, time.time() - start
        finally:
            shutil.rmtree(home, ignore_errors=True)

    def test_script_exits_zero(self):
        for stdin in (json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": "hello there", "cwd": "/tmp"}),
                      json.dumps({"prompt": "/clear"}), "{bad", "[]", ""):
            with self.subTest(stdin=stdin):
                p, took = self.run_script(stdin)
                self.assertEqual((p.returncode, p.stdout), (0, ""))
                self.assertLess(took, 3)

    def test_child_does_not_hold_hook_output(self):
        # The child prints and works for 4 s. The hook must return at once, and the
        # child's output must not reach the hook's stdout.
        code = ("import sys, time; sys.path.insert(0, %r); import jev_unhappy; "
                "jev_unhappy.remind = lambda: None; "
                "jev_unhappy.handle = lambda e: (print('child-out', flush=True), time.sleep(4)); "
                "jev_unhappy.main()" % HOOKS)
        start = time.time()
        p = subprocess.run([sys.executable, "-c", code], input=json.dumps({"prompt": "hello there"}),
                           capture_output=True, text=True, timeout=10)
        self.assertLess(time.time() - start, 3)
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))


if __name__ == "__main__":
    unittest.main()

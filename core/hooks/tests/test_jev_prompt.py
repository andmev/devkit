"""Tests for jev_prompt.py (was jev_prompt.py): route line, strength field, redaction,
record format, silent failure.

v1 had no unit tests for this hook, only a smoke test (andmev/dev-kit v1
plugins/kit/hooks/tests/test_codex.py, test_other_codex_hooks_exit_zero); it is ported
below as test_script_exits_zero. The HTTP call is mocked. No network.
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from _util import HOOKS, activate, make_repo, use_store
import jev_prompt

KEY = "k" * 32


def fake_response(answers):
    resp = mock.MagicMock()
    resp.__enter__.return_value = resp
    resp.read.return_value = json.dumps({"model": "jev-1", "answers": answers}).encode()
    return resp


def route_answer(choice, p=0.9):
    rest = (1.0 - p) / 4
    probs = {c: (p if c == choice else rest) for c in jev_prompt.ROUTES}
    return {"type": "choice", "choice": choice, "confidence": p, "probabilities": probs}


def score_answer(score, probs):
    return {"type": "score", "score": score, "confidence": 0.5,
            "legend": {"0": "mild", "1": "medium", "2": "strong"},
            "probabilities": {str(i): p for i, p in enumerate(probs)}}


class UnhappyTest(unittest.TestCase):
    def setUp(self):
        self.logdir = tempfile.mkdtemp(prefix="devkit-feedback-")
        self.patches = [
            mock.patch.object(jev_prompt, "LOG_DIR", self.logdir),
            mock.patch.dict(os.environ, {"TYPESAFE_API_KEY": KEY}),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        shutil.rmtree(self.logdir, ignore_errors=True)

    def run_handle(self, prompt, answers, cwd="/repo"):
        out = io.StringIO()
        with mock.patch.object(jev_prompt.urllib.request, "urlopen",
                               return_value=fake_response(answers)) as op:
            jev_prompt.handle({"prompt": prompt, "cwd": cwd}, out=out)
        self.out = out.getvalue()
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
        self.assertEqual(jev_prompt.unhandled_count(), 2)
        with open(os.path.join(self.logdir, "handled.jsonl"), "w") as f:
            f.write(json.dumps({"id": jev_prompt.record_id(recs[0])}) + "\n")
        self.assertEqual(jev_prompt.unhandled_count(), 1)

    def test_no_log_no_reminder(self):
        self.assertEqual(jev_prompt.unhandled_count(), 0)

    # --- project switch (D19) -----------------------------------------------

    def store_project(self, permissions):
        use_store(self)
        repo = make_repo()
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        activate(repo, permissions=permissions)
        return repo

    def test_permissions_deny_sends_nothing(self):
        repo = self.store_project("- task text to Jev (TypeSafe) for model routing and unhappy detection: deny\n")
        op = self.run_handle("you broke it again!", {"unhappy": {"type": "noul", "noul": 0.99}}, cwd=repo)
        op.assert_not_called()
        self.assertEqual(self.out, "devkit route: unknown\n")
        self.assertEqual(self.records(), [])

    def test_permissions_ask_sends_nothing(self):
        repo = self.store_project("- task text to Jev (TypeSafe) for model routing and unhappy detection: ask\n")
        op = self.run_handle("you broke it again!", {"unhappy": {"type": "noul", "noul": 0.99}}, cwd=repo)
        op.assert_not_called()
        self.assertEqual(self.out, "devkit route: unknown\n")

    def test_repository_agents_md_deny_wins(self):
        # The repository's own rules come first: its deny beats an allowing store.
        repo = self.store_project("- task text to Jev (TypeSafe): allow\n")
        with open(os.path.join(repo, "AGENTS.md"), "w") as f:
            f.write("# X\n\n## Permissions\n\n- May task text go to Jev (TypeSafe)? deny\n")
        op = self.run_handle("you broke it again!", {"unhappy": {"type": "noul", "noul": 0.99}}, cwd=repo)
        self.assertEqual(op.call_count, 0)

    # --- request shape -----------------------------------------------------

    def test_one_request_with_all_three_questions(self):
        op = self.run_handle("you deleted my data!", {
            "unhappy": {"type": "noul", "noul": 0.95},
            "strength": score_answer(1.9, [0.0, 0.1, 0.9]),
            "route": route_answer("risky", 0.7)})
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
        self.assertEqual(set(body["questions"]), {"unhappy", "strength", "route"})
        route = body["questions"]["route"]
        self.assertEqual(route["type"], "choice")
        self.assertEqual(list(route["criteria"]), list(jev_prompt.ROUTES))
        for desc in route["criteria"].values():
            self.assertIsInstance(desc, str)
        self.assertEqual(self.out, "devkit route: risky (p=0.70)\n")
        self.assertEqual(len(self.records()), 1)    # the unhappy log is still written

    # --- route line (D28) ---------------------------------------------------

    def test_route_line_for_each_class(self):
        for cls in jev_prompt.ROUTES:
            with self.subTest(cls=cls):
                self.run_handle("please do the work", {
                    "unhappy": {"type": "noul", "noul": 0.1}, "route": route_answer(cls, 0.834)})
                self.assertEqual(self.out, "devkit route: %s (p=0.83)\n" % cls)

    def test_route_uses_confidence_without_probabilities(self):
        self.run_handle("fix the typo", {"unhappy": {"type": "noul", "noul": 0.1},
                                         "route": {"type": "choice", "choice": "simple", "confidence": 0.5}})
        self.assertEqual(self.out, "devkit route: simple (p=0.50)\n")

    def test_bad_route_answer_gives_unknown_and_keeps_log(self):
        for bad in (None, {}, {"choice": "huge", "confidence": 0.9}, "simple", {"choice": "simple"}):
            with self.subTest(bad=bad):
                answers = {"unhappy": {"type": "noul", "noul": 0.9}}
                if bad is not None:
                    answers["route"] = bad
                self.run_handle("wrong file again", answers)
                self.assertEqual(self.out, "devkit route: unknown\n")
        self.assertEqual(len(self.records()), 5)

    def test_no_key_gives_unknown(self):
        with mock.patch.dict(os.environ, {"TYPESAFE_API_KEY": ""}), \
                mock.patch.object(jev_prompt, "api_key", return_value=""):
            op = self.run_handle("add a button", {"route": route_answer("simple")})
        op.assert_not_called()
        self.assertEqual(self.out, "devkit route: unknown\n")

    def test_timeout_gives_unknown(self):
        def slow(*a, **k):
            time.sleep(2)
            return fake_response({"route": route_answer("simple"), "unhappy": {"noul": 0.99}})
        out = io.StringIO()
        start = time.time()
        with mock.patch.object(jev_prompt, "JEV_TIMEOUT", 0.2), \
                mock.patch.object(jev_prompt.urllib.request, "urlopen", side_effect=slow):
            jev_prompt.handle({"prompt": "add a button", "cwd": "/repo"}, out=out)
        self.assertLess(time.time() - start, 1.5)
        self.assertEqual(out.getvalue(), "devkit route: unknown\n")
        self.assertEqual(self.records(), [])

    def test_http_timeout_is_short(self):
        op = self.run_handle("add a button", {"route": route_answer("simple")})
        self.assertEqual(op.call_args[1]["timeout"], 3.0)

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
        self.assertEqual(jev_prompt.parse_strength(score_answer(1.48, [0.0, 0.52, 0.48])), ("medium", 1.48))
        # bimodal: score 1.0, but level 2 is the most likely.
        self.assertEqual(jev_prompt.parse_strength(score_answer(1.0, [0.45, 0.05, 0.5]))[0], "strong")

    def test_parse_strength_falls_back_to_score(self):
        self.assertEqual(jev_prompt.parse_strength({"score": 0.4}), ("mild", 0.4))
        self.assertEqual(jev_prompt.parse_strength({"score": 1.6, "probabilities": "bad"}), ("strong", 1.6))
        self.assertEqual(jev_prompt.parse_strength({"score": 7}), ("strong", 7.0))
        self.assertEqual(jev_prompt.parse_strength({"score": -1}), ("mild", -1.0))

    def test_parse_strength_bad_answer(self):
        for bad in (None, {}, {"score": "x"}, "strong", []):
            with self.subTest(bad=bad):
                self.assertEqual(jev_prompt.parse_strength(bad), (None, None))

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
            self.assertLessEqual(len(text), jev_prompt.MAX_CHARS)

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
                mock.patch.object(jev_prompt.subprocess, "run", return_value=done) as run:
            self.assertEqual(jev_prompt.api_key(), KEY)
        self.assertIn("typesafe-api-key", run.call_args[0][0])

    def test_key_file(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        path = os.path.join(folder, "key")
        with open(path, "w") as handle:
            handle.write(KEY + "\n")
        with mock.patch.dict(os.environ, {"TYPESAFE_API_KEY": "", "TYPESAFE_API_KEY_FILE": path}), \
                mock.patch.object(jev_prompt.subprocess, "run") as run:
            self.assertEqual(jev_prompt.api_key(), KEY)
            os.remove(path)
            self.assertEqual(jev_prompt.api_key(), "")   # a missing file: no keychain read
        run.assert_not_called()

    def test_network_error_gives_unknown(self):
        out = io.StringIO()
        with mock.patch.object(jev_prompt.urllib.request, "urlopen", side_effect=OSError("no net")):
            jev_prompt.handle({"prompt": "bad work", "cwd": "/"}, out=out)
        self.assertEqual(out.getvalue(), "devkit route: unknown\n")
        self.assertEqual(self.records(), [])


class ScriptTest(unittest.TestCase):
    """Run the script as Claude Code does. The key is invalid, so the script never sends."""

    def setUp(self):
        use_store(self)
        self.proj = make_repo()
        self.addCleanup(shutil.rmtree, self.proj, ignore_errors=True)
        activate(self.proj)

    def run_script(self, stdin):
        home = tempfile.mkdtemp(prefix="devkit-home-")
        try:
            env = dict(os.environ, HOME=home, TYPESAFE_API_KEY="short key")
            start = time.time()
            p = subprocess.run([sys.executable, os.path.join(HOOKS, "jev_prompt.py")],
                               input=stdin, capture_output=True, text=True, timeout=5, env=env)
            return p, time.time() - start
        finally:
            shutil.rmtree(home, ignore_errors=True)

    def test_script_prints_unknown_without_key(self):
        for prompt in ("hello there", "ok"):
            with self.subTest(prompt=prompt):
                p, took = self.run_script(json.dumps({"hook_event_name": "UserPromptSubmit",
                                                      "prompt": prompt, "cwd": self.proj}))
                self.assertEqual((p.returncode, p.stdout), (0, "devkit route: unknown\n"))
                self.assertLess(took, 3)

    def test_script_does_nothing_without_devkit_section(self):
        bare = make_repo()          # a git repository without a store project.md
        self.addCleanup(shutil.rmtree, bare, ignore_errors=True)
        with open(os.path.join(bare, "AGENTS.md"), "w") as f:
            f.write("# p\n\n## Permissions\n\n- May task text go to Jev (TypeSafe)? allow\n")
        home = tempfile.mkdtemp(prefix="devkit-home-")
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        os.makedirs(os.path.join(home, ".claude", "feedback"))
        with open(os.path.join(home, ".claude", "feedback", "unhappy.jsonl"), "w") as f:
            f.write(json.dumps({"ts": "2026-12-01T10:00:00", "prompt": "a"}) + "\n")
        env = dict(os.environ, HOME=home, TYPESAFE_API_KEY=KEY)
        # A local fake server would be overkill: an unreachable proxy would hide a call, so
        # check by log: no HTTP means no write to the log dir, and no output.
        before = sorted(os.listdir(os.path.join(home, ".claude", "feedback")))
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "jev_prompt.py")],
                           input=json.dumps({"prompt": "you broke it again!", "cwd": bare}),
                           capture_output=True, text=True, timeout=5, env=env)
        self.assertEqual((p.returncode, p.stdout), (0, ""))
        self.assertEqual(sorted(os.listdir(os.path.join(home, ".claude", "feedback"))), before)

    def test_main_makes_no_http_call_and_no_log_without_devkit_section(self):
        bare = make_repo()          # a git repository without a store project.md
        self.addCleanup(shutil.rmtree, bare, ignore_errors=True)
        logdir = tempfile.mkdtemp(prefix="devkit-feedback-")
        self.addCleanup(shutil.rmtree, logdir, ignore_errors=True)
        event = json.dumps({"prompt": "you broke it again!", "cwd": bare})
        out = io.StringIO()
        with mock.patch.object(jev_prompt, "LOG_DIR", logdir), \
                mock.patch.dict(os.environ, {"TYPESAFE_API_KEY": KEY}), \
                mock.patch.object(jev_prompt.urllib.request, "urlopen") as op, \
                mock.patch.object(jev_prompt.sys, "stdin", io.StringIO(event)), \
                mock.patch("sys.stdout", out):
            jev_prompt.main()
        op.assert_not_called()
        self.assertEqual(out.getvalue(), "")
        self.assertEqual(os.listdir(logdir), [])

    def test_script_exits_zero_silently(self):
        for stdin in (json.dumps({"prompt": "/clear"}), json.dumps({"prompt": "/devkit:plan x"}),
                      "{bad", "[]", ""):
            with self.subTest(stdin=stdin):
                p, took = self.run_script(stdin)
                self.assertEqual((p.returncode, p.stdout), (0, ""))
                self.assertLess(took, 3)

    def test_script_prints_reminder_before_route(self):
        home = tempfile.mkdtemp(prefix="devkit-home-")
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        os.makedirs(os.path.join(home, ".claude", "feedback"))
        with open(os.path.join(home, ".claude", "feedback", "unhappy.jsonl"), "w") as f:
            f.write(json.dumps({"ts": "2026-12-01T10:00:00", "prompt": "a"}) + "\n")
        env = dict(os.environ, HOME=home, TYPESAFE_API_KEY="short key")
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "jev_prompt.py")],
                           input=json.dumps({"prompt": "hello there", "cwd": self.proj}),
                           capture_output=True, text=True, timeout=5, env=env)
        lines = p.stdout.splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("devkit: 1 unhandled unhappy-user event(s)"))
        self.assertEqual(lines[1], "devkit route: unknown")

    def test_kiro_uses_kiro_feedback_folder(self):
        home = tempfile.mkdtemp(prefix="devkit-home-")
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        kiro = os.path.join(home, "kiro-home")
        record = json.dumps({"ts": "2026-12-01T10:00:00", "prompt": "a"}) + "\n"
        os.makedirs(os.path.join(home, ".claude", "feedback"))
        with open(os.path.join(home, ".claude", "feedback", "unhappy.jsonl"), "w") as f:
            f.write(record)                      # a Claude record: Kiro does not count it
        env = dict(os.environ, HOME=home, KIRO_HOME=kiro, TYPESAFE_API_KEY="short key")
        cmd = [sys.executable, os.path.join(HOOKS, "jev_prompt.py"), "--harness", "kiro"]
        event = json.dumps({"prompt": "hello there", "cwd": self.proj})
        p = subprocess.run(cmd, input=event, capture_output=True, text=True, timeout=5, env=env)
        self.assertEqual(p.stdout, "devkit route: unknown\n")
        os.makedirs(os.path.join(kiro, "feedback"))
        with open(os.path.join(kiro, "feedback", "unhappy.jsonl"), "w") as f:
            f.write(record)
        p = subprocess.run(cmd, input=event, capture_output=True, text=True, timeout=5, env=env)
        lines = p.stdout.splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("in %s/unhappy.jsonl" % os.path.join(kiro, "feedback"), lines[0])
        self.assertNotIn(".claude", lines[0])
        env.pop("KIRO_HOME")                     # the default profile keeps the short form
        os.makedirs(os.path.join(home, ".kiro", "feedback"))
        with open(os.path.join(home, ".kiro", "feedback", "unhappy.jsonl"), "w") as f:
            f.write(record)
        p = subprocess.run(cmd, input=event, capture_output=True, text=True, timeout=5, env=env)
        self.assertIn("in ~/.kiro/feedback/unhappy.jsonl", p.stdout.splitlines()[0])

    def test_opencode_skill_mention_is_a_manual_override(self):
        # External review (PR3): "@devkit-exec plan.md" in OpenCode is the manual override that
        # "/devkit:exec" is in Claude: no reminder and no route line. A plain prompt gets both.
        home = tempfile.mkdtemp(prefix="devkit-home-")
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        cfg = os.path.join(home, "oc")
        os.makedirs(os.path.join(cfg, "devkit", "feedback"))
        with open(os.path.join(cfg, "devkit", "feedback", "unhappy.jsonl"), "w") as f:
            f.write(json.dumps({"ts": "2026-12-01T10:00:00", "prompt": "a"}) + "\n")
        env = dict(os.environ, HOME=home, OPENCODE_CONFIG_DIR=cfg, TYPESAFE_API_KEY="short key")
        env.pop("XDG_CONFIG_HOME", None)
        cmd = [sys.executable, os.path.join(HOOKS, "jev_prompt.py"), "--harness", "opencode"]
        for prompt, lines in (("@devkit-exec /tmp/plan.md", 0), ("hello there", 2)):
            with self.subTest(prompt=prompt):
                event = json.dumps({"prompt": prompt, "cwd": self.proj})
                p = subprocess.run(cmd, input=event, capture_output=True, text=True, timeout=5,
                                   env=env)
                self.assertEqual(len(p.stdout.splitlines()), lines, p.stdout)

    def test_opencode_empty_config_dir_warns_and_skips(self):
        # OPENCODE_CONFIG_DIR="" is a set value for OpenCode; devkit cannot follow it. The hook
        # prints one warning on stderr, no reminder and no route line, and exits 0 (fail open).
        home = tempfile.mkdtemp(prefix="devkit-home-")
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        xdg = os.path.join(home, "xdg")
        os.makedirs(os.path.join(xdg, "opencode", "devkit", "feedback"))
        with open(os.path.join(xdg, "opencode", "devkit", "feedback", "unhappy.jsonl"), "w") as f:
            f.write(json.dumps({"ts": "2026-12-01T10:00:00", "prompt": "a"}) + "\n")
        env = dict(os.environ, HOME=home, XDG_CONFIG_HOME=xdg, OPENCODE_CONFIG_DIR="",
                   TYPESAFE_API_KEY="short key")
        cmd = [sys.executable, os.path.join(HOOKS, "jev_prompt.py"), "--harness", "opencode"]
        event = json.dumps({"prompt": "hello there", "cwd": self.proj})
        p = subprocess.run(cmd, input=event, capture_output=True, text=True, timeout=5, env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout, "")
        self.assertEqual(p.stderr.count("OPENCODE_CONFIG_DIR is set but empty"), 1, p.stderr)

    def test_log_dir_per_harness(self):
        with mock.patch.dict(os.environ, {"KIRO_HOME": "/k"}):
            self.assertEqual(jev_prompt.log_dir("kiro"), "/k/feedback")
        with mock.patch.dict(os.environ, {"HOME": "/h"}):
            os.environ.pop("KIRO_HOME", None)
            self.assertEqual(jev_prompt.log_dir("kiro"), "/h/.kiro/feedback")
            self.assertEqual(jev_prompt.log_dir("claude"), "/h/.claude/feedback")

    def test_log_dir_opencode(self):
        """OpenCode: the devkit folder below the OpenCode config folder (XDG_CONFIG_HOME)."""
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "/x"}):
            os.environ.pop("OPENCODE_CONFIG_DIR", None)
            self.assertEqual(jev_prompt.log_dir("opencode"), "/x/opencode/devkit/feedback")
        with mock.patch.dict(os.environ, {"HOME": "/h", "XDG_CONFIG_HOME": ""}):
            os.environ.pop("OPENCODE_CONFIG_DIR", None)
            self.assertEqual(jev_prompt.log_dir("opencode"),
                             "/h/.config/opencode/devkit/feedback")
        # Set but empty: OpenCode uses it (an empty path is the current folder); devkit stops.
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "/x", "OPENCODE_CONFIG_DIR": ""}):
            with self.assertRaises(ValueError):
                jev_prompt.log_dir("opencode")
        # OPENCODE_CONFIG_DIR wins, as in OpenCode (S/util/src/global.ts) and rules.py
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "/x", "OPENCODE_CONFIG_DIR": "/c"}):
            self.assertEqual(jev_prompt.log_dir("opencode"), "/c/devkit/feedback")
        self.assertEqual(jev_prompt.LOG_SHOWN["opencode"], "~/.config/opencode/devkit/feedback")


if __name__ == "__main__":
    unittest.main()

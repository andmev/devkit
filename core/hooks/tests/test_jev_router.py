"""Tests for jev_router.py with the Jev switch in the devkit store (permissions.md).

Ported from andmev/dev-kit v1 plugins/kit/hooks/tests/test_jev_router.py; changes: the
switch is <project_dir>/permissions.md (deny or ask = off, default on) instead of
.claude/conveyor.md; the jev_denied() unit tests are in test_project_store.py;
"kit:implementer" is no longer in the allowlist; added switch tests. No network.
"""
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from _util import activate, make_repo, use_store, write
import devkitlib
import harness_io
import jev_router

KEY = "k" * 32
DENY = ("- push to main: ask\n"
        "- task text to Jev (TypeSafe) for model routing and unhappy detection: deny\n")
ALLOW = "- task text to Jev (TypeSafe) for model routing and unhappy detection: allow\n"


class RouterTest(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="devkit-state-")
        use_store(self)
        self.on = make_repo()
        self.on_dir = activate(self.on, permissions=ALLOW)
        self.off = make_repo()
        activate(self.off, permissions=DENY)
        self.env = mock.patch.dict(os.environ, {"DEVKIT_STATE_DIR": self.state, "TYPESAFE_API_KEY": KEY})
        self.env.start()
        # No test may reach the network.
        self.net = mock.patch.object(jev_router.urllib.request, "urlopen", side_effect=OSError("no net"))
        self.net.start()
        self.calls = []

    def tearDown(self):
        self.net.stop()
        self.env.stop()
        for d in (self.state, self.on, self.off):
            shutil.rmtree(d, ignore_errors=True)

    def ask(self, choice="opus", conf=0.9):
        def fake(state, key):
            self.calls.append(state)
            return choice, conf
        return fake

    def event(self, cwd, **tool_input):
        base = {"prompt": "Design the payment flow.", "description": "payments"}
        base.update(tool_input)
        return {"tool_name": "Agent", "cwd": cwd, "tool_input": base}

    def test_no_project_md_gives_no_output(self):
        for text in (None, "# proj\n\n## devkit\n\n## Permissions\n\n- Jev (TypeSafe)? allow\n"):
            d = make_repo()
            self.addCleanup(shutil.rmtree, d, ignore_errors=True)
            if text:
                write(os.path.join(d, "AGENTS.md"), text)   # repository files do not count
            with self.subTest(text=text):
                self.assertEqual(jev_router.decide(self.event(d), self.ask()), {})
        self.assertEqual(self.calls, [])
        self.assertFalse(os.path.exists(os.path.join(self.state, "router.log")))

    def test_permissions_deny_gives_no_output(self):
        self.assertEqual(jev_router.decide(self.event(self.off), self.ask()), {})
        self.assertEqual(self.calls, [])

    def test_deny_from_subfolder(self):
        sub = os.path.join(self.off, "src", "pkg")
        os.makedirs(sub)
        self.assertEqual(jev_router.decide(self.event(sub), self.ask()), {})
        self.assertEqual(self.calls, [])

    def test_no_permissions_file_is_on(self):
        d = make_repo()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        activate(d)
        self.assertTrue(jev_router.decide(self.event(d), self.ask()))

    def test_routes_allowlisted_type(self):
        ev = self.event(self.on, subagent_type="Explore", extra="kept")
        out = jev_router.decide(ev, self.ask("opus", 0.9))
        hso = out["hookSpecificOutput"]
        self.assertEqual(hso["permissionDecision"], "allow")
        expected = dict(ev["tool_input"], model="opus")
        self.assertEqual(hso["updatedInput"], expected)
        self.assertIn("opus", hso["additionalContext"])
        with open(os.path.join(self.state, "router.log")) as f:
            entry = json.loads(f.read().strip().splitlines()[-1])
        self.assertEqual((entry["type"], entry["choice"], entry["confidence"]), ("Explore", "opus", 0.9))
        self.assertNotIn("prompt", entry)
        self.assertNotIn("payment", json.dumps(entry))

    def test_missing_type_is_general_purpose(self):
        out = jev_router.decide(self.event(self.on), self.ask("haiku", 0.7))
        self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["model"], "haiku")
        self.assertNotIn("subagent_type", out["hookSpecificOutput"]["updatedInput"])

    def test_opencode_exec_worker_is_routed(self):
        # OpenCode subagent {agent: "devkit-worker"} -> harness_io gives subagent_type
        # devkit-worker; the router must set the model (external review, PR3).
        import io
        raw = {"hook_event_name": "PreToolUse", "tool_name": "subagent", "cwd": self.on,
               "tool_input": {"agent": "devkit-worker", "description": "d", "prompt": "p"}}
        ev = harness_io.read_event("opencode", io.StringIO(json.dumps(raw)))
        self.assertEqual(ev["tool_input"]["subagent_type"], "devkit-worker")
        out = jev_router.decide(ev, self.ask("haiku", 0.8))
        self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["model"], "haiku")

    def test_task_alias(self):
        ev = self.event(self.on, subagent_type="Explore")
        ev["tool_name"] = "Task"
        self.assertTrue(jev_router.decide(ev, self.ask()))

    def test_other_tool_ignored(self):
        ev = self.event(self.on)
        ev["tool_name"] = "Bash"
        self.assertEqual(jev_router.decide(ev, self.ask()), {})

    def test_not_in_allowlist(self):
        for t in ("kit:implementer", "devkit:plan-review", "expert", "Plan"):
            with self.subTest(t=t):
                self.assertEqual(jev_router.decide(self.event(self.on, subagent_type=t), self.ask()), {})
        self.assertEqual(self.calls, [])

    def test_explicit_model_untouched(self):
        self.assertEqual(jev_router.decide(self.event(self.on, model="sonnet"), self.ask()), {})
        self.assertEqual(self.calls, [])

    def test_jev_failure_gives_no_output(self):
        def boom(state, key):
            raise OSError("network down")
        self.assertEqual(jev_router.decide(self.event(self.on), boom), {})

    def test_low_confidence_gives_no_output(self):
        self.assertEqual(jev_router.decide(self.event(self.on), self.ask("opus", 0.59)), {})

    def test_unknown_choice_gives_no_output(self):
        self.assertEqual(jev_router.decide(self.event(self.on), self.ask("gpt", 0.99)), {})

    def test_bad_key_is_not_sent(self):
        with mock.patch.dict(os.environ, {"TYPESAFE_API_KEY": "short key"}):
            with mock.patch.object(jev_router.subprocess, "run", side_effect=OSError):
                self.assertEqual(jev_router.decide(self.event(self.on), self.ask()), {})
        self.assertEqual(self.calls, [])

    def test_redaction_and_limit(self):
        secret = "sk-" + "A" * 30
        ev = self.event(self.on, prompt="use %s and mail a@b.com " % secret + "x " * 3000)
        jev_router.decide(ev, self.ask())
        sent = self.calls[0]
        self.assertNotIn(secret, sent)
        self.assertNotIn("a@b.com", sent)
        self.assertLessEqual(len(sent), 3000)

    def test_ask_gives_no_output(self):
        write(os.path.join(self.on_dir, "permissions.md"), ALLOW.replace("allow", "ask"))
        self.assertEqual(jev_router.decide(self.event(self.on), self.ask()), {})
        self.assertEqual(self.calls, [])

    def test_quoted_json_keys_are_redacted(self):
        prompts = ['{"password":"hunter2"}', "{'api_key': 'hunter2'}", '{"token" : "hunter 2"}',
                   'DB_PASSWORD="hunter2"', "client_secret=hunter2"]
        for p in prompts:
            with self.subTest(p=p):
                self.calls.clear()
                jev_router.decide(self.event(self.on, prompt="use " + p), self.ask())
                self.assertNotIn("hunter", self.calls[0])
                self.assertIn("[REDACTED]", self.calls[0])

    def test_escaped_quotes_are_redacted(self):
        # A backslash-escaped quote must not end the value early.
        for p in [r'{"password":"prefix\"secret-suffix"}', r"{'token': 'a\'secret-suffix'}"]:
            with self.subTest(p=p):
                out = devkitlib.redact_secrets("use " + p)
                self.assertNotIn("secret-suffix", out)
                self.assertIn("[REDACTED]", out)

    def test_real_call_without_network_fails_silently(self):
        self.assertEqual(jev_router.decide(self.event(self.on)), {})

    def test_ask_jev_request_shape(self):
        resp = mock.MagicMock()
        resp.__enter__.return_value = resp
        resp.read.return_value = json.dumps(
            {"answers": {"model": {"type": "choice", "choice": "sonnet", "confidence": 0.8}}}).encode()
        with mock.patch.object(jev_router.urllib.request, "urlopen", return_value=resp) as op:
            self.assertEqual(jev_router.ask_jev("state", KEY), ("sonnet", 0.8))
        req = op.call_args[0][0]
        self.assertEqual(req.full_url, jev_router.JEV_URL)
        body = json.loads(req.data)
        self.assertEqual(body["questions"]["model"]["type"], "choice")


if __name__ == "__main__":
    unittest.main()

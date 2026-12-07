"""Tests for jev_router.py and the AGENTS.md Jev switch in devkitlib.py.

Ported from andmev/dev-kit v1 plugins/kit/hooks/tests/test_jev_router.py; changes: the
switch is AGENTS.md "Permissions" (deny = off, default on) instead of .claude/conveyor.md;
"kit:implementer" is no longer in the allowlist; added switch tests. No network.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from _util import make_repo, write
import devkitlib
import jev_router

KEY = "k" * 32
DENY = "# proj\n\n## devkit\n\n## Permissions\n\n- Push to main? ask\n- May task text go to Jev (TypeSafe)? deny\n\n## Other\n"
ALLOW = "# proj\n\n## devkit\n\n## Permissions\n\n- May task text go to Jev (TypeSafe)? allow\n"


class RouterTest(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp(prefix="devkit-state-")
        self.on = make_repo()
        write(os.path.join(self.on, "AGENTS.md"), ALLOW)
        self.off = make_repo()
        write(os.path.join(self.off, "AGENTS.md"), DENY)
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

    def test_no_devkit_section_gives_no_output(self):
        for text in (None, "# proj\n\n## Permissions\n\n- May task text go to Jev (TypeSafe)? allow\n"):
            d = make_repo()
            self.addCleanup(shutil.rmtree, d, ignore_errors=True)
            if text:
                write(os.path.join(d, "AGENTS.md"), text)
            with self.subTest(text=text):
                self.assertEqual(jev_router.decide(self.event(d), self.ask()), {})
        self.assertEqual(self.calls, [])
        self.assertFalse(os.path.exists(os.path.join(self.state, "router.log")))

    def test_agents_md_deny_gives_no_output(self):
        self.assertEqual(jev_router.decide(self.event(self.off), self.ask()), {})
        self.assertEqual(self.calls, [])

    def test_deny_from_subfolder(self):
        sub = os.path.join(self.off, "src", "pkg")
        os.makedirs(sub)
        self.assertEqual(jev_router.decide(self.event(sub), self.ask()), {})
        self.assertEqual(self.calls, [])

    def test_no_permissions_section_is_on(self):
        d = make_repo()
        write(os.path.join(d, "AGENTS.md"), "# proj\n\n## devkit\n")
        try:
            self.assertTrue(jev_router.decide(self.event(d), self.ask()))
        finally:
            shutil.rmtree(d)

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
        write(os.path.join(self.on, "AGENTS.md"), ALLOW.replace("allow", "ask"))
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


class JevSwitchTest(unittest.TestCase):
    """devkitlib.jev_denied: a plain text check of the AGENTS.md Permissions section."""

    def setUp(self):
        self.repo = make_repo()

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)

    def denied(self, text):
        write(os.path.join(self.repo, "AGENTS.md"), text)
        return devkitlib.jev_denied(self.repo)

    def test_deny(self):
        self.assertTrue(self.denied(DENY))

    def test_allow_is_on(self):
        self.assertFalse(self.denied(ALLOW))

    def test_ask_is_off(self):
        # A hook cannot ask the user, so "ask" sends nothing.
        self.assertTrue(self.denied(ALLOW.replace("allow", "ask")))
        self.assertTrue(self.denied("## Permissions\n- task text to Jev (TypeSafe) for model routing: ask\n"))

    def test_task_word_is_not_ask(self):
        self.assertFalse(self.denied("## Permissions\n- task text to Jev (TypeSafe): allow\n"))

    def test_claude_local_md_is_read(self):
        # Mode "local only" of setup writes the section to CLAUDE.local.md.
        write(os.path.join(self.repo, "CLAUDE.local.md"), DENY)
        self.assertTrue(devkitlib.jev_denied(self.repo))
        write(os.path.join(self.repo, "CLAUDE.local.md"), ALLOW.replace("allow", "ask"))
        self.assertTrue(devkitlib.jev_denied(os.path.join(self.repo)))

    def test_either_file_blocks(self):
        write(os.path.join(self.repo, "CLAUDE.local.md"), ALLOW)
        self.assertTrue(self.denied(DENY))
        self.assertFalse(self.denied(ALLOW))

    def test_no_file_is_on(self):
        self.assertFalse(devkitlib.jev_denied(self.repo))

    def test_deny_outside_permissions_is_ignored(self):
        self.assertFalse(self.denied("# p\n\n## Notes\n- Jev: deny\n\n## Permissions\n- Jev? allow\n"))

    def test_no_permissions_section_is_on(self):
        self.assertFalse(self.denied("# p\n\nJev deny\n"))

    def test_subsection_counts_and_next_section_ends_it(self):
        self.assertTrue(self.denied("## Permissions\n### Data\n- Jev (TypeSafe): deny\n"))
        self.assertFalse(self.denied("## Permissions\n- push: deny\n## Tools\n- Jev: deny\n"))

    def test_other_deny_line_does_not_turn_off(self):
        self.assertFalse(self.denied("## Permissions\n- Force push? deny\n- Jev? allow\n"))

    def test_main_worktree_file_is_read_in_linked_worktree(self):
        # Exec copies only the plan into a new worktree. An ignored CLAUDE.local.md with
        # "deny" stays in the main worktree, and the hooks must still see it.
        run = lambda *a: subprocess.run(["git", "-C", self.repo, *a], check=True, capture_output=True)
        run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init")
        wt = os.path.join(self.repo, ".claude", "worktrees", "x")
        run("worktree", "add", "-q", wt, "-b", "x")
        self.assertFalse(devkitlib.jev_denied(wt))
        write(os.path.join(self.repo, "CLAUDE.local.md"), DENY)
        self.assertTrue(devkitlib.jev_denied(wt))
        os.remove(os.path.join(self.repo, "CLAUDE.local.md"))
        write(os.path.join(self.repo, "AGENTS.md"), ALLOW)
        write(os.path.join(wt, "AGENTS.md"), ALLOW)
        self.assertFalse(devkitlib.jev_denied(wt))

    def test_case_insensitive(self):
        self.assertTrue(self.denied("## PERMISSIONS\n- send to JEV: DENY\n"))


if __name__ == "__main__":
    unittest.main()

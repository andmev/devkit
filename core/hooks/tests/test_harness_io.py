"""harness_io: read_event and write_result for Claude and Kiro. Kiro fixtures are payloads
captured from Kiro CLI 3.8.2 (V3). Kiro sends the prompt in the stdin field "prompt"."""
import io
import json
import os
import subprocess
import sys
import unittest

from _util import HOOKS, activate, make_repo, use_store

import harness_io

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def kiro_events():
    with open(os.path.join(FIXTURES, "kiro-hook-inputs.jsonl")) as f:
        return [json.loads(l) for l in f if l.strip()]


class ReadEventTest(unittest.TestCase):
    def test_claude_passes_the_json_through(self):
        data = {"hook_event_name": "UserPromptSubmit", "prompt": "hi", "cwd": "/x"}
        self.assertEqual(harness_io.read_event("claude", io.StringIO(json.dumps(data))), data)

    def test_kiro_prompt_comes_from_stdin_field(self):
        ev = [e for e in kiro_events() if e["hook_event_name"] == "UserPromptSubmit"][0]
        saved = os.environ.pop("USER_PROMPT", None)
        try:
            out = harness_io.read_event("kiro", io.StringIO(json.dumps(ev)))
        finally:
            if saved is not None:
                os.environ["USER_PROMPT"] = saved
        self.assertEqual(out["prompt"], ev["prompt"])
        self.assertEqual(out["cwd"], ev["cwd"])
        self.assertEqual(out["session_id"], ev["session_id"])

    def test_kiro_ignores_user_prompt_env(self):
        ev = {"hook_event_name": "UserPromptSubmit", "cwd": "/x", "prompt": "from stdin"}
        saved = os.environ.get("USER_PROMPT")
        os.environ["USER_PROMPT"] = "from env"
        try:
            out = harness_io.read_event("kiro", io.StringIO(json.dumps(ev)))
        finally:
            if saved is None:
                del os.environ["USER_PROMPT"]
            else:
                os.environ["USER_PROMPT"] = saved
        self.assertEqual(out["prompt"], "from stdin")

    def test_kiro_tool_event(self):
        ev = [e for e in kiro_events() if e.get("tool_name") == "execute_bash"][0]
        out = harness_io.read_event("kiro", io.StringIO(json.dumps(ev)))
        self.assertEqual(out["tool_name"], "execute_bash")
        self.assertEqual(out["tool_input"]["command"], ev["tool_input"]["command"])

    def test_bad_or_non_object_input_gives_empty_dict(self):
        for h in ("claude", "kiro"):
            for text in ("{bad", "[1]", "", "null"):
                self.assertEqual(harness_io.read_event(h, io.StringIO(text)), {})

    def test_tty_gives_empty_dict(self):
        class Tty(io.StringIO):
            def isatty(self):
                return True
        self.assertEqual(harness_io.read_event("kiro", Tty('{"a":1}')), {})

    def test_unknown_harness_is_an_error(self):
        with self.assertRaises(ValueError):
            harness_io.read_event("nope", io.StringIO("{}"))


class WriteResultTest(unittest.TestCase):
    def write(self, harness, **kw):
        out, err = io.StringIO(), io.StringIO()
        code = harness_io.write_result(harness, out=out, err=err, **kw)
        return code, out.getvalue(), err.getvalue()

    def test_text_goes_to_stdout_with_exit_0(self):
        for h in ("claude", "kiro"):
            self.assertEqual(self.write(h, text="devkit route: simple (p=0.90)"),
                             (0, "devkit route: simple (p=0.90)\n", ""))

    def test_empty_result_prints_nothing(self):
        for h in ("claude", "kiro"):
            self.assertEqual(self.write(h), (0, "", ""))

    def test_claude_json_output_is_written_as_is(self):
        obj = {"hookSpecificOutput": {"permissionDecision": "allow"}}
        self.assertEqual(self.write("claude", output=obj), (0, json.dumps(obj), ""))

    def test_kiro_has_no_json_output(self):
        obj = {"hookSpecificOutput": {"permissionDecision": "allow"}}
        self.assertEqual(self.write("kiro", output=obj), (0, "", ""))

    def test_block_gives_exit_2_and_stderr(self):
        for h in ("claude", "kiro"):
            self.assertEqual(self.write(h, block="devkit guard: denied"),
                             (2, "", "devkit guard: denied\n"))


class HarnessArgTest(unittest.TestCase):
    def test_default_is_claude(self):
        self.assertEqual(harness_io.harness_from_argv(["x.py"]), "claude")

    def test_both_forms(self):
        self.assertEqual(harness_io.harness_from_argv(["x.py", "--harness", "kiro"]), "kiro")
        self.assertEqual(harness_io.harness_from_argv(["x.py", "--harness=kiro"]), "kiro")

    def test_unknown_or_missing_value_falls_back_to_claude(self):
        self.assertEqual(harness_io.harness_from_argv(["x.py", "--harness", "zzz"]), "claude")
        self.assertEqual(harness_io.harness_from_argv(["x.py", "--harness"]), "claude")


class KiroScriptsTest(unittest.TestCase):
    """The scripts with --harness kiro, fed with the captured Kiro payloads."""

    def setUp(self):
        self.home = use_store(self)
        self.proj = make_repo()
        activate(self.proj, rules="- rule one\n")
        self.env = dict(os.environ, DEVKIT_HOME=self.home, TYPESAFE_API_KEY="short key",
                        DEVKIT_STATE_DIR=self.home, HOME=self.home)
        self.env.pop("USER_PROMPT", None)

    def run_script(self, script, event):
        event = dict(event, cwd=self.proj)
        p = subprocess.run([sys.executable, os.path.join(HOOKS, script), "--harness", "kiro"],
                           input=json.dumps(event), capture_output=True, text=True, timeout=10,
                           env=self.env, cwd=self.proj)
        return p.returncode, p.stdout, p.stderr

    def test_session_start_prints_guide(self):
        ev = [e for e in kiro_events() if e["hook_event_name"] == "SessionStart"][0]
        code, out, _ = self.run_script("session_guide.py", ev)
        self.assertEqual(code, 0)
        self.assertIn("devkit route:", out)
        self.assertIn("rule one", out)
        self.assertIn("\ndevkit session id: %s\n" % ev["session_id"], out)

    def test_prompt_submit_prints_route_line(self):
        ev = [e for e in kiro_events() if e["hook_event_name"] == "UserPromptSubmit"][0]
        self.assertEqual(self.run_script("jev_prompt.py", ev), (0, "devkit route: unknown\n", ""))

    def test_router_ignores_kiro_tools(self):
        for ev in kiro_events():
            if ev["hook_event_name"] == "PreToolUse":
                self.assertEqual(self.run_script("jev_router.py", ev), (0, "", ""))


if __name__ == "__main__":
    unittest.main()

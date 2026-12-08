"""harness_io: read_event and write_result for Claude, Kiro and OpenCode. Kiro fixtures are
payloads captured from Kiro CLI 3.8.2 (V3). Kiro sends the prompt in the stdin field "prompt".
OpenCode events are made by the devkit plugin (adapters/opencode/devkit.js): the tool hook sends
the OpenCode tool name and input; tool names and input keys are from OpenCode 2.4.5."""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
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
        for h in ("claude", "kiro", "opencode"):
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
        for h in ("claude", "kiro", "opencode"):
            self.assertEqual(self.write(h, text="devkit route: simple (p=0.90)"),
                             (0, "devkit route: simple (p=0.90)\n", ""))

    def test_empty_result_prints_nothing(self):
        for h in ("claude", "kiro", "opencode"):
            self.assertEqual(self.write(h), (0, "", ""))

    def test_claude_json_output_is_written_as_is(self):
        obj = {"hookSpecificOutput": {"permissionDecision": "allow"}}
        self.assertEqual(self.write("claude", output=obj), (0, json.dumps(obj), ""))

    def test_opencode_json_output_is_written_as_is(self):
        # the plugin reads updatedInput.model of the router from stdout
        obj = {"hookSpecificOutput": {"updatedInput": {"model": "haiku"}}}
        self.assertEqual(self.write("opencode", output=obj), (0, json.dumps(obj), ""))

    def test_kiro_has_no_json_output(self):
        obj = {"hookSpecificOutput": {"permissionDecision": "allow"}}
        self.assertEqual(self.write("kiro", output=obj), (0, "", ""))

    def test_block_gives_exit_2_and_stderr(self):
        for h in ("claude", "kiro", "opencode"):
            self.assertEqual(self.write(h, block="devkit guard: denied"),
                             (2, "", "devkit guard: denied\n"))


class HarnessArgTest(unittest.TestCase):
    def test_default_is_claude(self):
        self.assertEqual(harness_io.harness_from_argv(["x.py"]), "claude")

    def test_both_forms(self):
        self.assertEqual(harness_io.harness_from_argv(["x.py", "--harness", "kiro"]), "kiro")
        self.assertEqual(harness_io.harness_from_argv(["x.py", "--harness=kiro"]), "kiro")
        self.assertEqual(harness_io.harness_from_argv(["x.py", "--harness", "opencode"]), "opencode")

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


# OpenCode tool event -> devkit (Claude) names and Claude-shaped input. One row per tool:
# (OpenCode tool, input, expected devkit names, expected keys of every event).
OPENCODE_TABLE = (
    ("shell", {"command": "git push", "workdir": "/w", "timeout": 5, "background": True},
     ["Bash"], {"command": "git push", "timeout": 5, "run_in_background": True}),
    ("read", {"path": "src/a.py"}, ["Read"], {"file_path": "/work/src/a.py"}),
    ("read", {"path": "/abs/a.py"}, ["Read"], {"file_path": "/abs/a.py"}),
    ("read", {"path": "../x/./a.py"}, ["Read"], {"file_path": "/x/a.py"}),
    ("edit", {"path": "a.py", "oldString": "x", "newString": "y", "replaceAll": True},
     ["Edit", "MultiEdit"],
     {"file_path": "/work/a.py", "old_string": "x", "new_string": "y", "replace_all": True}),
    ("write", {"path": "a.py", "content": "hi"}, ["Write"],
     {"file_path": "/work/a.py", "content": "hi"}),
    ("glob", {"pattern": "*.py", "path": "src"}, ["Glob"], {"pattern": "*.py"}),
    ("grep", {"pattern": "foo"}, ["Grep"], {"pattern": "foo"}),
    ("webfetch", {"url": "https://x.y"}, ["WebFetch"], {"url": "https://x.y"}),
    ("websearch", {"query": "q"}, ["WebSearch"], {"query": "q"}),
    ("skill", {"id": "devkit-plan"}, ["Skill"], {"skill": "devkit-plan"}),
    ("todowrite", {"todos": []}, ["TodoWrite"], {"todos": []}),
    ("subagent", {"agent": "general", "description": "d", "prompt": "p"}, ["Agent", "Task"],
     {"subagent_type": "general-purpose", "description": "d", "prompt": "p"}),
    ("subagent", {"agent": "explore", "description": "d", "prompt": "p", "model": "a/b"},
     ["Agent", "Task"], {"subagent_type": "Explore", "model": "a/b"}),
    ("subagent", {"agent": "devkit-worker", "description": "d", "prompt": "p"},
     ["Agent", "Task"], {"subagent_type": "devkit-worker"}),
    ("zzz", {"a": 1}, ["zzz"], {"a": 1}),
    ("my_srv_query", {"q": 1}, ["mcp__my__srv_query", "mcp__my_srv__query", "my_srv_query"],
     {"q": 1}),
)

PATCH = "\n".join([
    "*** Begin Patch",
    "*** Add File: new/a.txt",
    "+one",
    "+two",
    "*** Update File: b.py",
    "*** Move to: c.py",
    "@@ def f():",
    " keep",
    "-old",
    "+new",
    "*** Delete File: d.txt",
    "*** End Patch",
])


class OpenCodeEventsTest(unittest.TestCase):
    def events(self, tool, tool_input, cwd="/work"):
        return harness_io.opencode_events(
            {"tool_name": tool, "tool_input": tool_input, "cwd": cwd, "session_id": "s1"})

    def test_table(self):
        for tool, tool_input, names, keys in OPENCODE_TABLE:
            with self.subTest(tool=tool, input=tool_input):
                events = self.events(tool, dict(tool_input))
                self.assertEqual([e["tool_name"] for e in events], names)
                for e in events:
                    self.assertEqual(e["cwd"], "/work")
                    self.assertEqual(e["session_id"], "s1")
                    self.assertEqual(e["hook_event_name"], "PreToolUse")
                    for k, v in keys.items():
                        self.assertEqual(e["tool_input"][k], v)

    def test_input_is_not_changed(self):
        tool_input = {"path": "a.py", "content": "x"}
        self.events("write", tool_input)
        self.assertEqual(tool_input, {"path": "a.py", "content": "x"})

    def test_oc_keys_stay_next_to_claude_keys(self):
        e = self.events("edit", {"path": "a.py", "oldString": "x", "newString": "y"})[0]
        self.assertEqual(e["tool_input"]["oldString"], "x")
        self.assertEqual(e["tool_input"]["old_string"], "x")

    def test_relative_path_without_absolute_cwd_stays_relative(self):
        e = self.events("read", {"path": "a.py"}, cwd="")[0]
        self.assertEqual(e["tool_input"]["file_path"], "a.py")

    def test_no_tool_input_gives_no_crash(self):
        events = harness_io.opencode_events({"tool_name": "shell"})
        self.assertEqual([e["tool_name"] for e in events], ["Bash"])

    def test_not_a_tool_event_gives_empty_list(self):
        self.assertEqual(harness_io.opencode_events({"prompt": "hi"}), [])
        self.assertEqual(harness_io.opencode_events({"tool_name": ""}), [])

    def test_patch_gives_one_set_of_events_per_file(self):
        events = self.events("patch", {"patchText": PATCH})
        self.assertEqual([(e["tool_name"], e["tool_input"]["file_path"]) for e in events], [
            (n, p) for p in ("/work/new/a.txt", "/work/b.py", "/work/c.py", "/work/d.txt")
            for n in ("Write", "Edit", "MultiEdit")])
        add, upd, move, dele = events[0], events[3], events[6], events[9]
        self.assertEqual(add["tool_input"]["content"], "one\ntwo")
        self.assertEqual(upd["tool_input"]["old_string"], "keep\nold")
        self.assertEqual(upd["tool_input"]["new_string"], "keep\nnew")
        self.assertEqual(move["tool_input"]["new_string"], "keep\nnew")
        self.assertEqual(dele["tool_input"]["old_string"], "")

    def test_bad_patch_text_gives_events_with_the_raw_text(self):
        events = self.events("patch", {"patchText": "garbage"})
        self.assertEqual([e["tool_name"] for e in events], ["Write", "Edit", "MultiEdit"])
        self.assertEqual(events[0]["tool_input"]["patchText"], "garbage")

    def test_read_event_opencode_gives_the_first_devkit_event(self):
        raw = {"hook_event_name": "PreToolUse", "tool_name": "subagent", "cwd": "/w",
               "tool_input": {"agent": "general", "description": "d", "prompt": "p"}}
        out = harness_io.read_event("opencode", io.StringIO(json.dumps(raw)))
        self.assertEqual(out["tool_name"], "Agent")
        self.assertEqual(out["tool_input"]["subagent_type"], "general-purpose")

    def test_read_event_opencode_keeps_a_prompt_event(self):
        raw = {"hook_event_name": "UserPromptSubmit", "prompt": "hi", "cwd": "/w"}
        self.assertEqual(harness_io.read_event("opencode", io.StringIO(json.dumps(raw))), raw)


class OpenCodeGuardTest(unittest.TestCase):
    """harness_io.py guard <script> <matcher>: one run of the guard for every devkit name of
    the tool that the Claude matcher selects; any non-zero exit blocks."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="devkit-guard-")
        self.log = os.path.join(self.dir, "log")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def script(self, body, name="g.sh"):
        path = os.path.join(self.dir, name)
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + body)
        os.chmod(path, 0o755)
        return path

    def py_guard(self, code):
        """A guard that runs python3 code with the event in `e`."""
        return self.script("python3 -c '%s'\n" % ("import json,sys;e=json.load(sys.stdin);" + code))

    def logger(self):
        """A guard that logs 'tool_name file_path' of each run."""
        return self.py_guard('open("%s","a").write(e["tool_name"]+" "+'
                             'e["tool_input"].get("file_path","")+"\\n")' % self.log)

    def run_guard(self, script, matcher, event):
        stdin = event if isinstance(event, str) else json.dumps(event)
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "harness_io.py"), "guard", script,
                            matcher], input=stdin, capture_output=True, text=True, timeout=20)
        return p.returncode, p.stderr

    def logged(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            return f.read().split("\n")[:-1]

    def test_guard_runs_for_every_selected_alias(self):
        ev = {"tool_name": "edit", "cwd": "/w", "tool_input": {"path": "a.py"}}
        self.assertEqual(self.run_guard(self.logger(), "*", ev), (0, ""))
        self.assertEqual(self.logged(), ["Edit /w/a.py", "MultiEdit /w/a.py"])

    def test_matcher_selects_names_as_claude_does(self):
        table = (   # matcher, OpenCode tool, expected guard runs
            ("Edit", "edit", ["Edit /w/a.py"]),
            ("Write", "edit", []),
            ("Edit|Write", "write", ["Write /w/a.py"]),
            ("Edit, Write", "write", ["Write /w/a.py"]),
            ("^Bash$", "shell", ["Bash "]),
            ("Bash", "read", []),
            ("", "read", ["Read /w/a.py"]),
            ("Multi.*", "edit", ["MultiEdit /w/a.py"]),
            ("mcp__my_srv__.*", "my_srv_query", ["mcp__my_srv__query "]),
            ("mcp__.*", "my_srv_query", ["mcp__my__srv_query ", "mcp__my_srv__query "]),
        )
        for matcher, tool, expected in table:
            with self.subTest(matcher=matcher, tool=tool):
                if os.path.exists(self.log):
                    os.remove(self.log)
                ev = {"tool_name": tool, "cwd": "/w", "tool_input": {"path": "a.py"}}
                self.assertEqual(self.run_guard(self.logger(), matcher, ev)[0], 0)
                self.assertEqual(self.logged(), expected)

    def test_a_blocking_guard_blocks_and_its_stderr_passes(self):
        guard = self.script("echo 'devkit guard: no' >&2\nexit 2\n")
        ev = {"tool_name": "shell", "cwd": "/w", "tool_input": {"command": "x"}}
        self.assertEqual(self.run_guard(guard, "Bash", ev), (2, "devkit guard: no\n"))

    def test_any_non_zero_exit_blocks(self):
        for exit_code in (1, 3):
            guard = self.script("exit %d\n" % exit_code)
            self.assertEqual(self.run_guard(guard, "*", {"tool_name": "read", "tool_input": {}})[0],
                             exit_code)

    def test_guard_that_blocks_only_one_alias_blocks(self):
        guard = self.py_guard('sys.exit(2 if e["tool_name"]=="MultiEdit" else 0)')
        ev = {"tool_name": "edit", "cwd": "/w", "tool_input": {"path": "a.py"}}
        self.assertEqual(self.run_guard(guard, "Edit|MultiEdit", ev)[0], 2)
        self.assertEqual(self.run_guard(guard, "Edit", ev)[0], 0)

    def test_guard_that_cannot_run_blocks(self):
        code, err = self.run_guard(os.path.join(self.dir, "missing"), "*",
                                   {"tool_name": "read", "tool_input": {}})
        self.assertEqual(code, 1)
        self.assertIn("did not run", err)

    def test_patch_runs_the_guard_for_every_file(self):
        ev = {"tool_name": "patch", "cwd": "/w", "tool_input": {"patchText": PATCH}}
        self.assertEqual(self.run_guard(self.logger(), "Write", ev)[0], 0)
        self.assertEqual(self.logged(), ["Write /w/new/a.txt", "Write /w/b.py", "Write /w/c.py",
                                         "Write /w/d.txt"])

    def test_patch_with_a_protected_file_blocks(self):
        guard = self.py_guard('sys.exit(2 if e["tool_input"]["file_path"]=="/w/d.txt" else 0)')
        ev = {"tool_name": "patch", "cwd": "/w", "tool_input": {"patchText": PATCH}}
        self.assertEqual(self.run_guard(guard, "Edit", ev)[0], 2)

    def test_not_json_runs_the_guard_once_with_the_raw_input(self):
        guard = self.script("cat > %s\n" % self.log)
        self.assertEqual(self.run_guard(guard, "*", "not json")[0], 0)
        with open(self.log) as f:
            self.assertEqual(f.read(), "not json")

    def test_bad_arguments_block(self):
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "harness_io.py"), "guard"],
                           input="{}", capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, 1)


class OpenCodeScriptsTest(unittest.TestCase):
    """The hook scripts with --harness opencode (the plugin sends Kiro-like stdin JSON)."""

    def setUp(self):
        self.home = use_store(self)
        self.proj = make_repo()
        activate(self.proj, rules="- rule one\n")
        self.env = dict(os.environ, DEVKIT_HOME=self.home, TYPESAFE_API_KEY="short key",
                        DEVKIT_STATE_DIR=self.home, HOME=self.home)
        self.env.pop("XDG_CONFIG_HOME", None)

    def run_script(self, script, event):
        event = dict(event, cwd=self.proj)
        p = subprocess.run([sys.executable, os.path.join(HOOKS, script), "--harness", "opencode"],
                           input=json.dumps(event), capture_output=True, text=True, timeout=10,
                           env=self.env, cwd=self.proj)
        return p.returncode, p.stdout, p.stderr

    def test_guide(self):
        code, out, _ = self.run_script("session_guide.py", {"hook_event_name": "SessionStart",
                                                             "session_id": "s1"})
        self.assertEqual(code, 0)
        self.assertIn("rule one", out)

    def test_prompt_route_line(self):
        out = self.run_script("jev_prompt.py", {"hook_event_name": "UserPromptSubmit",
                                                 "prompt": "ok"})
        self.assertEqual(out, (0, "devkit route: unknown\n", ""))

    def test_router_ignores_other_tools_and_agents_without_a_key(self):
        for tool, tool_input in (("shell", {"command": "ls"}),
                                 ("subagent", {"agent": "general", "description": "d", "prompt": "p"})):
            ev = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input}
            self.assertEqual(self.run_script("jev_router.py", ev), (0, "", ""))


if __name__ == "__main__":
    unittest.main()

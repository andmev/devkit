"""Claude behaviour: the hook scripts give the same stdout and exit code as v0.3.1 (commit
c985257) for recorded Claude inputs. Replaces the byte parity test for hooks (the hook source now
has a harness layer). The old scripts come from git history; no network and no key is used.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from _util import HOOKS, activate, make_repo, use_store

BASE = "c985257"
FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
SCRIPT_FOR = {"SessionStart": "session_guide.py", "UserPromptSubmit": "jev_prompt.py",
              "PreToolUse": "jev_router.py"}


def old_plugin(test) -> str:
    """Extract plugins/devkit of v0.3.1 into a temporary folder. Return its path."""
    tmp = tempfile.mkdtemp(prefix="devkit-old-")
    test.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
    try:
        tar = subprocess.run(["git", "-C", REPO, "archive", BASE, "plugins/devkit"],
                             check=True, capture_output=True).stdout
    except subprocess.CalledProcessError:
        raise AssertionError("commit %s is missing: fetch the full history" % BASE)
    subprocess.run(["tar", "-x", "-C", tmp], input=tar, check=True)
    return os.path.join(tmp, "plugins", "devkit")


def run(plugin: str, script: str, line: str, env: dict, cwd: str):
    p = subprocess.run([sys.executable, os.path.join(plugin, "hooks", script)], input=line,
                       capture_output=True, text=True, timeout=10, env=env, cwd=cwd)
    return p.returncode, p.stdout.replace(plugin, "<ROOT>"), p.stderr


class ClaudeBehaviourTest(unittest.TestCase):
    def setUp(self):
        self.home = use_store(self)
        self.proj = make_repo()
        self.addCleanup(shutil.rmtree, self.proj, ignore_errors=True)
        activate(self.proj, rules="- rule one\n")
        self.state = tempfile.mkdtemp(prefix="devkit-state-")
        self.addCleanup(shutil.rmtree, self.state, ignore_errors=True)
        self.env = dict(os.environ, DEVKIT_HOME=self.home, DEVKIT_STATE_DIR=self.state,
                        HOME=self.state, TYPESAFE_API_KEY="short key")
        self.old = old_plugin(self)
        self.new = os.path.dirname(HOOKS.rstrip("/"))
        # The guide text changed on purpose after v0.3.1 (stack layers, devkit 0.4.0). This test
        # checks the hook scripts, so the old scripts print the current guide.
        guide = os.path.join("references", "routing.md")
        shutil.copyfile(os.path.join(self.new, guide), os.path.join(self.old, guide))

    def lines(self):
        with open(os.path.join(FIXTURES, "claude-hook-inputs.jsonl")) as f:
            return [l.replace("__CWD__", self.proj) for l in f if l.strip()]

    def test_recorded_inputs_give_v031_outputs(self):
        for line in self.lines():
            script = SCRIPT_FOR[json.loads(line)["hook_event_name"]]
            with self.subTest(script=script, line=line[:80]):
                self.assertEqual(run(self.new, script, line, self.env, self.proj),
                                 run(self.old, script, line, self.env, self.proj))

    def test_default_harness_is_claude(self):
        line = self.lines()[1]
        self.assertEqual(run(self.new, "jev_prompt.py", line, self.env, self.proj)[1].strip(),
                         "devkit route: unknown")

    def test_bad_input_fails_silently(self):
        for script in ("jev_prompt.py", "jev_router.py"):   # the guide uses the cwd without input
            with self.subTest(script=script):
                self.assertEqual(run(self.new, script, "{bad", self.env, self.proj)[:2], (0, ""))


if __name__ == "__main__":
    unittest.main()

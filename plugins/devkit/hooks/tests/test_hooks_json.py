"""hooks.json wiring and fail-silent checks.

Ported from andmev/dev-kit v1 plugins/kit/hooks/tests/test_survival.py (HooksJsonTest,
test_hooks_fail_silently); changes: only the two Jev hooks.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

from _util import HOOKS


class HooksJsonTest(unittest.TestCase):
    def test_wiring(self):
        with open(os.path.join(HOOKS, "hooks.json")) as f:
            cfg = json.load(f)["hooks"]
        self.assertEqual(set(cfg), {"PreToolUse", "UserPromptSubmit"})
        (router,) = cfg["PreToolUse"]
        self.assertEqual(router["matcher"], "Agent|Task")
        self.assertTrue(router["hooks"][0]["command"].endswith('${CLAUDE_PLUGIN_ROOT}/hooks/jev_router.py"'))
        (unhappy,) = cfg["UserPromptSubmit"]
        self.assertTrue(unhappy["hooks"][0]["command"].endswith('${CLAUDE_PLUGIN_ROOT}/hooks/jev_unhappy.py"'))
        for groups in cfg.values():
            for g in groups:
                for h in g["hooks"]:
                    self.assertEqual(h["timeout"], 5)

    def test_hooks_fail_silently(self):
        env = dict(os.environ, TYPESAFE_API_KEY="short key",
                   DEVKIT_STATE_DIR=tempfile.mkdtemp(prefix="devkit-state-"))
        for script in ("jev_router.py", "jev_unhappy.py"):
            p = subprocess.run([sys.executable, os.path.join(HOOKS, script)],
                               input="{bad", capture_output=True, text=True, timeout=5, env=env)
            self.assertEqual((p.returncode, p.stdout), (0, ""), script)


if __name__ == "__main__":
    unittest.main()

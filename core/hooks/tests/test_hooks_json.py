"""hooks.json wiring and fail-silent checks.

Ported from andmev/dev-kit v1 plugins/kit/hooks/tests/test_survival.py (HooksJsonTest,
test_hooks_fail_silently); changes: only the devkit hooks; SessionStart guide test (D28).
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

from _util import HOOKS, activate, make_repo, use_store


class HooksJsonTest(unittest.TestCase):
    def test_wiring(self):
        with open(os.path.join(HOOKS, "hooks.json")) as f:
            cfg = json.load(f)["hooks"]
        self.assertEqual(set(cfg), {"SessionStart", "PreToolUse", "UserPromptSubmit"})
        (guide,) = cfg["SessionStart"]
        self.assertNotIn("matcher", guide)       # all sources: startup, resume, clear, compact
        self.assertTrue(guide["hooks"][0]["command"].endswith('${CLAUDE_PLUGIN_ROOT}/hooks/session_guide.py"'))
        (router,) = cfg["PreToolUse"]
        self.assertEqual(router["matcher"], "Agent|Task")
        self.assertTrue(router["hooks"][0]["command"].endswith('${CLAUDE_PLUGIN_ROOT}/hooks/jev_router.py"'))
        (prompt,) = cfg["UserPromptSubmit"]
        self.assertTrue(prompt["hooks"][0]["command"].endswith('${CLAUDE_PLUGIN_ROOT}/hooks/jev_prompt.py"'))
        for groups in cfg.values():
            for g in groups:
                for h in g["hooks"]:
                    self.assertEqual(h["timeout"], 5)

    def test_hooks_fail_silently(self):
        env = dict(os.environ, TYPESAFE_API_KEY="short key",
                   DEVKIT_STATE_DIR=tempfile.mkdtemp(prefix="devkit-state-"))
        for script in ("jev_router.py", "jev_prompt.py"):
            p = subprocess.run([sys.executable, os.path.join(HOOKS, script)],
                               input="{bad", capture_output=True, text=True, timeout=5, env=env)
            self.assertEqual((p.returncode, p.stdout), (0, ""), script)


class SessionGuideTest(unittest.TestCase):
    def test_prints_routing_guide(self):
        import shutil
        use_store(self)
        proj = make_repo()
        self.addCleanup(shutil.rmtree, proj, ignore_errors=True)
        folder = activate(proj)
        with open(os.path.join(os.path.dirname(HOOKS), "references", "routing.md")) as f:
            guide = f.read().strip().replace("${CLAUDE_PLUGIN_ROOT}", os.path.dirname(HOOKS))
        guide += "\n\ndevkit project folder: " + folder
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "session_guide.py")],
                           input=json.dumps({"hook_event_name": "SessionStart", "source": "startup",
                                             "cwd": proj}),
                           capture_output=True, text=True, timeout=5, cwd=proj)
        self.assertEqual((p.returncode, p.stdout), (0, guide + "\n"))
        for word in ("devkit route:", "hint", "Question", "Small change", "Larger work",
                     "Risky change", "30 min", "short mode", "full mode", "ask-codex", "exec",
                     "ASD-STE100", "Stage 2/4",
                     "devkit data", "project-dir", "Never write them", "absolute path"):
            self.assertIn(word, p.stdout)
        self.assertLessEqual(len(p.stdout), 10000)   # hook stdout cap (code.claude.com/docs/en/hooks)

    def test_missing_guide_is_silent(self):
        import io
        import session_guide
        from unittest import mock
        # main() reads the event from sys.stdin until EOF: give it an empty stream, or the
        # test waits forever when the test runner's stdin is an open pipe.
        with mock.patch.object(session_guide, "GUIDE", "/nonexistent/routing.md"), \
                mock.patch("sys.stdin", io.StringIO("")), \
                mock.patch("sys.stdout") as out:
            session_guide.main()
        out.write.assert_not_called()


if __name__ == "__main__":
    unittest.main()

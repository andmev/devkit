"""Tests for session_guide.py: prints the routing guide and the project rules only in a
devkit project (D27, v0.3 store)."""
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

from _util import HOOKS, activate, make_repo, use_store, write
import session_guide


class SessionGuideTest(unittest.TestCase):
    def setUp(self):
        use_store(self)

    def project(self, active=True, rules=None):
        d = make_repo()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        self.folder = activate(d, rules=rules) if active else ""
        return d

    def run_main(self, stdin, cwd=None):
        out = io.StringIO()
        with mock.patch.object(session_guide.sys, "stdin", stdin), \
                mock.patch("sys.stdout", out), \
                mock.patch.object(session_guide.os, "getcwd", return_value=cwd or "/nonexistent"):
            session_guide.main()
        return out.getvalue()

    def test_prints_guide_in_devkit_project(self):
        d = self.project()
        out = self.run_main(io.StringIO(json.dumps({"cwd": d})))
        self.assertIn("# devkit routing guide", out)
        self.assertIn("devkit project folder: %s\n" % self.folder, out)
        self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", out)
        self.assertIn(os.path.join(os.path.dirname(HOOKS), "hooks", "devkitlib.py"), out)
        self.assertNotIn("Project rules", out)
        self.assertIn("Stack layers and domain skills:", out)
        self.assertIn("the strictest rule wins", out)

    def test_session_id_only_for_kiro(self):
        d = self.project()
        ev = io.StringIO(json.dumps({"cwd": d, "session_id": "sess_1"}))
        self.assertNotIn("session id", self.run_main(ev))                  # Claude: unchanged
        with mock.patch.object(session_guide.sys, "argv", ["session_guide.py", "--harness", "kiro"]):
            out = self.run_main(io.StringIO(json.dumps({"cwd": d, "session_id": "sess_1"})))
        self.assertIn("devkit project folder: %s\ndevkit session id: sess_1\n" % self.folder, out)

    def test_prints_rules(self):
        d = self.project(rules="# Rules\n\n- 2026-12-08: run only targeted tests.\n")
        out = self.run_main(io.StringIO(json.dumps({"cwd": d})))
        head = "## Project rules (from %s)" % os.path.join(self.folder, "rules.md")
        self.assertIn(head, out)
        self.assertLess(out.index("# devkit routing guide"), out.index(head))
        self.assertIn("- 2026-12-08: run only targeted tests.", out)

    def test_long_rules_are_cut_under_cap(self):
        d = self.project(rules="- 2026-12-08: lesson\n" * 2000)
        out = self.run_main(io.StringIO(json.dumps({"cwd": d})))
        self.assertLess(len(out), 9000)
        self.assertIn("Stack layers and domain skills:", out)    # long rules never cut the guide
        self.assertIn("[Cut here. Read the full file: %s]" % os.path.join(self.folder, "rules.md"), out)

    def test_nothing_without_project_md(self):
        d = self.project(active=False)
        write(os.path.join(d, "AGENTS.md"), "# p\n\n## devkit\n")    # repository files do not count
        self.assertEqual(self.run_main(io.StringIO(json.dumps({"cwd": d}))), "")

    def test_tty_stdin_does_not_block_and_uses_getcwd(self):
        d = self.project()
        tty = mock.MagicMock()
        tty.isatty.return_value = True
        tty.read.side_effect = AssertionError("must not read a TTY")
        self.assertTrue(self.run_main(tty, cwd=d).strip())

    def test_empty_stdin_uses_getcwd(self):
        d = self.project()
        self.assertTrue(self.run_main(io.StringIO(""), cwd=d).strip())
        self.assertEqual(self.run_main(io.StringIO("{bad"), cwd=self.project(active=False)), "")

    def test_script_exits_zero(self):
        d = self.project()
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "session_guide.py")],
                           input=json.dumps({"cwd": d}), capture_output=True, text=True, timeout=5)
        self.assertEqual(p.returncode, 0)
        self.assertTrue(p.stdout.strip())
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "session_guide.py")],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5, cwd=d)
        self.assertEqual(p.returncode, 0)


if __name__ == "__main__":
    unittest.main()

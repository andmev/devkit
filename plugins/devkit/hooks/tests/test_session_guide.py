"""Tests for session_guide.py: prints the routing guide only in a devkit project (D27)."""
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

from _util import HOOKS, make_repo, write
import session_guide


class SessionGuideTest(unittest.TestCase):
    def project(self, text):
        d = make_repo()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        if text is not None:
            write(os.path.join(d, "AGENTS.md"), text)
        return d

    def run_main(self, stdin, cwd=None):
        out = io.StringIO()
        with mock.patch.object(session_guide.sys, "stdin", stdin), \
                mock.patch("sys.stdout", out), \
                mock.patch.object(session_guide.os, "getcwd", return_value=cwd or "/nonexistent"):
            session_guide.main()
        return out.getvalue()

    def test_prints_guide_in_devkit_project(self):
        d = self.project("# p\n\n## devkit\n")
        out = self.run_main(io.StringIO(json.dumps({"cwd": d})))
        self.assertTrue(out.strip())

    def test_nothing_without_devkit_section(self):
        for text in (None, "# p\n\n## Permissions\n"):
            with self.subTest(text=text):
                d = self.project(text)
                self.assertEqual(self.run_main(io.StringIO(json.dumps({"cwd": d}))), "")

    def test_tty_stdin_does_not_block_and_uses_getcwd(self):
        d = self.project("# p\n\n## devkit\n")
        tty = mock.MagicMock()
        tty.isatty.return_value = True
        tty.read.side_effect = AssertionError("must not read a TTY")
        self.assertTrue(self.run_main(tty, cwd=d).strip())

    def test_empty_stdin_uses_getcwd(self):
        d = self.project("# p\n\n## devkit\n")
        self.assertTrue(self.run_main(io.StringIO(""), cwd=d).strip())
        self.assertEqual(self.run_main(io.StringIO("{bad"), cwd=self.project(None)), "")

    def test_script_exits_zero(self):
        d = self.project("# p\n\n## devkit\n")
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "session_guide.py")],
                           input=json.dumps({"cwd": d}), capture_output=True, text=True, timeout=5)
        self.assertEqual(p.returncode, 0)
        self.assertTrue(p.stdout.strip())
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "session_guide.py")],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5, cwd=d)
        self.assertEqual(p.returncode, 0)


if __name__ == "__main__":
    unittest.main()

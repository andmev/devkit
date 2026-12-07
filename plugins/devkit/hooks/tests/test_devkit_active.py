"""Tests for devkitlib.devkit_active: the "## devkit" heading switches all hooks on (D27)."""
import os
import shutil
import subprocess
import unittest

from _util import make_repo, write
import devkitlib


class DevkitActiveTest(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)

    def test_no_files_is_off(self):
        self.assertFalse(devkitlib.devkit_active(self.repo))

    def test_agents_md_heading_is_on(self):
        write(os.path.join(self.repo, "AGENTS.md"), "# p\n\n## devkit\n")
        self.assertTrue(devkitlib.devkit_active(self.repo))

    def test_other_heading_is_off(self):
        write(os.path.join(self.repo, "AGENTS.md"), "# p\n\n## devkit notes\n\ndevkit\n## Permissions\n")
        self.assertFalse(devkitlib.devkit_active(self.repo))

    def test_case_insensitive(self):
        for h in ("## DEVKIT", "## DevKit", "# devkit", "### Devkit  "):
            with self.subTest(h=h):
                write(os.path.join(self.repo, "AGENTS.md"), "# p\n\n%s\n" % h)
                self.assertTrue(devkitlib.devkit_active(self.repo))

    def test_claude_local_md_is_read(self):
        write(os.path.join(self.repo, "CLAUDE.local.md"), "## devkit\n")
        self.assertTrue(devkitlib.devkit_active(self.repo))

    def test_main_worktree_claude_local_md_is_found_from_linked_worktree(self):
        run = lambda *a: subprocess.run(["git", "-C", self.repo, *a], check=True, capture_output=True)
        run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "init")
        wt = os.path.join(self.repo, ".claude", "worktrees", "x")
        run("worktree", "add", "-q", wt, "-b", "x")
        self.assertFalse(devkitlib.devkit_active(wt))
        write(os.path.join(self.repo, "CLAUDE.local.md"), "# local\n\n## devkit\n")
        self.assertTrue(devkitlib.devkit_active(wt))


if __name__ == "__main__":
    unittest.main()

"""Tests for devkitlib.devkit_active: the "## devkit" heading switches all hooks on (D27)."""
import os
import shutil
import subprocess
import unittest

from _util import make_repo, write
import devkitlib


class DevkitActiveTest(unittest.TestCase):
    def test_fenced_or_indented_example_is_not_active(self):
        for text in ("# p\n\n```md\n## devkit\n```\n", "# p\n\n    ## devkit\n", "# p\n\n~~~\n## devkit\n~~~\n"):
            with self.subTest(text=text):
                write(os.path.join(self.repo, "AGENTS.md"), text)
                self.assertFalse(devkitlib.devkit_active(self.repo))

    def test_level1_title_is_not_active(self):
        import tempfile, shutil
        import devkitlib
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        with open(os.path.join(d, "AGENTS.md"), "w") as f:
            f.write("# devkit\n\nThe repo title is not the setup section.\n")
        self.assertFalse(devkitlib.devkit_active(d))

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
        for h in ("## DEVKIT", "## DevKit", "## Devkit  "):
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

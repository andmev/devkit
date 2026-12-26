import os
import re
import unittest

from tests import helpers

SKILLS = os.path.join(helpers.ROOT, "plugins", "devkit", "skills")


class SkillsTest(unittest.TestCase):
    def test_each_skill_exists_and_is_short(self):
        for name in ("backlog", "ask-codex", "learn"):
            with self.subTest(skill=name):
                path = os.path.join(SKILLS, name, "SKILL.md")
                self.assertTrue(os.path.isfile(path), path)
                with open(path, encoding="utf-8") as f:
                    text = f.read()
                self.assertTrue(text.startswith("---\n"))
                front = text.split("---\n")[1]
                self.assertRegex(front, r"(?m)^name: %s$" % re.escape(name))
                self.assertRegex(front, r"(?m)^description: \S")
                self.assertLessEqual(len(text.splitlines()), 150)

    def test_no_devkit_rex_skill(self):
        # Rex's own `rex` skill (rex skill setup) teaches the commands in both harnesses.
        self.assertFalse(os.path.exists(os.path.join(SKILLS, "rex")))

    def test_ask_codex_has_rex_branch(self):
        with open(os.path.join(SKILLS, "ask-codex", "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        for needle in ('rex split -b "$REX_BLOCK" --split=below --ratio 30', "devkit-rex-run",
                       "rex block close <block>", "rex window new codex-<topic>",
                       "--keep-open", "--focus=false",
                       "rex wait <block> --json", "run_in_background",
                       "rex window close <window_id>", '"$(cat "<brief file>")"', "rex block ls"):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)

    def test_backlog_has_inbox(self):
        with open(os.path.join(SKILLS, "backlog", "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        for needle in ("## Inbox", "inbox.jsonl", "empty the inbox"):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)

    def test_backlog_uses_github_issues(self):
        with open(os.path.join(SKILLS, "backlog", "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        for needle in ("hasIssuesEnabled", "viewerPermission", "`later`", "`needs-me`", "--body-file",
                       "Fixes #N", "## Public repository", "backlog: files", "gh search issues --author @me"):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)
        for line in text.splitlines():  # in a fork, gh without -R can take the upstream repository
            if line.startswith(("gh issue", "gh label")):
                self.assertIn("-R <owner>/<repo>", line)

    def test_learn_knows_new_fields(self):
        with open(os.path.join(SKILLS, "learn", "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        for needle in ("`kind`", "`agent`", "design feedback"):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)

    def test_learn_memory_folder_uses_main_checkout(self):
        # Claude Code keeps memory under the main checkout, also in a worktree.
        with open(os.path.join(SKILLS, "learn", "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("--git-common-dir", text)
        self.assertNotIn("replaced by `-`)", text)


if __name__ == "__main__":
    unittest.main()

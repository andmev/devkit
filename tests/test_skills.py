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

    def test_learn_memory_folder_uses_main_checkout(self):
        # Claude Code keeps memory under the main checkout, also in a worktree.
        with open(os.path.join(SKILLS, "learn", "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("--git-common-dir", text)
        self.assertNotIn("replaced by `-`)", text)


if __name__ == "__main__":
    unittest.main()

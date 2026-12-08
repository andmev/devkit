#!/usr/bin/env python3
"""Tests for the skills of the devkit-cloudflare plugin.

Run: python3 -m unittest discover -s plugins/devkit-cloudflare/hooks/tests -v
"""

import re
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2] / "skills"
EXPECTED = {"workers-environments", "d1-migrations", "dev-testing", "stack-rules"}
# skill -> keys of project.md that its Project facts block must name
KEYS = {
    "workers-environments": ["envs:", "deploy dev:", "deploy prod:", "rollback:", "dev branch:"],
    "d1-migrations": ["databases:", "migrations:", "envs:", "base branch:"],
    "dev-testing": ["dev site:", "tests targeted:", "envs:", "base branch:", "dev branch:"],
}
# A key used as `<key>` or `key:` outside the Project facts block must be in that block.
USED_KEYS = ["envs:", "base branch:", "dev branch:", "dev site:", "tests targeted:", "databases:",
             "migrations:", "deploy dev:", "deploy prod:", "rollback:"]
OLD_WORDS = re.compile(r"conveyor|eng-|(?<![-\w])kit\b", re.IGNORECASE)


def read(name: str) -> str:
    return (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")


def frontmatter(text: str) -> dict:
    m = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL)
    if not m:
        return {}
    out = {}
    for line in m.group(1).splitlines():
        key, _, val = line.partition(":")
        out[key.strip()] = val.strip().strip('"')
    return out


def body_without_notes(text: str) -> str:
    """Text without the frontmatter and without Source/Changed note paragraphs."""
    text = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.DOTALL)
    keep, skip = [], False
    for line in text.splitlines():
        if line.startswith(("Source:", "Sources:", "Changed:")):
            skip = True
        elif not line.strip():
            skip = False
        if not skip:
            keep.append(line)
    return "\n".join(keep)


class SkillsTest(unittest.TestCase):
    def test_four_skills_exist(self):
        found = {p.parent.name for p in SKILLS.glob("*/SKILL.md")}
        self.assertEqual(found, EXPECTED)

    def test_frontmatter(self):
        for name in EXPECTED:
            fm = frontmatter(read(name))
            self.assertEqual(fm.get("name"), name, name)
            self.assertTrue(fm.get("description"), name)

    def test_source_and_changed_notes(self):
        for name in EXPECTED:
            text = read(name)
            self.assertIn("andmev/dev-kit @ 74e6faf", text, name)
            self.assertIn("Changed:", text, name)

    def test_no_old_kit_words(self):
        for name in EXPECTED:
            hits = OLD_WORDS.findall(body_without_notes(read(name)))
            self.assertEqual(hits, [], name)
            self.assertNotIn("conveyor", frontmatter(read(name)).get("description", "").lower())

    def test_project_facts_block(self):
        for name, keys in KEYS.items():
            text = read(name)
            self.assertIn("## Project facts", text, name)
            block = text.split("## Project facts", 1)[1].split("\n## ", 1)[0]
            for key in keys:
                self.assertIn("`%s`" % key, block, "%s: %s" % (name, key))
            self.assertIn("ask the user once", block, name)

    def test_used_keys_are_listed(self):
        for name in KEYS:
            text = read(name)
            block = text.split("## Project facts", 1)[1].split("\n## ", 1)[0]
            rest = body_without_notes(text).replace(block, "")
            for key in USED_KEYS:
                used = "`%s`" % key in rest or "<%s>" % key[:-1] in rest
                if used:
                    self.assertIn("`%s`" % key, block, "%s uses %s" % (name, key))
            self.assertNotIn("`develop`", rest, name)

    def test_stack_rules_has_no_own_keys(self):
        text = read("stack-rules")
        self.assertIn("## Project facts", text)
        self.assertIn("no `project.md` keys of its own", text)

    def test_dev_testing_writes_no_repository_file(self):
        text = read("dev-testing")
        self.assertNotIn(".claude/rules/testing.md", text)
        self.assertIn("Do not write a file in the\nrepository", text)

    def test_stack_rules_lists_new_red_list_entries(self):
        text = read("stack-rules")
        for needle in ("wrangler rollback", "wrangler secret put|delete|bulk", "wrangler pages secret put|delete|bulk",
                       "time-travel restore"):
            self.assertIn(needle, text)
        self.assertNotIn("red_list_extra", body_without_notes(text))


if __name__ == "__main__":
    unittest.main()

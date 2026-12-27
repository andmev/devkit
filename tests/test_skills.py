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

    def read(self, *path):
        with open(os.path.join(SKILLS, *path), encoding="utf-8") as f:
            return " ".join(f.read().split())

    def test_ask_codex_names_the_large_plan_and_separate_limits(self):
        text = self.read("ask-codex", "SKILL.md")
        front, body = text.split("---")[1], text.split("---", 2)[2]
        self.assertIn("large plan (more than 3 tasks)", front)
        self.assertIn("A large plan (more than 3 tasks, also when it is not risky)", body)
        self.assertIn("2 rounds for the plan and 2 rounds for the diff", body)
        self.assertIn("runs/codex-plan-<YYYYMMDD-HHMMSS>.md", body)
        self.assertIn("Plan review:", body)

    def test_backlog_waits_with_task_issues_for_reviews_of_a_large_plan(self):
        for path in (("backlog", "SKILL.md"), ("backlog", "references", "types-and-order.md")):
            text = self.read(*path)
            with self.subTest(path=path):
                self.assertIn("task sub-issues", text)
                self.assertIn("large plan", text)
                self.assertIn("not reviewed", text)
        text = self.read("backlog", "SKILL.md")
        self.assertIn("The parent and its first sub-issue (research or plan) may exist before the plan", text)
        self.assertIn("also for tasks added to an existing parent", text)

    def test_backlog_has_inbox(self):
        with open(os.path.join(SKILLS, "backlog", "references", "files.md"), encoding="utf-8") as f:
            text = f.read()
        # Jev can append while the skill works: move the file first, never clear the live one.
        for needle in ("## Inbox", "inbox.jsonl", "inbox-<time>.jsonl", "## Public repository"):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)

    def test_backlog_uses_github_issues(self):
        with open(os.path.join(SKILLS, "backlog", "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        for needle in ("hasIssuesEnabled", "viewerPermission", "`needs-me`", "`in-progress`",
                       "`in-review`", "`priority:p2`", "--parent", "--blocked-by", "--body-file", "next.jq",
                       "references/files.md", "Fixes #N", "backlog: files", "gh search issues --author @me"):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)
        for line in text.splitlines():  # in a fork, gh without -R can take the upstream repository
            if line.startswith(("gh issue", "gh label")):
                self.assertIn("-R <owner>/<repo>", line)

    def test_backlog_next_fields_match_the_command(self):
        with open(os.path.join(SKILLS, "backlog", "SKILL.md"), encoding="utf-8") as f:
            line = next(x for x in f if x.startswith("gh issue list") and "next.jq" in x)
        with open(os.path.join(SKILLS, "backlog", "next.jq"), encoding="utf-8") as f:
            query = f.read()
        fields = line.split("--json ")[1].split()[0].split(",")
        self.assertEqual(sorted(fields), sorted(["number", "title", "url", "labels", "parent", "blockedBy", "subIssues"]))
        for field in fields:
            self.assertIn(field, query)

    def test_backlog_types_are_the_same_in_both_files(self):
        with open(os.path.join(SKILLS, "backlog", "references", "types-and-order.md"), encoding="utf-8") as f:
            text = f.read()
        table = re.findall(r"^\| `type:([a-z-]+)` \|.*\| [0-9A-F]{6} \|$", text, re.M)
        with open(os.path.join(SKILLS, "backlog", "SKILL.md"), encoding="utf-8") as f:
            row = next(x for x in f if x.startswith("| `type:*`"))
        self.assertEqual(table and sorted(table), sorted(re.findall(r"`([a-z-]+)`", row)))
        for line in text.splitlines():
            if line.lstrip().startswith("`gh issue"):
                self.assertIn("-R <owner>/<repo>", line)

    def test_descriptions_are_valid_yaml(self):
        # ": " or " #" in a value without quotes breaks the frontmatter, and the skill is not found.
        for name in os.listdir(SKILLS):
            with open(os.path.join(SKILLS, name, "SKILL.md"), encoding="utf-8") as f:
                for line in f.read().split("---")[1].strip().splitlines():
                    value = line.split(": ", 1)[1]
                    with self.subTest(skill=name):
                        self.assertTrue(value[0] in "\"'" or not re.search(r": | #", value), line[:60])

    def test_superpowers_questions_are_answered(self):
        with open(os.path.join(helpers.ROOT, "plugins", "devkit", "hooks", "devkit-context.md"), encoding="utf-8") as f:
            text = " ".join(f.read().split())
        for needle in ("do not show the finishing menu", "do not ask for the execution method", "never merge"):
            self.assertIn(needle, text)

    def test_learning_always_ends(self):
        def text(name):
            with open(os.path.join(SKILLS, name, "SKILL.md"), encoding="utf-8") as f:
                return " ".join(f.read().split())
        self.assertIn("continue with step 6", text("learn"))
        self.assertIn("the project of its `cwd`", text("learn"))
        self.assertIn("not reviewed after the last fixes", text("ask-codex"))

    def test_claims_end_when_the_user_must_answer(self):
        with open(os.path.join(SKILLS, "backlog", "SKILL.md"), encoding="utf-8") as f:
            text = " ".join(f.read().split())
        for needle in ("Released: waits for the user", "another session works on", "PR of the parent"):
            self.assertIn(needle, text)

    def test_plans_become_issues(self):
        with open(os.path.join(helpers.ROOT, "plugins", "devkit", "hooks", "devkit-context.md"), encoding="utf-8") as f:
            text = f.read()
        for needle in ("one sub-issue per task", "The user never asks for this", "until the parent is done"):
            self.assertIn(needle, text)
        with open(os.path.join(SKILLS, "backlog", "SKILL.md"), encoding="utf-8") as f:
            self.assertIn("## Work a parent to the end", f.read())

    def test_issues_wait_for_the_plan_review(self):
        with open(os.path.join(SKILLS, "backlog", "SKILL.md"), encoding="utf-8") as f:
            text = " ".join(f.read().split())
        self.assertIn("The task sub-issues wait: for a large plan (more than 3 tasks) until both plan reviews ran", text)

    def test_learn_knows_new_fields(self):
        with open(os.path.join(SKILLS, "learn", "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        for needle in ("`kind`", "`agent`", "design feedback"):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)

    def test_learn_fixes_the_cause_in_devkit(self):
        with open(os.path.join(SKILLS, "learn", "SKILL.md"), encoding="utf-8") as f:
            text = " ".join(f.read().split())
        for needle in ("kind `self`", "background subagent", "why did devkit let this mistake through",
                       "claude/learned", "Never merge", "never change the installed plugin"):
            self.assertIn(needle, text)

    def test_ready_needs_two_reviews(self):
        with open(os.path.join(helpers.ROOT, "plugins", "devkit", "hooks", "devkit-context.md"), encoding="utf-8") as f:
            text = " ".join(f.read().split())
        for needle in ('## Before you say "ready"', "two independent reviews", "not reviewed yet, do not merge",
                       "in every place of the project"):
            self.assertIn(needle, text)

    def test_learn_memory_folder_uses_main_checkout(self):
        # Claude Code keeps memory under the main checkout, also in a worktree.
        with open(os.path.join(SKILLS, "learn", "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("--git-common-dir", text)
        self.assertNotIn("replaced by `-`)", text)


if __name__ == "__main__":
    unittest.main()

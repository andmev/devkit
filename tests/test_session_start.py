import json
import os
import re
import subprocess
import sys
import unittest

from tests import helpers
from tests.helpers import make_repo, tempdir

SCRIPT = os.path.join(helpers.HOOKS, "session_start.py")


class SessionStartTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempdir(self)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(self.home, ".claude"))
        self.fb = os.path.join(self.tmp, "fb")
        os.makedirs(self.fb)
        self.repo = make_repo(self.tmp, remote="git@github.com:Owner/Repo.git")
        self.store = os.path.join(self.tmp, "dk", "projects", "github.com", "Owner", "Repo")

    def run_hook(self, stdin, copilot=False, rex_block=None, rex_on_path=True):
        env = {k: v for k, v in os.environ.items() if k not in ("COPILOT_CLI", "REX_BLOCK")}
        bin_dir = os.path.join(self.tmp, "bin")
        os.makedirs(bin_dir, exist_ok=True)
        env["PATH"] = os.path.dirname(sys.executable) + os.pathsep + "/usr/bin:/bin"
        if rex_on_path:  # a fake rex that fails: no real Rex server is used
            fake = os.path.join(bin_dir, "rex")
            with open(fake, "w") as f:
                f.write("#!/bin/sh\nexit 1\n")
            os.chmod(fake, 0o755)
            env["PATH"] = bin_dir + os.pathsep + env["PATH"]
        if rex_block:
            env["REX_BLOCK"] = rex_block
        env.update(DEVKIT_HOME=os.path.join(self.tmp, "dk"), DEVKIT_FEEDBACK_DIR=self.fb,
                   HOME=self.home)
        if copilot:
            env["COPILOT_CLI"] = "1"
        p = subprocess.run([sys.executable, SCRIPT], input=stdin, capture_output=True,
                           text=True, env=env, timeout=20)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stderr, "")
        return json.loads(p.stdout)

    def context(self, copilot=False, cwd=None, rex_block=None):
        out = self.run_hook(json.dumps({"cwd": cwd or self.repo}), copilot, rex_block)
        if copilot:
            return out["additionalContext"]
        return out["hookSpecificOutput"]["additionalContext"]

    def test_claude_output_shape(self):
        out = self.run_hook(json.dumps({"cwd": self.repo}))
        self.assertNotIn("additionalContext", out)
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")
        self.assertIn("devkit store: " + self.store, out["hookSpecificOutput"]["additionalContext"])

    def test_context_says_subagent_report_is_a_claim(self):
        ctx = " ".join(self.context().split())
        self.assertIn("says about its own work", ctx)
        self.assertIn("Do not give it to the user as a result before the independent review", ctx)
        self.assertIn("claimed by the subagent, not reviewed yet", ctx)

    def test_context_needs_two_reviews_of_a_large_plan_before_approval(self):
        ctx = " ".join(self.context().split())
        for part in (
            "Large plan (more than 3 tasks)",
            "## Before the user approves a plan",
            "plan not reviewed yet, do not approve",
            "make a parent issue and its first sub-issue: the research or the plan",
            "The task sub-issues wait for the approval, those of a large plan also for its reviews",
            "Only one reviewer possible? Say so; the user decides",
            "both reviews again and a new approval",
            "after round 2 a fresh Opus agent checks it, or say \"not reviewed after the last fixes\"",
            "the reviews of a large or risky plan come before it",
            "A risky and large plan: both rows apply",
        ):
            with self.subTest(part=part):
                self.assertIn(part, ctx)
        self.assertNotIn("a plan that becomes issues", ctx)
        section = ctx.split("## Before the user approves a plan")[1].split("## ")[0]
        self.assertIn("`devkit:ask-codex`", section)
        self.assertIn("a fresh Opus subagent", section)

    def test_longest_realistic_context_stays_below_the_limit(self):
        os.makedirs(os.path.join(self.store, "backlog"))
        with open(os.path.join(self.store, "backlog", "inbox.jsonl"), "w") as f:
            f.write('{"a": 1}\n')
        with open(os.path.join(self.fb, "unhappy.jsonl"), "w") as f:
            f.write(json.dumps({"id": "x", "ts": "2026-01-01T00:00:00", "text": "t"}) + "\n")
        ctx = self.context(rex_block="block:test")
        self.assertIn("## Rex\n", ctx)
        self.assertIn("problem(s) that the user reported wait in", ctx)
        # Paths of a real machine, not of the temporary folders of the test.
        ctx = ctx.replace(self.store, "/Users/someone/.devkit/projects/github.com/owner/repo").replace(
            self.fb, "/Users/someone/.claude/feedback").replace(
            os.path.dirname(helpers.HOOKS), "/Users/someone/.claude/plugins/cache/devkit/devkit/3.13.0")
        self.assertNotIn(helpers.ROOT, ctx)
        # Counted here: with the long test paths the hook would name only the path of the rules.
        ctx += "\n\n## Project rules (/Users/someone/.devkit/projects/github.com/owner/repo/rules.md)\n\n"
        ctx += (("- " + "A project rule of one hundred characters. " * 3)[:99] + "\n") * 10
        self.assertLess(len(ctx), 9900, "the session context must stay below 10,000 characters")

    def test_context_has_no_agent_limit(self):
        ctx = " ".join(self.context(rex_block="blk_1").split())
        for gone in ("At most 3 subagents", "limit of 3", "Never start an agent CLI"):
            self.assertNotIn(gone, ctx)
        self.assertIn("start as many agents as the work needs", ctx.lower())
        self.assertIn("one browser test run at a time", ctx)
        self.assertIn("Another `claude` or `codex` session is permitted", ctx)
        self.assertIn("the two reviews before \"ready\" run in this session", ctx)
        self.assertIn("Never start `copilot` in a pane", ctx)

    def test_context_says_defect_class_is_searched_and_fixed_everywhere(self):
        ctx = " ".join(self.context().split())
        for part in (
            '"must stay unchanged" only for output that you checked against its source',
            '"not proved, report each difference"',
            "Each implementer or reviewer brief says",
            "Report every defect class that you find, also one that you fixed. In protected output: report it, do not fix it.",
            "After any report of a defect class (subagent, Codex, test, yourself)",
            "search all that the same code or method read or made, old files and copies too, for the same class",
            "Fix each hit before the task is complete; do not only record it",
            "A class outside the task's own work or output: only record it (Store).",
        ):
            with self.subTest(part=part):
                self.assertIn(part, ctx)

    def test_context_says_brief_is_checked_against_design_and_fix_order_names_class(self):
        ctx = " ".join(self.context().split())
        for part in (
            "before you send the brief, check it against that file",
            "Each output field and each step that replaces earlier output",
            "must not drop or change earlier output without a sign",
            "A fix order names the whole class of failing input, not only the examples",
            "orders a test for each kind (short, empty, outdated too)",
            "A kind without a test is an open point with a reason, not done",
        ):
            with self.subTest(part=part):
                self.assertIn(part, ctx)

    def test_context_stays_below_the_cap_of_claude_code(self):
        # Over 10,000 characters Claude Code gives only a path and a preview:
        # https://code.claude.com/docs/en/hooks.md. The rest is room for the project's rules.md.
        self.assertLess(len(self.context(rex_block="b1")), 9200)

    def test_long_project_rules_do_not_push_the_context_over_the_cap(self):
        # Over the cap Claude Code keeps only a preview, so the devkit text itself is lost.
        for size, whole in ((5, True), (60, False)):
            with self.subTest(size=size):
                self.context()  # makes the store
                with open(os.path.join(self.store, "rules.md"), "w") as f:
                    f.write("# Project rules\n" + ("- " + "x" * 98 + "\n") * size)
                ctx = self.context(rex_block="b1")
                self.assertLess(len(ctx), 10000)
                self.assertIn("## Store", ctx)
                self.assertEqual("x" * 98 in ctx, whole)
                if not whole:
                    self.assertIn("read all of %s now" % os.path.join(self.store, "rules.md"), ctx)
        self.assertEqual(self.context(copilot=True).count("x" * 98), 60)  # no such cap there

    def test_rules_stay_whole_up_to_the_cap(self):
        self.context()  # makes the store
        path = os.path.join(self.store, "rules.md")
        with open(path, "w") as f:
            f.write("x")
        room = 10000 - len(self.context(rex_block="b1"))
        # Claude Code counts UTF-16 units: an emoji is two.
        for text, whole in (("x" * room, True), ("x" * (room + 1), False), ("x" * (room - 1) + "\U0001F680", False)):
            with self.subTest(end=text[-1], n=len(text)):
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
                self.assertEqual(text in self.context(rex_block="b1"), whole)

    def test_context_says_a_queued_order_checks_the_state_of_other_work(self):
        self.assertIn("A queued order says \"check if X has landed\", not \"X has landed\"",
                      " ".join(self.context().split()))

    def test_context_names_the_rex_server_rules(self):
        path = re.search(r"read `(\S+rex-servers\.md)`", self.context(rex_block="b1")).group(1)
        with open(path, encoding="utf-8") as f:
            self.assertIn("rex block call -b <block> ports", f.read())

    def test_no_rex_section_without_rex_block(self):
        for copilot in (False, True):
            with self.subTest(copilot=copilot):
                self.assertNotIn("## Rex", self.context(copilot=copilot))

    def test_claude_in_rex_gets_policy_without_location(self):
        # Rex's own SessionStart hook gives Claude Code the location; devkit adds the policy.
        ctx = self.context(rex_block="block:test")
        self.assertIn("## Rex\n", ctx)
        self.assertIn("codex-<topic>", ctx)
        self.assertNotIn("## Rex location", ctx)
        self.assertNotIn("agent-<task>", ctx)
        script = os.path.join(helpers.ROOT, "plugins", "devkit", "bin", "devkit-rex-run")
        self.assertIn('"%s"' % script, ctx)
        self.assertNotIn("{rex_run}", ctx)

    def test_no_rex_section_without_rex_command(self):
        out = self.run_hook(json.dumps({"cwd": self.repo}), rex_block="block:test",
                            rex_on_path=False)
        self.assertNotIn("## Rex", out["hookSpecificOutput"]["additionalContext"])

    def test_copilot_in_rex_with_rex_down_gets_policy_only(self):
        ctx = self.context(copilot=True, rex_block="block:test")
        self.assertIn("## Rex\n", ctx)
        self.assertNotIn("## Rex location", ctx)

    def test_rex_section_kept_without_store(self):
        plain = os.path.join(self.tmp, "plain")
        os.makedirs(plain)
        ctx = self.context(cwd=plain, rex_block="block:test")
        self.assertNotIn("## Store", ctx)
        self.assertIn("## Rex\n", ctx)

    def write_status(self, **row):
        with open(os.path.join(self.fb, "jev-status.json"), "w") as f:
            json.dump(row, f)

    def test_jev_no_key_warning(self):
        self.write_status(state="no_key", fails=1)
        self.assertIn("Jev is off on this machine: no TypeSafe API key", self.context())

    def test_jev_failing_warning_after_three(self):
        self.write_status(state="error", error="URLError: offline", fails=2)
        self.assertNotIn("Jev", self.context())
        self.write_status(state="error", error="URLError: offline", fails=3)
        self.assertIn("Jev failed on the last 3 prompts (URLError: offline)", self.context())

    def test_jev_ok_or_missing_status_is_silent(self):
        self.assertNotIn("Jev is off", self.context())
        self.write_status(state="ok", fails=0)
        self.assertNotIn("Jev", self.context())

    def test_issue_inbox_reminder(self):
        self.context()  # makes the store
        inbox = os.path.join(self.store, "backlog", "inbox.jsonl")
        with open(inbox, "w") as f:
            f.write('{"prompt": "a"}\n{"prompt": "b"}\n\n')
        ctx = self.context()
        self.assertIn("2 problem(s) that the user reported wait in " + inbox, ctx)
        self.assertIn("devkit:backlog", ctx)
        with open(inbox, "w") as f:
            f.write("")
        self.assertNotIn("problem(s) that the user reported", self.context())
        # A session stopped while it sorted the inbox: its lines still wait.
        with open(os.path.join(self.store, "backlog", "inbox-1530.jsonl"), "w") as f:
            f.write('{"prompt": "a"}\n')
        self.assertIn("1 problem(s) that the user reported wait in " + inbox, self.context())

    def test_copilot_output_shape(self):
        out = self.run_hook(json.dumps({"cwd": self.repo}), copilot=True)
        self.assertEqual(list(out), ["additionalContext"])
        self.assertIn("devkit store: " + self.store, out["additionalContext"])

    def test_rules_md_included(self):
        os.makedirs(self.store)
        with open(os.path.join(self.store, "rules.md"), "w") as f:
            f.write("- rule one.\n")
        self.assertIn("- rule one.", self.context())

    def test_claude_md_only_in_copilot(self):
        with open(os.path.join(self.home, ".claude", "CLAUDE.md"), "w") as f:
            f.write("USERRULE\n")
        self.assertIn("USERRULE", self.context(copilot=True))
        self.assertNotIn("USERRULE", self.context())

    def test_claude_md_cap(self):
        with open(os.path.join(self.home, ".claude", "CLAUDE.md"), "w") as f:
            f.write("x" * 50000)
        ctx = self.context(copilot=True)
        self.assertIn("x" * 40000, ctx)
        self.assertNotIn("x" * 40001, ctx)
        self.assertIn("[devkit: cut at 40000 characters]", ctx)

    def write_record(self):
        with open(os.path.join(self.fb, "unhappy.jsonl"), "w") as f:
            f.write(json.dumps({"ts": "2026-12-17T09:47:20", "prompt": "why a patch"}) + "\n")

    def resume_context(self, source, copilot=False):
        out = self.run_hook(json.dumps({"cwd": self.repo, "source": source}), copilot)
        return out["additionalContext"] if copilot else out["hookSpecificOutput"]["additionalContext"]

    def test_resume_gives_reminder_only(self):
        self.write_record()
        for source in ("resume", "fork"):
            with self.subTest(source=source):
                text = self.resume_context(source)
                self.assertIn("1 unhandled unhappy record", text)
                self.assertNotIn("devkit store:", text)

    def test_resume_tells_about_the_inbox(self):
        self.context()  # makes the store
        with open(os.path.join(self.store, "backlog", "inbox.jsonl"), "w") as f:
            f.write('{"prompt": "a"}\n')
        self.assertIn("1 problem(s)", self.resume_context("resume"))

    def test_resume_tells_that_jev_fails(self):
        with open(os.path.join(self.fb, "jev-status.json"), "w") as f:
            json.dump({"state": "error", "fails": 3, "error": "down"}, f)
        self.assertIn("Jev failed", self.resume_context("resume"))

    def test_resume_without_records_is_empty(self):
        self.assertEqual(self.resume_context("resume"), "")

    def test_copilot_resume_keeps_full_context(self):
        self.assertIn("devkit store: " + self.store, self.resume_context("resume", copilot=True))

    def test_hooks_json_matches_resume_and_fork(self):
        with open(os.path.join(helpers.HOOKS, "hooks.json")) as f:
            [group] = json.load(f)["hooks"]["SessionStart"]
        self.assertEqual(set(group["matcher"].split("|")),
                         {"startup", "clear", "compact", "resume", "fork"})

    def test_reminder_line(self):
        with open(os.path.join(self.fb, "unhappy.jsonl"), "w") as f:
            f.write(json.dumps({"ts": "2026-12-09T10:00:00", "prompt": "p"}) + "\n")
        self.assertIn("devkit: 1 unhandled unhappy record(s)", self.context())

    def test_bad_record_types_keep_context(self):
        with open(os.path.join(self.fb, "unhappy.jsonl"), "w") as f:
            f.write(json.dumps({"ts": None, "prompt": "x"}) + "\n")
        with open(os.path.join(self.fb, "handled.jsonl"), "w") as f:
            f.write(json.dumps({"id": ["a"]}) + "\n")
        ctx = self.context()
        self.assertIn("devkit store: " + self.store, ctx)
        self.assertIn("superpowers:subagent-driven-development", ctx)

    def test_cut_utf8_line_keeps_context(self):
        with open(os.path.join(self.fb, "unhappy.jsonl"), "wb") as f:
            f.write(b'{"ts": "2026-12-09T10:00:00", "prompt": "ok"}\n{"ts": "x", "prompt": "\xd0')
        ctx = self.context()
        self.assertIn("superpowers:subagent-driven-development", ctx)
        self.assertIn("devkit: 1 unhandled unhappy record(s)", ctx)

    def test_no_repo_prints_text_only(self):
        plain = os.path.join(self.tmp, "plain")
        os.makedirs(plain)
        ctx = self.context(cwd=plain)
        self.assertIn("superpowers:subagent-driven-development", ctx)
        self.assertNotIn("devkit store:", ctx)
        self.assertNotIn("{store}", ctx)
        self.assertNotIn("## Store", ctx)
        self.assertNotIn("record it with", ctx)

    def test_harness_error_still_prints_json(self):
        import io
        from unittest import mock
        import session_start
        out = io.StringIO()
        with mock.patch.object(session_start.lib, "harness", side_effect=RuntimeError), \
                mock.patch("sys.stdin", io.StringIO("{}")), mock.patch("sys.stdout", out):
            session_start.main()
        self.assertIn("hookSpecificOutput", json.loads(out.getvalue()))

    def test_bad_stdin(self):
        out = self.run_hook("not json")
        self.assertIn("hookSpecificOutput", out)


if __name__ == "__main__":
    unittest.main()

"""Tests for rules.py: one canonical rule set and the Claude renderer.

Every test uses a temporary HOME and a temporary DEVKIT_HOME. No test reads or writes the
real ~/.claude, ~/.devkit or a real project.
"""
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from _util import HOOKS, activate, make_repo, use_store, write
import rules

SCRIPT = os.path.join(HOOKS, "rules.py")

SETUP_LINE = ("- setup rules: `Bash(git push * develop*)` (deny), "
              "`Bash(git push * HEAD:develop*)` (deny), `Bash(gh pr merge*)` (deny), "
              "`Read(/.env*)` (deny), `Read(/**/.env*)` (deny), "
              "`Bash(git reset --hard*)` (ask), `Edit(/.claude/settings.local.json)` (deny)\n")

CLAUDE_MD = """# How to work on my projects

Each rule comes from a real mistake. The date says when.

1. **Language.** Use short sentences. (2026-12-06: long output wasted
   tokens.)
2. **Effort.** Use high effort.
3. **Force push.** Never force-push a shared branch. (2026-12-07: agent force-pushed main.)

Some trailing text.
"""


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def dump(data):
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def snapshot(root):
    """{relative path: bytes} of every file below root."""
    out = {}
    for d, _, files in os.walk(root):
        for name in files:
            p = os.path.join(d, name)
            with open(p, "rb") as f:
                out[os.path.relpath(p, root)] = f.read()
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.store = use_store(self)
        self.home = os.path.realpath(tempfile.mkdtemp(prefix="devkit-rules-home-"))
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        patch = mock.patch.dict(os.environ, {"HOME": self.home})
        patch.start()
        self.addCleanup(patch.stop)
        self.claude = os.path.join(self.home, ".claude")
        self.global_md = os.path.join(self.store, "rules", "global.md")

    def project(self, setup_line=SETUP_LINE, extra=""):
        repo = make_repo()
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        folder = activate(repo)
        with open(os.path.join(folder, "project.md"), "a") as f:
            f.write("- profile: work\n" + setup_line + extra)
        return repo, folder

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = rules.cli(list(argv))
        return code, out.getvalue(), err.getvalue()


class ParseTest(Base):
    def test_project_md_setup_and_learn_rules(self):
        repo, folder = self.project(extra="- learn rules: `Bash(rm -rf *)` (deny)\n")
        recs = rules.project_records(folder)
        pairs = [(r["kind"], r["match"]) for r in recs]
        self.assertEqual(pairs[:3], [("deny", "Bash(git push * develop*)"),
                                     ("deny", "Bash(git push * HEAD:develop*)"),
                                     ("deny", "Bash(gh pr merge*)")])
        self.assertIn(("ask", "Bash(git reset --hard*)"), pairs)
        self.assertIn(("deny", "Bash(rm -rf *)"), pairs)
        self.assertTrue(all(r["scope"] == "project" for r in recs))

    def test_missing_files_give_no_records(self):
        self.assertEqual(rules.project_records(os.path.join(self.store, "none")), [])
        self.assertEqual(rules.global_records(), [])

    def test_global_md(self):
        write(self.global_md, "# devkit global rules\n\n## Permissions\n"
              "- deny: `Bash(git push --force *)` (2026-12-07: agent force-pushed main.)\n"
              "- ask: `Bash(npm publish*)`\n\n## Guards\n"
              "- guard: `Bash` `devkit-guard-push.sh` (2026-12-07: push to main.)\n\n"
              "## Lines\n- **Force push.** Never force-push. (2026-12-07: agent force-pushed main.)\n")
        recs = rules.global_records()
        self.assertEqual(recs[0], {"scope": "global", "kind": "deny",
                                   "match": "Bash(git push --force *)", "date": "2026-12-07",
                                   "cause": "agent force-pushed main"})
        self.assertEqual((recs[1]["kind"], recs[1]["date"]), ("ask", None))
        self.assertEqual((recs[2]["kind"], recs[2]["match"], recs[2]["script"]),
                         ("guard", "Bash", "devkit-guard-push.sh"))
        self.assertEqual(recs[3]["kind"], "line")
        self.assertEqual(recs[3]["match"],
                         "**Force push.** Never force-push. (2026-12-07: agent force-pushed main.)")
        self.assertEqual(recs[3]["date"], "2026-12-07")

    def test_stricter_wins(self):
        recs = [{"scope": "global", "kind": "ask", "match": "X", "date": None, "cause": None},
                {"scope": "global", "kind": "deny", "match": "X", "date": None, "cause": None},
                {"scope": "global", "kind": "allow", "match": "Y", "date": None, "cause": None},
                {"scope": "global", "kind": "ask", "match": "Y", "date": None, "cause": None}]
        merged = rules.strictest(recs)
        self.assertEqual([(r["kind"], r["match"]) for r in merged], [("deny", "X"), ("ask", "Y")])


class AddTest(Base):
    def test_add_global_deny_line_guard(self):
        rules.add_global({"kind": "deny", "match": "Bash(git push --force *)",
                          "date": "2026-12-07", "cause": "agent force-pushed main"})
        rules.add_global({"kind": "line", "match": "**Force push.** Never force-push. "
                          "(2026-12-07: agent force-pushed main.)"})
        write(os.path.join(self.store, "rules", "guards", "devkit-guard-x.sh"), "#!/bin/sh\nexit 0\n")
        rules.add_global({"kind": "guard", "match": "Bash", "script": "devkit-guard-x.sh"})
        text = read(self.global_md)
        self.assertIn("- deny: `Bash(git push --force *)` (2026-12-07: agent force-pushed main.)\n",
                      text)
        self.assertIn("- guard: `Bash` `devkit-guard-x.sh`\n", text)
        kinds = [r["kind"] for r in rules.global_records()]
        self.assertEqual(kinds, ["deny", "guard", "line"])

    def test_add_is_idempotent_and_never_weaker(self):
        rec = {"kind": "deny", "match": "Bash(x*)"}
        self.assertTrue(rules.add_global(rec))
        before = read(self.global_md)
        self.assertFalse(rules.add_global(rec))
        self.assertFalse(rules.add_global({"kind": "ask", "match": "Bash(x*)"}))
        self.assertEqual(read(self.global_md), before)

    def test_add_stricter_keeps_old_line(self):
        rules.add_global({"kind": "ask", "match": "Bash(y*)"})
        self.assertTrue(rules.add_global({"kind": "deny", "match": "Bash(y*)"}))
        text = read(self.global_md)
        self.assertIn("- ask: `Bash(y*)`", text)            # never deleted
        merged = rules.strictest(rules.global_records())
        self.assertEqual([(r["kind"], r["match"]) for r in merged], [("deny", "Bash(y*)")])

    def test_add_guard_needs_script(self):
        with self.assertRaises(rules.RulesError):
            rules.add_global({"kind": "guard", "match": "Bash", "script": "devkit-guard-none.sh"})
        with self.assertRaises(rules.RulesError):
            rules.add_global({"kind": "guard", "match": "Bash", "script": "../evil.sh"})

    def test_add_project_learn_rule(self):
        repo, folder = self.project()
        before = read(os.path.join(folder, "project.md"))
        self.assertTrue(rules.add_project(folder, {"kind": "deny", "match": "Bash(rm -rf *)"}))
        self.assertTrue(rules.add_project(folder, {"kind": "deny", "match": "Bash(dd *)"}))
        self.assertFalse(rules.add_project(folder, {"kind": "ask", "match": "Bash(gh pr merge*)"}))
        text = read(os.path.join(folder, "project.md"))
        self.assertTrue(text.startswith(before))
        self.assertIn("- learn rules: `Bash(rm -rf *)` (deny), `Bash(dd *)` (deny)\n", text)


class ClaudeProjectTest(Base):
    def settings(self, repo):
        return os.path.join(repo, ".claude", "settings.local.json")

    def test_fresh_file_equals_setup_output(self):
        repo, folder = self.project()
        rules.apply("claude", "project", project=repo)
        # What setup step 5.4 writes today: the rules of the setup rules line, by list.
        expected = {"permissions": {
            "deny": ["Bash(git push * develop*)", "Bash(git push * HEAD:develop*)",
                     "Bash(gh pr merge*)", "Read(/.env*)", "Read(/**/.env*)",
                     "Edit(/.claude/settings.local.json)"],
            "ask": ["Bash(git reset --hard*)"]}}
        self.assertEqual(read(self.settings(repo)), dump(expected))
        self.assertFalse(os.path.exists(os.path.join(folder, "backups")))

    def test_existing_user_rules_and_keys_kept(self):
        repo, folder = self.project()
        old = {"model": "x", "permissions": {"deny": ["Bash(curl *)", "Read(/.env*)"],
                                            "allow": ["Bash(gh pr merge*)"],
                                            "defaultMode": "plan"},
               "hooks": {"Stop": []}}
        write(self.settings(repo), json.dumps(old))
        rules.apply("claude", "project", project=repo)
        new = read_json(self.settings(repo))
        self.assertEqual(new["model"], "x")
        self.assertEqual(new["hooks"], {"Stop": []})
        self.assertEqual(new["permissions"]["defaultMode"], "plan")
        self.assertEqual(new["permissions"]["allow"], ["Bash(gh pr merge*)"])  # deny wins in Claude
        deny = new["permissions"]["deny"]
        self.assertEqual(deny[:2], ["Bash(curl *)", "Read(/.env*)"])
        self.assertEqual(deny.count("Read(/.env*)"), 1)
        self.assertIn("Bash(gh pr merge*)", deny)
        # backup of the old file in the store, not in the repository
        backups = os.listdir(os.path.join(folder, "backups"))
        self.assertEqual(len(backups), 1)
        self.assertTrue(backups[0].startswith("settings.local.json.bak-"))
        self.assertEqual(json.loads(read(os.path.join(folder, "backups", backups[0]))), old)
        self.assertEqual(sorted(os.listdir(os.path.join(repo, ".claude"))), ["settings.local.json"])

    def test_never_weaker(self):
        repo, folder = self.project()
        write(self.settings(repo), json.dumps({"permissions": {"deny": ["Bash(git reset --hard*)"]}}))
        rules.apply("claude", "project", project=repo)
        perms = read_json(self.settings(repo))["permissions"]
        self.assertIn("Bash(git reset --hard*)", perms["deny"])
        self.assertNotIn("ask", perms)

    def test_second_apply_changes_nothing(self):
        repo, folder = self.project()
        rules.apply("claude", "project", project=repo)
        before = snapshot(repo), snapshot(folder)
        changes = rules.apply("claude", "project", project=repo)
        self.assertEqual(changes, [])
        self.assertEqual((snapshot(repo), snapshot(folder)), before)

    def test_rerun_retires_previous_setup_rules_only(self):
        repo, folder = self.project()
        old_value = ("`Bash(git push * develop*)` (deny), `Bash(npm run deploy*)` (deny), "
                     "`Bash(git reset --hard*)` (deny), `Edit(/.claude/settings.local.json)` (deny)")
        write(self.settings(repo), json.dumps({"permissions": {
            "deny": ["Bash(curl *)", "Bash(git push * develop*)", "Bash(npm run deploy*)",
                     "Bash(git reset --hard*)", "Edit(/.claude/settings.local.json)",
                     "Write(/.claude/settings.local.json)"]}}))
        rules.apply("claude", "project", project=repo, previous=old_value)
        perms = read_json(self.settings(repo))["permissions"]
        self.assertIn("Bash(curl *)", perms["deny"])                  # user rule kept
        self.assertNotIn("Bash(npm run deploy*)", perms["deny"])      # old setup rule gone
        self.assertNotIn("Write(/.claude/settings.local.json)", perms["deny"])
        self.assertIn("Edit(/.claude/settings.local.json)", perms["deny"])
        self.assertNotIn("Bash(git reset --hard*)", perms["deny"])    # moved deny -> ask
        self.assertEqual(perms["ask"], ["Bash(git reset --hard*)"])

    def test_no_previous_no_delete(self):
        repo, folder = self.project()
        write(self.settings(repo), json.dumps({"permissions": {
            "deny": ["Bash(npm run deploy*)", "Write(/.claude/settings.local.json)"]}}))
        rules.apply("claude", "project", project=repo)
        deny = read_json(self.settings(repo))["permissions"]["deny"]
        self.assertIn("Bash(npm run deploy*)", deny)
        self.assertIn("Write(/.claude/settings.local.json)", deny)

    def test_malformed_json_changes_nothing(self):
        repo, folder = self.project()
        write(self.settings(repo), "{not json")
        before = snapshot(repo), snapshot(folder)
        with self.assertRaises(rules.RulesError):
            rules.apply("claude", "project", project=repo)
        self.assertEqual((snapshot(repo), snapshot(folder)), before)

    def test_inactive_project_is_an_error(self):
        repo = make_repo()
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        with self.assertRaises(rules.RulesError):
            rules.apply("claude", "project", project=repo)

    def test_learn_project_rule_reaches_settings(self):
        repo, folder = self.project()
        rules.apply("claude", "project", project=repo)
        rules.add_project(folder, {"kind": "deny", "match": "Bash(rm -rf *)"})
        rules.apply("claude", "project", project=repo)
        self.assertEqual(read_json(self.settings(repo))["permissions"]["deny"][-1], "Bash(rm -rf *)")


class ClaudeGlobalTest(Base):
    def settings(self):
        return os.path.join(self.claude, "settings.json")

    def add_guard(self, name="devkit-guard-push.sh", body="#!/bin/sh\nexit 2\n"):
        write(os.path.join(self.store, "rules", "guards", name), body)
        rules.add_global({"kind": "guard", "match": "Bash", "script": name})

    def test_deny_rule_like_learn(self):
        write(self.settings(), dump({"enabledPlugins": {"a": True},
                                     "permissions": {"deny": ["Bash(sudo *)"]}}))
        rules.add_global({"kind": "deny", "match": "Bash(git push --force *)",
                          "date": "2026-12-07", "cause": "agent force-pushed main"})
        rules.apply("claude", "global")
        # learn today: load, append to permissions.deny, dump
        self.assertEqual(read(self.settings()), dump({"enabledPlugins": {"a": True},
                         "permissions": {"deny": ["Bash(sudo *)", "Bash(git push --force *)"]}}))
        backups = [n for n in os.listdir(self.claude) if n.startswith("settings.json.bak-")]
        self.assertEqual(len(backups), 1)

    def test_no_settings_file(self):
        rules.add_global({"kind": "ask", "match": "Bash(npm publish*)"})
        rules.apply("claude", "global")
        self.assertEqual(read_json(self.settings()), {"permissions": {"ask": ["Bash(npm publish*)"]}})
        self.assertEqual(os.listdir(self.claude), ["settings.json"])  # no backup: no old file

    def test_guard_hook_entry(self):
        user_hook = {"matcher": "Edit", "hooks": [{"type": "command", "command": "/x/y.sh"}]}
        write(self.settings(), dump({"hooks": {"PreToolUse": [user_hook]}}))
        self.add_guard()
        rules.apply("claude", "global")
        script = os.path.join(self.claude, "hooks", "devkit-guard-push.sh")
        self.assertEqual(read(script), "#!/bin/sh\nexit 2\n")
        self.assertTrue(os.stat(script).st_mode & stat.S_IXUSR)
        pre = read_json(self.settings())["hooks"]["PreToolUse"]
        self.assertEqual(pre, [user_hook, {"matcher": "Bash", "hooks": [
            {"type": "command", "command": script}]}])
        self.assertEqual(rules.apply("claude", "global"), [])

    def test_guard_existing_entry_with_tilde_is_kept(self):
        entry = {"matcher": "Bash", "hooks": [
            {"type": "command", "command": "~/.claude/hooks/devkit-guard-push.sh"}]}
        write(self.settings(), dump({"hooks": {"PreToolUse": [entry]}}))
        write(os.path.join(self.claude, "hooks", "devkit-guard-push.sh"), "#!/bin/sh\nexit 2\n")
        self.add_guard()
        self.assertEqual(rules.apply("claude", "global"), [])

    def test_guard_script_never_overwritten(self):
        write(os.path.join(self.claude, "hooks", "devkit-guard-push.sh"), "#!/bin/sh\n# user\n")
        self.add_guard()
        before = snapshot(self.claude)
        with self.assertRaises(rules.RulesError):
            rules.apply("claude", "global")
        self.assertEqual(snapshot(self.claude), before)

    def test_async_or_other_script_is_not_the_guard(self):
        other = {"matcher": "Bash", "hooks": [
            {"type": "command", "command": "/elsewhere/devkit-guard-push.sh"},
            {"type": "command", "async": True,
             "command": os.path.join(self.claude, "hooks", "devkit-guard-push.sh")}]}
        write(self.settings(), dump({"hooks": {"PreToolUse": [other]}}))
        self.add_guard()
        rules.apply("claude", "global")
        self.assertEqual(len(read_json(self.settings())["hooks"]["PreToolUse"]), 2)

    def test_nan_is_malformed(self):
        write(self.settings(), '{"x": NaN}')
        rules.add_global({"kind": "deny", "match": "Bash(x*)"})
        with self.assertRaises(rules.RulesError):
            rules.apply("claude", "global")

    def test_backup_never_overwritten(self):
        write(self.settings(), dump({}))
        rules.add_global({"kind": "deny", "match": "Bash(a*)"})
        rules.apply("claude", "global")
        rules.add_global({"kind": "deny", "match": "Bash(b*)"})
        rules.apply("claude", "global")
        backups = sorted(n for n in os.listdir(self.claude) if ".bak-" in n)
        self.assertEqual(len(backups), 2)

    def test_stale_target_stops(self):
        rules.add_global({"kind": "deny", "match": "Bash(a*)"})
        changes = rules.plan("claude", "global")
        write(self.settings(), dump({"user": 1}))
        with self.assertRaises(rules.RulesError):
            rules._write_all(changes)
        self.assertEqual(read_json(self.settings()), {"user": 1})

    def test_line_appended_in_file_style(self):
        write(os.path.join(self.claude, "CLAUDE.md"), CLAUDE_MD)
        rules.add_global({"kind": "line", "match": "**Tests.** Run only changed tests. "
                          "(2026-12-08: full suite ran.)"})
        rules.apply("claude", "global")
        text = read(os.path.join(self.claude, "CLAUDE.md"))
        self.assertEqual(text, CLAUDE_MD.replace(
            "agent force-pushed main.)\n",
            "agent force-pushed main.)\n4. **Tests.** Run only changed tests. "
            "(2026-12-08: full suite ran.)\n"))
        self.assertTrue(any(n.startswith("CLAUDE.md.bak-") for n in os.listdir(self.claude)))

    def test_existing_wrapped_line_not_added(self):
        write(os.path.join(self.claude, "CLAUDE.md"), CLAUDE_MD)
        rules.add_global({"kind": "line", "match": "**Language.** Use short sentences. "
                          "(2026-12-06: long output wasted tokens.)"})
        self.assertEqual(rules.apply("claude", "global"), [])
        self.assertEqual(read(os.path.join(self.claude, "CLAUDE.md")), CLAUDE_MD)

    def test_line_without_claude_md(self):
        rules.add_global({"kind": "line", "match": "**A.** Do a. (2026-12-08: b.)"})
        rules.apply("claude", "global")
        self.assertEqual(read(os.path.join(self.claude, "CLAUDE.md")),
                         "- **A.** Do a. (2026-12-08: b.)\n")

    def test_malformed_global_settings_changes_nothing(self):
        write(self.settings(), "[1,")
        write(os.path.join(self.claude, "CLAUDE.md"), CLAUDE_MD)
        rules.add_global({"kind": "deny", "match": "Bash(x*)"})
        rules.add_global({"kind": "line", "match": "**N.** New. (2026-12-08: c.)"})
        before = snapshot(self.claude)
        with self.assertRaises(rules.RulesError):
            rules.apply("claude", "global")
        self.assertEqual(snapshot(self.claude), before)

    def test_no_temp_files_left(self):
        rules.add_global({"kind": "deny", "match": "Bash(x*)"})
        rules.apply("claude", "global")
        self.assertEqual(os.listdir(self.claude), ["settings.json"])

    def test_global_apply_does_not_touch_project(self):
        repo, folder = self.project()
        rules.add_global({"kind": "deny", "match": "Bash(x*)"})
        rules.apply("claude", "global")
        self.assertFalse(os.path.exists(os.path.join(repo, ".claude")))


class MigrateTest(Base):
    def fixture(self):
        settings = {"enabledPlugins": {"a": True},
                    "permissions": {"deny": ["Bash(git push --force *)", "Bash(sudo *)"],
                                    "ask": ["Bash(npm publish*)"], "allow": ["Bash(ls *)"]},
                    "hooks": {"PreToolUse": [
                        {"matcher": "Bash", "hooks": [{"type": "command",
                         "command": "~/.claude/hooks/devkit-guard-push.sh"}]},
                        {"matcher": "Edit", "hooks": [{"type": "command", "command": "/x/user.sh"}]}]}}
        write(os.path.join(self.claude, "settings.json"), json.dumps(settings, indent=4))
        write(os.path.join(self.claude, "hooks", "devkit-guard-push.sh"), "#!/bin/sh\nexit 2\n")
        write(os.path.join(self.claude, "CLAUDE.md"), CLAUDE_MD)

    def test_migrate_imports_without_changing_claude(self):
        self.fixture()
        before = snapshot(self.claude)
        rules.migrate("claude")
        self.assertEqual(snapshot(self.claude), before)
        recs = rules.global_records()
        pairs = [(r["kind"], r["match"]) for r in recs]
        self.assertIn(("deny", "Bash(git push --force *)"), pairs)
        self.assertIn(("deny", "Bash(sudo *)"), pairs)
        self.assertIn(("ask", "Bash(npm publish*)"), pairs)
        self.assertNotIn(("allow", "Bash(ls *)"), pairs)            # allow rules stay Claude-only
        self.assertIn(("guard", "Bash"), pairs)
        self.assertEqual(read(os.path.join(self.store, "rules", "guards", "devkit-guard-push.sh")),
                         "#!/bin/sh\nexit 2\n")
        lines = [r["match"] for r in recs if r["kind"] == "line"]
        self.assertEqual(lines, [
            "**Language.** Use short sentences. (2026-12-06: long output wasted tokens.)",
            "**Force push.** Never force-push a shared branch. (2026-12-07: agent force-pushed main.)"])
        # Rendering the imported rules changes no Claude file.
        self.assertEqual(rules.apply("claude", "global"), [])
        self.assertEqual(snapshot(self.claude), before)

    def test_migrate_twice_adds_nothing(self):
        self.fixture()
        rules.migrate("claude")
        text = read(self.global_md)
        rules.migrate("claude")
        self.assertEqual(read(self.global_md), text)

    def test_migrate_malformed_settings(self):
        write(os.path.join(self.claude, "settings.json"), "{")
        with self.assertRaises(rules.RulesError):
            rules.migrate("claude")
        self.assertFalse(os.path.exists(self.global_md))


class CliTest(Base):
    def test_unknown_harness(self):
        code, out, err = self.run_cli("apply", "--harness", "vim")
        self.assertEqual(code, 2)
        self.assertIn("harness", err)

    def test_apply_and_dry_run(self):
        repo, folder = self.project()
        code, out, err = self.run_cli("apply", "--harness", "claude", "--scope", "project",
                                      "--project", repo, "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn('"Bash(gh pr merge*)"', out)
        self.assertFalse(os.path.exists(os.path.join(repo, ".claude")))
        code, out, err = self.run_cli("apply", "--harness", "claude", "--scope", "project",
                                      "--project", repo)
        self.assertEqual(code, 0, err)
        self.assertIn("settings.local.json", out)
        code, out, err = self.run_cli("apply", "--harness", "claude", "--scope", "project",
                                      "--project", repo)
        self.assertIn("no change", out)

    def test_malformed_gives_exit_1(self):
        repo, folder = self.project()
        write(os.path.join(repo, ".claude", "settings.local.json"), "{")
        code, out, err = self.run_cli("apply", "--harness", "claude", "--scope", "project",
                                      "--project", repo)
        self.assertEqual(code, 1)
        self.assertIn("not valid JSON", err)

    def test_add_cli(self):
        code, out, err = self.run_cli("add", "--scope", "global", "--kind", "deny",
                                      "--match", "Bash(x*)", "--date", "2026-12-08",
                                      "--cause", "c")
        self.assertEqual(code, 0, err)
        self.assertIn("- deny: `Bash(x*)` (2026-12-08: c.)", read(self.global_md))

    def test_script_runs_on_system_python(self):
        """The CLI runs as a script (python3, no package import tricks)."""
        repo, folder = self.project()
        env = dict(os.environ)
        r = subprocess.run([sys.executable, SCRIPT, "apply", "--harness", "claude", "--scope",
                            "project", "--project", repo], capture_output=True, text=True,
                           env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.isfile(os.path.join(repo, ".claude", "settings.local.json")))


if __name__ == "__main__":
    unittest.main()

"""Tests for rules.py: one canonical rule set, the Claude plan, the Kiro and OpenCode renderers.

Every test uses a temporary HOME and a temporary DEVKIT_HOME. No test reads or writes the
real ~/.claude, ~/.kiro, ~/.config/opencode, ~/.devkit or a real project (Kiro tests use a
temporary KIRO_HOME, OpenCode tests a temporary XDG_CONFIG_HOME).
rules.py never writes a Claude Code file: agent_apply() makes the planned Claude changes the
way the agent does with the Edit and Write tools.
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
import devkitlib
import rules

SCRIPT = os.path.join(HOOKS, "rules.py")
# Kiro built-in tool IDs that change files or run commands, with the devkit names a guard
# must see for each. Source (2026-12-08): https://kiro.dev/docs/tools/ (catalog, surface
# table, `write` tag: fs_write, fs_append, str_replace, delete_file, code; `shell` tag:
# execute_bash/execute_pwsh, IDE control_bash_process/control_pwsh_process; createHook) and
# https://kiro.dev/docs/tools/code-intelligence/ (`code`: AST pattern rewrite, LSP rename).
# A new writing tool in the docs goes here first; the test then fails until KIRO_TOOLS has it.
KIRO_WRITING_TOOLS = {
    "fs_write": ("Write",),
    "fs_append": ("Write", "Edit"),
    "str_replace": ("Edit", "MultiEdit"),
    "delete_file": ("Write", "Edit"),
    "code": ("Write", "Edit", "MultiEdit", "Read"),
    "createHook": ("Write",),
    "execute_bash": ("Bash",),
    "execute_pwsh": ("Bash",),
    "control_bash_process": ("Bash",),
    "control_pwsh_process": ("Bash",),
}
# The Kiro hook matcher of a Bash guard (rules.KIRO_TOOLS).
BASH_IDS = "execute_bash|execute_pwsh|control_bash_process|control_pwsh_process"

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


def agent_apply(changes):
    """Make the planned Claude changes like the Edit tool (old_string must occur once) and the
    Write tool do."""
    for c in changes:
        if not c.by_agent:
            continue
        st = rules.agent_step(c)
        path = st["path"]
        if st["action"] == "create":
            assert not os.path.lexists(path), path
            write(path, st["content"])
        elif st["action"] == "write":
            write(path, st["content"])
        else:
            text = read(path)
            assert text.count(st["old_string"]) == 1, (path, st["old_string"])
            with open(path, "w", encoding="utf-8") as f:
                f.write(text.replace(st["old_string"], st["new_string"]))
        if st["executable"]:
            os.chmod(path, 0o755)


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
        # OpenCode: a temporary XDG_CONFIG_HOME and no OPENCODE_CONFIG_DIR (patch.dict restores
        # the whole environment on stop).
        patch = mock.patch.dict(os.environ, {"HOME": self.home, "XDG_CONFIG_HOME":
                                             os.path.join(self.home, "xdg-config")})
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("OPENCODE_CONFIG_DIR", None)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        self.claude = os.path.join(self.home, ".claude")
        self.global_md = os.path.join(self.store, "rules", "global.md")

    def project(self, setup_line=SETUP_LINE, extra=""):
        repo = make_repo()
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        folder = activate(repo)
        with open(os.path.join(folder, "project.md"), "a") as f:
            f.write("- profile: work\n" + setup_line + extra)
        return repo, folder

    def capply(self, scope="all", project="", previous=None):
        """rules.apply for Claude (writes nothing), then the agent's Edit and Write calls."""
        changes = rules.apply("claude", scope, project=project, previous=previous)
        agent_apply(changes)
        return changes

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
        [change] = rules.apply("claude", "project", project=repo)
        self.assertFalse(os.path.exists(self.settings(repo)))         # rules.py wrote nothing
        self.assertEqual(rules.agent_step(change)["action"], "create")
        agent_apply([change])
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
        self.capply("project", project=repo)
        new = read_json(self.settings(repo))
        self.assertEqual(new["model"], "x")
        self.assertEqual(new["hooks"], {"Stop": []})
        self.assertEqual(new["permissions"]["defaultMode"], "plan")
        self.assertEqual(new["permissions"]["allow"], ["Bash(gh pr merge*)"])  # deny wins in Claude
        deny = new["permissions"]["deny"]
        self.assertEqual(deny[:2], ["Bash(curl *)", "Read(/.env*)"])
        self.assertEqual(deny.count("Read(/.env*)"), 1)
        self.assertIn("Bash(gh pr merge*)", deny)
        # no backup: not in the store (Python never writes there), not in the repository
        self.assertFalse(os.path.exists(os.path.join(folder, "backups")))
        self.assertEqual(sorted(os.listdir(os.path.join(repo, ".claude"))), ["settings.local.json"])

    def test_never_weaker(self):
        repo, folder = self.project()
        write(self.settings(repo), json.dumps({"permissions": {"deny": ["Bash(git reset --hard*)"]}}))
        self.capply("project", project=repo)
        perms = read_json(self.settings(repo))["permissions"]
        self.assertIn("Bash(git reset --hard*)", perms["deny"])
        self.assertNotIn("ask", perms)

    def test_second_apply_changes_nothing(self):
        repo, folder = self.project()
        self.capply("project", project=repo)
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
        # rules.py writes nothing; the plan names each rule to add or remove (the report
        # when the self-protect rule blocks the agent's Edit call).
        before = snapshot(repo), snapshot(folder)
        [change] = rules.apply("claude", "project", project=repo, previous=old_value)
        self.assertEqual((snapshot(repo), snapshot(folder)), before)
        self.assertIn('remove from permissions.deny: "Bash(npm run deploy*)"', change.notes)
        self.assertIn('add to permissions.ask: "Bash(git reset --hard*)"', change.notes)
        self.assertIn('add to permissions.deny: "Bash(gh pr merge*)"', change.notes)
        agent_apply([change])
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
        self.capply("project", project=repo)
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
        self.capply("project", project=repo)
        rules.add_project(folder, {"kind": "deny", "match": "Bash(rm -rf *)"})
        # rules.py prints the exact Edit call for the agent and writes nothing.
        before = read(self.settings(repo))
        code, out, err = self.run_cli("apply", "--harness", "claude", "--scope", "project",
                                      "--project", repo)
        self.assertEqual(code, 0, err)
        self.assertIn("claude plan: 1 change(s)", out)
        self.assertIn("== claude edit 1/1: %s ==" % self.settings(repo), out)
        self.assertIn('add to permissions.deny: "Bash(rm -rf *)"', out)
        self.assertIn("--- old_string ---", out)
        self.assertIn("--- new_string ---", out)
        self.assertEqual(read(self.settings(repo)), before)
        self.capply("project", project=repo)
        self.assertEqual(read_json(self.settings(repo))["permissions"]["deny"][-1],
                         "Bash(rm -rf *)")

    def test_existing_file_gets_a_small_edit(self):
        repo, folder = self.project(setup_line="- setup rules: `Bash(gh pr merge*)` (deny)\n")
        write(self.settings(repo), dump({"model": "x", "permissions": {"deny": ["Bash(curl *)"]}}))
        [change] = rules.apply("claude", "project", project=repo)
        step = rules.agent_step(change)
        self.assertEqual(step["action"], "edit")
        self.assertEqual(step["old_string"], '      "Bash(curl *)"')
        self.assertEqual(step["new_string"], '      "Bash(curl *)",\n      "Bash(gh pr merge*)"')
        agent_apply([change])
        self.assertEqual(read_json(self.settings(repo))["permissions"]["deny"],
                         ["Bash(curl *)", "Bash(gh pr merge*)"])

    def test_no_change_gives_no_plan(self):
        repo, folder = self.project()
        self.capply("project", project=repo)
        self.assertEqual(rules.apply("claude", "project", project=repo), [])


class LockTest(Base):
    """Two writers: the check and the write run under one lock, so the second writer sees
    the change of the first and stops; no rule is lost silently."""

    def test_concurrent_writers_never_lose_a_rule(self):
        path = os.path.join(self.store, "target.txt")
        write(path, "base\n")
        script = (
            "import os, sys, time\n"
            "sys.path.insert(0, %r)\n"
            "import rules\n"
            "path, tag = sys.argv[1], sys.argv[2]\n"
            "old = open(path, 'rb').read()\n"
            "rules._read_bytes_orig = rules._read_bytes\n"
            "def slow(p):\n"
            "    data = rules._read_bytes_orig(p)\n"
            "    time.sleep(0.5)\n"
            "    return data\n"
            "rules._read_bytes = slow\n"
            "try:\n"
            "    rules._write_all([rules.Change(path, old, old + tag.encode() + b'\\n', None)])\n"
            "except rules.RulesError:\n"
            "    sys.exit(1)\n" % os.path.dirname(rules.__file__))
        procs = [subprocess.Popen([sys.executable, "-c", script, path, tag],
                                  stdin=subprocess.DEVNULL, env=dict(os.environ))
                 for tag in ("A", "B")]
        codes = sorted(p.wait(timeout=30) for p in procs)
        self.assertEqual(codes, [0, 1])                # one wrote, one stopped
        text = read(path)
        self.assertTrue(text in ("base\nA\n", "base\nB\n"), text)

    def test_lock_file_is_in_the_store(self):
        path = os.path.join(self.store, "t.txt")
        rules._write_all([rules.Change(path, None, b"x\n", None)])
        self.assertTrue(os.path.isfile(os.path.join(self.store, "rules", ".write.lock")))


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
        self.capply("global")
        # learn today: load, append to permissions.deny, dump
        self.assertEqual(read(self.settings()), dump({"enabledPlugins": {"a": True},
                         "permissions": {"deny": ["Bash(sudo *)", "Bash(git push --force *)"]}}))
        self.assertEqual(os.listdir(self.claude), ["settings.json"])      # no backup

    def test_symlinked_settings_python_writes_nothing(self):
        dotfiles = os.path.join(self.home, "dotfiles")
        target = os.path.join(dotfiles, "settings.json")
        write(target, dump({"permissions": {"deny": ["Bash(sudo *)"]}}))
        os.makedirs(self.claude)
        os.symlink(target, self.settings())
        rules.add_global({"kind": "deny", "match": "Bash(git push --force *)"})
        before = snapshot(dotfiles), snapshot(self.claude)
        changes = rules.apply("claude", "global")
        self.assertEqual((snapshot(dotfiles), snapshot(self.claude)), before)
        self.assertEqual([c.path for c in changes], [self.settings()])  # the agent edits it
        agent_apply(changes)
        self.assertTrue(os.path.islink(self.settings()))
        self.assertEqual(read_json(target)["permissions"]["deny"],
                         ["Bash(sudo *)", "Bash(git push --force *)"])

    def test_no_settings_file(self):
        rules.add_global({"kind": "ask", "match": "Bash(npm publish*)"})
        self.capply("global")
        self.assertEqual(read_json(self.settings()), {"permissions": {"ask": ["Bash(npm publish*)"]}})
        self.assertEqual(os.listdir(self.claude), ["settings.json"])  # no backup: no old file

    def test_guard_hook_entry(self):
        user_hook = {"matcher": "Edit", "hooks": [{"type": "command", "command": "/x/y.sh"}]}
        write(self.settings(), dump({"hooks": {"PreToolUse": [user_hook]}}))
        self.add_guard()
        self.capply("global")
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
        self.capply("global")
        self.assertEqual(len(read_json(self.settings())["hooks"]["PreToolUse"]), 2)

    def test_nan_is_malformed(self):
        write(self.settings(), '{"x": NaN}')
        rules.add_global({"kind": "deny", "match": "Bash(x*)"})
        with self.assertRaises(rules.RulesError):
            rules.apply("claude", "global")

    def test_python_never_writes_a_claude_change(self):
        rules.add_global({"kind": "deny", "match": "Bash(a*)"})
        changes = rules.plan("claude", "global")
        self.assertTrue(changes and all(c.by_agent for c in changes))
        with self.assertRaises(ValueError):
            rules._write_all(changes)
        self.assertFalse(os.path.exists(self.claude))

    def test_line_appended_in_file_style(self):
        write(os.path.join(self.claude, "CLAUDE.md"), CLAUDE_MD)
        rules.add_global({"kind": "line", "match": "**Tests.** Run only changed tests. "
                          "(2026-12-08: full suite ran.)"})
        [change] = rules.apply("claude", "global")
        self.assertEqual(change.notes, ["add rule line: **Tests.** Run only changed tests. "
                                        "(2026-12-08: full suite ran.)"])
        agent_apply([change])
        text = read(os.path.join(self.claude, "CLAUDE.md"))
        self.assertEqual(text, CLAUDE_MD.replace(
            "agent force-pushed main.)\n",
            "agent force-pushed main.)\n4. **Tests.** Run only changed tests. "
            "(2026-12-08: full suite ran.)\n"))
        self.assertEqual(os.listdir(self.claude), ["CLAUDE.md"])

    def test_existing_wrapped_line_not_added(self):
        write(os.path.join(self.claude, "CLAUDE.md"), CLAUDE_MD)
        rules.add_global({"kind": "line", "match": "**Language.** Use short sentences. "
                          "(2026-12-06: long output wasted tokens.)"})
        self.assertEqual(rules.apply("claude", "global"), [])
        self.assertEqual(read(os.path.join(self.claude, "CLAUDE.md")), CLAUDE_MD)

    def test_line_without_claude_md(self):
        rules.add_global({"kind": "line", "match": "**A.** Do a. (2026-12-08: b.)"})
        self.capply("global")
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
        self.capply("global")
        self.assertEqual(os.listdir(self.claude), ["settings.json"])

    def test_global_apply_does_not_touch_project(self):
        repo, folder = self.project()
        rules.add_global({"kind": "deny", "match": "Bash(x*)"})
        self.capply("global")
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

    def test_migrate_when_global_md_exists_first(self):
        """A Kiro run can make global.md first; a later Claude migrate still imports the
        old Claude rules, and a guard that global.md has keeps its store script."""
        rules.add_global({"kind": "deny", "match": "Bash(rm -rf *)", "date": "2026-12-08",
                          "cause": "from kiro"})
        self.fixture()
        rules.migrate("claude")
        pairs = [(r["kind"], r["match"]) for r in rules.global_records()]
        self.assertIn(("deny", "Bash(rm -rf *)"), pairs)
        self.assertIn(("deny", "Bash(sudo *)"), pairs)
        self.assertIn(("guard", "Bash"), pairs)
        self.assertEqual(len([r for r in rules.global_records() if r["kind"] == "line"]), 2)
        # the store copy of an imported guard may change later; a repeat run keeps it
        guard = os.path.join(self.store, "rules", "guards", "devkit-guard-push.sh")
        write(guard, "#!/bin/sh\nexit 0\n")
        text = read(self.global_md)
        self.assertEqual(rules.migrate("claude"), [])
        self.assertEqual(read(self.global_md), text)
        self.assertEqual(read(guard), "#!/bin/sh\nexit 0\n")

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
        self.assertIn("== claude create 1/1: %s ==" % os.path.join(repo, ".claude",
                                                                    "settings.local.json"), out)
        self.assertIn("--- content ---", out)
        self.assertFalse(os.path.exists(os.path.join(repo, ".claude")))
        self.capply("project", project=repo)
        code, out, err = self.run_cli("apply", "--harness", "claude", "--scope", "project",
                                      "--project", repo)
        self.assertIn("no change", out)
        self.assertNotIn("claude plan", out)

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
        self.assertIn("claude plan: 1 change(s)", r.stdout)
        self.assertFalse(os.path.exists(os.path.join(repo, ".claude", "settings.local.json")))


# ---- Kiro renderer -----------------------------------------------------------------

class KiroBase(Base):
    """Kiro files go below a temporary KIRO_HOME. HOME is temporary too."""

    def setUp(self):
        super().setUp()
        self.kiro = os.path.join(self.home, "kiro-home")
        patch = mock.patch.dict(os.environ, {"KIRO_HOME": self.kiro})
        patch.start()
        self.addCleanup(patch.stop)

    def ws_file(self, repo):
        return os.path.join(self.kiro, "workspace-roots", rules.kiro_workspace_hash(repo),
                            "permissions.yaml")

    def user_file(self):
        return os.path.join(self.kiro, "settings", "permissions.yaml")

    def items(self, path):
        """[(capability, match list or None, effect)] of a permissions.yaml."""
        return [(i["capability"], i["match"], i["effect"])
                for i in rules._yaml_rules(read(path), path)["items"]]


class KiroTranslateTest(unittest.TestCase):
    def test_translations(self):
        t = rules.kiro_permission
        self.assertEqual(t("Bash(git push * develop*)"), ("shell", ["git push * develop*"]))
        self.assertEqual(t("Bash(npm run:*)"), ("shell", ["npm run*"]))
        self.assertEqual(t("Bash"), ("shell", None))
        self.assertEqual(t("Read(/.env*)"), ("fs_read", [".env*"]))
        self.assertEqual(t("Read(/**/.env*)"), ("fs_read", ["**/.env*"]))
        self.assertEqual(t("Read(.env)"), ("fs_read", ["**/.env"]))
        self.assertEqual(t("Read(//etc/passwd)"), ("fs_read", ["/etc/passwd"]))
        self.assertEqual(t("Read(~/.ssh/**)"), ("fs_read", ["~/.ssh/**"]))
        self.assertEqual(t("Edit(/.claude/settings.local.json)"),
                         ("fs_write", [".claude/settings.local.json"]))
        self.assertEqual(t("Write(/src/**)"), ("fs_write", ["src/**"]))
        self.assertEqual(t("MultiEdit"), ("fs_write", None))
        self.assertEqual(t("WebFetch(domain:example.com)"), ("web_fetch", ["*example.com*"]))
        self.assertEqual(t("mcp__srv__tool"), ("mcp", ["srv/tool"]))
        self.assertEqual(t("mcp__srv"), ("mcp", ["srv/*"]))

    def test_read_deny_also_denies_writes(self):
        # Claude Code: a Read deny also blocks Edit and Write on the same path
        # (https://code.claude.com/docs/en/permissions#read-and-edit); Kiro writes use fs_write.
        w = lambda kind, rule: rules._kiro_wanted([{"kind": kind, "match": rule}], "test")
        self.assertEqual(w("deny", "Read(/.env*)"),
                         [("fs_read", [".env*"], "deny"), ("fs_write", [".env*"], "deny")])
        self.assertEqual(w("deny", "Read(~/.ssh/**)"),
                         [("fs_read", ["~/.ssh/**"], "deny"), ("fs_write", ["~/.ssh/**"], "deny")])
        self.assertEqual(w("deny", "Read"), [("fs_read", None, "deny")])    # bare: Read tool only
        self.assertEqual(w("ask", "Read(/.env*)"), [("fs_read", [".env*"], "ask")])
        self.assertEqual(w("deny", "Edit(/src/**)"), [("fs_write", ["src/**"], "deny")])
        self.assertEqual(w("deny", "Write(/src/**)"), [("fs_write", ["src/**"], "deny")])
        self.assertEqual(w("allow", "Read(/.env*)"), [])

    def test_every_writing_kiro_tool_has_a_guard_name(self):
        """Every documented Kiro built-in that changes files or runs commands is in
        KIRO_TOOLS with the devkit names that its guards check (fail toward blocking)."""
        tools = dict(rules.KIRO_TOOLS)
        for kiro_id, need in KIRO_WRITING_TOOLS.items():
            with self.subTest(kiro_id=kiro_id):
                self.assertIn(kiro_id, tools)
                self.assertTrue(set(need) <= set(tools[kiro_id]), tools[kiro_id])

    def test_no_kiro_form(self):
        for rule in ("Agent(Explore)", "Skill(plan)", "Bash(", "Foo(x)", "", "Read(a)(b)"):
            with self.subTest(rule=rule):
                self.assertIsNone(rules.kiro_permission(rule))

    def test_guard_matcher(self):
        m = rules.kiro_matcher
        self.assertEqual(m("Bash"), "execute_bash|execute_pwsh|control_bash_process|control_pwsh_process")
        self.assertEqual(m("Bash|Write|Edit"), "execute_bash|execute_pwsh|control_bash_process|"
                                               "control_pwsh_process|fs_write|fs_append|"
                                               "delete_file|code|createHook|str_replace")
        self.assertEqual(m("Write"), "fs_write|fs_append|delete_file|code|createHook")
        self.assertEqual(m("MultiEdit"), "fs_append|str_replace|delete_file|code")
        self.assertEqual(m("Read"), "read_file|list_directory|code")
        self.assertEqual(m("Agent|Task"), "invoke_sub_agent")
        self.assertEqual(m("WebFetch"), "web_fetch")
        self.assertEqual(m("Edit, Write"), "fs_append|str_replace|delete_file|code|fs_write|"
                                            "createHook")  # list
        # regex, "*" and "": no Kiro matcher; the runner applies the Claude matcher
        for regex in ("(Bash|Write)", "Bash.*", ".*", "*", "", "^Edit$"):
            self.assertEqual(m(regex), "", regex)
        self.assertIsNone(m("NotebookEdit"))       # no Kiro tool: reported
        self.assertIsNone(m("Bash|NotebookEdit"))
        self.assertIsNone(m("(Bash"))              # not a valid regex
        # MCP: Kiro selectors (hook events name the tool mcp_<server>_<tool>)
        self.assertEqual(m("mcp__x__y"), "@x/y")
        self.assertEqual(m("mcp__postgres__query"), "@postgres/query")
        self.assertEqual(m("mcp__postgres"), "@postgres")
        self.assertEqual(m("mcp__postgres__.*"), "@postgres")
        self.assertEqual(m("mcp__.*"), "@mcp")
        # no safe Kiro form: the guard is reported, not written as a hook that never runs
        self.assertIsNone(m("mcp__x__y|Bash"))
        self.assertIsNone(m("mcp__x__(a|b)"))
        self.assertIsNone(m("mcp__x.y__z"))


class KiroYamlTest(unittest.TestCase):
    def parse(self, text):
        return rules._yaml_rules(text, "p.yaml")

    def test_forms(self):
        text = ("# user file\npolicies:\n  - approve-for-me\nrules:\n"
                "  # comment\n"
                "  - capability: shell\n    match: [\"git *\", 'npm *', npx *]\n    effect: allow\n"
                "  - capability: fs_read\n    match:\n      - \"**/.env\"\n      - secrets/**\n"
                "    effect: deny\n"
                "  - capability: all\n    effect: ask  # trailing\n"
                "  - capability: mcp\n    match: [\"a/*\"]\n    exclude: [\"a/x\"]\n    effect: allow\n")
        got = self.parse(text)["items"]
        self.assertEqual([(i["capability"], i["match"], i["effect"], i["exclude"]) for i in got], [
            ("shell", ["git *", "npm *", "npx *"], "allow", False),
            ("fs_read", ["**/.env", "secrets/**"], "deny", False),
            ("all", None, "ask", False),
            ("mcp", ["a/*"], "allow", True)])

    def test_empty_and_missing_rules(self):
        self.assertEqual(self.parse("")["items"], [])
        self.assertEqual(self.parse("rules: []\n")["items"], [])
        self.assertEqual(self.parse("policies:\n  - x\n")["items"], [])

    def test_malformed(self):
        for text in ("rules: [unclosed\n", "rules: 5\n", "rules:\n  - capability shell\n",
                     "rules:\n  - capability: shell\n    effect: maybe\n",
                     "rules:\n  - match: [\"a\"]\n    effect: deny\n",
                     "rules:\n  - capability: shell\n    match: [\"a\n    effect: deny\n",
                     "rules: []\nrules: []\n", "rules:\n  oops\n"):
            with self.subTest(text=text):
                with self.assertRaises(rules.RulesError):
                    self.parse(text)

    def test_quoted_rules_key(self):
        for key in ('"rules"', "'rules'"):
            with self.subTest(key=key):
                text = ("%s:\n  - capability: shell\n    match: [\"git *\"]\n"
                        "    effect: deny\n" % key)
                self.assertEqual(len(self.parse(text)["items"]), 1)
                new = rules._yaml_with(text, [("fs_read", [".env*"], "deny")], "p.yaml")
                self.assertTrue(new.startswith(text))
                self.assertNotIn("\nrules:", new)              # no second rules key
                self.assertEqual(len(self.parse(new)["items"]), 2)
                with self.assertRaises(rules.RulesError):     # duplicate, quoted or not
                    self.parse(text + "rules: []\n")
        new = rules._yaml_with('"rules": []\n', [("shell", ["x *"], "ask")], "p.yaml")
        self.assertEqual(len(self.parse(new)["items"]), 1)

    def test_append_keeps_text_and_places_after_last_item(self):
        text = ("policies:\n  - approve-for-me\nrules:\n  # keep me\n"
                "  - capability: shell\n    match: [\"git *\"]\n    effect: allow\n"
                "# tail comment\n")
        new = rules._yaml_with(text, [("fs_read", [".env*"], "deny")], "p.yaml")
        self.assertTrue(new.startswith(text[:text.index("# tail comment")]))
        self.assertIn('  - capability: fs_read\n    match: [".env*"]\n    effect: deny\n', new)
        self.assertTrue(new.endswith("# tail comment\n"))
        self.assertLess(new.index("capability: fs_read"), new.index("# tail comment"))

    def test_append_to_empty_forms(self):
        item = [("shell", ["rm *"], "deny")]
        block = '  - capability: shell\n    match: ["rm *"]\n    effect: deny\n'
        self.assertEqual(rules._yaml_with("", item, "p"), "rules:\n" + block)
        self.assertEqual(rules._yaml_with("rules: []\n", item, "p"), "rules:\n" + block)
        self.assertEqual(rules._yaml_with("policies:\n  - x", item, "p"),
                         "policies:\n  - x\nrules:\n" + block)
        self.assertEqual(rules._yaml_with("rules:\n", item, "p"), "rules:\n" + block)

    def test_groups_by_capability_and_effect(self):
        new = rules._yaml_with("", [("shell", ["a*"], "deny"), ("shell", ["b*"], "deny"),
                                    ("shell", ["c*"], "ask")], "p")
        self.assertEqual(new.count("capability: shell"), 2)
        self.assertIn('match: ["a*", "b*"]', new)

    def test_existing_indent_is_used(self):
        text = "rules:\n- capability: shell\n  match: [\"a\"]\n  effect: allow\n"
        new = rules._yaml_with(text, [("shell", ["b"], "deny")], "p")
        self.assertIn('\n- capability: shell\n  match: ["b"]\n  effect: deny\n', new)


class KiroProjectTest(KiroBase):
    def test_fresh_workspace_file(self):
        repo, folder = self.project()
        changes = rules.apply("kiro", "project", project=repo)
        self.assertEqual([c.path for c in changes], [self.ws_file(repo)])
        self.assertTrue(self.ws_file(repo).startswith(os.path.join(self.kiro, "workspace-roots")))
        self.assertEqual(read(self.ws_file(repo)), (
            "rules:\n"
            '  - capability: shell\n    match: ["git push * develop*", "git push * HEAD:develop*", '
            '"gh pr merge*"]\n    effect: deny\n'
            '  - capability: fs_read\n    match: [".env*", "**/.env*"]\n    effect: deny\n'
            '  - capability: fs_write\n    match: [".env*", "**/.env*", '
            '".claude/settings.local.json"]\n    effect: deny\n'
            '  - capability: shell\n    match: ["git reset --hard*"]\n    effect: ask\n'))
        self.assertFalse(os.path.exists(os.path.join(repo, ".kiro")))     # nothing in the repo
        self.assertFalse(os.path.exists(os.path.join(repo, ".claude")))

    def test_workspace_hash_is_sha256_of_the_path(self):
        import hashlib
        self.assertEqual(rules.kiro_workspace_hash("/a/b"),
                         hashlib.sha256(b"/a/b").hexdigest()[:16])

    def test_second_apply_changes_nothing(self):
        repo, folder = self.project()
        rules.apply("kiro", "project", project=repo)
        before = read(self.ws_file(repo))
        self.assertEqual(rules.apply("kiro", "project", project=repo), [])
        self.assertEqual(read(self.ws_file(repo)), before)

    def test_user_content_kept_and_backup_made(self):
        repo, folder = self.project()
        old = ("policies:\n  - approve-for-me\nrules:\n  # mine\n"
               "  - capability: shell\n    match: [\"git *\", \"npm *\"]\n    effect: allow\n")
        write(self.ws_file(repo), old)
        rules.apply("kiro", "project", project=repo)
        new = read(self.ws_file(repo))
        self.assertTrue(new.startswith(old))
        self.assertIn("gh pr merge*", new)
        # the backup is next to the file below KIRO_HOME, never in the devkit store
        self.assertFalse(os.path.exists(os.path.join(folder, "backups")))
        ws = os.path.dirname(self.ws_file(repo))
        backups = [n for n in os.listdir(ws) if n.startswith("permissions.yaml.bak-")]
        self.assertEqual(len(backups), 1)
        self.assertEqual(read(os.path.join(ws, backups[0])), old)

    def test_covered_rule_is_not_added_but_weaker_one_is_made_stricter(self):
        repo, folder = self.project(setup_line="- setup rules: `Bash(sudo *)` (ask), "
                                    "`Bash(rm -rf*)` (deny)\n")
        write(self.ws_file(repo), "rules:\n  - capability: shell\n    match: [\"sudo *\"]\n"
              "    effect: deny\n  - capability: shell\n    match: [\"rm -rf*\"]\n"
              "    effect: allow\n")
        rules.apply("kiro", "project", project=repo)
        items = self.items(self.ws_file(repo))
        self.assertNotIn(("shell", ["sudo *"], "ask"), items)           # a deny already covers it
        self.assertIn(("shell", ["rm -rf*"], "deny"), items)            # deny > allow: add deny
        self.assertIn(("shell", ["rm -rf*"], "allow"), items)           # the user's rule stays

    def test_allow_rules_are_not_rendered(self):
        repo, folder = self.project(setup_line="- setup rules: `Bash(ls*)` (allow), "
                                    "`Bash(sudo *)` (deny)\n")
        rules.apply("kiro", "project", project=repo)
        self.assertEqual(self.items(self.ws_file(repo)), [("shell", ["sudo *"], "deny")])

    def test_rule_without_kiro_form_is_reported_not_dropped_silently(self):
        repo, folder = self.project(setup_line="- setup rules: `Agent(Explore)` (deny), "
                                    "`Bash(sudo *)` (deny)\n")
        rules.apply("kiro", "project", project=repo)
        self.assertEqual(rules.SKIPPED, [("project", "deny", "Agent(Explore)")])
        code, out, err = self.run_cli("apply", "--harness", "kiro", "--scope", "project",
                                      "--project", repo)
        self.assertEqual(code, 0)
        self.assertIn("no Kiro form", out)
        self.assertIn("Agent(Explore)", out)

    def test_malformed_yaml_changes_nothing(self):
        repo, folder = self.project()
        write(self.ws_file(repo), "rules:\n  - capability shell\n")
        with self.assertRaises(rules.RulesError):
            rules.apply("kiro", "project", project=repo)
        self.assertEqual(read(self.ws_file(repo)), "rules:\n  - capability shell\n")
        self.assertFalse(os.path.exists(os.path.join(folder, "backups")))
        code, out, err = self.run_cli("apply", "--harness", "kiro", "--scope", "project",
                                      "--project", repo)
        self.assertEqual(code, 1)
        self.assertIn("nothing was changed", err)

    def test_previous_setup_rules_never_delete_in_kiro(self):
        repo, folder = self.project()
        rules.apply("kiro", "project", project=repo)
        rules.apply("kiro", "project", project=repo, previous="`Bash(old *)` (deny)")
        self.assertIn("gh pr merge*", read(self.ws_file(repo)))

    def test_inactive_project_is_an_error(self):
        repo = make_repo()
        self.addCleanup(shutil.rmtree, repo, ignore_errors=True)
        with self.assertRaises(rules.RulesError):
            rules.apply("kiro", "project", project=repo)

    def test_home_is_temporary(self):
        self.assertEqual(rules.kiro_home(), self.kiro)
        self.assertTrue(self.kiro.startswith(self.home))

    def test_kiro_home_defaults_to_dot_kiro(self):
        with mock.patch.dict(os.environ, {"KIRO_HOME": ""}):
            self.assertEqual(rules.kiro_home(), os.path.join(self.home, ".kiro"))


class KiroGlobalTest(KiroBase):
    steering = property(lambda self: os.path.join(self.kiro, "steering", "devkit-rules.md"))
    hooks_file = property(lambda self: os.path.join(self.kiro, "hooks", "devkit-guards.json"))

    def add_guard(self, name="devkit-guard-push.sh", body="#!/bin/sh\nexit 2\n", match="Bash"):
        write(os.path.join(self.store, "rules", "guards", name), body)
        rules.add_global({"kind": "guard", "match": match, "script": name})

    def test_global_permissions_file(self):
        rules.add_global({"kind": "deny", "match": "Bash(git push --force *)",
                          "date": "2026-12-07", "cause": "agent force-pushed main"})
        rules.add_global({"kind": "ask", "match": "Bash(npm publish*)"})
        rules.apply("kiro", "global")
        self.assertEqual(read(self.user_file()), (
            "rules:\n"
            '  - capability: shell\n    match: ["git push --force *"]\n    effect: deny\n'
            '  - capability: shell\n    match: ["npm publish*"]\n    effect: ask\n'))
        self.assertEqual(rules.apply("kiro", "global"), [])

    def test_steering_that_shares_the_claude_md_target_is_never_written(self):
        target = os.path.join(self.home, "dotfiles", "AGENTS.md")
        write(target, "# shared\n")
        os.makedirs(os.path.join(self.home, ".claude"), exist_ok=True)
        os.symlink(target, os.path.join(self.home, ".claude", "CLAUDE.md"))
        os.makedirs(os.path.dirname(self.steering), exist_ok=True)
        os.symlink(target, self.steering)
        rules.add_global({"kind": "line", "match": "Rule one."})
        rules.add_global({"kind": "deny", "match": "Bash(sudo *)"})
        with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            rules.apply("kiro", "global")
        self.assertIn("Claude file", err.getvalue())
        self.assertEqual(read(target), "# shared\n")
        self.assertIn("sudo *", read(self.user_file()))         # other Kiro files still written

    def test_user_rules_kept_and_backup_next_to_file(self):
        old = "rules:\n  - capability: all\n    effect: allow\n"
        write(self.user_file(), old)
        rules.add_global({"kind": "deny", "match": "Bash(sudo *)"})
        rules.apply("kiro", "global")
        self.assertTrue(read(self.user_file()).startswith(old))
        names = [n for n in os.listdir(os.path.dirname(self.user_file())) if ".bak-" in n]
        self.assertEqual(len(names), 1)

    def test_malformed_user_file_changes_nothing(self):
        write(self.user_file(), "rules: {oops\n")
        rules.add_global({"kind": "deny", "match": "Bash(sudo *)"})
        rules.add_global({"kind": "line", "match": "Never do x. (2026-12-08: cause.)"})
        with self.assertRaises(rules.RulesError):
            rules.apply("kiro", "global")
        self.assertEqual(read(self.user_file()), "rules: {oops\n")
        self.assertFalse(os.path.exists(self.steering))                 # no partial write

    def test_steering_file_with_inclusion_always(self):
        rules.add_global({"kind": "line", "match": "**Force push.** Never force-push. "
                          "(2026-12-07: agent force-pushed main.)"})
        rules.apply("kiro", "global")
        text = read(self.steering)
        self.assertTrue(text.startswith("---\ninclusion: always\n---\n"))
        self.assertIn("- **Force push.** Never force-push. (2026-12-07: agent force-pushed main.)\n",
                      text)
        self.assertEqual(rules.apply("kiro", "global"), [])

    def test_steering_later_line_added_user_text_kept(self):
        rules.add_global({"kind": "line", "match": "First rule. (2026-12-07: a.)"})
        rules.apply("kiro", "global")
        text = read(self.steering) + "\nMy own note below the block.\n"
        write(self.steering, text)
        rules.add_global({"kind": "line", "match": "Second rule. (2026-12-08: b.)"})
        rules.apply("kiro", "global")
        new = read(self.steering)
        self.assertIn("My own note below the block.", new)
        self.assertLess(new.index("First rule"), new.index("Second rule"))
        self.assertLess(new.index("Second rule"), new.index("My own note"))
        self.assertEqual(new.count("First rule"), 1)

    def test_steering_foreign_file_is_an_error(self):
        write(self.steering, "---\ninclusion: always\n---\nMy file.\n")
        rules.add_global({"kind": "line", "match": "A rule. (2026-12-08: b.)"})
        with self.assertRaises(rules.RulesError):
            rules.apply("kiro", "global")
        self.assertEqual(read(self.steering), "---\ninclusion: always\n---\nMy file.\n")

    def test_steering_without_inclusion_always_is_an_error(self):
        rules.add_global({"kind": "line", "match": "A rule. (2026-12-08: b.)"})
        rules.apply("kiro", "global")
        write(self.steering, read(self.steering).replace("inclusion: always", "inclusion: manual"))
        rules.add_global({"kind": "line", "match": "B rule. (2026-12-08: c.)"})
        with self.assertRaises(rules.RulesError):
            rules.apply("kiro", "global")

    def test_guard_script_and_pretooluse_hook(self):
        user = {"version": "v1", "hooks": [{"name": "mine", "trigger": "Stop",
                                            "action": {"type": "command", "command": "true"}}]}
        write(self.hooks_file, dump(user))
        self.add_guard(match="Bash|Write")
        rules.apply("kiro", "global")
        script = os.path.join(self.kiro, "devkit", "guards", "devkit-guard-push.sh")
        self.assertEqual(read(script), "#!/bin/sh\nexit 2\n")
        self.assertTrue(os.stat(script).st_mode & stat.S_IXUSR)
        runner = os.path.join(self.kiro, "devkit", "guards", "_run_guard.py")
        self.assertTrue(os.stat(runner).st_mode & stat.S_IXUSR)
        data = read_json(self.hooks_file)
        self.assertEqual(data["hooks"][0], user["hooks"][0])
        self.assertEqual(data["hooks"][1], {
            "name": "devkit-guard-devkit-guard-push.sh", "trigger": "PreToolUse",
            "matcher": "execute_bash|execute_pwsh|control_bash_process|control_pwsh_process|"
                       "fs_write|fs_append|delete_file|code|createHook",
            "action": {"type": "command",
                       "command": "python3 %s %s 'Bash|Write'" % (runner, script)},
            "timeout": 10})
        self.assertEqual(data["version"], "v1")
        self.assertEqual(rules.apply("kiro", "global"), [])

    def test_guard_command_is_quoted_for_a_home_with_spaces(self):
        self.kiro = os.path.join(self.home, "kiro home")
        with mock.patch.dict(os.environ, {"KIRO_HOME": self.kiro}):
            self.add_guard()
            rules.apply("kiro", "global")
            script = os.path.join(self.kiro, "devkit", "guards", "devkit-guard-push.sh")
            runner = os.path.join(self.kiro, "devkit", "guards", "_run_guard.py")
            command = read_json(self.hooks_file)["hooks"][0]["action"]["command"]
            self.assertEqual(command, "python3 '%s' '%s' Bash" % (runner, script))
            r = subprocess.run(command, shell=True, input="", universal_newlines=True)
            self.assertEqual(r.returncode, 2)
            self.assertEqual(rules.apply("kiro", "global"), [])

    def test_guard_fresh_hooks_file(self):
        self.add_guard()
        rules.apply("kiro", "global")
        data = read_json(self.hooks_file)
        self.assertEqual(data["version"], "v1")
        self.assertEqual(len(data["hooks"]), 1)

    def test_guard_script_never_overwritten(self):
        self.add_guard()
        write(os.path.join(self.kiro, "devkit", "guards", "devkit-guard-push.sh"), "#!/bin/sh\nexit 0\n")
        with self.assertRaises(rules.RulesError):
            rules.apply("kiro", "global")
        self.assertFalse(os.path.exists(self.hooks_file))

    def test_guard_hooks_file_malformed_changes_nothing(self):
        write(self.hooks_file, "{")
        self.add_guard()
        with self.assertRaises(rules.RulesError):
            rules.apply("kiro", "global")
        self.assertFalse(os.path.exists(os.path.join(self.kiro, "devkit", "guards")))

    def test_one_script_two_matchers_gives_two_hooks(self):
        self.add_guard(match="Bash")
        self.add_guard(match="Write|Edit")
        changes = rules.apply("kiro", "global")
        self.assertEqual(len([c for c in changes if c.path.endswith(".sh")]), 1)
        self.assertEqual(len([c for c in changes if c.path.endswith("_run_guard.py")]), 1)
        hooks = read_json(self.hooks_file)["hooks"]
        self.assertEqual([h["matcher"] for h in hooks], [BASH_IDS,
                                                    "fs_write|fs_append|delete_file|code|"
                                                    "createHook|str_replace"])
        self.assertEqual(hooks[0]["name"], "devkit-guard-devkit-guard-push.sh")
        self.assertTrue(hooks[1]["name"].startswith("devkit-guard-devkit-guard-push.sh-"))
        self.assertEqual(len({h["name"] for h in hooks}), 2)
        self.assertEqual(rules.apply("kiro", "global"), [])

    def test_guard_existing_entry_with_other_command_is_an_error(self):
        self.add_guard()
        write(self.hooks_file, dump({"version": "v1", "hooks": [
            {"name": "devkit-guard-devkit-guard-push.sh", "trigger": "PreToolUse",
             "action": {"type": "command", "command": "/other.sh"}}]}))
        with self.assertRaises(rules.RulesError):
            rules.apply("kiro", "global")

    def test_global_apply_does_not_touch_claude_or_project(self):
        rules.add_global({"kind": "deny", "match": "Bash(sudo *)"})
        rules.apply("kiro", "global")
        self.assertFalse(os.path.exists(self.claude))
        self.assertFalse(os.path.exists(os.path.join(self.kiro, "workspace-roots")))

    def test_migrate_for_kiro_imports_nothing(self):
        self.assertEqual(rules.migrate("kiro"), [])

    def test_cli_apply_and_dry_run(self):
        rules.add_global({"kind": "deny", "match": "Bash(sudo *)"})
        code, out, err = self.run_cli("apply", "--harness", "kiro", "--scope", "global",
                                      "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn("capability: shell", out)
        self.assertFalse(os.path.exists(self.user_file()))
        code, out, err = self.run_cli("apply", "--harness", "kiro", "--scope", "global")
        self.assertEqual(code, 0, err)
        self.assertIn("permissions.yaml", out)
        self.assertTrue(os.path.isfile(self.user_file()))

    def test_script_runs_with_temporary_kiro_home(self):
        rules.add_global({"kind": "deny", "match": "Bash(sudo *)"})
        r = subprocess.run([sys.executable, SCRIPT, "apply", "--harness", "kiro", "--scope",
                            "global"], capture_output=True, text=True, env=dict(os.environ),
                           stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.isfile(self.user_file()))


# ---- review fixes: stale read, broad protection, Kiro guards, YAML forms, all-installed ----

class StaleReadTest(Base):
    def test_add_global_never_drops_a_concurrent_rule(self):
        rules.add_global({"kind": "deny", "match": "Bash(a *)"})
        orig = rules._global_text_with

        def racing(records, text):
            out = orig(records, text)
            # another process adds a rule after this process read the file
            with open(self.global_md, "a", encoding="utf-8") as f:
                f.write("- deny: `Bash(other *)`\n")
            return out
        with mock.patch.object(rules, "_global_text_with", racing):
            with self.assertRaises(rules.RulesError):
                rules.add_global({"kind": "deny", "match": "Bash(b *)"})
        self.assertIn("Bash(other *)", read(self.global_md))


class ClaudeDenyRuleTest(Base):
    """Claude Code's deny rules apply to the agent's Edit call, not to rules.py: rules.py only
    plans, so no deny rule can be bypassed (symlink, broad pattern, global file)."""

    def test_project_file_with_a_broad_deny_rule_is_not_written(self):
        repo, folder = self.project()
        local = os.path.join(repo, ".claude", "settings.local.json")
        write(local, json.dumps({"permissions": {"deny": ["Edit(/.claude/**)"]}}))
        before = snapshot(repo), snapshot(folder)
        code, out, err = self.run_cli("apply", "--harness", "claude", "--scope", "project",
                                      "--project", repo)
        self.assertEqual(code, 0, err)
        self.assertEqual((snapshot(repo), snapshot(folder)), before)
        self.assertIn("== claude edit 1/1: %s ==" % local, out)

    def test_global_files_with_a_deny_rule_are_not_written(self):
        write(os.path.join(self.claude, "settings.json"),
              dump({"permissions": {"deny": ["Edit(~/.claude/**)"]}}))
        write(os.path.join(self.claude, "CLAUDE.md"), CLAUDE_MD)
        write(os.path.join(self.store, "rules", "guards", "devkit-guard-x.sh"), "#!/bin/sh\n")
        rules.add_global({"kind": "deny", "match": "Bash(sudo *)"})
        rules.add_global({"kind": "guard", "match": "Bash", "script": "devkit-guard-x.sh"})
        rules.add_global({"kind": "line", "match": "**N.** New. (2026-12-08: c.)"})
        before = snapshot(self.claude)
        code, out, err = self.run_cli("apply", "--harness", "claude", "--scope", "global")
        self.assertEqual(code, 0, err)
        self.assertEqual(snapshot(self.claude), before)
        self.assertIn("claude plan: 3 change(s)", out)
        self.assertIn("chmod +x", out)

    def test_edit_pair(self):
        before = "a\nb\nc\n"
        self.assertEqual(rules.edit_pair(before, "a\nb\nX\nc\n"), ("b", "b\nX"))
        self.assertEqual(rules.edit_pair(before, "a\nB\nc\n"), ("b", "B"))
        # old_string grows until it is unique in the file
        before = "x\n]\ny\n]\n"
        old, new = rules.edit_pair(before, "x\n]\ny\nz\n]\n")
        self.assertEqual(before.count(old), 1)
        self.assertEqual(before.replace(old, new), "x\n]\ny\nz\n]\n")
        self.assertEqual(rules.edit_pair("\n", "new\n"), ("", "new\n"))


GUARD_PY = """#!/usr/bin/env python3
import json, sys
event = json.load(sys.stdin)
name, data = event.get("tool_name"), event.get("tool_input") or {}
if name == "Bash" and "BLOCKME" in data.get("command", ""):
    sys.stderr.write("devkit guard: BLOCKME is denied\\n")
    sys.exit(2)
if name == "Edit" and data.get("file_path", "").endswith(".lock"):
    sys.exit(2)
if name == "mcp__postgres__query" and "DROP" in data.get("sql", ""):
    sys.exit(2)
sys.exit(0)
"""


NAME_GUARD = """#!/usr/bin/env python3
import json, sys
name = json.load(sys.stdin).get("tool_name", "")
# blocks the devkit names only (a guard that checks the Claude names)
if name.startswith("mcp__") or name in ("Write", "Edit", "MultiEdit", "Task", "Agent") \\
        or name == "kiro_new_tool":
    sys.exit(2)
sys.exit(0)
"""


class KiroGuardReviewTest(KiroBase):
    hooks_file = property(lambda self: os.path.join(self.kiro, "hooks", "devkit-guards.json"))

    def add_guard(self, match, name="devkit-guard-x.py", body=GUARD_PY):
        write(os.path.join(self.store, "rules", "guards", name), body)
        rules.add_global({"kind": "guard", "match": match, "script": name})

    def run_hook(self, matcher, event):
        [hook] = [h for h in read_json(self.hooks_file)["hooks"]
                  if h.get("matcher", "") == matcher]
        r = subprocess.run(hook["action"]["command"], shell=True, input=json.dumps(event),
                           universal_newlines=True, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE)
        return r.returncode, r.stderr

    def test_bash_guard_blocks_execute_bash(self):
        self.add_guard("Bash|Edit")
        rules.apply("kiro", "global")
        m = BASH_IDS + "|fs_append|str_replace|delete_file|code"
        code, err = self.run_hook(m, {"hook_event_name": "PreToolUse", "tool_name":
                                      "execute_bash", "tool_input": {"command": "echo BLOCKME"}})
        self.assertEqual(code, 2)
        self.assertIn("BLOCKME is denied", err)
        self.assertEqual(self.run_hook(m, {"tool_name": "execute_bash",
                                           "tool_input": {"command": "echo ok"}})[0], 0)
        self.assertEqual(self.run_hook(m, {"tool_name": "str_replace",
                                           "tool_input": {"path": "/x/a.lock"}})[0], 2)
        self.assertEqual(self.run_hook(m, {"tool_name": "str_replace",
                                           "tool_input": {"path": "/x/a.txt"}})[0], 0)

    def test_broad_matcher_still_gives_devkit_names(self):
        self.add_guard(".*")
        rules.apply("kiro", "global")
        [hook] = read_json(self.hooks_file)["hooks"]
        self.assertNotIn("matcher", hook)                 # Kiro: every tool
        code, err = self.run_hook("", {"tool_name": "execute_bash",
                                       "tool_input": {"command": "echo BLOCKME"}})
        self.assertEqual(code, 2)
        self.assertIn("BLOCKME is denied", err)
        self.assertEqual(self.run_hook("", {"tool_name": "str_replace",
                                            "tool_input": {"path": "/x/a.lock"}})[0], 2)
        self.assertEqual(self.run_hook("", {"tool_name": "execute_bash",
                                            "tool_input": {"command": "echo ok"}})[0], 0)

    def test_regex_matchers_reach_kiro_tools(self):
        """A regex guard matcher gets a Kiro hook with no matcher; the runner tests the
        Claude matcher (unanchored, as RegExp.test) against the devkit name."""
        block_all = "#!/bin/sh\nexit 2\n"
        want = {"(Bash|Write)": {"execute_bash": 2, "fs_write": 2, "str_replace": 0,
                                 "read_file": 0},
                "Bash.*": {"execute_bash": 2, "fs_write": 0, "read_file": 0},
                ".*": {"execute_bash": 2, "fs_write": 2, "read_file": 2},
                "*": {"execute_bash": 2, "fs_write": 2}}
        for i, (matcher, codes) in enumerate(sorted(want.items())):
            with self.subTest(matcher=matcher):
                if os.path.exists(self.hooks_file):
                    os.unlink(self.hooks_file)
                self.add_guard(matcher, name="devkit-guard-r%d.sh" % i, body=block_all)
                rules.apply("kiro", "global")
                hooks = [h for h in read_json(self.hooks_file)["hooks"]
                         if "devkit-guard-r%d.sh" % i in h["name"]]
                self.assertEqual(len(hooks), 1)
                self.assertNotIn("matcher", hooks[0])
                for tool, code in codes.items():
                    r = subprocess.run(hooks[0]["action"]["command"], shell=True,
                                       input=json.dumps({"tool_name": tool, "tool_input": {}}),
                                       universal_newlines=True, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE)
                    self.assertEqual(r.returncode, code, (tool, r.stderr))

    def test_old_regex_hook_gets_the_new_matcher(self):
        self.add_guard("(Bash|Write)", name="devkit-guard-o.sh", body="#!/bin/sh\nexit 2\n")
        rules.apply("kiro", "global")
        [hook] = read_json(self.hooks_file)["hooks"]
        old = dict(hook, matcher="(Bash|Write)")          # what the older devkit wrote
        write(self.hooks_file, dump({"version": "v1", "hooks": [old]}))
        rules.apply("kiro", "global")
        self.assertEqual(read_json(self.hooks_file)["hooks"], [hook])

    def run_cmd(self, command, tool, tool_input=None):
        r = subprocess.run(command, shell=True,
                           input=json.dumps({"tool_name": tool, "tool_input": tool_input or {}}),
                           universal_newlines=True, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE)
        return r.returncode

    def guard_command(self, matcher, name):
        self.add_guard(matcher, name=name, body=NAME_GUARD)
        rules.apply("kiro", "global")
        [hook] = [h for h in read_json(self.hooks_file)["hooks"] if name in h["name"]]
        return hook

    def test_mcp_regex_guard_sees_the_mcp_name(self):
        hook = self.guard_command("mcp__.*", "devkit-guard-m.py")
        self.assertEqual(hook["matcher"], "@mcp")
        # the guard blocks only when tool_name starts with mcp__
        self.assertEqual(self.run_cmd(hook["action"]["command"], "mcp_postgres_query"), 2)
        self.assertEqual(self.run_cmd(hook["action"]["command"], "mcp_my_srv_query"), 2)
        hook = self.guard_command("mcp__my_srv__.*", "devkit-guard-m2.py")
        self.assertEqual(self.run_cmd(hook["action"]["command"], "mcp_my_srv_query"), 2)

    def test_claude_matcher_forms_are_valid(self):
        hook = self.guard_command("^Bash$", "devkit-guard-a.py")
        self.assertNotIn("matcher", hook)
        self.assertEqual(self.run_cmd(hook["action"]["command"], "fs_write"), 0)
        hook = self.guard_command("Edit, Write", "devkit-guard-b.py")
        self.assertEqual(hook["matcher"], "fs_append|str_replace|delete_file|code|fs_write|"
                                         "createHook")
        self.assertEqual(self.run_cmd(hook["action"]["command"], "str_replace"), 2)
        for bad in ("Bash(", "Bash`x`"):
            with self.subTest(bad=bad), self.assertRaises(rules.RulesError):
                self.add_guard(bad, name="devkit-guard-c.py")

    def test_mcp_guard_runs_once_per_split(self):
        """mcp_my_srv_query splits as mcp__my__srv_query and mcp__my_srv__query: a guard that
        checks only the second name still blocks (fail toward blocking)."""
        body = ('#!/usr/bin/env python3\nimport json, sys\n'
                'sys.exit(2 if json.load(sys.stdin).get("tool_name") == "mcp__my_srv__query" '
                'else 0)\n')
        for i, matcher in enumerate(("mcp__.*", "mcp__my_srv__query", "mcp__my__.*")):
            with self.subTest(matcher=matcher):
                hook = self.guard_command(matcher, "devkit-guard-s%d.py" % i)
                cmd = hook["action"]["command"]
                write(os.path.join(self.store, "rules", "guards", "devkit-guard-s%d.py" % i), body)
                write(os.path.join(self.kiro, "devkit", "guards", "devkit-guard-s%d.py" % i), body)
                want = 0 if matcher == "mcp__my__.*" else 2
                self.assertEqual(self.run_cmd(cmd, "mcp_my_srv_query"), want)
                self.assertEqual(self.run_cmd(cmd, "mcp_my_srv_other"), 0)

    def test_write_and_edit_guards_cover_append_and_delete(self):
        hook = self.guard_command("Write", "devkit-guard-w.py")
        self.assertEqual(hook["matcher"], "fs_write|fs_append|delete_file|code|createHook")
        for tool in ("fs_write", "fs_append", "delete_file", "code", "createHook"):
            self.assertEqual(self.run_cmd(hook["action"]["command"], tool), 2, tool)
        self.assertEqual(self.run_cmd(hook["action"]["command"], "str_replace"), 0)
        hook = self.guard_command("(Edit)", "devkit-guard-e.py")
        self.assertNotIn("matcher", hook)
        for tool, code in (("fs_append", 2), ("str_replace", 2), ("delete_file", 2), ("code", 2),
                           ("fs_write", 0), ("execute_bash", 0)):
            self.assertEqual(self.run_cmd(hook["action"]["command"], tool), code, tool)

    def test_regex_matcher_keeps_aliases(self):
        for i, (matcher, tool) in enumerate((("(MultiEdit)", "str_replace"),
                                             ("(Task)", "invoke_sub_agent"),
                                             ("Agen.*", "invoke_sub_agent"))):
            with self.subTest(matcher=matcher):
                hook = self.guard_command(matcher, "devkit-guard-a%d.py" % i)
                self.assertEqual(self.run_cmd(hook["action"]["command"], tool), 2)
                self.assertEqual(self.run_cmd(hook["action"]["command"], "execute_bash"), 0)

    def test_unknown_kiro_tool_is_tried_as_it_is(self):
        hook = self.guard_command(".*", "devkit-guard-u.py")
        self.assertEqual(self.run_cmd(hook["action"]["command"], "kiro_new_tool"), 2)
        hook = self.guard_command("kiro_new.*", "devkit-guard-u2.py")
        self.assertEqual(self.run_cmd(hook["action"]["command"], "kiro_new_tool"), 2)
        self.assertEqual(self.run_cmd(hook["action"]["command"], "execute_bash"), 0)

    def test_old_narrow_matcher_is_widened(self):
        self.add_guard("Write")
        rules.apply("kiro", "global")
        [hook] = read_json(self.hooks_file)["hooks"]
        write(self.hooks_file, dump({"version": "v1", "hooks": [dict(hook, matcher="fs_write")]}))
        rules.apply("kiro", "global")
        self.assertEqual(read_json(self.hooks_file)["hooks"], [hook])

    def test_mcp_guard_uses_kiro_selector_and_name(self):
        self.add_guard("mcp__postgres__query")
        rules.apply("kiro", "global")
        code, _ = self.run_hook("@postgres/query", {"tool_name": "mcp_postgres_query",
                                                    "tool_input": {"sql": "DROP TABLE x"}})
        self.assertEqual(code, 2)

    def test_mcp_guard_without_kiro_form_is_reported(self):
        self.add_guard("mcp__postgres__query|Bash")
        code, out, err = self.run_cli("apply", "--harness", "kiro", "--scope", "global")
        self.assertEqual(code, 0, err)
        self.assertIn("no Kiro form for guard rule mcp__postgres__query|Bash", out)
        self.assertFalse(os.path.exists(self.hooks_file))

    def test_disabled_or_other_trigger_hook_is_not_the_guard(self):
        self.add_guard("Bash")
        rules.apply("kiro", "global")
        good = read_json(self.hooks_file)["hooks"][0]
        for change in ({"enabled": False}, {"trigger": "PostToolUse"},
                       {"action": {"type": "agent", "prompt": "x"}}):
            with self.subTest(change=change):
                write(self.hooks_file, dump({"version": "v1", "hooks": [dict(good, **change)]}))
                rules.apply("kiro", "global")
                hooks = read_json(self.hooks_file)["hooks"]
                self.assertEqual(len(hooks), 2)
                self.assertEqual(hooks[0], dict(good, **change))        # user hook kept
                self.assertTrue(rules._kiro_hook_runs(hooks[1], BASH_IDS,
                                                      (good["action"]["command"],)))
                self.assertNotEqual(hooks[0]["name"], hooks[1]["name"])
                self.assertEqual(rules.apply("kiro", "global"), [])

    def test_old_direct_hook_is_moved_to_the_runner(self):
        self.add_guard("Bash")
        script = os.path.join(self.kiro, "devkit", "guards", "devkit-guard-x.py")
        write(script, GUARD_PY)
        os.chmod(script, 0o755)
        write(self.hooks_file, dump({"version": "v1", "hooks": [
            {"name": "devkit-guard-devkit-guard-x.py", "trigger": "PreToolUse",
             "matcher": "execute_bash", "action": {"type": "command", "command": script},
             "timeout": 10}]}))
        rules.apply("kiro", "global")
        hooks = read_json(self.hooks_file)["hooks"]
        self.assertEqual(len(hooks), 1)
        self.assertIn("_run_guard.py", hooks[0]["action"]["command"])
        self.assertEqual(hooks[0]["matcher"], BASH_IDS)     # widened
        self.assertEqual(rules.apply("kiro", "global"), [])
        self.assertEqual(self.run_hook(BASH_IDS, {"tool_name": "execute_bash",
                                         "tool_input": {"command": "BLOCKME"}})[0], 2)


# Every Kiro tool kind with its full candidate list (devkit aliases, MCP splits, raw ID).
RUNNER_TOOLS = {
    "execute_bash": ["Bash", "execute_bash"],
    "fs_write": ["Write", "fs_write"],
    "fs_append": ["Write", "Edit", "MultiEdit", "fs_append"],
    "str_replace": ["Edit", "MultiEdit", "str_replace"],
    "code": ["Edit", "Write", "MultiEdit", "Read", "code"],
    "invoke_sub_agent": ["Agent", "Task", "invoke_sub_agent"],
    "mcp_a_b_c": ["mcp__a__b_c", "mcp__a_b__c", "mcp_a_b_c"],
}
RECORD_GUARD = """#!/usr/bin/env python3
import json, os, sys
name = json.load(sys.stdin).get("tool_name")
with open(os.environ["GUARD_LOG"], "a") as f:
    f.write(name + "\\n")
sys.exit(2 if name == os.environ.get("GUARD_BLOCK") else 0)
"""


class RunnerMatcherTableTest(unittest.TestCase):
    """Matcher kinds x Kiro tool kinds: the runner runs the guard once per candidate name
    that the matcher selects, and any run that does not exit 0 blocks."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="devkit-runner-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.runner = os.path.join(self.dir, rules.KIRO_GUARD_RUNNER)
        with open(self.runner, "wb") as f:
            f.write(rules.kiro_guard_runner_text())
        self.guard = os.path.join(self.dir, "guard.py")
        write(self.guard, RECORD_GUARD)
        os.chmod(self.guard, 0o755)
        self.log = os.path.join(self.dir, "log")

    def run_runner(self, matcher, tool, block=None):
        if os.path.exists(self.log):
            os.unlink(self.log)
        env = dict(os.environ, GUARD_LOG=self.log, GUARD_BLOCK=block or "")
        r = subprocess.run([sys.executable, self.runner, self.guard, matcher],
                           input=json.dumps({"tool_name": tool, "tool_input": {}}),
                           universal_newlines=True, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env=env)
        seen = []
        if os.path.exists(self.log):
            with open(self.log) as f:
                seen = f.read().split()
        return r.returncode, seen

    def test_table(self):
        def only(*keep):
            return lambda names: [n for n in names if n in keep]
        kinds = {
            "": list,
            "*": list,
            " * ": list,
            ".*": list,
            "Bash|Edit": only("Bash", "Edit"),
            "Edit, Write": only("Edit", "Write"),
            "^Bash$": only("Bash"),
            "(Task|MultiEdit)": only("Task", "MultiEdit"),
            "Agen.*": lambda names: [n for n in names if n.startswith("Agen")],
            "_": only(),                        # plain: the exact name "_"
            r"\w_": lambda names: [n for n in names if "_" in n],
            "mcp__.*": lambda names: [n for n in names if n.startswith("mcp__")],
            "mcp__a_b__c": only("mcp__a_b__c"),
        }
        for matcher, pick in kinds.items():
            for tool, names in RUNNER_TOOLS.items():
                if "mcp__" in matcher and not tool.startswith("mcp_"):
                    continue                    # Kiro's @ selector never sends these
                want = pick(names)
                with self.subTest(matcher=matcher, tool=tool):
                    code, seen = self.run_runner(matcher, tool)
                    self.assertEqual((code, seen), (0, want))
                    for name in want:           # a guard that blocks only this name blocks
                        code, _ = self.run_runner(matcher, tool, block=name)
                        self.assertEqual(code, 2, name)

    def test_catch_all_reaches_every_mcp_split(self):
        for matcher in ("", "*", ".*"):
            with self.subTest(matcher=matcher):
                code, _ = self.run_runner(matcher, "mcp_my_srv_query", block="mcp__my_srv__query")
                self.assertEqual(code, 2)


DUMP_GUARD = """#!/usr/bin/env python3
import json, os, sys
event = json.load(sys.stdin)
with open(os.environ["GUARD_LOG"], "a") as f:
    f.write(json.dumps(event["tool_input"], sort_keys=True) + "\\n")
"""
# Guards that check Claude keys only, as migrated guards do.
BLOCK_GUARDS = {
    "content": "sys.exit(2 if 'SECRET' in ti.get('content', '') else 0)",
    "old_string": "sys.exit(2 if 'KEEP' in ti.get('old_string', '') else 0)",
    "new_string": "sys.exit(2 if 'SECRET' in ti.get('new_string', '') else 0)",
    "prefix": "sys.exit(2 if ti.get('file_path', '').startswith('/work/project/generated/') else 0)",
}
CWD = "/work/project"
# Kiro tool ID, Kiro tool_input -> the Claude keys that the guard must also see.
KIRO_INPUTS = (
    ("fs_write", {"path": "generated/a.py", "text": "SECRET"},
     {"file_path": "/work/project/generated/a.py", "content": "SECRET"}),
    ("fs_append", {"path": "./generated/../generated/a.py", "text": "SECRET"},
     {"file_path": "/work/project/generated/a.py", "content": "SECRET"}),
    ("str_replace", {"path": "generated/a.py", "oldStr": "KEEP", "newStr": "SECRET"},
     {"file_path": "/work/project/generated/a.py", "old_string": "KEEP",
      "new_string": "SECRET"}),
    ("delete_file", {"targetFile": "generated/a.py"},
     {"file_path": "/work/project/generated/a.py"}),
    ("delete_file", {"path": "/work/project/generated/a.py"},
     {"file_path": "/work/project/generated/a.py"}),
    ("fs_write", {"command": "create", "path": "/work/project/generated/a.py",
                  "file_text": "SECRET"},
     {"file_path": "/work/project/generated/a.py", "content": "SECRET"}),
    ("fs_write", {"command": "str_replace", "path": "generated/a.py", "old_str": "KEEP",
                  "new_str": "SECRET"},
     {"file_path": "/work/project/generated/a.py", "old_string": "KEEP",
      "new_string": "SECRET"}),
    ("code", {"path": "generated/a.py"}, {"file_path": "/work/project/generated/a.py"}),
    ("read_file", {"path": "generated/a.py"}, {"file_path": "/work/project/generated/a.py"}),
    # Real captured payload (harness-fixtures/kiro/hook-inputs.jsonl).
    ("execute_bash", {"command": "echo fine", "description": "Run fourth echo command",
                      "cwd": None, "start_in_background": None, "timeout": None},
     {"command": "echo fine"}),
)


class CodeOperationTest(unittest.TestCase):
    """The Kiro `code` tool: a read-only operation has only the Read name; a write operation
    (rename_symbol, format_code) and an unknown or missing operation keep the write names
    (fail toward blocking). pattern_rewrite always previews in kiro-cli 3.9.0, unless an
    apply flag asks for a write."""

    def setUp(self):
        self.ns = {"__name__": "runner_under_test"}
        exec(compile(rules.kiro_guard_runner_text(), rules.KIRO_GUARD_RUNNER, "exec"), self.ns)

    def names(self, tool_input):
        return self.ns["candidates"]("code", tool_input)

    def test_read_only_operations(self):
        for op in rules.KIRO_CODE_READ_OPS:
            with self.subTest(op=op):
                self.assertEqual(self.names({"operation": op, "file_path": "a.py"}),
                                 ["Read", "code"])
        for op in ("search_symbols", "lookup_symbols", "get_document_symbols",
                   "pattern_search", "pattern_rewrite", "find_references", "goto_definition",
                   "get_diagnostics", "get_hover", "get_completions"):
            self.assertIn(op, rules.KIRO_CODE_READ_OPS)

    def test_write_unknown_and_missing_operations(self):
        full = ["Edit", "Write", "MultiEdit", "Read", "code"]
        for tool_input in ({"operation": "rename_symbol", "file_path": "a.py"},
                           {"operation": "format_code", "file_path": "a.py"},
                           {"operation": "format"}, {"operation": "apply_edits"},
                           {"operation": 5}, {}, None):
            with self.subTest(tool_input=tool_input):
                self.assertEqual(self.names(tool_input), full)
        self.assertEqual(self.ns["candidates"]("code"), full)
        # generate_codebase_overview, search_codebase_map: only a third-party cheat sheet
        # names them, so they are not proven reads
        for op in ("rename_symbol", "format_code", "format", "generate_codebase_overview",
                   "search_codebase_map"):
            self.assertNotIn(op, rules.KIRO_CODE_READ_OPS)
            self.assertEqual(self.names({"operation": op}), full)

    def test_pattern_rewrite_apply_flag_is_a_write(self):
        full = ["Edit", "Write", "MultiEdit", "Read", "code"]
        for flags in ({"apply": True}, {"write": True}, {"dry_run": False},
                      {"preview": False}, {"apply": "true"}, {"apply": "TRUE"},
                      {"write": "1"}, {"dry_run": "false"}, {"dry_run": "False"},
                      {"preview": "0"}, {"apply": "yes"}, {"apply": 1}):
            with self.subTest(flags=flags):
                tool_input = dict({"operation": "pattern_rewrite", "pattern": "a",
                                   "replacement": "b"}, **flags)
                self.assertEqual(self.names(tool_input), full)
        self.assertEqual(self.names({"operation": "pattern_rewrite", "dry_run": True,
                                     "apply": False}), ["Read", "code"])
        for flags in ({"apply": "false"}, {"apply": "0"}, {"dry_run": "TRUE"},
                      {"preview": "1"}, {"write": " False "}, {"apply": None}):
            with self.subTest(flags=flags):
                tool_input = dict({"operation": "pattern_rewrite"}, **flags)
                self.assertEqual(self.names(tool_input), ["Read", "code"])

    def test_guard_runner_uses_the_operation(self):
        d = tempfile.mkdtemp(prefix="devkit-runner-")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        runner = os.path.join(d, rules.KIRO_GUARD_RUNNER)
        with open(runner, "wb") as f:
            f.write(rules.kiro_guard_runner_text())
        guard = os.path.join(d, "guard.py")
        write(guard, RECORD_GUARD)
        os.chmod(guard, 0o755)
        log = os.path.join(d, "log")

        def run(op):
            if os.path.exists(log):
                os.unlink(log)
            r = subprocess.run([sys.executable, runner, guard, "Edit"],
                               input=json.dumps({"tool_name": "code", "tool_input": {
                                   "operation": op, "file_path": "src/app.py"}}),
                               universal_newlines=True, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE,
                               env=dict(os.environ, GUARD_LOG=log, GUARD_BLOCK="Edit"))
            return r.returncode
        self.assertEqual(run("rename_symbol"), 2)
        self.assertEqual(run("format_code"), 2)
        self.assertEqual(run("nobody_knows"), 2)
        self.assertEqual(run("pattern_rewrite"), 0)
        self.assertEqual(run("search_symbols"), 0)


class RunnerInputTest(unittest.TestCase):
    """Each Kiro tool payload gets the Claude tool_input keys (the Kiro keys stay), and a
    guard that checks only Claude keys blocks the Kiro event."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="devkit-runner-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.runner = os.path.join(self.dir, rules.KIRO_GUARD_RUNNER)
        with open(self.runner, "wb") as f:
            f.write(rules.kiro_guard_runner_text())
        self.log = os.path.join(self.dir, "log")

    def guard(self, name, text):
        path = os.path.join(self.dir, name)
        write(path, text)
        os.chmod(path, 0o755)
        return path

    def run_runner(self, guard, tool, tool_input, cwd=CWD):
        if os.path.exists(self.log):
            os.unlink(self.log)
        event = {"hook_event_name": "PreToolUse", "cwd": cwd, "tool_name": tool,
                 "tool_input": tool_input}
        r = subprocess.run([sys.executable, self.runner, guard, ""],
                           input=json.dumps(event), universal_newlines=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           env=dict(os.environ, GUARD_LOG=self.log))
        return r.returncode

    def test_kiro_input_gets_claude_keys(self):
        dump = self.guard("dump.py", DUMP_GUARD)
        for tool, kiro_input, want in KIRO_INPUTS:
            with self.subTest(tool=tool, keys=sorted(kiro_input)):
                self.assertEqual(self.run_runner(dump, tool, dict(kiro_input)), 0)
                with open(self.log) as f:
                    runs = [json.loads(line) for line in f.read().splitlines()]
                self.assertTrue(runs)
                for got in runs:
                    for key, value in want.items():
                        self.assertEqual(got.get(key), value, key)
                    for key, value in kiro_input.items():
                        if key not in want:
                            self.assertEqual(got.get(key), value, key)

    def test_claude_key_guards_block_kiro_events(self):
        for kind, body in BLOCK_GUARDS.items():
            guard = self.guard(kind + ".py", "#!/usr/bin/env python3\nimport json, sys\n"
                               "ti = json.load(sys.stdin)['tool_input']\n" + body + "\n")
            for tool, kiro_input, want in KIRO_INPUTS:
                blocks = ("SECRET" in want.get("content", "") if kind == "content" else
                          "KEEP" in want.get("old_string", "") if kind == "old_string" else
                          "SECRET" in want.get("new_string", "") if kind == "new_string" else
                          want.get("file_path", "").startswith("/work/project/generated/"))
                with self.subTest(kind=kind, tool=tool, keys=sorted(kiro_input)):
                    self.assertEqual(self.run_runner(guard, tool, dict(kiro_input)),
                                     2 if blocks else 0)

    def test_claude_keys_win_and_no_cwd_keeps_relative(self):
        dump = self.guard("dump.py", DUMP_GUARD)
        self.run_runner(dump, "fs_write", {"path": "a.py", "file_path": "/x/b.py",
                                           "text": "t", "content": "c"})
        with open(self.log) as f:
            got = json.loads(f.readline())
        self.assertEqual((got["file_path"], got["content"]), ("/x/b.py", "c"))
        self.run_runner(dump, "fs_write", {"path": "a.py"}, cwd=None)
        with open(self.log) as f:
            self.assertEqual(json.loads(f.readline())["file_path"], "a.py")


class EmptyGuardMatcherTest(Base):
    def test_empty_matcher_is_valid_and_means_all(self):
        write(os.path.join(self.store, "rules", "guards", "devkit-guard-e.sh"),
              "#!/bin/sh\nexit 2\n")
        rules.add_global({"kind": "guard", "match": "", "script": "devkit-guard-e.sh"})
        self.assertIn(("guard", "*"), [(r["kind"], r["match"]) for r in rules.global_records()])

    def test_migrate_imports_empty_and_missing_matcher(self):
        settings = {"hooks": {"PreToolUse": [
            {"matcher": "", "hooks": [{"type": "command",
                                       "command": "~/.claude/hooks/devkit-guard-e.sh"}]},
            {"hooks": [{"type": "command", "command": "~/.claude/hooks/devkit-guard-f.sh"}]}]}}
        write(os.path.join(self.claude, "settings.json"), json.dumps(settings, indent=4))
        for name in ("devkit-guard-e.sh", "devkit-guard-f.sh"):
            write(os.path.join(self.claude, "hooks", name), "#!/bin/sh\nexit 2\n")
        before = snapshot(self.claude)
        rules.migrate("claude")
        pairs = [(r["kind"], r["match"], r.get("script")) for r in rules.global_records()]
        self.assertIn(("guard", "*", "devkit-guard-e.sh"), pairs)
        self.assertIn(("guard", "*", "devkit-guard-f.sh"), pairs)
        # The Claude plan sees the old "" and no-matcher hooks as the same guard: no change.
        self.assertEqual([c for c in rules.apply("claude", "global")
                          if c.path.endswith("settings.json")], [])
        self.assertEqual(snapshot(self.claude), before)
        rules.migrate("claude")                     # safe to repeat
        self.assertEqual(len([r for r in rules.global_records() if r["kind"] == "guard"]), 2)


class KiroYamlFormTest(KiroBase):
    def test_unsafe_forms_are_refused(self):
        for text in ("  rules:\n    - capability: shell\n      effect: deny\n",
                     "  # c\n  policies: []\n  rules: []\n",
                     "{rules: []}\n", "[1]\n", "- a\n", "rules: &r []\n",
                     "rules: []\n---\nrules: []\n", "x: &a 1\nrules: []\n", "<<: *base\n",
                     "? rules\n: []\n", "rules: !!seq []\n",
                     "rules:\n  - capability: *cap\n    effect: deny\n",
                     "rules:\n  - capability: shell\n    match: [*x]\n    effect: deny\n",
                     '"r\\u0075les": []\n', "'ru''les': []\n",
                     '"r\\u0075les":\n  - capability: shell\n    effect: deny\n'):
            with self.subTest(text=text):
                with self.assertRaises(rules.RulesError):
                    rules._yaml_with(text, [("shell", ["rm *"], "deny")], "p.yaml")

    def test_indented_file_changes_nothing(self):
        text = "  rules:\n    - capability: shell\n      match: [\"git *\"]\n      effect: deny\n"
        write(self.user_file(), text)
        rules.add_global({"kind": "deny", "match": "Bash(sudo *)"})
        code, out, err = self.run_cli("apply", "--harness", "kiro", "--scope", "global")
        self.assertEqual(code, 1)
        self.assertIn("indented", err)
        self.assertEqual(read(self.user_file()), text)

    def test_escaped_rules_key_changes_nothing(self):
        text = '"r\\u0075les":\n  - capability: shell\n    match: ["git *"]\n    effect: deny\n'
        write(self.user_file(), text)
        rules.add_global({"kind": "deny", "match": "Bash(sudo *)"})
        code, out, err = self.run_cli("apply", "--harness", "kiro", "--scope", "global")
        self.assertEqual(code, 1)
        self.assertIn("escape", err)
        self.assertEqual(read(self.user_file()), text)

    def test_document_start_is_fine(self):
        text = "---\n# mine\nrules:\n  - capability: shell\n    match: [\"a\"]\n    effect: allow\n"
        new = rules._yaml_with(text, [("shell", ["b"], "deny")], "p.yaml")
        self.assertTrue(new.startswith(text))


class AllInstalledTest(KiroBase):
    def install_kiro(self):
        write(rules.kiro_manifest(), "{}\n")

    def local(self, repo):
        return os.path.join(repo, ".claude", "settings.local.json")

    def test_detection(self):
        self.assertEqual(rules.installed_harnesses(), [])
        self.assertEqual(rules.installed_harnesses("kiro"), ["kiro"])
        os.makedirs(self.claude)
        self.assertEqual(rules.installed_harnesses(), ["claude"])
        self.install_kiro()
        self.assertEqual(rules.installed_harnesses(), ["claude", "kiro"])

    def test_learn_rule_reaches_every_installed_harness(self):
        os.makedirs(self.claude)
        self.install_kiro()
        repo, folder = self.project()
        write(self.local(repo), json.dumps({"permissions": {"deny": ["Bash(x *)"]}}))
        with open(os.path.join(folder, "project.md"), "a") as f:
            f.write("- learn rules: `Bash(rm -rf *)` (deny)\n")
        rules.add_global({"kind": "deny", "match": "Bash(sudo *)"})
        code, out, err = self.run_cli("apply", "--harness", "all-installed", "--current",
                                      "kiro", "--project", repo)
        self.assertEqual(code, 0, err)
        self.assertIn("harnesses: claude, kiro", out)
        self.assertIn("sudo *", read(self.user_file()))                 # Kiro: written
        self.assertIn("rm -rf *", read(self.ws_file(repo)))
        # Claude: planned for the agent, not written
        self.assertEqual(read_json(self.local(repo))["permissions"]["deny"], ["Bash(x *)"])
        self.assertFalse(os.path.exists(os.path.join(self.claude, "settings.json")))
        self.assertIn("claude plan: 2 change(s)", out)
        self.assertIn('add to permissions.deny: "Bash(rm -rf *)"', out)
        self.assertIn('add to permissions.deny: "Bash(sudo *)"', out)
        harnesses, changes = rules.apply_installed(project=repo, current="kiro")
        agent_apply(changes)
        self.assertIn("Bash(rm -rf *)", read_json(self.local(repo))["permissions"]["deny"])
        self.assertIn("Bash(sudo *)", read_json(os.path.join(self.claude, "settings.json"))
                      ["permissions"]["deny"])

    def test_other_harness_never_creates_the_claude_project_file(self):
        os.makedirs(self.claude)
        self.install_kiro()
        repo, folder = self.project()
        rules.apply_installed("project", project=repo, current="kiro")
        self.assertFalse(os.path.exists(self.local(repo)))
        self.assertTrue(os.path.isfile(self.ws_file(repo)))
        harnesses, changes = rules.apply_installed("project", project=repo, current="claude")
        self.assertFalse(os.path.exists(self.local(repo)))
        agent_apply(changes)
        self.assertTrue(os.path.isfile(self.local(repo)))

    def test_claude_plan_and_kiro_file_written(self):
        os.makedirs(self.claude)
        self.install_kiro()
        repo, folder = self.project()
        self.capply("project", project=repo)                     # has the self-protect rule
        with open(os.path.join(folder, "project.md"), "a") as f:
            f.write("- learn rules: `Bash(rm -rf *)` (deny)\n")
        before = read(self.local(repo))
        code, out, err = self.run_cli("apply", "--harness", "all-installed", "--current",
                                      "claude", "--scope", "project", "--project", repo)
        self.assertEqual(code, 0, err)
        self.assertIn('add to permissions.deny: "Bash(rm -rf *)"', out)
        self.assertEqual(read(self.local(repo)), before)
        self.assertIn("rm -rf *", read(self.ws_file(repo)))
        self.assertIn(self.ws_file(repo), out)

    def test_bad_file_stops_before_any_write(self):
        os.makedirs(self.claude)
        self.install_kiro()
        repo, folder = self.project()
        write(self.ws_file(repo), "  rules: []\n")
        with self.assertRaises(rules.RulesError):
            rules.apply_installed("project", project=repo, current="claude")
        self.assertFalse(os.path.exists(self.local(repo)))

    def test_harnesses_command(self):
        self.install_kiro()
        code, out, err = self.run_cli("harnesses", "--current", "claude")
        self.assertEqual((code, out), (0, "harnesses: claude, kiro\n"))

    def test_unknown_current_is_an_argument_error(self):
        code, out, err = self.run_cli("apply", "--harness", "all-installed", "--current", "x")
        self.assertEqual(code, 2)


# ---- OpenCode renderer -------------------------------------------------------------

class OpenCodeTranslateTest(unittest.TestCase):
    def test_mapping_table(self):
        P = rules.opencode_permission
        self.assertEqual(P("Bash"), [("shell", "*")])
        self.assertEqual(P("Bash(git push *)"), [("shell", "git push *")])
        self.assertEqual(P("Bash(npm run test:*)"), [("shell", "npm run test *")])
        self.assertEqual(P("Read"), [("read", "*")])
        self.assertEqual(P("Read(//etc/passwd)"), [("read", "/etc/passwd")])
        self.assertEqual(P("Read(~/.ssh/**)"), [("read", "~/.ssh/**")])
        self.assertEqual(P("Read(/.env*)"), [("read", ".env*")])
        self.assertEqual(P("Read(/**/.env*)"), [("read", ".env*"), ("read", "*/.env*")])
        self.assertEqual(P("Read(./src/x.py)"), [("read", "src/x.py")])
        self.assertEqual(P("Read(secrets.txt)"), [("read", "secrets.txt")])
        self.assertEqual(P("Edit(/.claude/settings.local.json)"),
                         [("edit", ".claude/settings.local.json")])
        self.assertEqual(P("Write(/a)"), [("edit", "a")])
        self.assertEqual(P("MultiEdit"), [("edit", "*")])
        self.assertEqual(P("WebFetch"), [("webfetch", "*")])
        self.assertEqual(P("WebFetch(domain:example.com)"),
                         [("webfetch", "*://example.com"), ("webfetch", "*://example.com/*"),
                          ("webfetch", "*://example.com:*")])
        self.assertEqual(P("WebSearch"), [("websearch", "*")])
        self.assertEqual(P("Agent"), [("subagent", "*")])
        self.assertEqual(P("Task"), [("subagent", "*")])
        self.assertEqual(P("Skill"), [("skill", "*")])
        self.assertEqual(P("Grep"), [("grep", "*")])
        self.assertEqual(P("Glob"), [("glob", "*")])

    def test_rules_without_opencode_form(self):
        for rule in ("Agent(Explore)", "Skill(devkit:plan)", "mcp__github__create_pr",
                     "mcp__github", "WebFetch(https://x.y/z)", "WebSearch(cats)", "Glob(x)",
                     "Grep(x)", "Bash()", "Read(~user/x)", "Read(a(b))", "WebFetch(domain:a b)",
                     "not a rule!"):
            with self.subTest(rule=rule):
                self.assertIsNone(rules.opencode_permission(rule))

    def test_wildcard_is_the_opencode_matcher(self):
        W = rules._oc_wildcard
        self.assertTrue(W("git push origin main", "git push *"))
        self.assertTrue(W("git push", "git push *"))            # trailing " *" is optional
        self.assertTrue(W("a/b/.env", "*/.env*"))                # * crosses "/"
        self.assertFalse(W("git status", "git push *"))
        self.assertTrue(W("shell", "*"))
        self.assertFalse(W("a.b", "a?c"))

    def test_intersection_not_inclusion(self):
        X = rules._oc_intersects
        self.assertTrue(X(".env*", "*local"))                    # .env.local
        self.assertTrue(X("git push *", "*"))
        self.assertTrue(X("git push *", "git push"))
        self.assertFalse(X("*.pem", "*.ts"))
        self.assertFalse(X("src/*", "lib/*"))

    def test_first_apply_puts_denies_after_asks(self):
        # External review (PR3): deny Bash(git push *) then ask Bash(*) must not make the push
        # approvable (OpenCode: last matching rule wins).
        wanted = rules._opencode_wanted([{"kind": "deny", "match": "Bash(git push *)"},
                                         {"kind": "ask", "match": "Bash(*)"}], "project")
        items = []
        rules._oc_add(items, wanted)
        self.assertEqual(items, [{"action": "shell", "resource": "*", "effect": "ask"},
                                 {"action": "shell", "resource": "git push *", "effect": "deny"}])

    def test_merge_keeps_denies_last(self):
        items = [{"action": "shell", "resource": "git push *", "effect": "deny"},
                 {"action": "read", "resource": ".env*", "effect": "deny"}]
        added = rules._oc_add(items, [{"action": "shell", "resource": "*", "effect": "ask"}])
        self.assertEqual(added, [{"action": "shell", "resource": "*", "effect": "ask"},
                                 {"action": "shell", "resource": "git push *", "effect": "deny"}])
        self.assertEqual(items[-1], {"action": "shell", "resource": "git push *", "effect": "deny"})
        self.assertEqual(rules._oc_add(items, [{"action": "shell", "resource": "*",
                                                "effect": "ask"}]), [])   # idempotent

    def test_overlapping_later_allow_makes_deny_appended_again(self):
        # External review (PR3): deny read .env* then a user allow read *local: .env.local
        # would be readable. The deny is not covered and is appended again.
        items = [{"action": "read", "resource": ".env*", "effect": "deny"},
                 {"action": "read", "resource": "*local", "effect": "allow"}]
        added = rules._oc_add(items, [{"action": "read", "resource": ".env*", "effect": "deny"}])
        self.assertEqual(added, [{"action": "read", "resource": ".env*", "effect": "deny"}])
        self.assertEqual(items[-1]["effect"], "deny")

    def test_overlap_ignores_path_case_on_darwin_and_win32(self):
        # External review (PR3): deny read .env* then allow read .ENV*: OpenCode ignores path
        # case on macOS (policy.ts ignoresCase), so .env is readable. The deny is appended again.
        deny = {"action": "read", "resource": ".env*", "effect": "deny"}
        allow = {"action": "read", "resource": ".ENV*", "effect": "allow"}
        for platform, want in (("darwin", True), ("win32", True), ("linux", False)):
            with self.subTest(platform=platform):
                self.assertEqual(rules._oc_overlap(deny, allow, platform), want)
        shell = ({"action": "shell", "resource": "git push *"},
                 {"action": "shell", "resource": "GIT PUSH *"})
        self.assertFalse(rules._oc_overlap(*shell, platform="darwin"))
        self.assertTrue(rules._oc_overlap(*shell, platform="win32"))
        self.assertTrue(rules._oc_overlap({"action": "*", "resource": ".ENV"}, deny, "darwin"))
        with mock.patch.object(rules.sys, "platform", "darwin"):
            items = [dict(deny), dict(allow)]
            self.assertEqual(rules._oc_add(items, [dict(deny)]), [deny])
            self.assertEqual(items[-1], deny)


class OpenCodeHomeTest(unittest.TestCase):
    def test_overlap_expands_home_on_both_sides(self):
        # External review (PR3): deny read ~/secrets/* then ask read /home/u/secrets/x: OpenCode
        # expands ~ and $HOME for path actions (agent.ts expandHome), so the ask overrides the
        # deny. The deny is appended again after it.
        with mock.patch.object(rules, "home", return_value="/home/u"):
            deny = {"action": "read", "resource": "~/secrets/*", "effect": "deny"}
            ask = {"action": "read", "resource": "/home/u/secrets/*", "effect": "ask"}
            self.assertTrue(rules._oc_overlap(deny, ask, "linux"))
            self.assertTrue(rules._oc_overlap(
                deny, {"action": "read", "resource": "$HOME/secrets/key"}, "linux"))
            self.assertEqual(rules._oc_expand_home("edit", "$HOME"), "/home/u")
            self.assertEqual(rules._oc_expand_home("read", "$HOME\\a"), "/home/u/a")
            self.assertEqual(rules._oc_expand_home("shell", "~/x"), "~/x")   # shell text stays
            # The ask for the same path in the other form is covered by the deny: not added.
            self.assertEqual(rules._oc_add([dict(deny)], [dict(ask)]), [])
            # An ask that overlaps (absolute form) comes after the deny: the deny follows it.
            part = {"action": "read", "resource": "/home/u/secrets/k*", "effect": "ask"}
            items = [dict(deny)]
            self.assertEqual(rules._oc_add(items, [dict(part)]), [part, deny])
            self.assertEqual(items[-1], deny)
            # An equal path in the other form already covers a deny.
            items = [{"action": "read", "resource": "/home/u/secrets/*", "effect": "deny"}]
            self.assertEqual(rules._oc_add(items, [dict(deny)]), [])


class OpenCodeSubstitutionTest(unittest.TestCase):
    """External review (PR3): OpenCode substitutes {env:VAR} and {file:path} in the config text
    before it reads the rules (S/core/src/config/variable.ts)."""

    def test_env_reference_expands_before_overlap(self):
        env = {"HOME": "/home/u", "TEAM": "ops"}
        with mock.patch.dict(rules.os.environ, env, clear=True), \
                mock.patch.object(rules, "home", return_value="/home/u"):
            deny = {"action": "read", "resource": "{env:HOME}/secrets/*", "effect": "deny"}
            part = {"action": "read", "resource": "/home/u/secrets/k*", "effect": "ask"}
            self.assertTrue(rules._oc_overlap(deny, part, "linux"))
            items = [dict(deny)]
            self.assertEqual(rules._oc_add(items, [dict(part)]), [part, deny])
            self.assertEqual(items[-1], deny)
            # The same path in the other form is covered by the deny.
            ask = {"action": "read", "resource": "/home/u/secrets/*", "effect": "ask"}
            self.assertEqual(rules._oc_add([dict(deny)], [dict(ask)]), [])
            # An unset variable is "", as in OpenCode; an action may hold a reference too.
            self.assertEqual(rules._oc_substitute("a{env:NOPE}b"), "ab")
            self.assertTrue(rules._oc_overlap(
                {"action": "{env:NOPE}shell", "resource": "git push *"},
                {"action": "shell", "resource": "git push origin"}, "linux"))

    def test_file_reference_overlaps_everything(self):
        devkit = {"action": "shell", "resource": "git push *", "effect": "deny"}
        loose = {"action": "shell", "resource": "{file:./allowed.txt}", "effect": "allow"}
        other = {"action": "{file:./a.txt}", "resource": "x", "effect": "allow"}
        self.assertTrue(rules._oc_overlap(loose, devkit, "linux"))
        self.assertTrue(rules._oc_overlap(other, devkit, "linux"))
        # deny, then a {file:} allow: the deny is appended again after it.
        items = [dict(devkit), dict(loose)]
        self.assertEqual(rules._oc_add(items, [dict(devkit)]), [devkit])
        self.assertEqual(items[-1], devkit)
        # A {file:} deny never counts as the same rule as the wanted deny.
        items = [{"action": "shell", "resource": "{file:./d.txt}", "effect": "deny"}]
        self.assertEqual(rules._oc_add(items, [dict(devkit)]), [devkit])
        # A new ask after an existing {file:} deny: that deny follows the ask.
        fdeny = {"action": "read", "resource": "{file:./d.txt}", "effect": "deny"}
        ask = {"action": "read", "resource": "/x/*", "effect": "ask"}
        items = [dict(fdeny)]
        self.assertEqual(rules._oc_add(items, [dict(ask)]), [ask, fdeny])


class OpenCodeExactTextTest(unittest.TestCase):
    """External review (PR3-6): home expansion and {env:VAR} substitution follow OpenCode
    v2.4.5 exactly (agent.ts expandHome with path.posix.join; variable.ts replaceEnv)."""

    def test_home_expansion_table(self):
        cases = [
            ("read", "~", "/home/u"),
            ("read", "$HOME", "/home/u"),
            ("read", "~/", "/home/u"),
            ("read", "~//secrets/*", "/home/u/secrets/*"),
            ("edit", "~/a/../b", "/home/u/b"),
            ("read", "~/../../../etc/x", "/etc/x"),
            ("read", "~/a/./b/", "/home/u/a/b/"),
            ("read", "$HOME\\a", "/home/u/a"),
            ("external_directory", "$HOME//x//y", "/home/u/x/y"),
            ("read", "~x", "~x"),
            ("shell", "~/x", "~/x"),
            ("read", "/abs/~/x", "/abs/~/x"),
        ]
        with mock.patch.object(rules, "home", return_value="/home/u"):
            for action, resource, want in cases:
                self.assertEqual(rules._oc_expand_home(action, resource), want, resource)
        with mock.patch.object(rules, "home", return_value="C:\\Users\\u"):
            self.assertIsNone(rules._oc_expand_home("read", "~/x"))
            self.assertTrue(rules._oc_overlap({"action": "read", "resource": "~/x"},
                                              {"action": "shell", "resource": "ls"}, "linux"))

    def test_substitution_table(self):
        env = {"STAR": "/secrets/\\u002a", "PLAIN": "/p", "QUOTE": 'a"b', "TAB": "a\tb",
               "BROKEN": "a\\", "SLASH": "\\/x"}
        cases = [
            # (text, escaped form, raw form)
            ("{env:PLAIN}/*", "/p/*", "/p/*"),
            ("{env:STAR}", "/secrets/\\u002a", "/secrets/*"),
            ("{env:SLASH}", "\\/x", "/x"),
            ("{env:NOPE}x", "x", "x"),
            ("{env:QUOTE}", 'a"b', None),
            ("{env:TAB}", "a\tb", None),
            ("{env:BROKEN}", "a\\", None),
        ]
        with mock.patch.dict(rules.os.environ, env, clear=True):
            for text, escaped, raw in cases:
                self.assertEqual(rules._oc_substitute(text), escaped, text)
                self.assertEqual(rules._oc_substitute(text, raw=True), raw, text)

    def test_reviewer_cases_keep_the_deny_last(self):
        env = {"S": "/secrets/\\u002a", "Q": 'x"y'}
        with mock.patch.dict(rules.os.environ, env, clear=True), \
                mock.patch.object(rules, "home", return_value="/home/u"):
            cases = [
                # ~//secrets/* is <home>/secrets/* natively: the ask overrides it.
                ({"action": "read", "resource": "~//secrets/*", "effect": "deny"},
                 {"action": "read", "resource": "/home/u/secrets/key.txt", "effect": "ask"}),
                # {env:S} decodes to /secrets/* natively.
                ({"action": "read", "resource": "{env:S}", "effect": "deny"},
                 {"action": "read", "resource": "/secrets/key.txt", "effect": "ask"}),
                # A value that is not a JSON string part: unknown text, overlaps everything.
                ({"action": "read", "resource": "{env:Q}", "effect": "deny"},
                 {"action": "read", "resource": "/anything", "effect": "ask"}),
            ]
            for deny, ask in cases:
                text = json.dumps({"permissions": [deny]})
                new = json.loads(rules._oc_config_with(text, [dict(ask)], "f"))
                self.assertEqual(new["permissions"], [deny, ask, deny], deny["resource"])
            # The same rule in its escaped form is still the same rule (no change).
            deny = {"action": "read", "resource": "{env:S}", "effect": "deny"}
            text = json.dumps({"permissions": [deny]})
            self.assertEqual(rules._oc_config_with(text, [dict(deny)], "f"), text)


class OpenCodeJsoncTest(unittest.TestCase):
    item = {"action": "shell", "resource": "sudo *", "effect": "deny"}

    def test_strict_json_rewritten_with_indent(self):
        text = ('{"model": "x", "permissions": '
                '[{"action": "read", "resource": "*", "effect": "allow"}]}')
        new = rules._oc_config_with(text, [self.item], "f")
        data = json.loads(new)
        self.assertEqual(data["model"], "x")
        self.assertEqual(data["permissions"][-1], self.item)
        self.assertEqual(new, dump(data))

    def test_jsonc_keeps_comments_byte_for_byte(self):
        text = ('// my config\n{\n  /* model */ "model": "x", // trailing\n'
                '  "permissions": [\n    // keep me\n'
                '    {"action": "shell", "resource": "*", "effect": "allow"}, // ok\n  ],\n'
                '  "url": "http://a/b//c", // not a comment inside a string\n}\n')
        new = rules._oc_config_with(text, [self.item], "f")
        for comment in ("// my config", "/* model */", "// trailing", "// keep me", "// ok",
                        "// not a comment inside a string"):
            self.assertIn(comment, new)
        data = rules._jsonc_parse(new, "f")
        self.assertEqual(data["url"], "http://a/b//c")
        self.assertEqual(data["permissions"], [
            {"action": "shell", "resource": "*", "effect": "allow"}, self.item])
        # only insertions: the text up to the end of the old last item stays
        cut = text.index("// ok\n") + len("// ok")
        self.assertTrue(new.startswith(text[:cut]))
        self.assertTrue(new.endswith(text[text.index("],"):]))

    def test_jsonc_without_permissions_gets_member(self):
        text = '{\n  // c\n  "model": "x"\n}\n'
        new = rules._oc_config_with(text, [self.item], "f")
        self.assertIn("// c", new)
        self.assertEqual(rules._jsonc_parse(new, "f"),
                         {"model": "x", "permissions": [self.item]})
        text = '{ /* empty */ }'
        self.assertEqual(rules._jsonc_parse(rules._oc_config_with(text, [self.item], "f"), "f"),
                         {"permissions": [self.item]})

    def test_jsonc_no_trailing_comma_and_empty_array(self):
        text = '{"a": 1, // x\n "permissions": [ /* none */ ]}'
        new = rules._oc_config_with(text, [self.item, dict(self.item, resource="su *",
                                                           effect="ask")], "f")
        self.assertIn("/* none */", new)
        self.assertEqual(len(rules._jsonc_parse(new, "f")["permissions"]), 2)
        text = '{"permissions": [{"action": "a", "resource": "b", "effect": "ask"} // c\n]}'
        new = rules._oc_config_with(text, [self.item], "f")
        self.assertIn("// c", new)
        self.assertEqual(rules._jsonc_parse(new, "f")["permissions"][1], self.item)

    def test_odd_structure_refused(self):
        bad = [
            '// c\n{"permissions": {"shell": "deny"}}',        # v1 object form in permissions
            '// c\n{"permissions": ["x"]}',                    # items not objects
            '// c\n{"a": 1, "a": 2}',                          # duplicate key
            '{"a": 1, "a": 2}',
            '// c\n[1, 2]',                                    # top level not an object
            '// c\n{"a": 1',                                   # broken
            '/* open comment {"a": 1}',
            '// c\n{"permissions": [{"action": "x", "resource": "y", "effect": "maybe"}]}',
            '// c\n{"a": 1}\n{"b": 2}',
        ]
        for text in bad:
            with self.subTest(text=text):
                with self.assertRaises(rules.RulesError):
                    rules._oc_config_with(text, [self.item], "f")


class OpenCodeBase(Base):
    def setUp(self):
        super().setUp()
        self.oc = os.path.join(self.home, "xdg-config", "opencode")

    def config(self, name="opencode.json"):
        return os.path.join(self.oc, name)

    def rules_json(self):
        return os.path.join(self.oc, "devkit", "rules.json")

    def perms(self, path):
        return rules._jsonc_parse(read(path), path).get("permissions")


class OpenCodeGlobalTest(OpenCodeBase):
    agents = property(lambda self: os.path.join(self.oc, "AGENTS.md"))

    def test_home_resolution(self):
        self.assertEqual(rules.opencode_home(), self.oc)
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": ""}):
            self.assertEqual(rules.opencode_home(),
                             os.path.join(self.home, ".config", "opencode"))
        with mock.patch.dict(os.environ, {"OPENCODE_CONFIG_DIR": "/x/oc"}):
            self.assertEqual(rules.opencode_home(), "/x/oc")
        self.assertEqual(rules.opencode_manifest(),
                         os.path.join(self.oc, "devkit", "install-manifest.json"))

    def test_empty_config_dir_is_an_error(self):
        # OpenCode reads OPENCODE_CONFIG_DIR with ?? (S/util/src/global.ts:79): an empty value is
        # set, and an empty path is the current folder. devkit does not follow it: rules.py
        # stops with a clear error and exits 1 before it writes anything.
        with mock.patch.dict(os.environ, {"OPENCODE_CONFIG_DIR": ""}):
            self.assertEqual(devkitlib.opencode_config_dir(),
                             ("", devkitlib.OPENCODE_EMPTY_CONFIG_DIR))
            with self.assertRaises(rules.RulesError) as cm:
                rules.opencode_home()
            self.assertIn("OPENCODE_CONFIG_DIR is set but empty", str(cm.exception))
            rules.add_global({"kind": "deny", "match": "Bash(git push --force *)"})
            code, out, err = self.run_cli("apply", "--harness", "opencode", "--scope", "global")
            self.assertEqual(code, 1, out)
            self.assertIn("OPENCODE_CONFIG_DIR is set but empty", err)
            self.assertFalse(os.path.exists(self.oc))
        self.assertEqual(devkitlib.opencode_config_dir(), (self.oc, ""))

    def test_new_config_file(self):
        rules.add_global({"kind": "deny", "match": "Bash(git push --force *)"})
        rules.add_global({"kind": "ask", "match": "Bash(npm publish*)"})
        rules.add_global({"kind": "allow", "match": "Bash(ls *)"})          # Claude-only
        rules.add_global({"kind": "deny", "match": "Agent(Explore)"})      # no form
        rules.apply("opencode", "global")
        # asks first, denies last: OpenCode uses the last matching rule.
        self.assertEqual(read_json(self.config()), {"permissions": [
            {"action": "shell", "resource": "npm publish*", "effect": "ask"},
            {"action": "shell", "resource": "git push --force *", "effect": "deny"}]})
        self.assertEqual(rules.OPENCODE_SKIPPED, [("global", "deny", "Agent(Explore)")])
        self.assertFalse(os.path.exists(self.config("opencode.jsonc")))
        self.assertEqual(rules.apply("opencode", "global"), [])

    def test_existing_strict_json_keeps_keys_and_backup(self):
        old = dump({"$schema": "https://opencode.ai/config.json", "model": "a/b"})
        write(self.config(), old)
        rules.add_global({"kind": "deny", "match": "Read(~/.ssh/**)"})
        rules.apply("opencode", "global")
        data = read_json(self.config())
        self.assertEqual(data["model"], "a/b")
        self.assertEqual(data["permissions"], [
            {"action": "read", "resource": "~/.ssh/**", "effect": "deny"},
            {"action": "edit", "resource": "~/.ssh/**", "effect": "deny"}])
        backups = [n for n in os.listdir(self.oc) if n.startswith("opencode.json.bak-")]
        self.assertEqual(len(backups), 1)
        self.assertEqual(read(os.path.join(self.oc, backups[0])), old)

    def test_jsonc_preferred_and_comments_kept(self):
        write(self.config(), "{}\n")
        old = '{\n  // mine\n  "model": "a/b",\n}\n'
        write(self.config("opencode.jsonc"), old)
        rules.add_global({"kind": "deny", "match": "Bash(sudo *)"})
        rules.apply("opencode", "global")
        self.assertEqual(read(self.config()), "{}\n")                  # untouched
        new = read(self.config("opencode.jsonc"))
        self.assertIn("  // mine\n", new)
        self.assertEqual(self.perms(self.config("opencode.jsonc")),
                         [{"action": "shell", "resource": "sudo *", "effect": "deny"}])
        self.assertEqual(rules.apply("opencode", "global"), [])

    def test_odd_jsonc_changes_nothing(self):
        old = '// c\n{"permissions": {"shell": "deny"}}\n'
        write(self.config("opencode.jsonc"), old)
        rules.add_global({"kind": "deny", "match": "Bash(sudo *)"})
        rules.add_global({"kind": "line", "match": "Never x. (2026-12-08: c.)"})
        with self.assertRaises(rules.RulesError):
            rules.apply("opencode", "global")
        self.assertEqual(read(self.config("opencode.jsonc")), old)
        self.assertFalse(os.path.exists(self.agents))

    def test_add_or_stricter(self):
        def S(resource, effect):
            return {"action": "shell", "resource": resource, "effect": effect}
        write(self.config(), dump({"permissions": [
            S("curl *", "deny"), S("*", "allow"),    # a later broad allow shadows the deny
            S("sudo *", "deny"),                     # covers deny and ask
            S("rm *", "ask"),                        # ask, then deny: append deny
            S("git push *", "deny"), S("git push *", "allow"),   # later allow wins: append
            S("make *", "deny"), S("ls *", "allow"),  # a later unrelated allow: covered
        ]}))
        for rule in ("Bash(sudo *)", "Bash(rm *)", "Bash(git push *)", "Bash(curl *)",
                     "Bash(make *)"):
            rules.add_global({"kind": "deny", "match": rule})
        rules.add_global({"kind": "ask", "match": "Bash(sudo *)"})
        rules.apply("opencode", "global")
        self.assertEqual(self.perms(self.config())[8:], [
            S("rm *", "deny"), S("git push *", "deny"), S("curl *", "deny")])
        self.assertEqual(rules.apply("opencode", "global"), [])

    def test_both_config_files_are_one_rule_list(self):
        # OpenCode loads opencode.json, then opencode.jsonc (discovery.ts names): a broad ask
        # in jsonc would override a json deny, so the deny is added again in jsonc (last).
        def S(resource, effect):
            return {"action": "shell", "resource": resource, "effect": effect}
        write(self.config(), dump({"permissions": [S("git push *", "deny")],
                                   "instructions": ["/x.md"]}))
        write(self.config("opencode.jsonc"), "{\n  // mine\n}\n")
        rules.add_global({"kind": "ask", "match": "Bash(*)"})
        rules.apply("opencode", "global")
        self.assertEqual(self.perms(self.config()), [S("git push *", "deny")])   # untouched
        self.assertEqual(self.perms(self.config("opencode.jsonc")),
                         [S("*", "ask"), S("git push *", "deny")])
        self.assertEqual(rules.apply("opencode", "global"), [])
        # A deny that the json file already gives (and nothing later weakens) is covered.
        rules.add_global({"kind": "deny", "match": "Bash(git push *)"})
        self.assertEqual(rules.apply("opencode", "global")[0].path, self.rules_json())
        self.assertEqual(len(self.perms(self.config("opencode.jsonc"))), 2)
        # A json deny that a later jsonc allow overrides is added again in jsonc.
        write(self.config(), dump({"permissions": [S("rm *", "deny")]}))
        write(self.config("opencode.jsonc"), dump({"permissions": [S("*", "allow")]}))
        rules.add_global({"kind": "deny", "match": "Bash(rm *)"})
        rules.apply("opencode", "global")
        self.assertEqual(self.perms(self.config("opencode.jsonc"))[-1], S("rm *", "deny"))

    def test_legacy_permission_and_tools_keys_count_in_load_order(self):
        # External review (PR3): permission {"bash": {"git push *": "deny"}} is a native
        # shell deny (normalize.ts migrates tools, then permission, then permissions). A new
        # ask Bash(*) would override it, so the deny is appended again after the ask.
        def S(resource, effect):
            return {"action": "shell", "resource": resource, "effect": effect}
        write(self.config(), dump({"permission": {"bash": {"git push *": "deny"}}}))
        rules.add_global({"kind": "ask", "match": "Bash(*)"})
        rules.apply("opencode", "global")
        data = read_json(self.config())
        self.assertEqual(data["permission"], {"bash": {"git push *": "deny"}})   # untouched
        self.assertEqual(data["permissions"], [S("*", "ask"), S("git push *", "deny")])
        self.assertEqual(rules.apply("opencode", "global"), [])
        # tools {"bash": false} is a shell deny of "*"; a legacy string covers every action.
        effective = rules._oc_effective({"tools": {"bash": False, "write": True},
                                         "permission": "ask",
                                         "permissions": [S("ls", "allow")]}, "f")
        self.assertEqual(effective, [S("*", "deny"),
                                     {"action": "edit", "resource": "*", "effect": "allow"},
                                     {"action": "*", "resource": "*", "effect": "ask"},
                                     S("ls", "allow")])
        for bad in ({"tools": {"bash": "no"}}, {"permission": 1},
                    {"permission": {"bash": {"x": "block"}}}, {"permission": "maybe"}):
            with self.subTest(bad=bad), self.assertRaises(rules.RulesError):
                rules._oc_effective(bad, "f")

    def test_global_denies_also_go_to_rules_json(self):
        # agents.<id>.permissions load after the config rules (agent.ts), so the plugin
        # enforces the devkit global denies itself; asks stay in the config only.
        rules.add_global({"kind": "deny", "match": "Bash(git push *)"})
        rules.add_global({"kind": "ask", "match": "Bash(npm publish*)"})
        rules.apply("opencode", "global")
        self.assertEqual(read_json(self.rules_json())["global"], {"permissions": [
            {"action": "shell", "resource": "git push *", "effect": "deny"}]})
        self.assertEqual(rules.apply("opencode", "global"), [])

    def test_out_of_scope_global_rules_go_to_the_config_only(self):
        # The plugin covers shell, read, write, edit, patch, grep and glob only (2026-12-08):
        # a WebFetch or WebSearch deny goes to the native config, not to rules.json.
        rules.add_global({"kind": "deny", "match": "Bash(git push *)"})
        rules.add_global({"kind": "deny", "match": "WebFetch"})
        rules.add_global({"kind": "deny", "match": "WebSearch"})
        rules.add_global({"kind": "deny", "match": "mcp__github"})
        rules.apply("opencode", "global")
        self.assertEqual(read_json(self.config())["permissions"], [
            {"action": "shell", "resource": "git push *", "effect": "deny"},
            {"action": "webfetch", "resource": "*", "effect": "deny"},
            {"action": "websearch", "resource": "*", "effect": "deny"}])
        self.assertEqual(read_json(self.rules_json())["global"], {"permissions": [
            {"action": "shell", "resource": "git push *", "effect": "deny"}]})
        self.assertEqual(rules.OPENCODE_NATIVE_ONLY, [("global", "deny", "WebFetch"),
                                                      ("global", "deny", "WebSearch")])
        self.assertEqual(rules.OPENCODE_SKIPPED, [("global", "deny", "mcp__github")])
        out = io.StringIO()
        with redirect_stdout(out):
            rules._print_skipped()
        self.assertIn("rule WebFetch (global) is outside the devkit plugin scope", out.getvalue())

    own = property(lambda self: os.path.join(self.oc, "devkit", "global-rules.md"))

    def test_no_agents_md_lines_go_to_own_file_listed_in_instructions(self):
        # OpenCode reads ~/.claude/CLAUDE.md only while AGENTS.md is missing: never create it.
        rules.add_global({"kind": "line", "match": "Use short sentences. (2026-12-08: c.)"})
        rules.apply("opencode", "global")
        self.assertFalse(os.path.exists(self.agents))
        text = read(self.own)
        self.assertIn(rules._STEER_BEGIN, text)
        self.assertIn("- Use short sentences. (2026-12-08: c.)\n", text)
        self.assertFalse(text.startswith("---"))                       # no front matter
        self.assertEqual(read_json(self.config()), {"instructions": [self.own]})
        self.assertEqual(rules.apply("opencode", "global"), [])
        rules.add_global({"kind": "line", "match": "Second rule."})
        rules.add_global({"kind": "deny", "match": "Bash(sudo *)"})
        rules.apply("opencode", "global")
        self.assertEqual(read(self.own).count(rules._STEER_BEGIN), 1)
        self.assertIn("- Second rule.\n", read(self.own))
        data = read_json(self.config())
        self.assertEqual(data["instructions"], [self.own])
        self.assertEqual(data["permissions"],
                         [{"action": "shell", "resource": "sudo *", "effect": "deny"}])
        # a user AGENTS.md made later: devkit keeps its own file, the lines never split
        write(self.agents, "# mine\n")
        rules.add_global({"kind": "line", "match": "Third rule."})
        rules.apply("opencode", "global")
        self.assertEqual(read(self.agents), "# mine\n")
        self.assertIn("- Third rule.\n", read(self.own))

    def test_instructions_added_to_jsonc_with_comments_and_user_entries(self):
        old = '{\n  // mine\n  "instructions": ["~/notes.md"], // keep\n  "model": "a/b",\n}\n'
        write(self.config("opencode.jsonc"), old)
        rules.add_global({"kind": "line", "match": "Rule one."})
        rules.apply("opencode", "global")
        new = read(self.config("opencode.jsonc"))
        self.assertIn("  // mine\n", new)
        self.assertIn("// keep", new)
        data = rules._jsonc_parse(new, "f")
        self.assertEqual(data["instructions"], ["~/notes.md", self.own])
        self.assertEqual(data["model"], "a/b")
        self.assertEqual(rules.apply("opencode", "global"), [])

    def test_odd_instructions_refused(self):
        old = '{"instructions": "x.md"}'
        write(self.config(), old)
        rules.add_global({"kind": "line", "match": "Rule one."})
        with self.assertRaises(rules.RulesError):
            rules.apply("opencode", "global")
        self.assertEqual(read(self.config()), old)
        self.assertFalse(os.path.exists(self.own))

    def test_agents_md_user_text_kept(self):
        old = "# My rules\n\nBe kind."
        write(self.agents, old)
        rules.add_global({"kind": "line", "match": "Rule one."})
        rules.apply("opencode", "global")
        new = read(self.agents)
        self.assertTrue(new.startswith(old + "\n"))
        self.assertIn("- Rule one.\n" + rules._STEER_END, new)
        self.assertTrue(any(n.startswith("AGENTS.md.bak-") for n in os.listdir(self.oc)))
        self.assertFalse(os.path.exists(self.own))
        self.assertFalse(os.path.exists(self.config()))              # no instructions entry
        rules.add_global({"kind": "line", "match": "Rule two."})
        rules.apply("opencode", "global")
        self.assertIn("- Rule two.\n", read(self.agents))

    def test_agents_md_link_to_claude_md_is_never_written(self):
        # External review (PR3): an AGENTS.md link to ~/.claude/CLAUDE.md would get a Python
        # write into a Claude file. The lines go to devkit's own file instead.
        claude_md = os.path.join(self.home, ".claude", "CLAUDE.md")
        write(claude_md, "# Claude rules\n")
        os.makedirs(self.oc, exist_ok=True)
        os.symlink(claude_md, self.agents)
        rules.add_global({"kind": "line", "match": "Rule one."})
        with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            rules.apply("opencode", "global")
        self.assertIn("Claude file", err.getvalue())
        self.assertEqual(read(claude_md), "# Claude rules\n")
        self.assertTrue(os.path.islink(self.agents))
        self.assertIn("- Rule one.\n", read(self.own))
        self.assertEqual(read_json(self.config()), {"instructions": [self.own]})

    def test_shared_symlink_target_with_claude_md_is_never_written(self):
        # External review (PR3): ~/.claude/CLAUDE.md and AGENTS.md both link to
        # ~/dotfiles/AGENTS.md. A write to AGENTS.md would change the Claude instructions.
        target = os.path.join(self.home, "dotfiles", "AGENTS.md")
        write(target, "# shared\n")
        os.makedirs(os.path.join(self.home, ".claude"), exist_ok=True)
        os.symlink(target, os.path.join(self.home, ".claude", "CLAUDE.md"))
        os.makedirs(self.oc, exist_ok=True)
        os.symlink(target, self.agents)
        rules.add_global({"kind": "line", "match": "Rule one."})
        with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            rules.apply("opencode", "global")
        self.assertIn("Claude file", err.getvalue())
        self.assertEqual(read(target), "# shared\n")
        self.assertIn("- Rule one.\n", read(self.own))
        self.assertEqual(read_json(self.config()), {"instructions": [self.own]})

    def test_claude_config_dir_files_are_claude_files(self):
        # External review (PR3): with CLAUDE_CONFIG_DIR, that folder's CLAUDE.md is the Claude
        # file (https://code.claude.com/docs/en/claude-directory). A shared dotfiles target of
        # it and AGENTS.md is never written by Python.
        cdir = os.path.join(self.home, "claude-cfg")
        os.makedirs(cdir)
        target = os.path.join(self.home, "dotfiles", "rules.md")
        write(target, "# shared\n")
        os.symlink(target, os.path.join(cdir, "CLAUDE.md"))
        os.makedirs(self.oc, exist_ok=True)
        os.symlink(target, self.agents)
        self.assertFalse(rules._is_claude_file(self.agents))
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": cdir}):
            self.assertTrue(rules._is_claude_file(self.agents))
            self.assertTrue(rules._is_claude_file(os.path.join(cdir, "settings.json")))
            rules.add_global({"kind": "line", "match": "Rule one."})
            with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
                rules.apply("opencode", "global")
        self.assertIn("Claude file", err.getvalue())
        self.assertEqual(read(target), "# shared\n")
        self.assertIn("- Rule one.\n", read(self.own))

    def test_python_write_to_a_claude_target_of_the_plan_stops_the_run(self):
        # A planned Claude file (by_agent) and a Python change with the same real file: no write.
        target = os.path.join(self.home, "dotfiles", "x.md")
        write(target, "x\n")
        link = os.path.join(self.home, "elsewhere", "y.md")
        os.makedirs(os.path.dirname(link))
        os.symlink(target, link)
        change = rules.Change(link, b"x\n", b"y\n", None)
        with self.assertRaises(rules.RulesError):
            rules._write_all([change], [target])
        self.assertEqual(read(target), "x\n")
        rules._write_all([change])                     # not a Claude file: written
        self.assertEqual(read(target), "y\n")

    def test_agents_md_link_to_a_dotfiles_file_is_written_through(self):
        target = os.path.join(self.home, "dotfiles", "AGENTS.md")
        write(target, "# mine\n")
        os.makedirs(self.oc, exist_ok=True)
        os.symlink(target, self.agents)
        rules.add_global({"kind": "line", "match": "Rule one."})
        rules.apply("opencode", "global")
        self.assertTrue(os.path.islink(self.agents))
        self.assertIn("- Rule one.\n", read(target))
        self.assertFalse(os.path.exists(self.own))

    def test_agents_md_broken_markers(self):
        for old in ("x\n" + rules._STEER_END + "\n" + rules._STEER_BEGIN + "\n",
                    "x\n" + rules._STEER_BEGIN + "\n- a\n"):
            with self.subTest(old=old):
                write(self.agents, old)
                rules.add_global({"kind": "line", "match": "Rule one."})
                with self.assertRaises(rules.RulesError):
                    rules.apply("opencode", "global")
                self.assertEqual(read(self.agents), old)

    def add_guard(self, name="devkit-guard-push.sh", body="#!/bin/sh\nexit 2\n", match="Bash"):
        write(os.path.join(self.store, "rules", "guards", name), body)
        rules.add_global({"kind": "guard", "match": match, "script": name})

    def test_guard_copied_and_listed(self):
        self.add_guard()
        self.add_guard(match="Edit|Write")
        rules.apply("opencode", "global")
        dst = os.path.join(self.oc, "devkit", "guards", "devkit-guard-push.sh")
        self.assertEqual(read(dst), "#!/bin/sh\nexit 2\n")
        self.assertTrue(os.stat(dst).st_mode & stat.S_IXUSR)
        self.assertEqual(read_json(self.rules_json()), {"version": 1, "projects": {}, "guards": [
            {"matcher": "Bash", "script": dst}, {"matcher": "Edit|Write", "script": dst}]})
        self.assertEqual(rules.apply("opencode", "global"), [])

    def test_differing_guard_script_refused(self):
        self.add_guard()
        dst = os.path.join(self.oc, "devkit", "guards", "devkit-guard-push.sh")
        write(dst, "#!/bin/sh\nexit 0\n")
        with self.assertRaises(rules.RulesError):
            rules.apply("opencode", "global")
        self.assertEqual(read(dst), "#!/bin/sh\nexit 0\n")
        self.assertFalse(os.path.exists(self.rules_json()))

    def test_import_global_is_empty(self):
        self.assertEqual(rules.OpenCodeRenderer().import_global(), [])


class OpenCodeProjectTest(OpenCodeBase):
    def test_rules_json_for_two_projects(self):
        repo1, _ = self.project()
        repo2, _ = self.project(setup_line="- setup rules: `Bash(sudo *)` (deny), "
                                "`Agent(Explore)` (deny)\n")
        rules.apply("opencode", "project", project=repo1)
        rules.apply("opencode", "project", project=repo2)
        data = read_json(self.rules_json())
        self.assertEqual(data["version"], 1)
        self.assertEqual(sorted(data["projects"]), sorted([os.path.realpath(repo1),
                                                           os.path.realpath(repo2)]))
        p1 = data["projects"][os.path.realpath(repo1)]["permissions"]
        self.assertIn({"action": "shell", "resource": "gh pr merge*", "effect": "deny"}, p1)
        self.assertIn({"action": "read", "resource": "*/.env*", "effect": "deny"}, p1)
        self.assertIn({"action": "edit", "resource": "*/.env*", "effect": "deny"}, p1)
        self.assertIn({"action": "shell", "resource": "git reset --hard*", "effect": "ask"}, p1)
        self.assertEqual(data["projects"][os.path.realpath(repo2)]["permissions"],
                         [{"action": "shell", "resource": "sudo *", "effect": "deny"}])
        self.assertEqual(rules.OPENCODE_SKIPPED, [("project", "deny", "Agent(Explore)")])
        self.assertFalse(os.path.exists(os.path.join(repo1, ".opencode")))
        self.assertFalse(os.path.exists(os.path.join(repo1, "opencode.json")))
        self.assertEqual(rules.apply("opencode", "project", project=repo1), [])
        backups = [n for n in os.listdir(os.path.dirname(self.rules_json())) if ".bak-" in n]
        self.assertEqual(len(backups), 1)                  # the second project changed it

    def test_out_of_scope_project_rules_stay_out_of_rules_json(self):
        repo, _ = self.project(setup_line="- setup rules: `Bash(sudo *)` (deny), "
                               "`WebFetch(domain:example.com)` (deny), `WebSearch` (ask)\n")
        rules.apply("opencode", "project", project=repo)
        perms = read_json(self.rules_json())["projects"][os.path.realpath(repo)]["permissions"]
        self.assertEqual(perms, [{"action": "shell", "resource": "sudo *", "effect": "deny"}])
        self.assertEqual(rules.OPENCODE_NATIVE_ONLY, [
            ("project", "deny", "WebFetch(domain:example.com)"), ("project", "ask", "WebSearch")])
        self.assertFalse(os.path.exists(self.config()))

    def test_project_and_global_share_one_rules_json_change(self):
        repo, _ = self.project()
        write(os.path.join(self.store, "rules", "guards", "g.sh"), "#!/bin/sh\n")
        rules.add_global({"kind": "guard", "match": "Bash", "script": "g.sh"})
        changes = rules.apply("opencode", "all", project=repo)
        self.assertEqual([c.path for c in changes].count(self.rules_json()), 1)
        data = read_json(self.rules_json())
        self.assertEqual(len(data["guards"]), 1)
        self.assertIn(os.path.realpath(repo), data["projects"])

    def test_unknown_rules_json_shape_refused(self):
        repo, _ = self.project()
        for text in ('{"version": 2}', '{"other": 1}', '[]', '{"projects": []}',
                     '{"projects": {"/x": {"permissions": [1]}}}', '{oops',
                     '{"projects": {"/x": {"permissions": {"action": "shell", '
                     '"resource": "*", "effect": "deny"}}}}',
                     '{"projects": {"/x": {"permissions": [{"action": "shell", '
                     '"resource": "*", "effect": "deny", "x": 1}]}}}',
                     '{"projects": {"rel": {"permissions": []}}}',
                     '{"global": []}',
                     '{"global": {"permissions": [{"action": "shell", "resource": "*", '
                     '"effect": "ask"}]}}'):
            with self.subTest(text=text):
                write(self.rules_json(), text)
                with self.assertRaises(rules.RulesError):
                    rules.apply("opencode", "project", project=repo)
                self.assertEqual(read(self.rules_json()), text)

    def test_cli_dry_run_writes_nothing(self):
        repo, _ = self.project()
        rules.add_global({"kind": "deny", "match": "Bash(sudo *)"})
        code, out, err = self.run_cli("apply", "--harness", "opencode", "--project", repo,
                                      "--dry-run")
        self.assertEqual(code, 0, err)
        self.assertIn(self.rules_json(), out)
        self.assertIn('"sudo *"', out)
        self.assertFalse(os.path.exists(self.oc))
        code, out, err = self.run_cli("apply", "--harness", "opencode", "--project", repo)
        self.assertEqual(code, 0, err)
        self.assertTrue(os.path.isfile(self.rules_json()))
        self.assertTrue(os.path.isfile(self.config()))

    def test_cli_reports_skipped(self):
        repo, _ = self.project(setup_line="- setup rules: `Agent(Explore)` (deny)\n")
        code, out, err = self.run_cli("apply", "--harness", "opencode", "--scope", "project",
                                      "--project", repo)
        self.assertEqual(code, 0, err)
        self.assertIn("no OpenCode form", out)
        self.assertIn("Agent(Explore)", out)


class OpenCodeInstalledTest(OpenCodeBase):
    def test_detection_needs_the_manifest(self):
        self.assertEqual(rules.installed_harnesses(), [])
        self.assertEqual(rules.installed_harnesses("opencode"), ["opencode"])
        os.makedirs(self.oc)                                 # a config dir alone is not enough
        self.assertEqual(rules.installed_harnesses(), [])
        write(rules.opencode_manifest(), "{}\n")
        self.assertEqual(rules.installed_harnesses(), ["opencode"])
        os.makedirs(self.claude)
        self.assertEqual(rules.installed_harnesses(), ["claude", "opencode"])

    def test_all_installed_reaches_opencode(self):
        os.makedirs(self.claude)
        write(rules.opencode_manifest(), "{}\n")
        repo, _ = self.project()
        rules.add_global({"kind": "deny", "match": "Bash(sudo *)"})
        code, out, err = self.run_cli("apply", "--harness", "all-installed", "--current",
                                      "claude", "--project", repo)
        self.assertEqual(code, 0, err)
        self.assertIn("harnesses: claude, opencode", out)
        self.assertIn(os.path.realpath(repo), read_json(self.rules_json())["projects"])
        self.assertIn({"action": "shell", "resource": "sudo *", "effect": "deny"},
                      read_json(self.config())["permissions"])


if __name__ == "__main__":
    unittest.main()

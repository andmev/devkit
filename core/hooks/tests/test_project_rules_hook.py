"""project_rules_hook.py: the Kiro PreToolUse hook that applies the devkit project rules in
every folder of the project (subfolders and worktrees), not only in the launch folder that
Kiro hashes for workspace-roots.

Every test uses a temporary DEVKIT_HOME, HOME and KIRO_HOME.
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from _util import HOOKS, activate, git, make_repo, use_store
import project_rules_hook as hook
import rules

SCRIPT = os.path.join(HOOKS, "project_rules_hook.py")
RULES = ("- setup rules: `Bash(echo SMOKEDENY*)` (deny), `Bash(git push --force*)` (ask), "
         "`Read(/.env*)` (deny), `Edit(/secret/**)` (deny), `WebFetch(domain:evil.com)` (deny), "
         "`Bash(gh pr merge*)` (allow)\n")


class Base(unittest.TestCase):
    def setUp(self):
        use_store(self)
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="devkit-prh-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.kiro = os.path.join(self.tmp, "kiro")
        env = mock.patch.dict(os.environ, {"HOME": os.path.join(self.tmp, "home"),
                                           "KIRO_HOME": self.kiro})
        env.start()
        self.addCleanup(env.stop)
        self.repo = make_repo(remote="https://github.com/acme/app.git")
        self.addCleanup(shutil.rmtree, self.repo, True)
        self.folder = activate(self.repo)
        with open(os.path.join(self.folder, "project.md"), "a") as f:
            f.write(RULES)
        self.sub = os.path.join(self.repo, "sub")
        os.makedirs(self.sub)

    def run_hook(self, cwd, tool, tool_input, raw=None):
        event = {"session_id": "sess_1", "hook_event_name": "PreToolUse", "cwd": cwd,
                 "tool_name": tool, "tool_input": tool_input}
        err = io.StringIO()
        stdin = io.StringIO(raw if raw is not None else json.dumps(event))
        code = hook.main(["project_rules_hook.py", "--harness", "kiro"], stdin=stdin, err=err)
        return code, err.getvalue()

    def assertBlocked(self, cwd, tool, tool_input, *needles):
        code, err = self.run_hook(cwd, tool, tool_input)
        self.assertEqual(code, 2, (tool, tool_input, err))
        for needle in needles:
            self.assertIn(needle, err)
        return err

    def assertAllowed(self, cwd, tool, tool_input):
        code, err = self.run_hook(cwd, tool, tool_input)
        self.assertEqual(code, 0, (tool, tool_input, err))
        self.assertEqual(err, "")


class DenyTest(Base):
    def test_subfolder_shell_deny_blocks(self):
        err = self.assertBlocked(self.sub, "execute_bash", {"command": "echo SMOKEDENY1"},
                                 "Bash(echo SMOKEDENY*)", "deny")
        self.assertIn(os.path.join(self.folder, "project.md"), err)

    def test_kiro_cmd_key_and_root(self):
        self.assertBlocked(self.repo, "execute_bash", {"cmd": "echo SMOKEDENY1"})

    def test_compound_wrapped_and_nested_commands(self):
        for command in ("cd /tmp && echo SMOKEDENY1", "ls; echo SMOKEDENY1 | cat",
                        'echo "$(echo SMOKEDENY2)"', "echo `echo SMOKEDENY3`",
                        "FOO=1 timeout 5 echo SMOKEDENY4", "bash -c 'echo SMOKEDENY5'",
                        "nohup /bin/echo SMOKEDENY6", "(echo SMOKEDENY7)",
                        'echo "SMOKEDENY8"', "true\necho SMOKEDENY9", "eval echo SMOKEDENY10"):
            with self.subTest(command=command):
                self.assertBlocked(self.sub, "execute_bash", {"command": command})

    def test_unparseable_command_still_checked(self):
        self.assertBlocked(self.sub, "execute_bash", {"command": "echo SMOKEDENY1 'open"})

    def test_other_commands_pass(self):
        for command in ("echo fine", "echo SMOKE", "git status", "gh pr merge 1"):
            with self.subTest(command=command):
                self.assertAllowed(self.sub, "execute_bash", {"command": command})

    def test_worktree_of_the_project(self):
        wt = os.path.join(self.tmp, "wt")
        git(self.repo, "worktree", "add", "-q", wt, "-b", "feat")
        os.makedirs(os.path.join(wt, "deep"))
        self.assertBlocked(os.path.join(wt, "deep"), "execute_bash",
                           {"command": "echo SMOKEDENY1"})
        # path rules are relative to the worktree root too
        self.assertBlocked(os.path.join(wt, "deep"), "fs_write",
                           {"path": "../.env", "text": "x"})

    def test_read_deny_covers_reads_and_writes(self):
        self.assertBlocked(self.sub, "read_file", {"path": os.path.join(self.repo, ".env")})
        self.assertBlocked(self.sub, "fs_write", {"path": "../.env.local", "text": "x"})
        self.assertBlocked(self.repo, "str_replace", {"path": ".env", "oldStr": "a",
                                                      "newStr": "b"})
        self.assertAllowed(self.sub, "read_file", {"path": os.path.join(self.repo, "app.py")})
        self.assertAllowed(self.sub, "read_file", {"path": os.path.join(self.tmp, ".env")})

    def test_edit_deny_covers_writes_only(self):
        self.assertBlocked(self.sub, "fs_write", {"path": "../secret/a.txt", "text": "x"})
        self.assertBlocked(self.sub, "delete_file", {"targetFile": "../secret/a.txt"})
        self.assertBlocked(self.repo, "code", {"operation": "rename_symbol",
                                               "file_path": "secret/a.py"})
        self.assertAllowed(self.sub, "read_file", {"path": "../secret/a.txt"})

    def test_web_fetch_domain(self):
        self.assertBlocked(self.sub, "web_fetch", {"url": "https://api.evil.com/x"})
        self.assertBlocked(self.sub, "web_fetch", {"url": "https://evil.com"})
        self.assertAllowed(self.sub, "web_fetch", {"url": "https://notevil.com/"})

    def test_bare_tool_and_mcp_rules(self):
        with open(os.path.join(self.folder, "project.md"), "a") as f:
            f.write("- learn rules: `WebSearch` (deny), `mcp__github__*` (deny)\n")
        self.assertBlocked(self.sub, "remote_web_search", {"query": "x"})
        self.assertBlocked(self.sub, "mcp_github_create_issue", {})
        self.assertAllowed(self.sub, "mcp_linear_list", {})


class AskTest(Base):
    def test_ask_blocks_with_a_message_in_a_subfolder(self):
        self.assertBlocked(self.sub, "execute_bash", {"command": "git push --force origin x"},
                           "Bash(git push --force*)", "ask", "cannot ask", self.repo)

    def test_ask_is_left_to_kiro_where_the_native_rule_applies(self):
        rules.apply("kiro", "project", project=self.repo)
        self.assertAllowed(self.repo, "execute_bash", {"command": "git push --force origin x"})
        # deny rules still block there
        self.assertBlocked(self.repo, "execute_bash", {"command": "echo SMOKEDENY1"})
        # the native file is for the root only: a subfolder still blocks
        self.assertBlocked(self.sub, "execute_bash", {"command": "git push --force origin x"})


class NoProjectTest(Base):
    def test_repo_without_devkit(self):
        other = make_repo(remote="https://github.com/acme/other.git")
        self.addCleanup(shutil.rmtree, other, True)
        self.assertAllowed(other, "execute_bash", {"command": "echo SMOKEDENY1"})

    def test_not_a_repo(self):
        self.assertAllowed(self.tmp, "execute_bash", {"command": "echo SMOKEDENY1"})

    def test_bad_event_outside_a_project(self):
        with mock.patch("os.getcwd", return_value=self.tmp):
            code, err = self.run_hook(None, None, None, raw="not json")
        self.assertEqual((code, err), (0, ""))


class FailClosedTest(Base):
    def set_project_md(self, data: bytes):
        with open(os.path.join(self.folder, "project.md"), "wb") as f:
            f.write(data)

    def test_malformed_rule_line_blocks(self):
        self.set_project_md(b"# p\n- setup rules: `Bash(rm *)` (deny), `Bash(x *\n")
        self.assertBlocked(self.sub, "execute_bash", {"command": "echo fine"},
                           "project.md", "malformed")

    def test_unknown_kind_blocks(self):
        self.set_project_md(b"# p\n- setup rules: `Bash(rm *)` (forbid)\n")
        self.assertBlocked(self.sub, "execute_bash", {"command": "echo fine"}, "malformed")

    def test_not_utf8_blocks(self):
        self.set_project_md(b"# p\n- setup rules: `Bash(rm *)` (deny) \xff\xfe\n")
        self.assertBlocked(self.sub, "execute_bash", {"command": "echo fine"}, "project.md")

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root reads any file")
    def test_unreadable_blocks(self):
        path = os.path.join(self.folder, "project.md")
        os.chmod(path, 0)
        self.addCleanup(os.chmod, path, 0o644)
        self.assertBlocked(self.sub, "execute_bash", {"command": "echo fine"}, "project.md")

    def test_empty_and_none_rule_lines_are_fine(self):
        self.set_project_md(b"# p\n- setup rules: none\n- learn rules:\n")
        self.assertAllowed(self.sub, "execute_bash", {"command": "echo SMOKEDENY1"})

    def test_bad_event_inside_a_project_blocks(self):
        with mock.patch("os.getcwd", return_value=self.sub):
            code, err = self.run_hook(None, None, None, raw="not json")
        self.assertEqual(code, 2)
        self.assertIn("event", err)


class ScriptTest(Base):
    def test_cli_exit_codes(self):
        def run(command):
            event = {"session_id": "s", "hook_event_name": "PreToolUse", "cwd": self.sub,
                     "tool_name": "execute_bash", "tool_input": {"command": command}}
            return subprocess.run([sys.executable, SCRIPT, "--harness", "kiro"],
                                  input=json.dumps(event), capture_output=True, text=True,
                                  timeout=30)
        p = run("echo SMOKEDENY1")
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("SMOKEDENY", p.stderr)
        p = run("echo fine")
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))


class BashPatternTest(unittest.TestCase):
    """Claude Code Bash rule matching (https://code.claude.com/docs/en/permissions,
    "Wildcard patterns")."""

    def m(self, rule, command):
        return hook.bash_matches(rule, command)

    def test_patterns(self):
        self.assertTrue(self.m("npm run build", "npm run build"))
        self.assertFalse(self.m("npm run build", "npm run build --watch"))
        self.assertTrue(self.m("npm run *", "npm run"))
        self.assertTrue(self.m("ls *", "ls -la"))
        self.assertFalse(self.m("ls *", "lsof"))
        self.assertTrue(self.m("ls*", "lsof"))
        self.assertTrue(self.m("ls:*", "ls"))
        self.assertTrue(self.m("git * main", "git push origin main"))
        self.assertFalse(self.m("* --help *", "npm --help"))
        self.assertTrue(self.m("rm *", "FOO=bar rm -rf tmp/"))
        self.assertTrue(self.m("grep *", "xargs grep pattern"))
        self.assertTrue(self.m("*", "anything at all"))


if __name__ == "__main__":
    unittest.main()

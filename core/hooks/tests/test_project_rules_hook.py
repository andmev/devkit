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

    def test_read_deny_covers_search_tools(self):
        # ext-findings-klf-3: grep_search / file_search over a denied folder
        with open(os.path.join(self.folder, "project.md"), "a") as f:
            f.write("- learn rules: `Read(/secret/**)` (deny)\n")
        secret = os.path.join(self.repo, "secret")
        self.assertBlocked(self.repo, "grep_search", {"pattern": "key", "path": "secret"})
        self.assertBlocked(self.sub, "grep_search", {"pattern": "key", "path": secret})
        self.assertBlocked(self.repo, "grep_search", {"pattern": "key", "include": "secret/**"})
        self.assertBlocked(self.repo, "grep_search", {"pattern": "k", "path": ".",
                                                      "include": "secre?/**/*.txt"})
        self.assertBlocked(self.repo, "grep_search", {"pattern": "k", "include": "**/*.env*"})
        self.assertBlocked(self.repo, "file_search", {"pattern": "secret/**"})
        self.assertBlocked(self.repo, "file_search", {"pattern": "**/*", "path": "secret"})
        self.assertBlocked(self.repo, "list_directory", {"path": "secret"})
        self.assertBlocked(self.repo, "grep_search", {"pattern": "k", "paths": ["src", secret]})
        self.assertBlocked(self.repo, "read_file",
                           {"operations": [{"mode": "Line", "path": "secret/a.txt"}]})
        self.assertBlocked(self.repo, "code", {"operation": "search_symbols",
                                               "path": "secret/a.py"})
        # a read-class tool without any path input: devkit cannot see what it reads
        self.assertBlocked(self.repo, "grep_search", {"pattern": "key"}, "(deny)")
        self.assertBlocked(self.repo, "list_directory", {})
        # searches that cannot reach a denied file
        self.assertAllowed(self.repo, "grep_search", {"pattern": "secret", "path": "src"})
        self.assertAllowed(self.repo, "grep_search", {"pattern": "k", "path": "src",
                                                      "include": "*.py"})
        self.assertAllowed(self.repo, "file_search", {"pattern": "src/**/*.py"})
        self.assertAllowed(self.repo, "list_directory", {"path": "src"})

    def test_edit_deny_covers_writes_only(self):
        self.assertBlocked(self.sub, "fs_write", {"path": "../secret/a.txt", "text": "x"})
        self.assertBlocked(self.sub, "delete_file", {"targetFile": "../secret/a.txt"})
        self.assertBlocked(self.repo, "code", {"operation": "rename_symbol",
                                               "file_path": "secret/a.py"})
        self.assertAllowed(self.sub, "read_file", {"path": "../secret/a.txt"})

    def test_code_write_operations_are_writes(self):
        # kiro-cli 3.9.0 payload: operation + RELATIVE file_path (backlog
        # kiro-code-tool-permission-capability). A rename or format can change files beyond
        # file_path (https://kiro.dev/docs/tools/code-intelligence/, Permissions), so any
        # Edit/Write path deny of the project blocks it.
        self.set_rules(RULES.replace("`Read(/.env*)` (deny), ", ""))
        for op in ("rename_symbol", "format_code", "format", "nobody_knows"):
            with self.subTest(op=op):
                self.assertBlocked(self.repo, "code", {"operation": op,
                                                       "file_path": "secret/a.py"},
                                   "Edit(/secret/**)", "(deny)")
                err = self.assertBlocked(self.repo, "code", {"operation": op,
                                                             "file_path": "src/app.py"},
                                         "Edit(/secret/**)", "(deny)", op)
                self.assertIn("beyond", err)
        self.assertBlocked(self.sub, "code", {"file_path": "app.py"}, "Edit(/secret/**)")
        self.assertBlocked(self.repo, "code", {"operation": "pattern_rewrite",
                                               "file_path": "src/app.py", "pattern": "a",
                                               "replacement": "b", "apply": True},
                           "Edit(/secret/**)")

    def set_rules(self, line):
        path = os.path.join(self.folder, "project.md")
        with open(path) as f:
            text = f.read().replace(RULES, line)
        with open(path, "w") as f:
            f.write(text)

    def test_code_write_meets_any_path_read_deny(self):
        # a Read deny also blocks writes, and a rename can touch any file: every path Read
        # deny of the project blocks a code write (fail toward blocking)
        self.set_rules("- setup rules: `Read(/src/secrets/**)` (deny)\n")
        for op in ("rename_symbol", "format_code", "nobody_knows"):
            with self.subTest(op=op):
                err = self.assertBlocked(self.repo, "code", {"operation": op,
                                                             "file_path": "src/app.py"},
                                         "Read(/src/secrets/**)", "(deny)",
                                         "path Read deny rule")
                self.assertNotIn("Edit/Write path rule", err)
        self.assertAllowed(self.repo, "code", {"operation": "search_symbols",
                                               "file_path": "src/app.py"})

    def test_code_write_message_names_an_edit_rule(self):
        self.set_rules("- setup rules: `Edit(/secret/**)` (deny)\n")
        err = self.assertBlocked(self.repo, "code", {"operation": "rename_symbol",
                                                     "file_path": "src/app.py"},
                                 "Edit(/secret/**)", "Edit/Write path rule")
        self.assertNotIn("Read deny", err)

    def test_code_write_message_names_a_read_ask_rule(self):
        # a Read ask rule is named as an ask rule, not as a Read deny rule
        self.set_rules("- setup rules: `Read(/src/**)` (ask)\n")
        err = self.assertBlocked(self.repo, "code", {"operation": "rename_symbol",
                                                     "file_path": "src/app.py"},
                                 "Read(/src/**)", "(ask)", "path Read ask rule",
                                 "by its file_path")
        self.assertNotIn("Read deny", err)
        self.assertNotIn("every path Read", err)
        self.assertNotIn("Edit/Write path rule", err)

    def test_code_write_ignores_a_read_ask_rule_elsewhere(self):
        self.set_rules("- setup rules: `Read(/docs/**)` (ask)\n")
        self.assertAllowed(self.repo, "code", {"operation": "rename_symbol",
                                               "file_path": "src/app.py"})

    def test_code_read_operations_are_reads(self):
        # pattern_rewrite "Always previews - use write tools to apply" (kiro-cli 3.9.0)
        for op in ("pattern_rewrite", "search_symbols", "get_document_symbols",
                   "find_references"):
            with self.subTest(op=op):
                self.assertAllowed(self.repo, "code", {"operation": op,
                                                       "file_path": "secret/a.py",
                                                       "pattern": "a", "replacement": "b"})
        # a Read path deny still covers a read operation
        self.assertBlocked(self.repo, "code", {"operation": "get_document_symbols",
                                               "file_path": ".env.py"}, "Read(/.env*)")

    def test_code_write_without_write_rules_passes(self):
        path = os.path.join(self.folder, "project.md")
        with open(path) as f:
            text = f.read().replace(RULES, "- setup rules: `Bash(echo SMOKEDENY*)` (deny)\n")
        with open(path, "w") as f:
            f.write(text)
        self.assertAllowed(self.repo, "code", {"operation": "rename_symbol",
                                               "file_path": "src/app.py"})
        self.assertBlocked(self.repo, "execute_bash", {"command": "echo SMOKEDENY1"})

    def test_code_write_meets_a_write_ask_rule(self):
        with open(os.path.join(self.folder, "project.md"), "a") as f:
            f.write("- learn rules: `Write(/docs/**)` (ask)\n")
        path = os.path.join(self.folder, "project.md")
        with open(path) as f:
            text = f.read().replace("`Edit(/secret/**)` (deny), ", "").replace(
                "`Read(/.env*)` (deny), ", "")
        with open(path, "w") as f:
            f.write(text)
        self.assertBlocked(self.repo, "code", {"operation": "rename_symbol",
                                               "file_path": "src/app.py"},
                           "Write(/docs/**)", "(ask)")
        self.assertAllowed(self.repo, "code", {"operation": "search_symbols",
                                               "file_path": "docs/a.py"})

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


class WrapperTest(Base):
    """Wrapper options that take a separate value, `sh -c --`, `env -S` and dynamic names."""

    def test_wrapper_options_with_values(self):
        for command in ("sudo -u root echo SMOKEDENY1", "sudo -g wheel -u root echo SMOKEDENY1",
                        "sudo -C 3 echo SMOKEDENY1", "sudo --user root echo SMOKEDENY1",
                        "timeout -s KILL 5 echo SMOKEDENY1", "timeout -k 2 5 echo SMOKEDENY1",
                        "timeout --signal=KILL 5 echo SMOKEDENY1",
                        "env -u X echo SMOKEDENY1", "env -C /tmp echo SMOKEDENY1",
                        "env -i FOO=1 echo SMOKEDENY1", "env -S 'echo SMOKEDENY1'",
                        "xargs -I {} echo SMOKEDENY1 {}", "xargs -n 1 -P 4 echo SMOKEDENY1",
                        "xargs -d , echo SMOKEDENY1", "stdbuf -o L echo SMOKEDENY1",
                        "stdbuf -i 0 -e L echo SMOKEDENY1", "nice -n 5 echo SMOKEDENY1",
                        "ionice -c 3 echo SMOKEDENY1", "ionice -c 2 -n 7 echo SMOKEDENY1",
                        "exec -a name echo SMOKEDENY1", "sudo -u root env -u X nice -n 1 echo SMOKEDENY1",
                        "ls | xargs -I {} sudo -u root echo SMOKEDENY1 {}"):
            with self.subTest(command=command):
                self.assertBlocked(self.sub, "execute_bash", {"command": command})

    def test_shell_c_with_double_dash(self):
        for command in ('sh -c -- "echo SMOKEDENY1"', "bash -c -- 'echo SMOKEDENY1'",
                        "bash -lc 'echo SMOKEDENY1'"):
            with self.subTest(command=command):
                self.assertBlocked(self.sub, "execute_bash", {"command": command})

    def test_dynamic_command_names_block(self):
        for command in ("X=echo; $X SMOKEDENY1", '"$X" anything',
                        "sudo -u root $X y", "`which echo` y", "$(which echo) y", "${X} y"):
            with self.subTest(command=command):
                self.assertBlocked(self.sub, "execute_bash", {"command": command},
                                   "built at run time")

    def test_dynamic_name_ask_rule_only(self):
        with open(os.path.join(self.folder, "project.md"), "w") as f:
            f.write("# p\n- setup rules: `Bash(git push --force*)` (ask)\n")
        self.assertBlocked(self.sub, "execute_bash", {"command": "$GIT push"}, "(ask)",
                           "built at run time")

    def test_dynamic_name_without_shell_rules_passes(self):
        with open(os.path.join(self.folder, "project.md"), "w") as f:
            f.write("# p\n- setup rules: `Read(/.env*)` (deny)\n")
        self.assertAllowed(self.sub, "execute_bash", {"command": "$EDITOR x"})

    def test_plain_commands_with_options_pass(self):
        for command in ("sudo -u root ls", "timeout -s KILL 5 make", "xargs -I {} rm {}",
                        "echo $HOME", 'echo "$(date)"', "nice -n 5 echo fine"):
            with self.subTest(command=command):
                self.assertAllowed(self.sub, "execute_bash", {"command": command})


class ShellSyntaxTest(Base):
    """Backslash-newline, nesting depth and single quotes, as bash reads them."""

    def test_table(self):
        deep = "eval " * 12 + "ls"
        cases = [
            # (command, blocked)
            ("ec\\\nho SMOKEDENY1", True),                 # continuation joins the word
            ("echo \\\nSMOKEDENY1", True),
            ('bash -c "ec\\\nho SMOKEDENY1"', True),       # also inside double quotes
            ("echo 'ec\\\nho SMOKEDENY1'", False),         # literal in single quotes
            ("eval eval eval eval eval 'echo SMOKEDENY1'", True),
            ("eval eval eval eval eval eval eval 'echo SMOKEDENY1'", True),
            (deep, True),                                  # deeper than MAX_NESTING: block
            ("echo '$(echo SMOKEDENY1)'", False),          # single quotes: literal text
            ("echo '`echo SMOKEDENY1`'", False),
            ("echo \"it's\" '$(echo SMOKEDENY1)'", False),
            ('echo "$(echo SMOKEDENY1)"', True),           # double quotes: substitution runs
            ("echo \"it's $(echo SMOKEDENY1)\"", True),
            ("echo $(true $(echo SMOKEDENY1))", True),     # nested substitution
            ("echo $(echo ')' ; echo SMOKEDENY1)", True),  # a quoted ) inside the body
            ("ls <(echo SMOKEDENY1)", True),
            ("echo $'x' $(echo SMOKEDENY1)", True),
            ("echo 'open $(echo SMOKEDENY1)", True),       # no closing quote: still checked
            ("echo $(echo SMOKEDENY1", True),              # no closing ): still checked
            # external review 2026-12-08 (ext-findings-klf-2)
            ("if true; then echo SMOKEDENY1; fi", True),   # reserved words before the command
            ("env -S'echo SMOKEDENY1'", True),             # attached env -S string
            ("env -S 'echo\\_SMOKEDENY1'", True),          # env's own \_ separator
            ("echo $'SMOKEDENY1'", True),                  # ANSI-C quoting
            ("$'\\145cho' SMOKEDENY1", True),              # ANSI-C command word: echo
            ("cat <<'EOF'\necho SMOKEDENY1\nEOF", False),  # a quoted heredoc body is text
        ]
        for command, blocked in cases:
            with self.subTest(command=command):
                if blocked:
                    self.assertBlocked(self.sub, "execute_bash", {"command": command})
                else:
                    self.assertAllowed(self.sub, "execute_bash", {"command": command})

    def test_too_deep_message(self):
        self.assertBlocked(self.sub, "execute_bash", {"command": "eval " * 12 + "ls"},
                           "deeper than %d levels" % hook.MAX_NESTING)


class AskTest(Base):
    def test_ask_blocks_with_a_message_in_a_subfolder(self):
        self.assertBlocked(self.sub, "execute_bash", {"command": "git push --force origin x"},
                           "Bash(git push --force*)", "ask", "cannot ask", self.repo)

    def test_ask_in_a_worktree_names_the_main_checkout(self):
        wt = os.path.join(self.tmp, "wt")
        git(self.repo, "worktree", "add", "-q", wt, "-b", "feat")
        err = self.assertBlocked(wt, "execute_bash", {"command": "git push --force origin x"},
                                 "(ask)", "project root %s " % self.repo)
        self.assertNotIn("project root %s " % os.path.realpath(wt), err)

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

    def test_rule_that_raises_blocks(self):
        # `[z-a]` passes rules._validate but is a bad regex range: the check raises.
        self.set_project_md(b"# p\n- setup rules: `Read(/[z-a]*)` (deny)\n")
        self.assertBlocked(self.sub, "read_file", {"path": os.path.join(self.repo, "a.txt")},
                           "check failed", "error")

    def test_unexpected_error_blocks(self):
        with mock.patch.object(hook, "decide", side_effect=RuntimeError("boom")):
            code, err = self.run_hook(self.sub, "execute_bash", {"command": "ls"})
        self.assertEqual(code, 2)
        self.assertIn("boom", err)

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

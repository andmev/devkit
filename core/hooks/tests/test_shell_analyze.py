"""shell_analyze.py: the shared shell analyzer. The tables are ported from the shell tables of
adapters/opencode/devkit.test.js, plus the cases of the external review (2026-12-08)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import shell_analyze as sa  # noqa: E402


def texts(command):
    return [" ".join(c.argv) for c in sa.analyze(command).commands]


def primary(command):
    return [c.argv for c in sa.analyze(command).commands if c.primary]


def hits(command, prog="git push"):
    """True when the command can run `prog` (a form starts with it) or cannot be analyzed."""
    an = sa.analyze(command)
    if sa.opaque(an):
        return True
    return any(t == prog or t.startswith(prog + " ") for t in texts(command))


class TokenizerTest(unittest.TestCase):
    def test_words(self):
        self.assertEqual(primary("2>/dev/null git push origin main"),
                         [["git", "push", "origin", "main"]])
        self.assertEqual(primary("a 'b c' \"d $X\" e\\ f"), [["a", "b c", "d $X", "e f"]])
        self.assertEqual(primary("echo $(git push) | tee >(wc) 2>&1"),
                         [["git", "push"], ["echo", "$(git push)"], ["wc"], ["tee", ">(wc)"]])
        self.assertEqual(primary("a; b && c || d & e\nf"),
                         [["a"], ["b"], ["c"], ["d"], ["e"], ["f"]])
        an = sa.analyze("x=1 y=$'a\\tb' cmd")
        self.assertEqual(an.commands[0].argv, ["cmd"])
        self.assertEqual(an.commands[0].assigns, ["x=1", "y=a\tb"])

    def test_ansi_c(self):
        self.assertEqual(sa.ansi_c("\\x41\\101\\u0042\\n"), "AAB\n")
        self.assertEqual(sa.ansi_c("push\\0x"), "push")
        self.assertEqual(primary("echo $'SMOKEDENY1'"), [["echo", "SMOKEDENY1"]])

    def test_dynamic_words(self):
        c = sa.analyze("git $X \"$(date)\" 'lit$'").commands[-1]
        self.assertEqual(c.argv, ["git", "$X", "$(date)", "lit$"])
        self.assertEqual(c.dynamic, [False, True, True, False])

    def test_redirects_are_kept_apart(self):
        c = sa.analyze("echo x > out.txt 2>&1").commands[0]
        self.assertEqual(c.argv, ["echo", "x"])
        self.assertEqual(c.redirects, [(">", "out.txt"), (">&", "1")])

    def test_heredoc_bodies(self):
        self.assertEqual(primary("cat <<'EOF'\ngit push\nEOF\necho done"),
                         [["cat"], ["echo", "done"]])
        self.assertIn(["git", "push"], primary("cat <<EOF\n$(git push)\nEOF"))
        self.assertNotIn(["git", "push"], primary("cat <<'EOF'\n$(git push)\nEOF"))
        self.assertEqual(primary('git commit -m "$(cat <<\'EOF\'\nfix: x\n\nbody\nEOF\n)"'),
                         [["cat"], ["git", "commit", "-m", "$(cat <<'EOF'\nfix: x\n\nbody\nEOF\n)"]])
        self.assertTrue(hits("cat <<EOF | sh\ngit push\nEOF"))   # sh reads stdin


class ShellTableTest(unittest.TestCase):
    """devkit.test.js: forms that hide `git push` and forms that cannot run it."""

    BLOCKED = [
        "(git push origin main)", "echo $(git push origin main)", "echo `git push origin main`",
        "FOO=1 git push origin main", 'FOO="a b" BAR=2 git push origin main',
        "git  push   origin main", "git\tpush origin main", "env FOO=1 git push",
        "command git push", "sudo -E git push", 'g"it" push origin', "git \\\npush origin",
        "ls; { git push; }", "cat <(git push)", "eval 'git push'", "bash -c 'git push'",
        "sh -ec 'git push'", "$CMD push origin", "echo (", "echo `x",
        # compound commands
        "if true; then git push origin main; fi", "if git push; then :; fi",
        "if ! git push; then :; else git status; fi",
        "if false; then :; elif true; then git push; fi", "while true; do git push; done",
        "until git push; do :; done", "for x in a b; do git push origin $x; done",
        "select x in a; do git push; done", "time git push", "case $x in a) git push;; esac",
        "f() { git push; }; f", "function f { echo; }", "coproc git status",
        # quotes, redirections, dynamic words
        "2>/dev/null git push origin main", "git $'push' origin main", ">out git push",
        'git "push"', "g\\it push", "$(echo git) push", "${X}push",
        "git push origin main 2>&1 >/dev/null", "&>log git push", "git 2>/dev/null push",
        "<in git push", "git $'\\x70ush'", 'git $"push"', "git 'pu'\"sh\" x",
        "sudo -u root git push", "$X", "g* push", "echo 'unterminated",
        # env -S
        "env -S'git push origin main'", "env -S 'git push origin main'",
        'env -S"git push origin main"', "env -Sgit\\ push origin main",
        "env -iS'git push origin main'", "env -i -S 'git push' origin main",
        "env --split-string='git push origin main'", "env --split-string 'git push origin main'",
        "env --sp='git push' origin main", "/usr/bin/env -S'git push origin main'",
        "env -S'FOO=1 git push' origin main", "env -S'-i git push' origin main",
        "sudo -u me env -S'git push' origin", "env -S'env -S\"git push\"' origin",
        "nohup /usr/bin/env -S'git push' origin &",
        "env -S'git\\_push origin'", 'env -S"$CMD"', "env -S'${X}push'",
    ]
    PASSED = [
        "git status", "echo git push", "git status && echo $(date)", "bash script.sh",
        "if true; then git status; fi", "for f in *.md; do wc -l $f; done",
        'git commit -m "fix case and function names"', "cat a <<< b",
        'git commit -m "push it" 2>/dev/null', "npm test > out.txt 2>&1",
        "find . -name '*.js' -exec wc -l {} \\;", "ls *.md # git push", "echo $HOME",
        "git status --porcelain | grep push", "env -S'git status'", "env FOO=1 git status",
        "env -- git status", "ls | xargs grep x", "env -u S git status", "echo $((1 + 2))",
        "cat <<'EOF'\nhello\nEOF", "git status -- npm run deploy:main",
    ]

    def test_blocked(self):
        for command in self.BLOCKED:
            with self.subTest(command=command):
                self.assertTrue(hits(command), command)

    def test_passed(self):
        for command in self.PASSED:
            with self.subTest(command=command):
                self.assertFalse(hits(command), (command, sa.opaque(sa.analyze(command)),
                                                 texts(command)))


class ReviewFindingsTest(unittest.TestCase):
    """The 8 findings of the external review (ext-findings-klf-2)."""

    def test_wrappers_are_unwrapped(self):
        an = sa.analyze("env CI=1 sh -c 'npm --prefix app run release'")
        self.assertIn(["npm", "--prefix", "app", "run", "release"],
                      [c.argv for c in an.commands])

    def test_env_chdir(self):
        c = sa.analyze("env -C app npm run release").commands[0]
        self.assertEqual((c.argv, c.chdir), (["npm", "run", "release"], ["app"]))
        c = sa.analyze("env --chdir=app npm run x").commands[0]
        self.assertEqual(c.chdir, ["app"])
        c = sa.analyze("env -C $D npm run x").commands[0]
        self.assertEqual(c.chdir, [None])
        nested = [c for c in sa.analyze("env -C app sh -c 'npm run x'").commands
                  if c.argv[0] == "npm"]
        self.assertEqual(nested[0].chdir, ["app"])

    def test_if_then(self):
        self.assertIn(["echo", "SMOKEDENY1"], primary("if true; then echo SMOKEDENY1; fi"))

    def test_env_split_attached_and_escapes(self):
        self.assertIn(["echo", "SMOKEDENY1"], primary("env -S'echo SMOKEDENY1'"))
        self.assertIn(["echo", "SMOKEDENY1"], primary("env -S 'echo\\_SMOKEDENY1'"))
        self.assertEqual(sa.env_split('a\\_b "c\\_d" \'e\\nf\' #x'), ["a", "b", "c d", "e\\nf"])
        self.assertEqual(sa.env_split("a\\cb c"), ["a"])
        self.assertIsNone(sa.env_split("a $X"))
        # env does not read shell operators: `git push; ls` is the words git, push;, ls
        self.assertIn(["git", "push;", "ls"], primary("env -S'git push; ls'"))
        self.assertIsNone(sa.env_split("a\\qb"))

    def test_ansi_c_argument(self):
        self.assertIn(["echo", "SMOKEDENY1"], primary("echo $'SMOKEDENY1'"))

    def test_command_word_only(self):
        self.assertEqual(primary("git status -- npm run deploy:main"),
                         [["git", "status", "--", "npm", "run", "deploy:main"]])


class ReviewFindings3Test(unittest.TestCase):
    """The analyzer findings of the external review ext-findings-klf-3."""

    # (command, a command that must be found, or None: the call must be unresolved)
    FOUND = [
        ("eval -- 'echo SMOKEDENY1'", ["echo", "SMOKEDENY1"]),
        ("eval -- -- x", ["--", "x"]),
        ("bash --rcfile /dev/null -c 'echo SMOKEDENY1'", ["echo", "SMOKEDENY1"]),
        ("bash -rcfile /dev/null -c 'echo SMOKEDENY1'", ["echo", "SMOKEDENY1"]),
        ("bash --init-file x --norc -c 'echo SMOKEDENY1'", ["echo", "SMOKEDENY1"]),
        ("bash --norc --noprofile -e -o pipefail -c 'echo SMOKEDENY1'", ["echo", "SMOKEDENY1"]),
        ("bash -eo pipefail -c 'echo SMOKEDENY1'", ["echo", "SMOKEDENY1"]),
        ("bash -O extglob +O nullglob -c 'echo SMOKEDENY1'", ["echo", "SMOKEDENY1"]),
        ("bash +o posix -c 'echo SMOKEDENY1'", ["echo", "SMOKEDENY1"]),
        ("bash -c -e 'echo SMOKEDENY1'", ["echo", "SMOKEDENY1"]),
        ("bash -c - 'echo SMOKEDENY1'", ["echo", "SMOKEDENY1"]),
        ("bash -c -- 'echo SMOKEDENY1' arg0", ["echo", "SMOKEDENY1"]),
        ("zsh --emulate sh -o errexit -c 'echo SMOKEDENY1'", ["echo", "SMOKEDENY1"]),
        ("zsh --no-rcs -c 'echo SMOKEDENY1'", ["echo", "SMOKEDENY1"]),
        ("fish --no-config -c 'echo SMOKEDENY1'", ["echo", "SMOKEDENY1"]),
        ("fish --command='echo SMOKEDENY1'", ["echo", "SMOKEDENY1"]),
        ("fish -C 'echo SMOKEDENY1' -c true", ["echo", "SMOKEDENY1"]),
        ("cat <<EOF\nhi\nEO\\\nF\necho SMOKEDENY1", ["echo", "SMOKEDENY1"]),
        ("cat <<EO\\\nF\nhi\nEOF\necho SMOKEDENY1", ["echo", "SMOKEDENY1"]),
        ("cat <<\"E\"'O'F\nhi\nEOF\necho SMOKEDENY1", ["echo", "SMOKEDENY1"]),
        ("cat <<E\\OF\nhi\nEOF\necho SMOKEDENY1", ["echo", "SMOKEDENY1"]),
    ]
    UNRESOLVED = [
        "bash --weird x -c 'echo SMOKEDENY1'", "bash -Q -c 'echo SMOKEDENY1'",
        "bash -e$X -c 'echo SMOKEDENY1'", "dash --rcfile x -c 'echo SMOKEDENY1'",
        "fish --weird -c 'echo SMOKEDENY1'", "bash --rcfile=x -c 'echo SMOKEDENY1'",
    ]

    def test_bodies_are_found(self):
        for command, want in self.FOUND:
            with self.subTest(command=command):
                an = sa.analyze(command)
                self.assertIn(want, [c.argv for c in an.commands], (an.commands, an.unresolved))

    def test_unreadable_options_are_unresolved(self):
        for command in self.UNRESOLVED:
            with self.subTest(command=command):
                self.assertTrue(sa.opaque(sa.analyze(command)), command)

    def test_quoted_heredoc_keeps_continuations(self):
        # a quoted delimiter: the body is literal, `EO\` + `F` does not end it
        self.assertNotIn(["echo", "SMOKEDENY1"],
                         primary("cat <<'EOF'\nEO\\\nF\necho SMOKEDENY1\nEOF"))
        # an escaped backslash before the newline does not join the lines
        self.assertNotIn(["echo", "SMOKEDENY1"],
                         primary("cat <<EOF\nEO\\\\\nF\necho SMOKEDENY1\nEOF"))

    def test_eval_runs_in_the_current_shell(self):
        an = sa.analyze('eval "cd app"; npm run release')
        by = {" ".join(c.argv): c.scope for c in an.commands}
        self.assertEqual(by["cd app"], ())
        self.assertEqual(by["npm run release"], ())
        an = sa.analyze("bash -c 'cd app'; npm run release")
        self.assertNotEqual({" ".join(c.argv): c.scope for c in an.commands}["cd app"], ())


class LimitTest(unittest.TestCase):
    def test_depth(self):
        self.assertEqual(sa.opaque(sa.analyze("eval " * 7 + "ls")), "")
        self.assertIn("deeper than %d" % sa.MAX_NESTING, sa.opaque(sa.analyze("eval " * 12 + "ls")))
        deep = "echo " + "$(" * 30 + "x" + ")" * 30
        self.assertIn("deeper", sa.opaque(sa.analyze(deep)))

    def test_continuations_and_single_quotes(self):
        self.assertEqual(primary("ec\\\nho SMOKEDENY1"), [["echo", "SMOKEDENY1"]])
        self.assertEqual(primary("echo '$(echo SMOKEDENY1)'"), [["echo", "$(echo SMOKEDENY1)"]])
        self.assertEqual(sa.join_continuations("a\\\nb 'c\\\nd'"), "ab 'c\\\nd'")

    def test_scopes(self):
        an = sa.analyze("(cd app; true); npm run x $(cd b)")
        by = {" ".join(c.argv): c.scope for c in an.commands}
        self.assertNotEqual(by["cd app"], ())
        self.assertEqual(by["npm run x $(cd b)"], ())
        self.assertNotEqual(by["cd b"], ())

    def test_precommand_guesses(self):
        cmds = sa.analyze("sudo --weird val git push").commands
        self.assertTrue(any(c.argv == ["git", "push"] and not c.primary for c in cmds))
        self.assertTrue(sa.analyze("echo x | xargs git").commands[1].xargs)

    def test_timeout_duration(self):
        self.assertEqual(primary("timeout -k 2 5 make"), [["make"]])


if __name__ == "__main__":
    unittest.main()

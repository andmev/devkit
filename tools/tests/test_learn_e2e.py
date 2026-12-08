"""End to end: one global deny rule that learn adds reaches all three harnesses.

Install devkit for Kiro and OpenCode with tools/install.py, add one global deny rule with
rules.py (the copy that the Claude plugin runs), then run `apply --harness all-installed`.
Check the Claude plan, Kiro settings/permissions.yaml and OpenCode opencode.json. Temporary
HOME, XDG_CONFIG_HOME and KIRO_HOME; nothing touches the real ~/.claude, ~/.kiro, ~/.config or
~/.devkit. Python 3.9 compatible.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
INSTALL = os.path.join(REPO, "tools", "install.py")
RULES = os.path.join(REPO, "plugins", "devkit", "hooks", "rules.py")
RULE = "Bash(git push --force *)"


class LearnRuleReachesAllHarnessesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="devkit-learn-e2e-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = os.path.join(self.tmp, "home")
        self.kiro = os.path.join(self.tmp, "kiro-home")
        self.oc = os.path.join(self.tmp, "xdg", "opencode")
        os.makedirs(os.path.join(self.home, ".claude"))
        self.env = dict(os.environ, HOME=self.home, KIRO_HOME=self.kiro,
                        XDG_CONFIG_HOME=os.path.join(self.tmp, "xdg"),
                        DEVKIT_OPENCODE_BIN=os.path.join(self.tmp, "no-such-opencode"))
        for name in ("DEVKIT_HOME", "OPENCODE_CONFIG_DIR", "DEVKIT_OPENCODE_MODELS"):
            self.env.pop(name, None)

    def run_ok(self, *argv):
        r = subprocess.run([sys.executable] + list(argv), env=self.env, cwd=self.tmp,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def read(self, *parts):
        with open(os.path.join(*parts)) as f:
            return f.read()

    def test_one_deny_rule_reaches_claude_kiro_and_opencode(self):
        self.run_ok(INSTALL, "--harness", "kiro")
        self.run_ok(INSTALL, "--harness", "opencode")
        self.run_ok(RULES, "add", "--scope", "global", "--kind", "deny", "--match", RULE,
                    "--date", "2026-12-08", "--cause", "agent force-pushed main")
        self.assertIn(RULE, self.read(self.home, ".devkit", "rules", "global.md"))

        out = self.run_ok(RULES, "apply", "--harness", "all-installed", "--current", "claude",
                          "--scope", "global")
        self.assertIn("harnesses: claude, kiro, opencode", out)

        # Claude Code: rules.py writes nothing; the plan creates ~/.claude/settings.json.
        settings = os.path.join(self.home, ".claude", "settings.json")
        self.assertFalse(os.path.exists(settings))
        self.assertIn("== claude create 1/1: %s ==" % settings, out)
        content = out.split("--- content ---\n", 1)[1].split("--- end ---", 1)[0]
        self.assertIn(RULE, json.loads(content)["permissions"]["deny"])

        # Kiro CLI: global permissions file.
        self.assertIn('  - capability: shell\n    match: ["git push --force *"]\n'
                      '    effect: deny\n',
                      self.read(self.kiro, "settings", "permissions.yaml"))

        # OpenCode: permissions array of the global config.
        self.assertIn({"action": "shell", "resource": "git push --force *", "effect": "deny"},
                      json.loads(self.read(self.oc, "opencode.json"))["permissions"])

        # A second run writes no Kiro or OpenCode change (the Claude plan stays until the
        # agent makes it).
        again = self.run_ok(RULES, "apply", "--harness", "all-installed", "--current",
                            "claude", "--scope", "global")
        self.assertNotIn("permissions.yaml: ", again)
        self.assertNotIn("opencode.json: ", again)


if __name__ == "__main__":
    unittest.main()

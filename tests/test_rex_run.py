import base64
import os
import subprocess
import unittest

from tests import helpers

SCRIPT = os.path.join(helpers.ROOT, "plugins", "devkit", "bin", "devkit-rex-run")


def osc(state, msg, app="codex"):
    b64 = base64.b64encode(msg.encode()).decode()
    return "\033]7501;state=%s:app=%s:msg=%s\033\\" % (state, app, b64)


def run(*cmd):
    return subprocess.run([SCRIPT, "codex", "Codex review", "--", *cmd], capture_output=True,
                          text=True, stdin=subprocess.DEVNULL, timeout=10)


class RexRunTest(unittest.TestCase):
    def test_is_executable(self):
        self.assertTrue(os.access(SCRIPT, os.X_OK))

    def test_success_reports_working_then_done(self):
        p = run("sh", "-c", "echo hi")
        self.assertEqual(p.returncode, 0)
        self.assertEqual(p.stdout, osc("working", "Codex review") + "hi\n"
                         + osc("done", "Codex review: done"))

    def test_failure_reports_error_and_keeps_status(self):
        p = run("sh", "-c", "exit 3")
        self.assertEqual(p.returncode, 3)
        self.assertTrue(p.stdout.endswith(osc("error", "Codex review: failed (exit 3)")))

    def test_interrupt_reports_idle(self):
        # Program Status spec: "When the user interrupts or cancels a program, report idle."
        p = run("sh", "-c", "exit 130")
        self.assertEqual(p.returncode, 130)
        self.assertTrue(p.stdout.endswith(osc("idle", "Codex review: stopped")))

    def test_empty_command_fails_without_report(self):
        p = subprocess.run([SCRIPT, "ci", "CI", "--"], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=10)
        self.assertEqual(p.returncode, 2)
        self.assertEqual(p.stdout, "")
        self.assertIn("usage", p.stderr)

    def test_arguments_pass_unchanged(self):
        p = run("printf", "%s|", "a b", "`echo x`", "$HOME")
        self.assertIn("a b|`echo x`|$HOME|", p.stdout)


if __name__ == "__main__":
    unittest.main()

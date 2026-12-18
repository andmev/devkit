import json
import subprocess
import unittest
from types import SimpleNamespace

from tests import helpers  # noqa: F401  (puts hooks on sys.path)
import rexctx

SKILL_LINE = "Use the rex skill for Rex commands; if it is not loaded, run `rex skill show`."


def fake(stdout="", code=0):
    return lambda *a, **k: SimpleNamespace(returncode=code, stdout=stdout)


def raising(exc):
    def run(*a, **k):
        raise exc
    return run


class RexCtxTest(unittest.TestCase):
    ids = json.dumps({"session_id": "S1", "block_id": "B1"})

    def test_empty_without_rex_block(self):
        self.assertEqual(rexctx.rex_context({}, "copilot", fake(self.ids)), "")

    def test_empty_when_rex_missing(self):
        self.assertEqual(rexctx.rex_context({"REX_BLOCK": "B1"}, "copilot", raising(FileNotFoundError())), "")

    def test_empty_on_timeout(self):
        run = raising(subprocess.TimeoutExpired("rex", 2))
        self.assertEqual(rexctx.rex_context({"REX_BLOCK": "B1"}, "copilot", run), "")

    def test_empty_on_bad_json(self):
        self.assertEqual(rexctx.rex_context({"REX_BLOCK": "B1"}, "copilot", fake("nope")), "")

    def test_empty_on_non_object_json(self):
        self.assertEqual(rexctx.rex_context({"REX_BLOCK": "B1"}, "copilot", fake("[]")), "")

    def test_stale_block_keeps_notice_without_ids(self):
        # a real server that cannot place REX_BLOCK answers with no session_id/block_id
        out = rexctx.rex_context({"REX_BLOCK": "B1"}, "copilot", fake('{"account": "me"}'))
        self.assertTrue(out.startswith("## Rex location"))
        self.assertIn("Rex cannot tell which pane you are in: pass explicit -s and -b.", out)
        self.assertIn(SKILL_LINE, out)
        self.assertNotIn("session:", out)

    def test_never_autostarts_a_server(self):
        seen = []

        def run(cmd, **k):
            seen.append(cmd)
            return SimpleNamespace(returncode=0, stdout=self.ids)
        rexctx.rex_context({"REX_BLOCK": "B1"}, "copilot", run)
        self.assertEqual(seen[0][:3], ["rex", "--autostart=false", "whoami"])

    def test_empty_in_claude_code(self):
        # Rex's own hook covers Claude Code; devkit must not call rex there.
        calls = []
        out = rexctx.rex_context({"REX_BLOCK": "B1"}, "claude", lambda *a, **k: calls.append(a))
        self.assertEqual((out, calls), ("", []))

    def test_empty_on_nonzero(self):
        self.assertEqual(rexctx.rex_context({"REX_BLOCK": "B1"}, "copilot", fake(self.ids, 1)), "")

    def test_block_contains_ids_and_skill_line(self):
        out = rexctx.rex_context({"REX_BLOCK": "B1"}, "copilot", fake(self.ids))
        self.assertTrue(out.startswith("## Rex location"))
        for s in ("S1", "B1", SKILL_LINE):
            self.assertIn(s, out)
        self.assertNotIn("cannot tell", out)

    def test_mismatch_adds_explicit_target_notice(self):
        out = rexctx.rex_context({"REX_BLOCK": "B2"}, "copilot", fake(self.ids))
        self.assertIn("Rex cannot tell which pane you are in: pass explicit -s and -b.", out)


if __name__ == "__main__":
    unittest.main()

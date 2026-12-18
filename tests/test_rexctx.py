import json
import subprocess
import unittest
from types import SimpleNamespace

from tests import helpers  # noqa: F401  (puts hooks on sys.path)
import rexctx

SKILL_LINE = "Load the devkit:rex skill before you use the rex command."


def fake(stdout="", code=0):
    return lambda *a, **k: SimpleNamespace(returncode=code, stdout=stdout)


def raising(exc):
    def run(*a, **k):
        raise exc
    return run


class RexCtxTest(unittest.TestCase):
    ids = json.dumps({"session_id": "S1", "block_id": "B1"})

    def test_empty_without_rex_block(self):
        self.assertEqual(rexctx.rex_context({}, fake(self.ids)), "")

    def test_empty_when_rex_missing(self):
        self.assertEqual(rexctx.rex_context({"REX_BLOCK": "B1"}, raising(FileNotFoundError())), "")

    def test_empty_on_timeout(self):
        run = raising(subprocess.TimeoutExpired("rex", 2))
        self.assertEqual(rexctx.rex_context({"REX_BLOCK": "B1"}, run), "")

    def test_empty_on_bad_json(self):
        self.assertEqual(rexctx.rex_context({"REX_BLOCK": "B1"}, fake("nope")), "")

    def test_empty_on_missing_ids(self):
        self.assertEqual(rexctx.rex_context({"REX_BLOCK": "B1"}, fake('{"session_id": "S1"}')), "")

    def test_empty_on_nonzero(self):
        self.assertEqual(rexctx.rex_context({"REX_BLOCK": "B1"}, fake(self.ids, 1)), "")

    def test_block_contains_ids_and_skill_line(self):
        out = rexctx.rex_context({"REX_BLOCK": "B1"}, fake(self.ids))
        self.assertTrue(out.startswith("## Rex"))
        for s in ("S1", "B1", SKILL_LINE):
            self.assertIn(s, out)
        self.assertNotIn("cannot tell", out)

    def test_mismatch_adds_explicit_target_notice(self):
        out = rexctx.rex_context({"REX_BLOCK": "B2"}, fake(self.ids))
        self.assertIn("Rex cannot tell which pane you are in: pass explicit -s and -b.", out)


if __name__ == "__main__":
    unittest.main()

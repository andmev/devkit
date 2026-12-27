import io
import json
import os
import unittest
from unittest import mock

from tests.helpers import tempdir

import lib
import merge_guard
import ready
from tests import test_ready
from tests.test_ready import CODEX, OPUS

URL = "https://github.com/o/r/pull/7"


class MergeGuardTest(test_ready.ReadyTest):
    def merge(self, command, calls=(), size=True):
        out = io.StringIO()
        with mock.patch.object(ready, "pull_requests", return_value={URL: size}), mock.patch("sys.stdout", out):
            merge_guard.handle({"tool_input": {"command": command}, "cwd": "/x", "session_id": "s1",
                                "transcript_path": self.transcript(*calls)})
        return json.loads(out.getvalue())["hookSpecificOutput"]["permissionDecisionReason"] if out.getvalue() else ""

    def test_large_merge_without_reviews_is_denied(self):
        self.assertIn("Codex, Opus agent", self.merge("gh pr merge 7 --squash"))
        self.assertIn("Codex", self.merge("cd x && gh pr merge 7 -R o/r", calls=[OPUS]))
        self.assertIn("Opus agent", self.merge("gh pr merge " + URL, calls=[CODEX]))

    def test_merge_with_both_reviews_passes_once(self):
        self.assertEqual(self.merge("gh pr merge 7", calls=[CODEX, OPUS]), "")
        # the same reviews cannot cover a second pull request
        with mock.patch.object(ready, "pull_requests", return_value={"https://github.com/o/r/pull/8": True}):
            out = io.StringIO()
            with mock.patch("sys.stdout", out):
                merge_guard.handle({"tool_input": {"command": "gh pr merge 8"}, "cwd": "/x", "session_id": "s1",
                                    "transcript_path": os.path.join(self.fb, "t.jsonl")})
            self.assertIn("deny", out.getvalue())

    def test_other_commands_and_small_prs_pass(self):
        self.assertEqual(self.merge("gh pr view 7"), "")
        self.assertEqual(self.merge("gh pr merge 7", size=False), "")
        self.assertEqual(self.merge("DEVKIT_REVIEWS_ELSEWHERE=1 gh pr merge 7"), "")

    def test_target(self):
        self.assertEqual(merge_guard.target("7 --squash -R o/r"), URL)
        self.assertEqual(merge_guard.target("--squash feature"), "feature")


if __name__ == "__main__":
    unittest.main()

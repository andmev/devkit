import json
import os
import re
import unittest
from unittest import mock

from tests import helpers
from tests.helpers import make_repo, tempdir, git

import lib


class StoreKeyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempdir(self)

    def test_key_from_ssh_remote(self):
        repo = make_repo(self.tmp, remote="git@github.com:Owner/Repo.git")
        self.assertEqual(lib.project_key(repo), "github.com/Owner/Repo")

    def test_key_from_https_with_token(self):
        repo = make_repo(self.tmp, remote="https://user:tok@GitHub.com/Owner/Repo.git")
        self.assertEqual(lib.project_key(repo), "github.com/Owner/Repo")

    def test_key_without_remote(self):
        repo = make_repo(self.tmp, name="my repo")
        self.assertRegex(lib.project_key(repo), r"^local/my_repo-[0-9a-f]{12}$")

    def test_worktree_same_key(self):
        repo = make_repo(self.tmp, remote="git@github.com:Owner/Repo.git")
        wt = os.path.join(self.tmp, "wt")
        git(repo, "worktree", "add", "-q", wt)
        self.assertEqual(lib.project_key(wt), lib.project_key(repo))

    def test_not_a_repo(self):
        with mock.patch.dict(os.environ, {"DEVKIT_HOME": self.tmp}):
            self.assertEqual(lib.project_key(self.tmp), "")
            self.assertEqual(lib.store_dir(self.tmp, create=True), "")

    def test_store_dir_create(self):
        repo = make_repo(self.tmp, remote="git@github.com:Owner/Repo.git")
        home = os.path.join(self.tmp, "home")
        with mock.patch.dict(os.environ, {"DEVKIT_HOME": home}):
            store = lib.store_dir(repo, create=True)
        self.assertEqual(store, os.path.join(home, "projects", "github.com", "Owner", "Repo"))
        for sub in ("specs", "plans", "backlog", "runs"):
            self.assertTrue(os.path.isdir(os.path.join(store, sub)), sub)


class HarnessTest(unittest.TestCase):
    def test_harness_env(self):
        with mock.patch.dict(os.environ, {"COPILOT_CLI": "1"}):
            self.assertEqual(lib.harness(), "copilot")
        env = dict(os.environ)
        env.pop("COPILOT_CLI", None)
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(lib.harness(), "claude")

    def test_context_json_shapes(self):
        self.assertEqual(lib.context_json("T", "claude"), {
            "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "T"}})
        self.assertEqual(lib.context_json("T", "copilot"), {"additionalContext": "T"})


class RedactTest(unittest.TestCase):
    def test_redact(self):
        out = lib.redact_secrets("token=abc123 sk-" + "a" * 20)
        self.assertNotIn("abc123", out)
        self.assertNotIn("sk-aaaa", out)
        self.assertIn("[REDACTED]", out)


class UnhandledTest(unittest.TestCase):
    def test_unhandled_count_skips_bad_lines(self):
        d = tempdir(self)
        recs = [{"ts": "2026-12-09T10:00:0%d" % i, "prompt": "p%d" % i} for i in range(3)]
        with open(os.path.join(d, "unhappy.jsonl"), "w") as f:
            for r in recs:
                f.write(json.dumps(r) + "\n")
            f.write("{broken\n")
        with open(os.path.join(d, "handled.jsonl"), "w") as f:
            f.write(json.dumps({"id": lib.record_id(recs[0])}) + "\n")
            f.write("not json\n")
        self.assertEqual(lib.unhandled_count(d), 2)

    def test_unhandled_count_no_files(self):
        self.assertEqual(lib.unhandled_count(tempdir(self)), 0)


if __name__ == "__main__":
    unittest.main()

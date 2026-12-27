import io
import json
import os
import stat
import time
import unittest
from unittest import mock

from tests.helpers import tempdir

import jev
import merge_guard

U7, U8 = "https://github.com/o/r/pull/7", "https://github.com/o/r/pull/8"
BIG = {"state": "OPEN", "additions": 900, "deletions": 0, "files": [{"path": "a.py"}]}
SMALL = {"state": "OPEN", "additions": 3, "deletions": 0, "files": [{"path": "a.py"}]}
STUB = """#!/usr/bin/env python3
import json, os, sys
table = json.load(open(os.environ["GH_TABLE"]))
open(os.environ["GH_LOG"], "a").write(json.dumps([sys.argv[1:], os.getcwd()]) + "\\n")
args = sys.argv[3:]
name = args[0] if args and not args[0].startswith("-") else ""
pr = table.get(name)
if pr is None:
    sys.exit(1)
print(json.dumps(dict(pr, url=pr.get("url", "https://github.com/o/r/pull/7"))))
"""
TABLE = {"7": BIG, U7: BIG, "feature": BIG, "": BIG, "9": SMALL,
         "8": dict(BIG, url=U8)}
CODEX_CMD = 'codex exec -s read-only "$(cat %s)" # review'


class MergeGuardTest(unittest.TestCase):
    def setUp(self):
        self.d = tempdir(self)
        self.bin = os.path.join(self.d, "bin")
        os.mkdir(self.bin)
        gh = os.path.join(self.bin, "gh")
        with open(gh, "w") as f:
            f.write(STUB)
        os.chmod(gh, os.stat(gh).st_mode | stat.S_IEXEC)
        self.log, self.table = os.path.join(self.d, "log"), os.path.join(self.d, "table.json")
        with open(self.table, "w") as f:
            json.dump(TABLE, f)
        env = {"PATH": self.bin + os.pathsep + os.environ["PATH"], "GH_TABLE": self.table, "GH_LOG": self.log,
               "DEVKIT_FEEDBACK_DIR": os.path.join(self.d, "fb")}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def transcript(self, *calls):
        now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - 60))
        rows = []
        for n, (name, inp) in enumerate(calls):
            rows.append({"type": "assistant", "timestamp": now, "message": {"content": [
                {"type": "tool_use", "id": "toolu_%d" % n, "name": name, "input": inp}]}})
            rows.append({"type": "user", "timestamp": now, "message": {"content": [
                {"type": "tool_result", "tool_use_id": "toolu_%d" % n, "content": "done"}]}})
        path = os.path.join(self.d, "t.jsonl")
        with open(path, "w") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)
        return path

    def run_hook(self, command, calls=()):
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            merge_guard.handle({"tool_input": {"command": command}, "cwd": self.d, "session_id": "s",
                                "transcript_path": self.transcript(*calls)})
        return json.loads(out.getvalue())["hookSpecificOutput"]["permissionDecision"] if out.getvalue() else "allow"

    def reviews(self, text):
        brief = "brief%d.md" % abs(hash(text))
        with open(os.path.join(self.d, brief), "w") as f:
            f.write(text)
        return [("Bash", {"command": CODEX_CMD % brief}),
                ("Agent", {"description": "Independent review", "prompt": text, "model": "opus"})]

    def test_commands(self):
        both7 = self.reviews("Review " + U7)
        both_hash = self.reviews("Review PR #7 and o/r#8")
        table = [  # (command, reviews, expected)
            ("gh pr merge 7", (), "deny"),
            ("gh pr merge 7", both7, "allow"),
            ("gh pr merge 7", both_hash, "allow"),
            ("gh pr merge 8 --squash", both_hash, "allow"),          # one run covers two pull requests
            ("gh pr merge 7 && gh pr merge 8", both7, "deny"),       # every merge is checked
            ("gh pr merge 7 && gh pr merge 8", both_hash, "allow"),
            ("for i in 1; do gh pr merge 7; done", (), "deny"),
            ("if x; then gh pr merge 7; fi", (), "deny"),
            ("gh -R o/r pr merge 7", (), "deny"),
            ("gh pr merge 7 -R o/r", (), "deny"),
            ("gh pr merge \\\n  7", (), "deny"),
            ("echo hi\ngh pr merge 7", (), "deny"),
            ("echo 'a;b' && gh pr merge 7", (), "deny"),
            ("FOO=1 gh pr merge 7", (), "deny"),
            ("bash -c 'gh pr merge 7'", (), "deny"),
            ("gh pr merge $N", (), "deny"),
            ("gh pr merge $(cat n)", (), "deny"),
            ("gh pr merge `cat n`", (), "deny"),
            ("gh pr merge 99", (), "deny"),                          # the lookup fails
            ("gh pr merge", (), "deny"),                             # branch of cwd
            ("gh pr merge feature", (), "deny"),
            ("gh pr merge 'unclosed", (), "deny"),
            ("gh pr merge 7", self.reviews("Review something else"), "deny"),
            ("gh pr merge 7", self.reviews("Review PR #70"), "deny"),
            ("gh pr merge 9", (), "allow"),                          # small
            ("gh pr merge 7 --disable-auto", (), "allow"),
            ("gh pr merge --help", (), "allow"),
            ("gh pr view 7", (), "allow"),
            ("echo gh pr merge 7", (), "allow"),
            ("echo 'gh pr merge 7'", (), "allow"),
            ("git commit -m 'gh pr merge 7'", (), "allow"),
            ("grep 'gh pr merge' x", (), "allow"),
            ("cat <<EOF\ngh pr merge 7\nEOF", (), "allow"),
            ("DEVKIT_REVIEWS_ELSEWHERE=1 gh pr merge 7", (), "allow"),
            ("DEVKIT_USER_APPROVED=1 gh pr merge $N", (), "allow"),
        ]
        for command, calls, want in table:
            with self.subTest(command=command, calls=len(calls)):
                self.assertEqual(self.run_hook(command, calls), want)

    def test_lookup_uses_name_repo_and_cd(self):
        os.mkdir(os.path.join(self.d, "sub"))
        self.run_hook("cd sub && gh pr merge 7 -R o/r")
        args, cwd = json.loads(open(self.log).readlines()[-1])
        self.assertEqual((args[:3], args[3:5], os.path.basename(cwd)), (["pr", "view", "7"], ["-R", "o/r"], "sub"))

    def test_explained_elsewhere_and_no_state_write(self):
        state = os.path.join(self.d, "fb", "ready")
        os.makedirs(state)
        with open(os.path.join(state, "s.json"), "w") as f:
            json.dump({"explained": {U7: "elsewhere"}}, f)
        self.assertEqual(self.run_hook("gh pr merge 7"), "allow")
        self.assertEqual(self.run_hook("gh pr merge 7", self.reviews("Review " + U7)), "allow")
        self.assertEqual(os.listdir(state), ["s.json"])
        with open(os.path.join(state, "s.json")) as f:
            self.assertEqual(json.load(f), {"explained": {U7: "elsewhere"}})

    def test_hook_script_never_blocks_bash(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "plugins", "devkit", "hooks",
                               "hooks.json")) as f:
            commands = [h["command"] for g in json.load(f)["hooks"]["PreToolUse"] for h in g["hooks"]]
        self.assertTrue(all(c.endswith("|| true") for c in commands))


if __name__ == "__main__":
    unittest.main()

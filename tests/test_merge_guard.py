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
print(json.dumps(dict(pr, url=name)))
"""
U9, U99 = "https://github.com/o/r/pull/9", "https://github.com/o/r/pull/99"
TABLE = {U7: BIG, U8: BIG, U9: SMALL}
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
        both_list = self.reviews("Review PRs 7 and 8")
        other_repo = self.reviews("Review https://github.com/o/other/pull/7 and o/other#7")
        m7, m8 = "gh pr merge " + U7, "gh pr merge " + U8
        table = [  # (command, reviews, expected)
            (m7, (), "deny"),
            (m7, both7, "allow"),
            (m7, both_hash, "allow"),
            (m8 + " --squash", both_hash, "allow"),
            (m8, both_list, "allow"),                                  # "PRs 7 and 8" names both
            (m7 + " && " + m8, both7, "deny"),                         # every merge is checked
            (m7 + " && " + m8, both_list, "allow"),
            (m7, self.reviews("Review something else"), "deny"),
            (m7, self.reviews("Review PR #70"), "deny"),               # 7 is not 70
            (m7, self.reviews("Review https://github.com/o/r/pull/70"), "deny"),
            (m7, other_repo, "deny"),                                  # same owner/repo only
            ("gh pr merge " + U9, (), "allow"),                        # small
            # forms that hide the target: denied
            ("gh pr merge 7", both7, "deny"),
            ("gh pr merge", both7, "deny"),
            ("gh pr merge $N", both7, "deny"),
            ("gh pr merge $(cat n)", both7, "deny"),
            ("gh pr merge " + U7 + " " + U8, both7, "deny"),
            ("gh -R o/r pr merge 7", both7, "deny"),
            ("gh pr merge 7 -R o/r", both7, "deny"),
            ("GH_REPO=o/r gh pr merge 7", both7, "deny"),
            ("cd x && gh pr merge 7", both7, "deny"),
            ("gh pr merge \\\n  7", both7, "deny"),
            ("echo hi\ngh pr merge 7", both7, "deny"),
            ("for i in 1; do gh pr merge 7; done", both7, "deny"),
            ("if x; then gh pr merge 7; fi", both7, "deny"),
            ("bash -c 'gh pr merge 7'", both7, "deny"),
            ("sh -c \"gh pr merge $N\"", both7, "deny"),
            ("eval 'gh pr merge 7'", both7, "deny"),
            ("echo $(gh pr merge 7)", both7, "deny"),
            ("echo \"$(gh pr merge 7)\"", both7, "deny"),
            ("echo `gh pr merge 7`", both7, "deny"),
            ("(gh pr merge 7)", both7, "deny"),
            ("timeout 5 gh pr merge 7", both7, "deny"),
            ("env X=1 gh pr merge 7", both7, "deny"),
            ("/opt/bin/gh pr merge 7", both7, "deny"),
            ("command gh pr merge 7", both7, "deny"),
            ("gh --repo o/r pr merge 7", both7, "deny"),
            ("gh pr merge 'unclosed", both7, "deny"),
            # the same forms with the literal URL are fine
            ("timeout 5 /opt/bin/gh pr merge " + U7, both7, "allow"),
            ("GH_REPO=o/r gh -R o/r pr merge " + U7, both7, "allow"),
            ("bash -c 'gh pr merge %s'" % U7, both7, "allow"),
            ("x=$(gh pr merge %s)" % U7, both7, "allow"),
            ("gh pr merge " + U99, both7, "deny"),                    # the lookup fails
            (m7, both7[:1], "deny"),                                   # one review is not two
            # help and disable-auto
            ("gh pr merge 7 --disable-auto", (), "allow"),
            ("gh pr merge --help", (), "allow"),
            # plain mentions
            ("gh pr view 7", (), "allow"),
            ("echo gh pr merge 7", (), "allow"),
            ("echo 'gh pr merge 7'", (), "allow"),
            ("echo \"gh pr merge 7\"", (), "allow"),
            ("git commit -m 'gh pr merge 7'", (), "allow"),
            ("grep 'gh pr merge' x", (), "allow"),
            ("grep -r gh\\ pr\\ merge x", (), "allow"),
            ("cat <<EOF\ngh pr merge 7\nEOF", (), "allow"),
            ("git commit -m \"$(cat <<'EOF'\nDon't gh pr merge 7\nEOF\n)\"", (), "allow"),
            ("ls # gh pr merge 7", (), "allow"),
            ("ls # don't gh pr merge 7", (), "allow"),
            ("# it's gh pr merge 7\nls", (), "allow"),
            # overrides
            ("DEVKIT_REVIEWS_ELSEWHERE=1 gh pr merge 7", (), "allow"),
            ("DEVKIT_USER_APPROVED=1 gh pr merge $N", (), "allow"),
        ]
        for command, calls, want in table:
            with self.subTest(command=command, calls=len(calls)):
                self.assertEqual(self.run_hook(command, calls), want)

    def test_codex_counts_brief_not_output_file(self):
        def brief(name, text):
            with open(os.path.join(self.d, name), "w") as f:
                f.write(text)
        brief("brief.md", "Review something else")
        brief("out.md", "Review " + U7)
        opus = ("Agent", {"description": "Independent review", "prompt": "Review " + U7, "model": "opus"})
        cmd = 'codex exec -s read-only -o out.md "$(cat brief.md)" # review'
        self.assertEqual(self.run_hook("gh pr merge " + U7, [("Bash", {"command": cmd}), opus]), "deny")
        cmd = 'S=%s; codex exec -s read-only -o "$S/out.md" "$(cat "$S/brief.md")" # review' % self.d
        brief("brief.md", "Review " + U7)
        self.assertEqual(self.run_hook("gh pr merge " + U7, [("Bash", {"command": cmd}), opus]), "allow")

    def test_lookups_run_together(self):
        import time
        slow = os.path.join(self.bin, "gh")
        with open(slow, "w") as f:
            f.write("#!/bin/sh\nsleep 1\nexit 1\n")
        start = time.time()
        self.assertEqual(self.run_hook("gh pr merge %s; gh pr merge %s; gh pr merge %s" % (U7, U8, U9)), "deny")
        self.assertLess(time.time() - start, 2.5)

    def test_no_import_of_ready_without_merge(self):
        import sys
        sys.modules.pop("ready", None)
        self.assertEqual(self.run_hook("ls && echo merge"), "allow")
        self.assertNotIn("ready", sys.modules)

    def test_explained_elsewhere_and_no_state_write(self):
        state = os.path.join(self.d, "fb", "ready")
        os.makedirs(state)
        with open(os.path.join(state, "s.json"), "w") as f:
            json.dump({"explained": {U7: "elsewhere"}}, f)
        self.assertEqual(self.run_hook("gh pr merge " + U7), "allow")
        self.assertEqual(self.run_hook("gh pr merge " + U7, self.reviews("Review " + U7)), "allow")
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

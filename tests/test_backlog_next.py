"""next.jq of the backlog skill: which issue comes next. Input as `gh issue list --json` gives it."""
import json
import os
import shutil
import subprocess
import unittest

from tests import helpers

JQ = os.path.join(helpers.ROOT, "plugins", "devkit", "skills", "backlog", "next.jq")
HERE = "https://github.com/o/r/issues/"


def issue(n, labels="", parent=None, blocked=(), subs=(), base=HERE):
    return {"number": n, "title": "t%d" % n, "url": HERE + str(n),
            "labels": [{"name": x} for x in labels.split()],
            "parent": {"number": parent, "title": "t%d" % parent, "url": base + str(parent)} if parent else None,
            "blockedBy": {"nodes": [{"number": b, "state": s} for b, s in blocked]},
            "subIssues": {"nodes": [{"number": s, "url": HERE + str(s)} for s in subs]}}


@unittest.skipUnless(shutil.which("jq"), "jq is not installed")
class NextTest(unittest.TestCase):
    def groups(self, *items):
        p = subprocess.run(["jq", "-r", "-f", JQ], input=json.dumps(items), capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, 0, p.stderr)
        out, name = {}, None
        for line in p.stdout.splitlines():
            if line.startswith("#"):
                out[name].append(int(line[1:].split()[0]))
            else:
                name = line.rstrip(":")
                out[name] = []
        return out

    def next(self, *items):
        return self.groups(*items).get("Next", [])

    def test_chain(self):
        parent = issue(1, subs=(2, 3))
        self.assertEqual(self.next(parent, issue(2, parent=1), issue(3, parent=1, blocked=[(2, "OPEN")])), [2])
        self.assertEqual(self.next(parent, issue(3, parent=1, blocked=[(2, "CLOSED")])), [3])

    def test_order_is_the_order_of_the_sub_issue_list(self):
        self.assertEqual(self.next(issue(1, subs=(5, 3, 4)), issue(3, parent=1), issue(4, parent=1), issue(5, parent=1)),
                         [5, 3, 4])
        # Two levels: #9 is under the first child, #6 under the second.
        self.assertEqual(self.next(issue(1, subs=(2, 3)), issue(2, parent=1, subs=(9,)), issue(3, parent=1, subs=(6,)),
                                   issue(6, parent=3), issue(9, parent=2)), [9, 6])

    def test_priority(self):
        self.assertEqual(self.next(issue(1, "priority:p1"), issue(2, "priority:p0"), issue(3), issue(4, "priority:p2")),
                         [2, 1, 3])
        self.assertEqual(self.next(issue(1, "priority:p0", subs=(5,)), issue(2), issue(5, parent=1)), [5, 2])

    def test_a_waiting_parent_holds_its_tasks(self):
        for parent in (issue(1, "priority:p2", subs=(2,)), issue(1, "needs-me", subs=(2,)),
                       issue(1, subs=(2,), blocked=[(9, "OPEN")])):
            self.assertEqual(self.next(parent, issue(2, "priority:p0", parent=1)), [])

    def test_parent_in_another_repository(self):
        other = "https://github.com/o/other/issues/"
        self.assertEqual(self.next(issue(1, "priority:p2"), issue(2, parent=1, base=other)), [2])
        self.assertEqual(self.next(issue(2, parent=2, base=other)), [2])

    def test_finished_parent_in_review(self):
        self.assertEqual(self.groups(issue(1, "in-review", subs=(2,))), {"In review": [1]})

    def test_nothing_is_hidden(self):
        got = self.groups(issue(1, "in-progress"), issue(2, "in-review"), issue(3, "needs-me"), issue(4, "priority:p2"),
                          issue(5, blocked=[(1, "OPEN")]), issue(6), issue(7, subs=(8,)))
        self.assertEqual(got, {"Next": [6], "In progress": [1], "In review": [2], "Needs the user": [3], "Blocked": [5],
                               "Later": [4], "All sub-issues closed": [7]})
        self.assertEqual(self.groups(), {})


if __name__ == "__main__":
    unittest.main()

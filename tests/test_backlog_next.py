"""next.jq of the backlog skill: which issue comes next. Input as `gh issue list --json` gives it."""
import json
import os
import shutil
import subprocess
import time
import unittest

from tests import helpers

JQ = os.path.join(helpers.ROOT, "plugins", "devkit", "skills", "backlog", "next.jq")
HERE = "https://github.com/o/r/issues/"


def issue(n, labels="", parent=None, blocked=(), subs=(), base=HERE, title=None):
    """blocked: (number, state[, title]); subs: number or (number, title)."""
    blocked = [(b + ("t%d" % b[0],))[:3] for b in blocked]
    subs = [s if isinstance(s, tuple) else (s, "t%d" % s) for s in subs]
    return {"number": n, "title": title or "t%d" % n, "url": HERE + str(n),
            "labels": [{"name": x} for x in labels.split()],
            "parent": {"number": parent, "title": "t%d" % parent, "url": base + str(parent)} if parent else None,
            "blockedBy": {"nodes": [{"number": b, "state": s, "title": t, "url": HERE + str(b)} for b, s, t in blocked]},
            "subIssues": {"nodes": [{"number": s, "url": HERE + str(s), "title": t, "state": "OPEN"} for s, t in subs]}}


@unittest.skipUnless(shutil.which("jq"), "jq is not installed")
class NextTest(unittest.TestCase):
    def groups(self, *items):
        out = {}
        for name, lines in self.lines(*items).items():
            out[name] = [int(x[1:].split()[0]) for x in lines]
        return out

    def lines(self, *items):
        p = subprocess.run(["jq", "-r", "-f", JQ], input=json.dumps(items), capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, 0, p.stderr)
        out, name = {}, None
        for line in p.stdout.splitlines():
            if line.startswith("#"):
                out[name].append(line)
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

    def test_a_started_parent_comes_first(self):
        items = [issue(1, title="E1: a", subs=(3,)), issue(2, "in-progress", title="E2: b", subs=(4,)),
                 issue(3, parent=1), issue(4, parent=2), issue(5)]
        self.assertEqual(self.next(*items), [4, 3, 5])
        self.assertEqual(self.next(*items, issue(6, "priority:p0")), [6, 4, 3, 5])

    def test_a_started_parent_with_low_priority_is_not_later(self):
        self.assertEqual(self.next(issue(1, "in-progress priority:p2", subs=(2,)), issue(2, parent=1), issue(9)), [2, 9])

    def test_interrupted_work_is_printed_before_next(self):
        got = self.groups(issue(1, "in-progress", subs=(3, 4)), issue(3, "in-progress", parent=1),
                          issue(4, parent=1, blocked=[(3, "OPEN")]), issue(90), issue(7, "in-progress", subs=(8,)))
        self.assertEqual(list(got), ["In progress", "Next", "Blocked"])
        self.assertEqual(got["In progress"], [3, 7])  # 7: all its tasks are closed, it must be finished

    def test_a_finished_parent_can_still_wait(self):
        got = self.groups(issue(1, "in-progress", subs=(2,), blocked=[(99, "OPEN")]), issue(99, "priority:p0"),
                          issue(3, "needs-me", subs=(4,)))
        self.assertEqual(got, {"Next": [99], "Needs the user": [3], "Blocked": [1]})

    def test_needs_me_is_visible_on_a_claimed_task(self):
        self.assertEqual(self.groups(issue(1, "in-progress needs-me")), {"Needs the user": [1]})

    def test_missing_block_is_reported(self):
        def items(blocked=(), prefix="E1"):
            a, b = prefix + ".1: x", prefix + ".2: y"
            return (issue(1, title=prefix + ": p", subs=((2, a), (3, b))), issue(2, title=a, parent=1),
                    issue(3, title=b, parent=1, blocked=blocked))
        self.assertEqual(self.groups(*items())["Fix the order"], [3])
        self.assertEqual(self.next(*items()), [2])  # not offered before the order is correct
        self.assertNotIn("Fix the order", self.groups(*items([(2, "OPEN", "E1.1: x")])))
        self.assertNotIn("Fix the order", self.groups(*items(prefix="M1")))  # codes of the repository, without blocks

    def test_a_waiting_parent_holds_its_tasks(self):
        for parent in (issue(1, "priority:p2", subs=(2,)), issue(1, "needs-me", subs=(2,)),
                       issue(1, subs=(2,), blocked=[(9, "OPEN")])):
            self.assertEqual(self.next(parent, issue(2, "priority:p0", parent=1)), [])

    def test_parent_in_another_repository(self):
        other = "https://github.com/o/other/issues/"
        self.assertEqual(self.next(issue(1, "priority:p2"), issue(2, parent=1, base=other)), [2])
        self.assertEqual(self.next(issue(2, parent=2, base=other)), [2])

    def test_a_block_can_be_indirect_but_not_incomplete(self):
        def items(*blocks):
            subs = tuple((n, "E1.%d: x" % (n - 1)) for n in (2, 3, 4))
            return [issue(1, title="E1: p", subs=subs)] + [
                issue(n, title=t, parent=1, blocked=[(b, "OPEN", "E1.%d: x" % (b - 1)) for b in bl])
                for (n, t), bl in zip(subs, blocks)]
        self.assertNotIn("Fix the order", self.groups(*items((), (2,), (3,))))
        self.assertEqual(self.groups(*items((), (2,), (2,)))["Fix the order"], [4])  # E1.3 does not wait for E1.2

    def test_a_blocker_in_another_repository_has_its_own_codes(self):
        there = {"number": 9, "state": "OPEN", "title": "E5: api", "url": "https://github.com/other/repo/issues/9"}
        shop = issue(2, title="E2: shop")
        shop["blockedBy"]["nodes"] = [there]
        self.assertEqual(self.groups(shop), {"Blocked": [2]})
        self.assertIn("waits for other/repo#9", self.lines(shop)["Blocked"][0])
        a, b = issue(3, title="E1.1: x", parent=1), issue(4, title="E1.2: y", parent=1)
        b["blockedBy"]["nodes"] = [there]  # it can wait for E1.1 there: nobody can see it here
        self.assertNotIn("Fix the order", self.groups(issue(1, title="E1: p", subs=((3, "E1.1: x"), (4, "E1.2: y"))), a, b))

    def test_a_product_name_is_not_a_code(self):
        self.assertEqual(self.groups(issue(1, title="D1: migration fails"), issue(2, title="D1: slow query")), {"Next": [1, 2]})

    def test_many_issues_are_fast(self):
        start = time.time()
        self.groups(*[issue(n, blocked=[(n - 1, "OPEN")] if n > 1 else []) for n in range(1, 301)])
        self.assertLess(time.time() - start, 3)

    def test_later_priorities(self):  # some repositories also have p3
        self.assertEqual(self.groups(issue(1, "priority:p2"), issue(2, "priority:p3")), {"Later": [1, 2]})

    def test_codes_give_the_order_of_parents(self):
        # #31 is E1 and comes before #30, which is E2. E10 comes after E2. Issues without a code come last.
        self.assertEqual(self.next(
            issue(5), issue(20, title="E10: c", subs=((21, "E10.1: x"),)), issue(21, title="E10.1: x", parent=20),
            issue(30, title="E2: b", subs=((32, "E2.1: x"),)), issue(32, title="E2.1: x", parent=30),
            issue(31, title="E1: a", subs=((33, "E1.1: x"),)), issue(33, title="E1.1: x", parent=31)), [33, 32, 21, 5])

    def test_blocked_names_the_blocker(self):
        got = self.lines(issue(30, blocked=[(31, "OPEN"), (29, "CLOSED")]), issue(31))
        self.assertTrue(got["Blocked"][0].endswith("- waits for #31"), got)

    def test_good_order_is_not_reported(self):
        parent = issue(1, title="E1: a", subs=((2, "E1.1: x"), (4, "E1.2a: y"), (3, "E1.2b: z"), (5, "E1.10: w")))
        first = [(2, "OPEN", "E1.1: x")]
        got = self.groups(parent, issue(2, title="E1.1: x", parent=1),
                          issue(4, title="E1.2a: y", parent=1, blocked=first),
                          issue(3, title="E1.2b: z", parent=1, blocked=first),
                          issue(5, title="E1.10: w", parent=1, blocked=[(4, "OPEN", "E1.2a: y"), (3, "OPEN", "E1.2b: z")]))
        self.assertEqual(got, {"Next": [2], "Blocked": [4, 3, 5]})

    def test_wrong_order_is_reported(self):
        # The title says first, "blocked by" says second.
        got = self.groups(issue(30, title="E1.1: x", parent=1, blocked=[(31, "OPEN", "E1.2: y")]),
                          issue(31, title="E1.2: y", parent=1))
        self.assertEqual(got["Fix the order"], [30, 31])
        # The same number with a letter means "at the same time", so one cannot block the other.
        got = self.groups(issue(30, title="E1.2b: x", parent=1, blocked=[(31, "OPEN", "E1.2a: y")]),
                          issue(31, title="E1.2a: y", parent=1))
        self.assertEqual(got["Fix the order"], [30])
        # A parent: E1 waits for E2.
        got = self.groups(issue(30, title="E1: x", blocked=[(31, "OPEN", "E2: y")]), issue(31, title="E2: y"))
        self.assertEqual(got["Fix the order"], [30])
        # The list of the parent has another order than the titles.
        got = self.groups(issue(1, title="E1: a", subs=((3, "E1.2: y"), (2, "E1.1: x"))),
                          issue(2, title="E1.1: x", parent=1),
                          issue(3, title="E1.2: y", parent=1, blocked=[(2, "OPEN", "E1.1: x")]))
        self.assertEqual(got["Fix the order"], [1])
        # Two sessions took the same number.
        got = self.groups(issue(1, title="E1: a"), issue(2, title="E1: b"))
        self.assertEqual(got["Fix the order"], [1, 2])

    def test_a_block_between_tasks_of_two_parents_is_correct(self):
        got = self.groups(issue(3, title="E1.2: x", parent=1, blocked=[(4, "OPEN", "E2.1: y")]),
                          issue(4, title="E2.1: y", parent=2))
        self.assertNotIn("Fix the order", got)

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

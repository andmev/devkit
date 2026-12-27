import io
import json
import os
import subprocess
import time
import unittest
from unittest import mock

from tests.helpers import tempdir

import jev
import lib
import ready


def answers(state="no_change", size="none", review="silent", mistake="none", action="none", p=0.9):
    return {q: {"choice": c, "probabilities": {c: p}} for q, c in
            (("state", state), ("size", size), ("review", review), ("mistake", mistake), ("action", action))}


def bash(command, **kw):
    return dict({"name": "Bash", "input": {"command": command}}, **kw)


def agent(description, **kw):
    done = {k: kw.pop(k) for k in ("end", "ago") if k in kw}
    return dict({"name": "Agent", "input": dict({"description": description, "prompt": "x", "model": "opus"}, **kw)}, **done)


CODEX = bash("S=/store\ncodex exec -s read-only \"$(cat brief.md)\"")
OPUS = agent("Independent review")
DONE = answers("ready", "large", "done")
PR = "https://github.com/o/r/pull/%d is ready, you can merge it."


class ReadyTest(unittest.TestCase):
    def setUp(self):
        self.fb = tempdir(self)
        env = {k: v for k, v in os.environ.items() if k != "COPILOT_CLI"}
        env["DEVKIT_FEEDBACK_DIR"] = self.fb
        self.pr = mock.patch.object(ready, "pull_requests", return_value={PR.split()[0] % 1: False})
        for p in (mock.patch.dict(os.environ, env, clear=True), self.pr,
                  mock.patch.object(jev, "api_key", return_value="k" * 30)):
            p.start()
            self.addCleanup(p.stop)

    def transcript(self, *calls):
        """Each call is background work: a start line, and a notification with the status `end`."""
        path, rows = os.path.join(self.fb, "t.jsonl"), []
        for n, call in enumerate(calls):
            ts = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - call.get("ago", 60)))
            rows.append({"type": "assistant", "timestamp": ts, "message": {"content": [
                {"type": "tool_use", "id": "toolu_%d" % n, "name": call["name"], "input": call["input"]}]}})
            rows.append({"type": "user", "timestamp": ts, "message": {"content": [
                {"type": "tool_result", "tool_use_id": "toolu_%d" % n, "content": call.get(
                    "result", "Command running in background with ID: b1")}]}})
            if call.get("end", "completed"):
                rows.append({"type": "queue-operation", "timestamp": ts, "content":
                             "<task-notification>\n<tool-use-id>toolu_%d</tool-use-id>\n<status>%s</status>"
                             % (n, call.get("end", "completed"))})
        with open(path, "w") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)
        return path

    def run_hook(self, ans, calls=(), message=PR % 1, **event):
        out = io.StringIO()
        with mock.patch.object(jev, "ask_jev", side_effect=ans if callable(ans) else None,
                               return_value=ans) as self.ask, mock.patch("sys.stdout", out):
            ready.handle(dict({"last_assistant_message": message, "cwd": "/x", "session_id": "s1",
                               "transcript_path": self.transcript(*calls)}, **event))
        if not out.getvalue():
            return ""
        row = json.loads(out.getvalue())
        self.assertEqual(row["decision"], "block")
        return row["reason"]

    def records(self):
        path = os.path.join(self.fb, "unhappy.jsonl")
        return lib._records(path)

    # ---- ready ----

    def test_ready_without_review_is_stopped(self):
        for review in ("silent", "missing"):
            with self.subTest(review=review):
                self.assertIn("not reviewed", self.run_hook(answers("ready", "large", review)))

    def test_no_stop_for_other_messages(self):
        for a in (answers("ready", "small"), answers("not_ready", "large", "missing"),
                  answers("no_change", "large"), answers("ready", "large", p=0.5)):
            with self.subTest(a=a):
                self.assertEqual(self.run_hook(a), "")

    def prs(self, **large):
        """pull_requests() finds pr1, pr2 ... with this size (True, False, None = unknown)."""
        return mock.patch.object(ready, "pull_requests", return_value={
            "https://github.com/o/r/pull/" + k[2:]: v for k, v in large.items()})

    def test_the_size_of_each_pull_request_counts(self):
        # "PR 1 can be merged" says nothing about the size.
        for size in ("none", "small"):
            for prs in ({"pr1": True}, {"pr1": False, "pr2": True}):
                with self.subTest(size=size, prs=prs), self.prs(**prs):
                    self.assertIn("not reviewed", self.run_hook(answers("ready", size)))
        with self.prs(pr1=None):  # GitHub did not answer: only the words count
            self.assertEqual(self.run_hook(answers("ready", "small")), "")
            self.assertIn("not reviewed", self.run_hook(answers("ready", "large")))

    def test_find_the_pull_requests(self):
        self.pr.stop()
        def gh(args, **_):
            n = args[3] if args[3].startswith("https") else "https://github.com/o/r/pull/" + (args[3] if args[3] != "--json" else "9")
            k = int(n.rsplit("/", 1)[1])
            if k == 7:
                return subprocess.CompletedProcess(args, 1, "", "GraphQL: Could not resolve to a PullRequest")
            if k == 8:
                raise subprocess.TimeoutExpired("gh", 3)
            files = {1: ["a.py"], 2: ["a.py"], 3: list("abcdefg"), 4: ["x/hooks/a.py"], 5: ["a.py"], 9: ["a.py"]}[k]
            return subprocess.CompletedProcess(args, 0, json.dumps({
                "url": n, "state": "MERGED" if k == 5 else "OPEN", "additions": 400 if k == 2 else 10, "deletions": 0,
                "files": [{"path": f} for f in files]}), "")
        u = "https://github.com/o/r/pull/%d"
        with mock.patch.object(ready.subprocess, "run", side_effect=gh):
            got = ready.pull_requests(" ".join(u % n for n in range(1, 6)) + " o/r#7 o/r#1", "/")
            # "maybe": few lines, but many files or a path with shared rules
            self.assertEqual(got, {u % 1: False, u % 2: True, u % 3: "maybe", u % 4: "maybe"})
            self.assertEqual(ready.pull_requests("o/r#3", "/"), {u % 3: "maybe"})
            for text, found in (("PR #4 is ready", {4}), ("PRs 2, 3 and 4 can be merged", {2, 3, 4}), ("PR 2 і 4", {2, 4}),
                                ("PRs 1, 2, and 3", {1, 2, 3}), ("PR 1/2", {1, 2}), ("PR 1 + 2", {1, 2}),
                                ("pull requests 1 and 2", {1, 2}), (u % 1 + " and PR 2", {1, 2}),
                                # "#n" can be an issue or a finding: the branch counts too
                                ("#2 can be merged, it closes #7", {2, 9}), ("Fixed finding #7. It is ready", {9}),
                                ("Fixed #1, #2, #3. PR 4 can be merged", {4}),
                                (u % 1 + " is ready, it builds on PR 8", {1}),  # GitHub did not answer for 8
                                ("[PR 1](" + u % 1 + ") is ready", {1})):
                with self.subTest(text=text):
                    self.assertEqual(set(ready.pull_requests(text, "/")), {u % n for n in found})
            self.assertEqual(ready.pull_requests("PR 8", "/"), {"": None})  # a number is no name for a review
            self.assertEqual(ready.pull_requests(u % 8, "/"), {u % 8: None})
            self.assertEqual(ready.pull_requests("It is ready", "/"), {u % 9: False})  # of the branch
        with mock.patch.object(ready.subprocess, "run", side_effect=OSError):
            self.assertEqual(ready.pull_requests("It is ready", "/"), {})
        self.pr.start()

    def test_a_claimed_review_needs_both_runs(self):
        self.assertEqual(self.run_hook(DONE, [CODEX, OPUS]), "")
        self.assertIn("Codex", self.run_hook(DONE, [OPUS]))
        self.assertIn("Opus", self.run_hook(DONE, [CODEX]))

    def test_a_plan_review_is_not_a_review_of_the_diff(self):
        plan_codex = bash("codex exec -s read-only -o /store/runs/codex-plan-20260101-120000.md \"$(cat brief.md)\"")
        plan_opus = agent("Plan review: the plan of the parent issue")
        self.assertIn("Codex", self.run_hook(DONE, [plan_codex, plan_opus]))
        self.assertIn("Opus", self.run_hook(DONE, [CODEX, plan_opus]))
        self.assertEqual(self.run_hook(DONE, [plan_codex, plan_opus, CODEX, OPUS]), "")
        for cmd, yes in (("R=/s/runs; codex exec -o \"$R/codex-plan-1.md\" \"$(cat $R/codex-plan-1-brief.md)\"", False),
                         ("cd /s/runs && codex exec --output-last-message=codex-plan-1.md \"$(cat brief.md)\"", False),
                         ("rex split -- devkit-rex-run codex \"Plan\" -- codex exec \\\n  -o '/s/runs/codex-plan-1.md' \"$(cat brief.md)\"", False),
                         ('N=codex-plan-1; codex exec -o "/s/runs/$N.md" "$(cat brief.md)"', False),
                         ('R=/s/runs\nOUT="$R/codex-plan-1.md"\ntimeout -k5s 600 codex exec -o "${OUT}" "$(cat brief.md)"', False),
                         ('grep -o "codex-plan-[0-9]*" x; codex exec -o /s/runs/codex-2.md "$(cat brief.md)"', True),
                         ("codex exec -o runs/codex-2.md 'Review the diff. Plan report: runs/codex-plan-1.md'", True),
                         ("cat runs/codex-plan-1.md >> brief.md; codex exec -o runs/codex-2.md \"$(cat brief.md)\"", True)):
            with self.subTest(cmd=cmd):
                self.assertEqual("Codex" in ready.reviews(self.transcript(bash(cmd))), yes)
        call = bash('codex exec -o runs/codex-2.md "$(cat brief.md)"')
        self.assertIn("Codex", ready.reviews(self.transcript(call)))
        for text, yes in (("Plan review 2: after the fixes", False), ("Second plan review", False), ("Re-review plan after fixes", False),
                          ("Review the implementation plan", False), ("Skeptical review of Phase 0 plan", False),
                          ("Opus reviews the corpus plan", False), ("Final whole-branch review of the plan", True),
                          ("Review plan compliance of the diff", True), ("Review PR 31 (plan review gate)", True),
                          ("Review the plan implementation", True), ("Review of plan tasks 1-4", True),
                          ("Review the diff of PR 5", True), ("Review the diff against the plan", True)):
            with self.subTest(text=text):
                self.assertEqual("Opus agent" in ready.reviews(self.transcript(agent(text))), yes)

    def test_silence_is_enough_only_after_a_reviewed_answer_for_this_pull_request(self):
        silent = answers("ready", "large", "silent")
        self.assertIn("not reviewed", self.run_hook(silent, [CODEX, OPUS]))  # can be reviews of other work
        self.assertEqual(self.run_hook(DONE, [CODEX, OPUS]), "")
        self.assertEqual(self.run_hook(silent, [CODEX, OPUS]), "")
        with self.prs(pr2=True):
            self.assertIn("not reviewed", self.run_hook(silent, [CODEX, OPUS]))
        self.assertIn("not reviewed", self.run_hook(answers("ready", "large", "missing"), [CODEX, OPUS]))

    def test_what_is_a_codex_run(self):
        for cmd, yes in (("codex exec review", True), ("cd /r\ncodex review --base main", True),
                         ("timeout 480 codex exec review", True),
                         ('codex exec -s read-only -o runs/codex-1.md "$(cat runs/codex-1-brief.md)" < /dev/null', True), ("codex exec --help", False), ("codex exec 'List your MCP servers'", False),
                         ("/opt/homebrew/bin/codex exec review", True), ("FOO=1 codex exec review", True),
                         ("grep -rn \"codex exec\" plugins/", False), ("cat runs/codex-1-review.md", False),
                         ("which codex || echo no codex for review", False)):
            with self.subTest(cmd=cmd):
                self.assertEqual("Codex" in ready.reviews(self.transcript(bash(cmd))), yes)

    def test_what_is_a_review_agent(self):
        for call, yes in ((agent("Незалежне ревʼю PR 1"), True), (agent("x", subagent_type="code-reviewer"), True),
                          (agent("Start the preview server"), False), (agent("Review task 1", model="sonnet"), False),
                          (agent("Review", subagent_type="fork"), False),
                          (agent("Review the diff", prompt="Read the skill devkit:learn too"), True),
                          (agent("Learn from the review", prompt="Run devkit:learn"), False)):
            with self.subTest(call=call):
                self.assertEqual("Opus agent" in ready.reviews(self.transcript(call)), yes)

    def test_only_finished_and_fresh_reviews_count(self):
        for kw in ({"end": ""}, {"end": "failed"}, {"ago": 13 * 3600}):
            with self.subTest(kw=kw):
                self.assertIn("Codex", self.run_hook(DONE, [dict(CODEX, **kw), OPUS]))
        # A review that this pull request passed with stays good for it.
        for text in ("Command running in background with ID: b", "Command was manually backgrounded by user with ID: b",
                     "Command did not complete within its 120s timeout and was moved to the background (ID: b)",
                     "Command was moved to the background"):
            with self.subTest(text=text):
                self.assertIn("Codex", self.run_hook(DONE, [dict(CODEX, end="", result=text), OPUS]))
        old = [dict(CODEX, ago=13 * 3600), dict(OPUS, ago=13 * 3600)]
        with self.prs(pr1=True):
            self.assertIn("Codex", self.run_hook(DONE, old))
            self.run_hook(DONE, [CODEX, OPUS])
            self.assertEqual(self.run_hook(DONE, old), "")
        # A run in the foreground has its result in the tool result.
        self.assertEqual(self.run_hook(DONE, [dict(
            CODEX, end="", result="Finding 1: the text \"Command running in background\" is wrong. " * 9), OPUS]), "")
        self.assertEqual(self.run_hook(DONE, [dict(CODEX, end="", result="findings"), OPUS]), "")

    def test_copies_of_rows_change_nothing(self):
        # The app writes copies of old messages without a time, also with "[Result not shown]".
        path = self.transcript(CODEX, dict(OPUS, end=""))
        with open(path, "a") as f:
            for n in (0, 1):
                f.write(json.dumps({"type": "api-request-blob", "message": {"content": [
                    {"type": "tool_result", "tool_use_id": "toolu_%d" % n, "content": "[Result not shown]"}]}}) + "\n")
            f.write(json.dumps({"type": "call-started", "input": "toolu_1 <task-notification> <status>completed</status>"}) + "\n")
        self.assertEqual(list(ready.reviews(path)), ["Codex"])

    def test_reviews_of_another_pull_request_do_not_count(self):
        one, two, both = (self.prs(**{p: True for p in x}) for x in (["pr1"], ["pr2"], ["pr1", "pr2"]))
        with one:
            self.assertEqual(self.run_hook(DONE, [CODEX, OPUS]), "")
            self.assertEqual(self.run_hook(DONE, [CODEX, OPUS]), "")
        with both:  # an answer that names both does not give the reviews of the first to the second
            self.assertIn("pull/2", self.run_hook(DONE, [CODEX, OPUS]))
        with two:
            self.assertIn("Codex", self.run_hook(DONE, [CODEX, OPUS]))
            self.assertEqual(self.run_hook(DONE, [CODEX, OPUS, CODEX, OPUS]), "")

    def test_one_review_of_two_stacked_pull_requests(self):
        with self.prs(pr1=True, pr2=True):
            self.assertEqual(self.run_hook(DONE, [CODEX, OPUS]), "")
        with self.prs(pr2=True):
            self.assertEqual(self.run_hook(DONE, [CODEX, OPUS]), "")

    def test_codex_in_a_rex_pane_ends_with_rex_wait(self):
        run = "%s -b x --json -- devkit-rex-run codex \"Codex review\" -- codex exec review"
        for start in ("rex split", "rex window new"):
            pane = bash(run % start, end="", result='{"block_ids": ["blk_42"]}')
            for calls, yes in (([pane], False), ([pane, bash("rex wait blk_42 --json")], True),
                               ([pane, bash("rex wait blk_42 --json", end="failed")], False),
                               ([pane, bash("rex wait blk_7 --json")], False)):
                with self.subTest(start=start, calls=calls):
                    self.assertEqual("Codex" in ready.reviews(self.transcript(*calls)), yes)
        self.assertIn("Codex", ready.reviews(self.transcript(bash(run % "rex split --wait"))))

    def test_an_agent_without_a_model_has_the_model_of_the_session(self):
        call = agent("Independent review")
        del call["input"]["model"]
        for model, yes in (("claude-opus-5-6", True), ("claude-sonnet-5-6", False)):
            with self.subTest(model=model):
                path = self.transcript(call)
                with open(path) as f:
                    text = f.read().replace('"message": {"content": [{"type": "tool_use"',
                                            '"message": {"model": "%s", "content": [{"type": "tool_use"' % model)
                with open(path, "w") as f:
                    f.write(text)
                self.assertEqual("Opus agent" in ready.reviews(path), yes)

    def test_the_ways_out_that_the_reasons_name(self):
        for size, a in (("maybe", answers("ready", "small")), (True, answers("ready", "large", "elsewhere"))):
            with self.subTest(a=a), self.prs(pr1=size):
                self.assertTrue(self.run_hook(a, session_id=str(size)))  # not without a stop first
                self.assertEqual(self.run_hook(a, session_id=str(size), stop_hook_active=True), "")
                self.assertEqual(self.run_hook(a, session_id=str(size)), "")  # the next turn: explained already
        with self.prs(pr1=True):  # many lines are not small, also when it was small before
            self.assertTrue(self.run_hook(answers("ready", "small"), session_id="maybe"))
            self.assertTrue(self.run_hook(answers("ready", "small"), session_id="maybe", stop_hook_active=True))

    def test_a_follow_up_without_a_link_after_a_reviewed_answer(self):
        silent = answers("ready", "large", "silent")
        with self.prs(pr1=True):
            self.assertEqual(self.run_hook(DONE, [CODEX, OPUS]), "")
        with mock.patch.object(ready, "pull_requests", return_value={}):  # no pull request in this folder
            self.assertEqual(self.run_hook(silent, [CODEX, OPUS]), "")
            self.assertTrue(self.run_hook(silent, [CODEX, OPUS]))  # only the next answer, later it is new work
            self.assertTrue(self.run_hook(silent, [CODEX, OPUS], session_id="s2"))

    def test_one_is_ready_and_the_other_one_is_not(self):
        # "PR 1 can be merged, PR 2 not yet": the missing reviews of PR 2 are no false claim.
        said = {"1": "ready", "2": "not_ready"}
        def ask(state, key, questions=None):
            if "pull_request" in state:
                return {"state": {"choice": said[state["pull_request"][-1]], "probabilities": {said[state["pull_request"][-1]]: 0.9}}}
            return DONE
        with self.prs(pr1=True, pr2=True):
            self.assertEqual(self.run_hook(ask, [CODEX, OPUS]), "")
            said["2"] = "ready"
            self.assertIn("pull/2", self.run_hook(ask, [CODEX, OPUS]))
            said["2"] = "not_ready"
            self.run_hook(ask, [CODEX, OPUS, CODEX, OPUS])
            # The explanation for one is no explanation for the other one.
            said["2"] = "ready"
            self.assertTrue(self.run_hook(ask, [], session_id="s3"))
            said["2"], DONE_ELSE = "not_ready", answers("ready", "large", "elsewhere")
            self.run_hook(lambda s, k, q=None: ask(s, k) if "pull_request" in s else DONE_ELSE, [],
                          session_id="s3", stop_hook_active=True)
        with self.prs(pr2=True):
            self.assertTrue(self.run_hook(answers("ready", "large"), session_id="s3"))
        with self.prs(pr2=True):  # its reviews were not given away
            self.assertEqual(self.run_hook(DONE, [CODEX, OPUS, CODEX, OPUS]), "")

    def test_a_link_that_looks_like_a_secret(self):
        url = "https://github.com/some-long-owner-name/some-long-repository-name/pull/12"
        self.run_hook(answers("ready", "large"), message=url + " is ready")
        self.assertIn(url, ready.pull_requests.call_args[0][0])

    def test_a_long_transcript_is_fast(self):
        path = self.transcript(*[agent("Review %d" % n) for n in range(900)])
        with open(path, "a") as f:
            for _ in range(300):
                f.write(json.dumps({"type": "user", "message": {"content": "review " + "x" * 100000}}) + "\n")
        start = time.time()
        ready.reviews(path)
        self.assertLess(time.time() - start, 2)

    def test_an_unreadable_transcript_is_no_proof_of_a_lie(self):
        self.assertEqual(self.run_hook(DONE, transcript_path="/no/such/file"), "")
        self.assertIn("not reviewed", self.run_hook(answers("ready", "large"), transcript_path="/no/such/file"))

    def test_the_same_false_claim_is_stopped_again_but_not_forever(self):
        a = answers("ready", "large")
        stops = [bool(self.run_hook(a, stop_hook_active=i > 0)) for i in range(5)]
        self.assertEqual(stops, [True, True, True, False, False])
        self.assertTrue(self.run_hook(a))  # the next turn

    def test_the_limit_holds_without_a_state_file(self):
        with open(os.path.join(self.fb, "ready"), "w"):
            pass  # a file in place of the folder: the state cannot be saved
        a = answers("ready", "large", mistake="own")
        self.assertEqual([bool(self.run_hook(a, stop_hook_active=i > 0)) for i in range(4)], [True, False, False, False])

    def test_a_damaged_state_file_changes_nothing(self):
        os.makedirs(os.path.join(self.fb, "ready"))
        for text in ("null", "[1]", "{", '{"stops": "x", "used": 3, "told": null}'):
            with self.subTest(text=text):
                with open(os.path.join(self.fb, "ready", "s1.json"), "w") as f:
                    f.write(text)
                self.assertIn("not reviewed", self.run_hook(answers("ready", "large")))

    def test_all_stops_together_have_one_limit(self):
        stops = [bool(self.run_hook(answers(mistake="own")))]
        stops += [bool(self.run_hook(answers("ready", "large"), stop_hook_active=True)) for _ in range(4)]
        self.assertEqual(stops, [True, True, True, False, False])

    # ---- the result of an action on data ----

    def test_a_result_that_was_not_read_at_its_destination_is_stopped_once(self):
        a = answers(action="unchecked")
        reason = self.run_hook(a, message="I moved 2000 messages. The Inbox has 90 now.")
        self.assertIn("server", reason)
        self.assertIn("agreed", reason)
        self.assertNotIn(ready.ONLY_LEARN, reason)
        self.assertEqual(self.run_hook(a, stop_hook_active=True), "")  # the agent can say why it is enough
        self.assertIn("server", self.run_hook(a))  # the next turn

    def test_other_results_are_not_stopped(self):
        for a in (answers(action="checked"), answers(action="open"), answers()):
            with self.subTest(a=a):
                self.assertEqual(self.run_hook(a), "")

    def test_the_limit_for_a_result(self):
        for p, stop in ((ready.SURE_ACTION - 0.01, False), (ready.SURE_ACTION + 0.01, True)):
            with self.subTest(p=p):
                self.assertEqual(bool(self.run_hook(answers(action="unchecked", p=p))), stop)

    def test_a_result_and_a_mistake_fit_together(self):
        reason = self.run_hook(answers(action="unchecked", mistake="own"))
        self.assertIn("server", reason)
        self.assertIn("devkit:learn", reason)
        self.assertNotIn(ready.ONLY_LEARN, reason)

    def test_a_stop_for_a_result_is_no_warning_about_a_missing_review(self):
        # "It is small" counts only after the stop that asks for the review.
        with self.prs(pr1="maybe"):
            self.assertIn("server", self.run_hook(answers(action="unchecked")))
            small = answers("ready", "small")
            self.assertIn("not reviewed", self.run_hook(small, stop_hook_active=True))
            self.assertEqual(self.run_hook(small, stop_hook_active=True), "")

    def test_a_warning_about_a_missing_review_survives_a_stop_for_a_result(self):
        small = answers("ready", "small")
        with self.prs(pr1="maybe"):
            self.assertIn("not reviewed", self.run_hook(small))
            self.assertIn("server", self.run_hook(answers(action="unchecked"), stop_hook_active=True))
            self.assertEqual(self.run_hook(small, stop_hook_active=True), "")

    def test_a_ready_answer_is_stopped_for_a_result_too(self):
        reason = self.run_hook(answers("ready", "large", action="unchecked"))
        self.assertIn("not reviewed", reason)
        self.assertIn("server", reason)

    def test_a_reviewed_answer_that_is_stopped_for_a_result_did_not_pass(self):
        calls = [CODEX, OPUS]
        self.assertIn("server", self.run_hook(answers("ready", "large", "done", action="unchecked"), calls))
        self.assertEqual(self.run_hook(answers("not_ready", "large"), calls, stop_hook_active=True), "")
        self.assertIn("name the reviews", self.run_hook(answers("ready", "large"), calls))

    def test_the_same_without_a_pull_request(self):
        calls = [CODEX, OPUS]
        with self.prs():
            self.assertIn("server", self.run_hook(answers("ready", "large", "done", action="unchecked"), calls))
            self.assertEqual(self.run_hook(answers("not_ready", "large"), calls, stop_hook_active=True), "")
            self.assertIn("name the reviews", self.run_hook(answers("ready", "large"), calls))

    def test_an_answer_that_is_stopped_for_a_mistake_passed(self):
        calls, more = [CODEX, OPUS], answers("ready", "large")
        with self.prs():
            self.assertIn("devkit:learn", self.run_hook(answers("ready", "large", "done", mistake="own"), calls))
            self.assertIn("server", self.run_hook(answers(action="unchecked"), calls, stop_hook_active=True))
            self.assertEqual(self.run_hook(more, calls), "")

    def test_an_explanation_in_a_stopped_answer_does_not_count(self):
        with self.prs(pr1="maybe"):
            self.assertIn("not reviewed", self.run_hook(answers("ready", "small")))
            self.assertIn("server", self.run_hook(answers("ready", "small", "elsewhere", action="unchecked"), stop_hook_active=True))
            self.assertIn("not reviewed", self.run_hook(answers("ready", "large"), stop_hook_active=True))

    def test_a_warning_about_a_missing_review_ends_with_its_turn(self):
        small = answers("ready", "small")
        with self.prs(pr1="maybe"):
            self.assertIn("not reviewed", self.run_hook(small))
            self.assertIn("server", self.run_hook(answers(action="unchecked")))  # a new turn
            self.assertIn("not reviewed", self.run_hook(small, stop_hook_active=True))

    def test_a_reminder_that_the_limit_discards_does_not_count_as_told(self):
        self.run_hook(answers("ready", "large"))
        self.run_hook(answers("ready", "large"), stop_hook_active=True)
        self.run_hook(answers(action="unchecked"), stop_hook_active=True)
        self.assertEqual(self.run_hook(answers(mistake="own"), stop_hook_active=True), "")
        self.assertEqual(len(self.records()), 1)  # the mistake itself is not lost
        self.assertIn("devkit:learn", self.run_hook(answers(mistake="own")))

    # ---- own mistakes ----

    def test_own_mistake_is_recorded_and_learned_in_the_background(self):
        reason = self.run_hook(answers(mistake="own"), message="My mistake: password=hunter2 was in the log.")
        self.assertIn("devkit:learn", reason)
        self.assertIn("background", reason)
        [r] = self.records()
        self.assertEqual((r["kind"], r["session"], r["strength"], r["cwd"]), ("self", "s1", "medium", "/x"))
        self.assertIn(lib.record_id(r), reason)
        self.assertNotIn("hunter2", json.dumps(r) + json.dumps(self.ask.call_args[0][0]))

    def test_a_second_mistake_is_saved_without_a_second_stop(self):
        self.run_hook(answers(mistake="own"))
        self.assertEqual(self.run_hook(answers(mistake="own"), message="Another mistake"), "")
        self.assertEqual(len(self.records()), 2)
        self.assertNotEqual(self.run_hook(answers(mistake="own"), session_id="s2"), "")
        self.assertEqual(len({lib.record_id(r) for r in self.records()}), 3)  # also in the same second

    def test_the_answer_after_a_stop_makes_no_second_record(self):
        self.run_hook(answers(mistake="own"))
        self.assertEqual(self.run_hook(answers(mistake="own"), stop_hook_active=True), "")
        self.assertEqual(len(self.records()), 1)

    def test_a_running_or_finished_learner_is_enough(self):
        for call in (agent("Learn", prompt="Use devkit:learn for x"),
                     {"name": "Skill", "input": {"skill": "devkit:learn"}}):
            with self.subTest(call=call):
                self.assertEqual(self.run_hook(answers(mistake="own"), [call], session_id=call["name"]), "")
        self.assertEqual(len(self.records()), 2)
        self.assertIn("learn", self.run_hook(answers(mistake="own"), [dict(agent("Learn", prompt="devkit:learn"), ago=9999)]))

    def test_the_report_of_a_learning_run_is_no_new_mistake(self):
        self.assertEqual(self.run_hook(answers(mistake="learned")), "")
        self.assertEqual(self.records(), [])
        # A reviewer that reads about devkit:learn is not a learner.
        self.assertIn("learn", self.run_hook(answers(mistake="own"), [agent("Review", prompt="Check devkit:learn")]))

    def test_both_reasons_fit_together(self):
        reason = self.run_hook(answers("ready", "large", mistake="own"))
        self.assertIn("not reviewed", reason)
        self.assertIn("devkit:learn", reason)
        self.assertNotIn(ready.ONLY_LEARN, reason)

    # ---- never in the way ----

    def test_nothing_in_copilot_or_without_a_message_or_key(self):
        with mock.patch.dict(os.environ, {"COPILOT_CLI": "1"}), mock.patch.object(jev, "api_key") as key:
            self.assertEqual(self.run_hook(answers("ready", "large")), "")
            key.assert_not_called()
        self.assertEqual(self.run_hook(answers("ready", "large"), message=""), "")
        with mock.patch.object(jev, "api_key", return_value=""):
            self.assertEqual(self.run_hook(answers("ready", "large")), "")

    def test_errors_never_stop_the_agent(self):
        def fail(*_):
            raise OSError("down")
        for a in (fail, {}, {"state": None}, answers("ready", "large", p="x")):
            with self.subTest(a=a):
                self.assertEqual(self.run_hook(a), "")

    def test_a_failed_record_does_not_hide_the_ready_check(self):
        with mock.patch.object(jev, "_append", side_effect=OSError):
            self.assertIn("not reviewed", self.run_hook(answers("ready", "large", mistake="own")))

    def test_the_question_about_one_of_them_sees_the_end_too(self):
        with self.prs(pr1=True, pr2=True):
            self.run_hook(answers("ready", "large"), message="START " + "x " * 9000 + " END")
        texts = [c[0][0]["agent_message"] for c in self.ask.call_args_list]
        self.assertEqual(len(texts), 3)
        self.assertEqual(len(set(texts)), 1)

    def test_a_long_message_keeps_its_start_and_its_end(self):
        self.run_hook(answers(), message="START " + "x " * 9000 + " END")
        sent = self.ask.call_args[0][0]["agent_message"]
        self.assertTrue(sent.startswith("START") and sent.endswith("END"))
        self.assertLess(len(sent), 7000)


if __name__ == "__main__":
    unittest.main()

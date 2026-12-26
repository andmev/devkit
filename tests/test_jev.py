import io
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

from tests import helpers
from tests.helpers import tempdir

import jev

STRENGTH = {"score": 1.2, "probabilities": {"0": 0.1, "1": 0.8, "2": 0.1}}


def kind(name, p=0.9):
    probs = {k: 0.0 for k in ("correction", "design_feedback", "issue", "instruction")}
    probs[name] = p
    return {"kind": {"choice": name, "probabilities": probs}, "strength": STRENGTH,
            "work": {"choice": "none", "probabilities": {"none": 1.0}}}


UNHAPPY = kind("correction")


class JevTest(unittest.TestCase):
    def setUp(self):
        self.fb = tempdir(self)
        env = {k: v for k, v in os.environ.items() if k != "COPILOT_CLI"}
        env["DEVKIT_FEEDBACK_DIR"] = self.fb
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        k = mock.patch.object(jev, "api_key", return_value="k" * 30)
        k.start()
        self.addCleanup(k.stop)
        o = mock.patch("sys.stdout", io.StringIO())
        o.start()
        self.addCleanup(o.stop)

    def records(self):
        path = os.path.join(self.fb, "unhappy.jsonl")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return [json.loads(l) for l in f]

    def test_unhappy_writes_record(self):
        with mock.patch.object(jev, "ask_jev", return_value=UNHAPPY):
            jev.handle({"prompt": "wrong again", "cwd": "/x"})
        [r] = self.records()
        self.assertEqual(set(r), {"ts", "cwd", "p", "prompt", "strength", "strength_score",
                                  "harness", "kind", "agent"})
        self.assertEqual((r["strength"], r["p"], r["harness"], r["cwd"]),
                         ("medium", 0.9, "claude", "/x"))

    def test_happy_writes_nothing(self):
        with mock.patch.object(jev, "ask_jev", return_value=kind("instruction", 0.5)):
            jev.handle({"prompt": "thanks", "cwd": "/x"})
        self.assertEqual(self.records(), [])

    def test_top_choice_is_enough_for_a_correction(self):
        # Two real complaints of 2026-12-26 had 0.64 and 0.70 and were lost.
        with mock.patch.object(jev, "ask_jev", return_value=kind("correction", 0.64)):
            jev.handle({"prompt": "why must I do this", "cwd": "/x"})
        self.assertEqual(len(self.records()), 1)

    def sent(self, prompt):
        with mock.patch.object(jev, "ask_jev", return_value=UNHAPPY) as ask:
            jev.handle({"prompt": prompt, "cwd": "/x"})
        return ask.call_args[0][0]["user_message"] if ask.called else None

    def test_service_text_is_not_the_users_words(self):
        # The app puts this text before the prompt. With it, Jev gave 0.8 in place of 0.99.
        note = '<system-reminder id="1">\nThe user forked.\n</system-reminder id="1">\n'
        system = "[SYSTEM NOTIFICATION - NOT USER INPUT]\nAn agent stopped.\n\n<task-notification>x</task-notification>"
        for prompt, words in ((note + note + "\n<!-- reply 1 -->\nwrong again", "wrong again"),
                              ("wrong again\n" + note, "wrong again"), (system + "\n\nwrong again", "wrong again"),
                              (note + "<task-notification>done</task-notification>", None), (system, None),
                              ("[SYSTEM NOTIFICATION - NOT USER INPUT]\nAn agent stopped.", None)):
            with self.subTest(prompt=prompt):
                self.assertEqual(self.sent(prompt), words)

    def test_words_of_the_user_stay(self):
        for prompt in ("Why is <system-reminder> mine? You broke it! The tag </system-reminder> is not my text",
                       "You removed <!-- the header --> from my page"):
            self.assertEqual(self.sent(prompt), prompt)
        paste = '<pasted_content id="1">%s</pasted_content id="1">'
        self.assertEqual(self.sent(paste % "a <!-- b" + " You broke it " + paste % "c --> d"),
                         "[pasted text] You broke it [pasted text]")
        start = time.time()
        self.sent("<!-- " * 20000 + "<system-reminder>" * 5000 + " wrong")
        self.assertLess(time.time() - start, 1)

    def test_the_agent_judges_when_jev_fails(self):
        out = io.StringIO()
        with mock.patch.object(jev, "ask_jev", side_effect=OSError("down")), mock.patch("sys.stdout", out):
            jev.handle({"prompt": "wrong again", "cwd": "/x"})
        self.assertIn("devkit:learn", out.getvalue())

    def test_prompt_redacted(self):
        with mock.patch.object(jev, "ask_jev", return_value=UNHAPPY) as ask:
            jev.handle({"prompt": "password=hunter2 why", "cwd": "/x"})
        self.assertNotIn("hunter2", json.dumps(ask.call_args[0][0]))
        self.assertNotIn("hunter2", self.records()[0]["prompt"])

    def test_no_key_no_request(self):
        with mock.patch.object(jev, "api_key", return_value=""), \
                mock.patch.object(jev, "ask_jev") as ask:
            jev.handle({"prompt": "wrong", "cwd": "/x"})
        ask.assert_not_called()

    def test_timeout_writes_nothing(self):
        def slow(*_):
            time.sleep(5)
            return UNHAPPY
        with mock.patch.object(jev, "ask_jev", side_effect=slow):
            t = time.time()
            jev.handle({"prompt": "wrong", "cwd": "/x"})
            self.assertLess(time.time() - t, 3.5)
        self.assertEqual(self.records(), [])

    def test_copilot_harness_field(self):
        with mock.patch.dict(os.environ, {"COPILOT_CLI": "1"}), \
                mock.patch.object(jev, "ask_jev", return_value=UNHAPPY):
            jev.handle({"prompt": "wrong", "cwd": "/x"})
        self.assertEqual(self.records()[0]["harness"], "copilot")

    def run_handle(self, answers, copilot=False):
        env = {"COPILOT_CLI": "1"} if copilot else {}
        out = io.StringIO()
        with mock.patch.dict(os.environ, env), mock.patch.object(jev, "ask_jev", return_value=answers), \
                mock.patch("sys.stdout", out):
            jev.handle({"prompt": "wrong again", "cwd": "/x"})
        return out.getvalue()

    def test_unhappy_tells_agent_now(self):
        out = json.loads(self.run_handle(UNHAPPY))
        hso = out["hookSpecificOutput"]
        self.assertEqual(hso["hookEventName"], "UserPromptSubmit")
        self.assertIn("learn", hso["additionalContext"])
        self.assertIn("medium", hso["additionalContext"])
        self.assertNotIn("additionalContext", out)

    def test_happy_prints_nothing(self):
        self.assertEqual(self.run_handle(kind("instruction")), "")

    def test_copilot_prints_nothing(self):
        # Copilot CLI drops the output of command userPromptSubmitted hooks.
        self.assertEqual(self.run_handle(UNHAPPY, copilot=True), "")
        self.assertEqual(len(self.records()), 1)

    # ---- context, kinds, inbox, status (2026-12-18) ----

    def transcript(self, *texts):
        path = os.path.join(self.fb, "t.jsonl")
        with open(path, "w") as f:
            for t in texts:
                f.write(json.dumps({"type": "user", "message": {"content": "q"}}) + "\n")
                f.write(json.dumps({"type": "assistant", "message": {"content": [
                    {"type": "thinking", "thinking": "hidden"},
                    {"type": "text", "text": t}]}}) + "\n")
                f.write(json.dumps({"type": "assistant", "message": {"content": [
                    {"type": "tool_use", "name": "Bash"}]}}) + "\n")
        return path

    def test_state_has_last_agent_message(self):
        path = self.transcript("old answer", "Option A or B? I recommend A.")
        with mock.patch.object(jev, "ask_jev", return_value=kind("design_feedback")) as ask:
            jev.handle({"prompt": "no, B", "cwd": "/x", "transcript_path": path})
        self.assertEqual(ask.call_args[0][0], {"agent_last_message": "Option A or B? I recommend A.",
                                               "user_message": "no, B"})

    def test_state_without_transcript(self):
        with mock.patch.object(jev, "ask_jev", return_value=kind("instruction")) as ask:
            jev.handle({"prompt": "go", "cwd": "/x", "transcript_path": "/nope.jsonl"})
        self.assertEqual(ask.call_args[0][0], {"user_message": "go"})

    def test_last_agent_message_is_cut_and_redacted(self):
        path = self.transcript("start " * 100 + "middle " * 400 + "Which one?")
        msg = jev.last_agent_message(path)
        self.assertLessEqual(len(msg), jev.AGENT_CHARS)
        self.assertTrue(msg.endswith("Which one?"))
        self.assertNotIn("start", msg)
        self.assertNotIn("hunter2", jev.last_agent_message(self.transcript("password=hunter2 ok")))

    def test_design_feedback_writes_nothing(self):
        self.assertEqual(self.run_handle(kind("design_feedback")), "")
        self.assertEqual(self.records(), [])

    def test_correction_record_has_kind_and_agent(self):
        path = self.transcript("I pushed to main.")
        with mock.patch.object(jev, "ask_jev", return_value=UNHAPPY):
            jev.handle({"prompt": "I did not ask to push!", "cwd": "/x", "transcript_path": path})
        r = self.records()[0]
        self.assertEqual((r["kind"], r["agent"]), ("correction", "I pushed to main."))

    def test_pasted_content_is_not_judged(self):
        prompt = '<pasted_content id="a1">Codex: FAILED, wrong again</pasted_content>'
        with mock.patch.object(jev, "ask_jev") as ask:
            jev.handle({"prompt": prompt, "cwd": "/x"})
        ask.assert_not_called()
        with mock.patch.object(jev, "ask_jev", return_value=kind("instruction")) as ask:
            jev.handle({"prompt": "look at this: " + prompt, "cwd": "/x"})
        self.assertEqual(ask.call_args[0][0]["user_message"], "look at this: [pasted text]")

    def test_issue_goes_to_inbox_and_tells_agent(self):
        store = os.path.join(self.fb, "store")
        with mock.patch.object(jev.lib, "store_dir", return_value=store):
            out = self.run_handle(kind("issue", 0.7))
        inbox = os.path.join(store, "backlog", "inbox.jsonl")
        with open(inbox) as f:
            [r] = [json.loads(l) for l in f]
        self.assertEqual((r["prompt"], r["cwd"]), ("wrong again", "/x"))
        ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("devkit:backlog", ctx)
        self.assertIn(inbox, ctx)
        self.assertEqual(self.records(), [])

    def test_issue_without_store_still_tells_agent(self):
        with mock.patch.object(jev.lib, "store_dir", return_value=""):
            out = self.run_handle(kind("issue"))
        self.assertIn("devkit:backlog", json.loads(out)["hookSpecificOutput"]["additionalContext"])

    # ---- new work becomes issues (2026-12-26) ----

    def work(self, choice, p=0.9, kind_name="instruction", store="/s"):
        answers = dict(kind(kind_name), work={"choice": choice, "probabilities": {choice: p}})
        with mock.patch.object(jev.lib, "store_dir", return_value=store):
            return self.run_handle(answers)

    def test_large_work_tells_agent_to_make_issues(self):
        ctx = json.loads(self.work("large"))["hookSpecificOutput"]["additionalContext"]
        for needle in ("devkit:backlog", "parent issue", "until the parent is done"):
            self.assertIn(needle, ctx)

    def test_other_work_says_nothing(self):
        self.assertEqual(self.work("small"), "")
        self.assertEqual(self.work("none"), "")
        self.assertEqual(self.work("large", 0.55), "")  # not sure
        self.assertEqual(self.work("large", store=""), "")  # no git repository, no issues

    def test_large_work_does_not_hide_a_correction(self):
        ctx = json.loads(self.work("large", kind_name="correction"))["hookSpecificOutput"]["additionalContext"]
        self.assertIn("learn", ctx)
        self.assertIn("parent issue", ctx)

    def test_the_agent_checks_that_it_is_an_order(self):
        self.assertIn("If the user orders this work", jev.WORK)

    def test_a_large_issue_is_saved_and_starts_one_parent(self):
        # "Sync loses attachments. Can this be fixed?" can be a report and large work.
        store = os.path.join(self.fb, "store")
        inbox = os.path.join(store, "backlog", "inbox.jsonl")
        ctx = json.loads(self.work("large", kind_name="issue", store=store))["hookSpecificOutput"]["additionalContext"]
        self.assertTrue(os.path.exists(inbox))
        self.assertIn("parent issue", ctx)
        self.assertIn(inbox, ctx)
        self.assertNotIn("If you do not fix it in this turn", ctx)  # one instruction, not two

    def test_one_bad_answer_does_not_hide_the_other(self):
        large = {"choice": "large", "probabilities": {"large": 0.9}}
        with mock.patch.object(jev.lib, "store_dir", return_value=os.path.join(self.fb, "s")):
            for bad in (None, "x", {"choice": "issue"}):
                self.assertIn("parent issue", self.run_handle({"kind": bad, "work": large}))
            for bad in (None, "x", {"choice": "large"}, {"choice": "large", "probabilities": {"large": None}}):
                self.assertIn("devkit:backlog", self.run_handle(dict(kind("issue"), work=bad)))

    def test_one_bad_probability_does_not_hide_the_answer(self):
        store = os.path.join(self.fb, "s")
        row = {"choice": "issue", "probabilities": {"issue": 0.94, "correction": None}}
        with mock.patch.object(jev.lib, "store_dir", return_value=store):
            self.assertIn("devkit:backlog", self.run_handle({"kind": row, "work": {"choice": "none", "probabilities": {"none": 1}}}))

    def test_the_agent_judges_when_the_answer_is_incomplete(self):
        out = io.StringIO()
        with mock.patch.object(jev, "ask_jev", return_value={"work": None}), mock.patch("sys.stdout", out):
            jev.handle({"prompt": "wrong again", "cwd": "/x"})
        self.assertIn("devkit:learn", out.getvalue())

    def test_status_says_when_the_work_answer_is_missing(self):
        with mock.patch.object(jev, "ask_jev", return_value=dict(kind("instruction"), work=None)):
            jev.handle({"prompt": "a", "cwd": "/x"})
        self.assertEqual(self.status()["state"], "error")

    def test_work_question_is_sent(self):
        self.assertEqual(set(jev.QUESTIONS["work"]["criteria"]), {"large", "small", "none"})

    def status(self):
        with open(os.path.join(self.fb, "jev-status.json")) as f:
            return json.load(f)

    def test_status_ok_resets_fails(self):
        with mock.patch.object(jev, "ask_jev", side_effect=RuntimeError("down")):
            jev.handle({"prompt": "a", "cwd": "/x"})
            jev.handle({"prompt": "b", "cwd": "/x"})
        self.assertEqual((self.status()["state"], self.status()["fails"]), ("error", 2))
        with mock.patch.object(jev, "ask_jev", return_value=kind("instruction")):
            jev.handle({"prompt": "c", "cwd": "/x"})
        self.assertEqual((self.status()["state"], self.status()["fails"]), ("ok", 0))

    def test_status_incomplete_answer(self):
        with mock.patch.object(jev, "ask_jev", return_value={"work": {"choice": "none", "probabilities": {}}}):
            jev.handle({"prompt": "a", "cwd": "/x"})
        self.assertEqual(self.status()["state"], "error")

    def test_status_no_key(self):
        with mock.patch.object(jev, "api_key", return_value=""):
            jev.handle({"prompt": "a", "cwd": "/x"})
        self.assertEqual(self.status()["state"], "no_key")

    def test_bad_stdin(self):
        env = dict(os.environ, TYPESAFE_API_KEY="")
        p = subprocess.run([sys.executable, os.path.join(helpers.HOOKS, "jev.py")],
                           input="x", capture_output=True, text=True, env=env, timeout=20)
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))


if __name__ == "__main__":
    unittest.main()

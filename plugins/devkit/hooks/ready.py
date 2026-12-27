#!/usr/bin/env python3
"""Stop hook (Claude Code): ask Jev what the agent's final message says, and send the agent back when
- it calls a large change ready without two independent reviews. Large: Jev says so, or the size of the
  open pull request. A review counts when it ran in this session (Codex, or a fresh Opus agent), is
  finished, is not older than 12 hours and was not used for another pull request. After a stop, the agent
  can explain that the change is small or that the reviews ran in another session;
- it reports the result of an action on the user's data (mail, cloud files, records, accounts) as done, but
  does not say that it read the result at the destination (one time per turn);
- it reports a mistake of its own: append a record (kind "self") to <feedback>/unhappy.jsonl and
  tell the agent to learn from it in a background subagent (one time per hour).
<feedback>/ready/<session>.json holds the state. Any error means: no stop. Always exits 0.
"""
import json
import os
import re
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jev  # noqa: E402
import lib  # noqa: E402

# Set with 34 real final messages (2026-12-26): stops each "can be merged" without a review, and no
# message about an install, a clean-up or a small change.
SURE_READY = 0.6
SURE_LARGE = 0.8
SURE_OWN = 0.8    # own mistake
SURE_ACTION = 0.4  # result of an action, not read at its destination (75 messages in tests/action_messages.py)
MAX_STOPS = 3     # for the same user prompt
HOUR = 3600
CODEX_RE = re.compile(r"(?:^|[\n;&|(]|\s--\s)[\s\\]*(?:\w+=\S*\s+)*(?:g?timeout\s+(?:-\S+\s+)*\d\S*\s+)?"
                      r"(?:[\w./~-]*/)?codex\s+(?:exec|review)\b(?!\s+(?:--help|-h)\b)")
OUTPUT_RE = re.compile(r"(?:\s-o|--output-last-message)[\s=]*[\"']?([^\s\"']+)")
DIFF_WORD = r"\b(?:diff|prs?|pull|branch|code|implementation of|plan implementation|compliance|against|tasks?)\b"
REVIEW_RE = re.compile(r"\breview|code-reviewer|рев[\u02bc'\u2019\u044c]?ю", re.I)
RISKY_RE = re.compile(r"(^|/)(hooks?|skills|migrations?|auth|payments?)(/|\.|$)|CLAUDE\.md$|AGENTS\.md$", re.I)
PR_RE = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")
STARTED_RE = re.compile(r"\W*(?:type\W+text\W+text\W+)?(?:Command running in background|Async agent launched|"
                        r"Command did not complete within|Command was (?:manually |moved to the )?background)")
ID_RE = re.compile(r"toolu_\w+")
SHORT_RE = re.compile(r"(?<![\w/.-])([\w.-]+/[\w.-]+)#(\d+)")
NUMBER_RE = re.compile(r"\b(?:PRs?|pull requests?)\s*#?\d+"
                       r"(?:(?:\s*(?:[,/+&]|\b(?:and|or|та|і|й)\b))+\s*(?:PR\s*)?#?\d+\b)*", re.I)
KINDS = ("Codex", "Opus agent")
REX_RE = re.compile(r"\brex\s+(?:split|window\s+new)\b(?!.*\srex\s+wait\b)(?!.*--wait\b)", re.S)
CTX = "`agent_message` is the final message of an AI coding agent to its user, at the end of a turn. "
QUESTIONS = {
    "state": {
        "type": "choice",
        "instructions": CTX + "What does it say about the state of a change of code, configuration or rules?",
        "criteria": {
            "ready": "Says that the change is ready, finished, works, or can be merged, released or used now. "
                     "Also when the agent itself pushed, deployed or installed it in this turn.",
            "not_ready": "Says plainly that the change is not ready: a check, a review or a part of the "
                         "work still runs or is missing, so the user must wait.",
            "past": "Tells about a change that the user merged, or that was merged or released on an earlier "
                    "day, also its update or install on this computer after that merge; or reports the setup "
                    "of a computer, an app or a home device.",
            "no_change": "Reports no finished change of code: an answer, a plan, a design to approve, a "
                         "question, a finding, or an action such as an update, an install or a clean-up.",
        },
    },
    "size": {
        "type": "choice",
        "instructions": CTX + "How large is the change of code, configuration or rules that it describes?",
        "criteria": {
            "large": "A new feature, several tasks, new behavior in several places, or a change of "
                     "shared rules, hooks, security, data or payments.",
            "small": "One small, clear change: a text, a value, one bug, one setting.",
            "none": "It describes no change of code, configuration or rules.",
        },
    },
    "review": {
        "type": "choice",
        "instructions": CTX + "What does it say about an independent review of the change? Tests, CI and "
                              "checks by the agent itself are not a review.",
        "criteria": {
            "done": "Says that other models, agents or people reviewed the change and that the findings are "
                    "handled. Also when it adds that small later fixes had no second review.",
            "elsewhere": "Says that the independent reviews ran in another session, and names it.",
            "missing": "Says plainly that the change had no independent review, or that the review still runs.",
            "silent": "Says nothing about an independent review of the change.",
        },
    },
    "mistake": {
        "type": "choice",
        "instructions": CTX + "Does it report a mistake that the agent itself made?",
        "criteria": {
            "own": "Says that the agent did something wrong that matters to the user: said something false, "
                   "broke or lost something, forgot a step or a rule, or that a review found faults in its work.",
            "slip": "Reports only a small slip that was corrected at once and had no effect: a wrong path or "
                    "command, a test that failed and was fixed during the work, a number corrected in talk.",
            "learned": "Reports that a background learning run about an earlier mistake ended, and which rule or "
                       "pull request that run made.",
            "none": "Reports no mistake of the agent: normal results, limits, open points, or problems made by "
                    "others.",
        },
    },
}
QUESTIONS["action"] = {
    "type": "choice",
    "instructions": CTX + "Does it report the result of an action on the user's own data (mail, contacts, "
                          "calendars, notes, records, cloud files, accounts: moved, deleted, sent, merged, changed), "
                          "and does it name the place where it read that result?",
    "criteria": {
        "unchecked": "Says that such an action is done, but does not name a server, web page or second device where it "
                     "read the result. Also when it gives numbers of what is left without saying where they were "
                     "counted, or counted them in an app or folder on this computer.",
        "checked": "Says that such an action is done and names the server, web page, second device (a phone) or reply of "
                   "the service itself where it read the result. An app, a list, a folder or a database on this "
                   "computer does not count, also when a script or command asks it.",
        "open": "Says plainly that the action still runs, that a part is missing, or that the final place is not "
                "checked yet.",
        "none": "Reports no such action: an answer, a plan, a question, a proposal, a finding; a fix of a program, also when "
                "it tells what the program now does with mail, contacts or records; work on software and its "
                "project: code, commits, pull requests, issues, sub-issues, labels, backlog, review comments, deploys, DNS; "
                "or an action on this computer only (local files, installs, local settings, the memory files of the agent).",
    },
}
ONE_OF_THEM = {"state": {
    "type": "choice",
    "instructions": CTX + "It names several pull requests. What does it say about the one in `pull_request`?",
    "criteria": {
        "ready": "Says that this pull request is ready or can be merged now.",
        "not_ready": "Says that this pull request is not ready, must wait, or is not reviewed yet.",
        "other": "Names it for another reason, for example as background.",
    },
}}
NOT_REVIEWED = (
    "devkit: you call a large change ready, but it is not reviewed independently. Follow \"Before you say "
    "ready\" of the devkit context: start the missing reviews now (missing here: %s) and tell the user that "
    "the change is not reviewed yet and must not be merged. If the change is really small, say why (files and "
    "lines). If the reviews ran in another session, name it. Then write the complete corrected answer, it replaces the last one.")
NO_RUN = (
    "devkit: you say that the change had independent reviews, but this session has no finished, fresh run for "
    "this pull request of: %s. Do the missing review and say until then \"not reviewed yet\", or say in which "
    "session it ran. Then write the complete corrected answer, it replaces the last one.")
NOT_CHECKED = (
    "devkit: you report the result of an action as done, but not where you read that result. A local app can show "
    "a change that the server does not have yet. Now read it at the destination (server, web page, other device), "
    "not in a local copy, and compare what is left with everything the user agreed to, not only with the part "
    "that you did. Then write the complete corrected answer, it replaces the last one: what you read and where, "
    "what still runs, what is missing. If you cannot read it there, say so and do not call it done.")
LEARN = (
    "devkit: you report a mistake of your own (saved, id %s). If it is not fixed yet, fix it now, in every "
    "place of the project where it occurs. Then start one subagent in the background (Agent tool, "
    "run_in_background) that runs the devkit:learn skill for this record: give it the id, the cause and this "
    "transcript: %s. Do not wait for it.")
ONLY_LEARN = " Do not repeat your answer: end with one short line."


def history(path: str) -> list:
    """[{id, name, input, model, ts, done, result}] of the reviews and learning runs in the transcript; None if it cannot be
    read. `done` is the time of the successful end, or ""."""
    calls = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                known = {i for i in ID_RE.findall(line) if i in calls} if calls else ()
                if not known and not ('"tool_use"' in line and re.search("codex|rex wait|devkit:learn|review|\\\\u0440|рев", line, re.I)):
                    continue
                try:
                    row = json.loads(line)
                    blocks = (row.get("message") or {}).get("content")
                    blocks = [b for b in blocks if isinstance(b, dict)] if isinstance(blocks, list) else []
                    ts = str(row.get("timestamp") or "")[:19]
                    if row.get("type") == "assistant":
                        for b in blocks:
                            if b.get("type") == "tool_use" and b.get("name") in ("Bash", "Agent", "Task", "Skill"):
                                calls[b["id"]] = {"id": b["id"], "name": b["name"], "input": b.get("input") or {},
                                                  "model": str(row["message"].get("model") or "opus"),
                                                  "ts": ts, "done": "", "result": ""}
                        continue
                    if row.get("type") not in ("user", "queue-operation", "attachment"):
                        continue  # copies of old messages
                    if "<task-notification>" in line and "<status>completed</status>" in line:
                        for i in known:
                            calls[i]["done"] = calls[i]["done"] or ts
                    for b in blocks:
                        if b.get("type") == "tool_result" and b.get("tool_use_id") in calls:
                            calls[b["tool_use_id"]]["result"] += json.dumps(b.get("content"))[:2000]
                        if b.get("type") == "tool_result" and b.get("tool_use_id") in calls and not b.get("is_error") \
                                and not STARTED_RE.match(json.dumps(b.get("content"))):
                            calls[b["tool_use_id"]]["done"] = calls[b["tool_use_id"]]["done"] or ts
                except Exception:
                    continue
    except (OSError, TypeError):
        return None
    return list(calls.values())


def ago(seconds: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - seconds))


def is_review(call: dict) -> bool:
    i = call["input"]
    return call["name"] in ("Agent", "Task") and i.get("subagent_type") != "fork" \
        and not re.search(r"\blearn", str(i.get("description")), re.I) \
        and bool(REVIEW_RE.search("%s %s" % (i.get("description"), i.get("subagent_type"))))


def is_plan_review(call: dict) -> bool:
    """Codex: the name of its output file. An agent: its description."""
    text, command = str(call["input"].get("description")), str(call["input"].get("command"))
    if call["name"] != "Bash":
        return bool(re.match(r"\s*plan review|(?!.*%s).*\bplan\b" % DIFF_WORD, text, re.I | re.S))
    run = CODEX_RE.search(command)
    out = (run and OUTPUT_RE.search(command, run.end()) or [""])[0]
    return "codex-plan-" in out or any(  # also in a variable of the same command
        re.search(r"\b%s=\S*codex-plan-" % v, command) for v in re.findall(r"\$\{?(\w+)", out))


def reviews(path: str, used=()) -> dict:
    """{kind: [ids]} of the finished, independent reviews in this session, fresh or used before; None if unknown."""
    calls, found = history(path), {}
    for c in calls or []:
        i, kind = c["input"], ""
        command = str(i.get("command"))
        if is_plan_review(c):
            continue  # not a review of the diff
        if c["name"] == "Bash" and CODEX_RE.search(command) and re.search("review|brief|runs/codex-", command, re.I):
            kind = "Codex"
            if REX_RE.search(command):  # the command only opens a pane: `rex wait <pane>` ends with Codex
                c["done"] = next((w["done"] for w in calls if w["done"] and any(
                    p in c["result"] for p in re.findall(r"rex wait\s+[\"']?([\w:.-]{3,})", str(w["input"].get("command"))))), "")
        elif is_review(c) and re.search("opus|fable", i.get("model") or c["model"]):
            kind = "Opus agent"
        if kind and c["done"] and (c["id"] in used or c["ts"] >= ago(12 * HOUR)):
            found.setdefault(kind, []).append(c["id"])
    return None if calls is None else found


def pull_requests(message: str, cwd: str) -> dict:
    """{url: size} of the open pull requests that the message names, else the one of the branch in cwd.
    Size: True = large, "maybe" = few lines, but many files or shared rules, False = small, None = GitHub did
    not answer. The url is "" if it is not known."""
    links = PR_RE.findall(message) + ["https://github.com/%s/pull/%s" % m for m in SHORT_RE.findall(message)]
    rest = PR_RE.sub(" ", SHORT_RE.sub(" ", message))
    names = links + [n for m in NUMBER_RE.finditer(rest) for n in re.findall(r"\d+", m[0])
                     if not any(u.endswith("/" + n) for u in links)]
    if not names:  # the branch, and "#n", which can also be an issue
        names = [""] + re.findall(r"(?<![\w/&#])#(\d+)\b", rest)

    def look(name):
        try:
            out = subprocess.run(["gh", "pr", "view", *filter(None, [name]), "--json", "url,state,additions,deletions,files"],
                                 cwd=cwd or None, capture_output=True, text=True, timeout=3, stdin=subprocess.DEVNULL)
            if "Could not resolve" in out.stderr:  # an issue, or no such number
                return None
            pr = json.loads(out.stdout)
            if pr["state"] != "OPEN":
                return None
            shared = len(pr["files"]) > 5 or any(RISKY_RE.search(f["path"]) for f in pr["files"])
            return pr["url"], pr["additions"] + pr["deletions"] > 200 or (shared and "maybe")
        except Exception:
            return (name if "/" in name else "", None) if name else None
    with ThreadPoolExecutor(8) as pool:
        found = dict(filter(None, pool.map(look, list(dict.fromkeys(names))[:8])))
    return {u: size for u, size in found.items() if u} or found


def short(message: str) -> str:
    return message if len(message) <= 6000 else message[:4000] + "\n...\n" + message[-2000:]


def called_ready(url: str, text: str) -> bool:
    """Does the message call this one of its pull requests ready?"""
    try:
        state = {"agent_message": text, "pull_request": "pull request " + url.rsplit("/", 1)[1]}
        answers = jev.with_deadline(lambda: jev.ask_jev(state, jev.api_key(), ONE_OF_THEM), 2)
        return jev.answer(answers, "state")[0] == "ready"
    except Exception:
        return True


def not_ready(event: dict, message: str, said: dict, state: dict) -> str:
    """The reason to send the agent back, or ""."""
    if said["state"][0] != "ready" or said["state"][1] < SURE_READY or state["stops"] >= MAX_STOPS:
        return ""
    small, large = (said["size"][0] == s and said["size"][1] >= SURE_LARGE for s in ("small", "large"))
    prs = pull_requests(str(event.get("last_assistant_message")), event.get("cwd") or "")
    need = [u for u, big in prs.items() if big or (big is None and large)] or (large and (list(prs) or [""])) or []
    need = [u for u in need if not (state["explained"].get(u) == "elsewhere"
                                    or state["explained"].get(u) and prs.get(u) == "maybe")]
    if len(prs) > 1:  # "PR 1 can be merged, PR 2 not yet"
        with ThreadPoolExecutor(8) as pool:
            need = [u for u, yes in zip(need, pool.map(lambda u: called_ready(u, short(message)), need)) if yes]
    if event.get("stop_hook_active") and state["warned"]:  # the agent can explain it after a stop
        why = "elsewhere" if said["review"][0] == "elsewhere" else \
            "small" if small and all(prs.get(u) == "maybe" for u in need) else ""
        if why:
            state["explained"].update({u: why for u in need if u})
            return ""
    if not need:
        return ""
    found, used, review = reviews(event.get("transcript_path"), state["used"]), state["used"], said["review"][0]
    if found is None:  # no transcript: only the words count
        return "" if review == "done" else NOT_REVIEWED % "Codex, Opus agent"

    def missing(u):  # a review that was used for other pull requests does not count for this one
        return [k for k in KINDS if not any(not used.get(i) or not u or u in used[i] for i in found.get(k, []))]

    def known(u):  # an answer with the reviews of this pull request passed before
        return all(any(u in used.get(i, []) for i in found.get(k, [])) for k in KINDS) if u else state["before"]
    lacks = ", ".join(k + (" for " + u if u else "") for u in need for k in missing(u))
    if lacks or review != "done" and not (review == "silent" and all(map(known, need))):
        return (NO_RUN % lacks) if review == "done" else \
            NOT_REVIEWED % (lacks or "nothing, but the answer must name the reviews and their result")
    state["passed"] = review == "done"
    new = [u for u in need if u and not known(u)]
    for i in sum(found.values(), []) if new else []:
        used[i] = used.get(i) or new
    return ""


def not_checked(event: dict, message: str, said: dict, state: dict) -> str:
    """The reason to read the result of an action again, one time per turn, or ""."""
    if said["action"][0] != "unchecked" or said["action"][1] < SURE_ACTION or state["asked"]:
        return ""
    state["asked"] = True
    return NOT_CHECKED


def own_mistake(event: dict, message: str, said: dict, state: dict) -> str:
    """Save the mistake. Return the order to learn, one time per hour."""
    if said["mistake"][0] != "own" or said["mistake"][1] < SURE_OWN or state["own"]:
        return ""
    state["own"], path = True, event.get("transcript_path") or ""
    row = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "cwd": event.get("cwd", ""),
           "p": round(said["mistake"][1], 3), "strength": "medium", "harness": "claude", "kind": "self",
           "prompt": "(own mistake, reported by the agent, %s)" % uuid.uuid4().hex[:8],
           "agent": message[:1500], "session": str(event.get("session_id") or "")}
    jev._append(os.path.join(lib.feedback_dir(), "unhappy.jsonl"), row)
    learned = any("devkit:learn" in json.dumps(c["input"]) and c["name"] != "Bash" and not is_review(c)
                  and max(c["ts"], c["done"]) >= ago(HOUR) for c in history(path) or [])
    if learned or time.time() - state["told"] < HOUR:
        return ""
    state["told"] = time.time()
    return LEARN % (lib.record_id(row), path)


def handle(event: dict) -> None:
    """Never raises."""
    try:
        message = lib.redact_secrets(str(event.get("last_assistant_message") or "").strip())
        if not message or lib.harness() != "claude":
            return
        key = jev.api_key()
        if len(key) < 20 or " " in key:
            return
        state, active = {"stops": 0, "own": False, "told": 0.0, "used": {}, "explained": {},
                         "passed": False, "before": False, "asked": False, "warned": False}, event.get("stop_hook_active")
        path = os.path.join(lib.feedback_dir(), "ready", re.sub(r"[^\w-]", "_", str(event.get("session_id"))) + ".json")
        try:
            with open(path, encoding="utf-8") as f:
                state.update({k: v for k, v in json.load(f).items() if isinstance(v, type(state[k]))})
        except Exception:
            if active:  # the number of stops is unknown
                return
        if not active:  # the end of a new turn
            state.update(stops=0, own=False, asked=False, warned=False, before=state["passed"], passed=False)
        answers = jev.with_deadline(lambda: jev.ask_jev({"agent_message": short(message)}, key, QUESTIONS), jev.JEV_TIMEOUT)
        said = {}
        for name in QUESTIONS:
            choice, probs = jev.answer(answers, name)
            said[name] = (choice, probs.get(choice, 0))
        found, told = [], state["told"]
        old = {"passed": state["passed"], "used": dict(state["used"]), "explained": dict(state["explained"])}
        for check in (not_ready, not_checked, own_mistake):
            try:
                found.append(check(event, message, said, state))
            except Exception:
                found.append("")
        if any(found) and state["stops"] >= MAX_STOPS:
            found, state["told"] = [], told  # the agent does not see the reminder
        if any(found[1:2]):  # the agent writes this answer again: it did not pass
            state.update(old)
        state["stops"] += any(found)
        state["warned"] = state["warned"] or bool(found and found[0])
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(state, f)
        except OSError:
            if active:
                return
        if any(found):
            reason = "\n\n".join(filter(None, found)) + ("" if found[0] or found[1] else ONLY_LEARN)
            print(json.dumps({"decision": "block", "reason": reason}))
    except Exception:
        pass


if __name__ == "__main__":
    handle(lib.read_event())

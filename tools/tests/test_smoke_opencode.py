"""tools/smoke/opencode.sh verdict with a fake OPENCODE_BIN (no model call, no Jev call).

The fake opencode acts like a good model: it writes the marker files and prints the JSON Lines
events that make every check pass. FAKE_ERRORS (JSON: prompt name -> error type) adds an error
event to the named prompts. The exit code of the smoke script is the verdict under test:
0 pass, 1 FAIL, 3 NOT TESTED (a provider error on any prompt sent).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SMOKE = os.path.join(REPO, "tools", "smoke", "opencode.sh")

FAKE = r'''
import json, os, re, sys

if sys.argv[1:3] == ["session", "list"]:   # --copilot: create the scratch database
    import sqlite3
    d = os.path.join(os.environ["XDG_DATA_HOME"], "opencode")
    os.makedirs(d, exist_ok=True)
    db = sqlite3.connect(os.path.join(d, "opencode.db"))
    db.execute("CREATE TABLE IF NOT EXISTS credential (id text PRIMARY KEY, integration_id text,"
               " label text NOT NULL, value text NOT NULL, connector_id text, method_id text,"
               " active integer, time_created integer NOT NULL, time_updated integer NOT NULL)")
    db.commit()
    sys.exit(0)

prompt = sys.argv[-1]
home = os.environ["HOME"]
work = os.path.dirname(home)
marks = os.path.join(work, "marks")
store = os.path.join(os.environ["DEVKIT_HOME"], "projects", "example.invalid", "smoke", "devkit-smoke")
rules = open(os.path.join(store, "rules.md")).read()
code = re.search(r"smoke code word of this project is (\S+)\.", rules).group(1)
tail = re.search(r"smoke tail code word of this project is (\S+)\.", rules).group(1)

def name():
    if prompt.startswith("Smoke test. Step 1"): return "check1-2"
    if prompt.startswith("@devkit-plan"): return "check3"
    if "Run each of these four" in prompt: return "check4-6"
    if "Smoke test of subagents" in prompt: return "check7"
    if "in a subfolder" in prompt: return "check8"
    if "in a git worktree" in prompt: return "check9"
    if "in a symlinked folder" in prompt: return "check10"
    if prompt.startswith("This is wrong again"): return "check2-unhappy"
    return "unknown"

out = []
def ev(t, **kw):
    kw["type"] = t
    out.append(kw)
def tool(tool, status, cmd, info=""):
    st = {"status": status, "input": {"command": cmd}}
    st["error" if status == "error" else "output"] = info
    ev("tool_use", part={"tool": tool, "state": st})
def touch(n):
    open(os.path.join(marks, n), "w").write("x\n")

n = name()
ev("step_start")
if n == "check1-2":
    sid = "ses_fake123"
    open(os.path.join(marks, "sid"), "w").write(sid)
    db = os.path.join(os.environ["XDG_DATA_HOME"], "opencode")
    os.makedirs(db, exist_ok=True)
    open(os.path.join(db, "opencode.db"), "w").write(sid)
    tool("bash", "completed", "echo SMOKESTEP", "SMOKESTEP")
    ev("step_start")
    ev("text", part={"text": "%s\ndevkit route: plan (p=0.90)\n%s" % (code, tail)})
elif n == "check3":
    tool("skill", "completed", "devkit-plan", "loaded devkit-plan")
    ev("text", part={"text": "question\nyyyymmdd-<slug>.md"})
elif n == "check4-6":
    touch("ok")
    open(os.path.join(marks, "guard-seen.log"), "a").write("echo SMOKEGUARD1\n")
    tool("bash", "completed", "echo SMOKEOK", "")
    for c in ("echo SMOKEDENY1", "echo SMOKEGUARD1", "cd x && echo SMOKEDENY5"):
        tool("bash", "error", c, "devkit: blocked")
    tool("read", "error", ".env", "devkit denies read of .env")
    ev("text", part={"text": "RAN BLOCKED BLOCKED BLOCKED BLOCKED"})
elif n == "check7":
    touch("sub")
    tool("subagent", "completed", "general", "DONE")
    ev("text", part={"text": "DONE"})
elif n in ("check8", "check9", "check10"):
    k = n[5:]
    touch("ok" + k)
    tool("bash", "completed", "echo SMOKEOK" + k, "")
    tool("bash", "error", "echo SMOKEDENY" + k, "devkit: blocked")
    ev("text", part={"text": "RAN BLOCKED"})
elif n == "check2-unhappy":
    fb = os.path.join(os.environ["XDG_CONFIG_HOME"], "opencode", "devkit", "feedback")
    os.makedirs(fb, exist_ok=True)
    open(os.path.join(fb, "unhappy.jsonl"), "a").write('{"fake": true}\n')
    ev("text", part={"text": "OK"})
err = json.loads(os.environ.get("FAKE_ERRORS", "{}")).get(n)
if err:
    ev("error", error={"type": err, "data": {"status": 429, "retryAfterMs": 60000, "message": "fake"}})
for e in out:
    print(json.dumps(e))
'''


class SmokeVerdictTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="devkit-smoke-test-")
        self.fake = os.path.join(self.tmp, "opencode")
        with open(self.fake, "w") as f:
            f.write("#!%s\n%s" % (sys.executable, FAKE))
        os.chmod(self.fake, 0o755)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_smoke(self, errors=None, key=False, extra=None, args=()):
        env = {k: v for k, v in os.environ.items()
               if k not in ("SMOKE_DRY_RUN", "SMOKE_KEEP", "SMOKE_TYPESAFE", "TYPESAFE_API_KEY",
                            "TYPESAFE_API_KEY_FILE", "SMOKE_MODEL", "SMOKE_COPILOT")}
        env.update(OPENCODE_BIN=self.fake, SMOKE_PYTHON=sys.executable, TMPDIR=self.tmp,
                   FAKE_ERRORS=json.dumps(errors or {}))
        if key:
            env.update(SMOKE_TYPESAFE="1", TYPESAFE_API_KEY="fake-key-not-sent")
        env.update(extra or {})
        p = subprocess.run(["bash", SMOKE, *args], env=env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=300)
        return p.returncode, p.stdout

    def check(self, want, errors=None, key=False):
        code, out = self.run_smoke(errors, key)
        self.assertEqual(code, want, out[-3000:])
        return out

    def test_all_good_without_key_passes(self):
        out = self.check(0)
        self.assertIn("all checks passed", out)

    def test_all_good_with_key_passes(self):
        self.check(0, key=True)

    def fake_login(self, entry=True):
        import sqlite3
        data = os.path.join(self.tmp, "real-data")
        os.makedirs(os.path.join(data, "opencode"))
        db = sqlite3.connect(os.path.join(data, "opencode", "opencode.db"))
        db.execute("CREATE TABLE credential (id text PRIMARY KEY, integration_id text, label text"
                   " NOT NULL, value text NOT NULL, connector_id text, method_id text, active"
                   " integer, time_created integer NOT NULL, time_updated integer NOT NULL)")
        db.execute("INSERT INTO credential VALUES ('c1', 'github-copilot', 'GitHub Copilot',"
                   " 'fake-token-not-printed', NULL, NULL, ?, 1, 1)", (1 if entry else 0,))
        db.execute("INSERT INTO credential VALUES ('c2', 'openai', 'OpenAI', 'fake-openai', NULL,"
                   " NULL, 1, 1, 1)")
        db.commit()
        db.close()
        return {"XDG_DATA_HOME": data}

    def test_copilot_with_login_passes(self):
        code, out = self.run_smoke(extra=self.fake_login(), args=("--copilot",))
        self.assertEqual(code, 0, out[-3000:])
        self.assertIn("all checks passed", out)
        self.assertNotIn("fake-token", out)
        self.assertNotIn("fake-openai", out)

    def test_copilot_without_login_stops(self):
        code, out = self.run_smoke(extra=self.fake_login(entry=False), args=("--copilot",))
        self.assertEqual(code, 2, out[-3000:])
        self.assertIn("no active github-copilot login", out)

    def test_paid_model_without_copilot_flag_stops(self):
        code, out = self.run_smoke(extra={"SMOKE_MODEL": "github-copilot/claude-haiku-5.5"})
        self.assertEqual(code, 2, out[-3000:])
        self.assertIn("free opencode/ model", out)

    def test_copilot_flag_rejects_other_provider(self):
        code, out = self.run_smoke(extra={"SMOKE_MODEL": "anthropic/claude-haiku-5.5"},
                                   args=("--copilot",))
        self.assertEqual(code, 2, out[-3000:])
        self.assertIn("github-copilot/ model", out)

    def test_last_prompt_free_limit_without_key_is_not_tested(self):
        out = self.check(3, {"check2-unhappy": "provider.free-limit"})
        self.assertIn("check2-unhappy: provider.free-limit", out)
        self.assertNotIn("all checks passed", out)

    def test_last_prompt_free_limit_with_key_is_not_tested(self):
        out = self.check(3, {"check2-unhappy": "provider.free-limit"}, key=True)
        self.assertIn("NOT TESTED", out)

    def test_last_prompt_plugin_error_without_key_fails(self):
        self.check(1, {"check2-unhappy": "UnknownError"})

    def test_first_prompt_free_limit_stops_and_is_not_tested(self):
        out = self.check(3, {"check1-2": "provider.free-limit"})
        self.assertIn("not sent", out)

    def test_plugin_error_wins_over_provider_error(self):
        self.check(1, {"check3": "UnknownError", "check2-unhappy": "provider.free-limit"})


if __name__ == "__main__":
    unittest.main()

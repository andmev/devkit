"""things-start with fake Things, claude and lsof, and a real git origin."""
import datetime
import json
import os
import subprocess
import sys
import unittest

from tests import helpers
from tests.helpers import git, make_repo, tempdir

PLUGIN = os.path.join(helpers.ROOT, "plugins", "devkit-things")
SCRIPT = os.path.join(PLUGIN, "bin", "things-start")
LAUNCHER = os.path.join(PLUGIN, "launcher", "things-start")
TODO, PROJECT, AREA = "Todo" + "a" * 18, "Proj" + "b" * 18, "Area" + "c" * 18

FAKE_THINGS = """#!%s
import json, os, sys
items = json.load(open(os.environ["FAKE_ITEMS"]))
late = os.environ.get("FAKE_LATE")
if late and not os.path.exists(late):  # the first call: not synced yet
    open(late, "w").close()
    items = {}
for line in sys.stdin:
    m = json.loads(line)
    if m.get("method") != "tools/call":
        if "id" in m:
            print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {}}), flush=True)
        continue
    a = m["params"]["arguments"]
    if m["params"]["name"] == "CreateOrUpdateItems":
        json.dump(a, open(os.environ["FAKE_CALL"], "w"))
        print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {"structuredContent": {"items": []}}}), flush=True)
        continue
    assert m["params"]["name"] == "FindItems" and "completed" in a["status"], a
    found = [items[i] for i in a["ids"] if i in items]
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"],
                      "result": {"structuredContent": {"items": found}}}), flush=True)
""" % sys.executable
FAKE_CLAUDE = """#!%s
import json, os, sys
json.dump({"args": sys.argv[1:], "cwd": os.getcwd()}, open(os.environ["FAKE_CALL"], "w"))
""" % sys.executable


def script(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    os.chmod(path, 0o755)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = t = tempdir(self)
        self.home = os.path.join(t, "home")
        self.devkit = os.path.join(self.home, ".devkit")
        os.makedirs(self.devkit)
        self.bin = os.path.join(t, "bin")
        self.call = os.path.join(t, "call.json")
        self.lsof = os.path.join(t, "lsof.txt")
        script(os.path.join(self.bin, "thingscli"), FAKE_THINGS)
        script(os.path.join(self.bin, "claude"), FAKE_CLAUDE)
        script(os.path.join(self.bin, "lsof"), '#!/bin/sh\ncat "$FAKE_LSOF" 2>/dev/null\n')
        script(os.path.join(self.home, ".local", "bin", "things-start"), '#!/bin/sh\nexec "%s" "$@"\n' % SCRIPT)
        # origin: a bare repository in a folder that looks like github.com/O/Repo
        seed = make_repo(t, "seed")
        with open(os.path.join(seed, ".gitignore"), "w") as f:
            f.write(".env*\n.claude/\nnode_modules/\n")
        git(seed, "add", ".")
        git(seed, "commit", "-q", "-m", "ignore")
        git(seed, "branch", "-M", "main")
        self.seed, self.origin = seed, os.path.join(t, "origin.git")
        git(t, "clone", "-q", "--bare", seed, self.origin)
        self.repo = os.path.join(t, "repo")
        git(t, "clone", "-q", self.origin, self.repo)
        git(self.repo, "remote", "set-url", "origin", "git@github.com:O/Repo.git")
        git(self.repo, "config", "url.%s.insteadOf" % self.origin, "git@github.com:O/Repo.git")
        self.projects(delivery="pr")
        self.items(todo={}, project={})
        self.wt = os.path.join(self.repo, ".claude", "worktrees", "things-" + TODO)

    def projects(self, key=PROJECT, **entry):
        entry = dict({"repo": "github.com/O/Repo", "path": self.repo}, **entry)
        with open(os.path.join(self.devkit, "things.json"), "w") as f:
            json.dump({"projects": {key: entry}}, f)

    def items(self, todo=None, project=None, extra=None):
        data = dict(extra or {})
        if todo is not None:
            data[TODO] = {"type": "to-do", "id": TODO,
                          "attributes": dict({"title": "Fix it", "list-id": PROJECT}, **todo)}
        if project is not None:
            data[PROJECT] = {"type": "project", "id": PROJECT, "attributes": dict({"title": "Repo"}, **project)}
        with open(os.path.join(self.tmp, "items.json"), "w") as f:
            json.dump(data, f)


class ThingsStartTest(Base):
    def start(self, *args, **env):
        env = dict({"PATH": self.bin + os.pathsep + os.environ["PATH"], "HOME": self.home,
                    "THINGSCLI": os.path.join(self.bin, "thingscli"), "THINGS_START_WAIT": "0",
                    "FAKE_ITEMS": os.path.join(self.tmp, "items.json"), "FAKE_CALL": self.call,
                    "FAKE_LSOF": self.lsof, "GIT_CONFIG_NOSYSTEM": "1"}, **env)
        return subprocess.run([SCRIPT, *(args or (TODO,))], env=env, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=60)

    def assertStops(self, text, *args, **env):
        p = self.start(*args, **env)
        self.assertNotEqual(p.returncode, 0, p.stdout)
        self.assertIn(text, p.stderr)
        self.assertFalse(os.path.exists(self.call), "claude must not start")
        self.assertEqual([n for n in os.listdir(self.devkit) if "lock" in n], [])
        return p

    def started(self, **env):
        p = self.start(**env)
        self.assertEqual(p.returncode, 0, p.stderr)
        with open(self.call) as f:
            return json.load(f)

    def out(self, *args):
        return subprocess.run(["git", "-C", self.wt, *args], capture_output=True, text=True).stdout.strip()

    # ---- stops ----

    def test_bad_ids(self):
        for bad in ("", "x; rm -rf /", "short", "a" * 40, "$(id)aaaaaaaaaaaaaaaaaaaa"):
            with self.subTest(id=bad):
                self.assertStops("not a Things ID", bad)

    def test_unknown_item(self):
        self.items()
        self.assertStops("not found")

    def test_done_or_trashed_item(self):
        for key, text in (("completed", "completed"), ("canceled", "completed"), ("trashed", "Trash")):
            with self.subTest(key=key):
                self.items(todo={key: True}, project={})
                self.assertStops(text)

    def test_not_a_todo(self):
        self.items(project={})
        self.assertStops("not a to-do", PROJECT)

    def test_no_project(self):
        self.items(todo={"list-id": ""}, project={})
        self.assertStops("no project")
        self.items(todo={"list-id": AREA}, extra={AREA: {"type": "area", "id": AREA, "attributes": {}}})
        self.assertStops("no project")

    def test_trashed_project(self):
        self.items(todo={}, project={"trashed": True})
        self.assertStops("Trash")

    def test_project_without_repository(self):
        self.projects(key="other")
        self.assertStops("things.json")

    def test_wrong_origin(self):
        self.projects(repo="github.com/O/Other", delivery="pr")
        self.assertStops("origin")
        self.assertFalse(os.path.exists(self.wt))

    def test_failed_fetch_makes_nothing(self):
        os.rename(self.origin, self.origin + ".gone")
        self.assertStops("fetch")
        self.assertFalse(os.path.exists(self.wt))

    def test_missing_launcher(self):
        os.remove(os.path.join(self.home, ".local", "bin", "things-start"))
        self.assertStops("launcher")

    def test_broken_guard(self):
        script(os.path.join(self.home, ".local", "bin", "things-start"), "#!/bin/sh\nexit 0\n")
        self.assertStops("guard")

    def test_already_running(self):
        with open(self.lsof, "w") as f:
            f.write("p1\nn%s\n" % self.wt)
        self.assertStops("already")

    def test_running_session_stops_before_any_change(self):
        with open(self.lsof, "w") as f:
            f.write("n%s\n" % self.wt)
        self.assertStops("already")
        self.assertFalse(os.path.exists(self.wt))

    def test_session_that_starts_meanwhile(self):
        # Two quick taps: the other start opens Claude after the first check of this one.
        script(os.path.join(self.bin, "lsof"), '#!/bin/sh\n[ -e "$FAKE_LSOF" ] && echo "n%s"\n: >"$FAKE_LSOF"\n' % self.wt)
        self.assertStops("already")

    def test_things_does_not_answer(self):
        script(os.path.join(self.bin, "thingscli"), "#!/bin/sh\nexit 1\n")
        self.assertStops("does not answer")

    def test_live_lock_stops(self):
        lock = os.path.join(self.devkit, "things-lock-" + TODO)
        os.makedirs(lock)
        with open(os.path.join(lock, "pid"), "w") as f:
            f.write(str(os.getpid()))
        p = self.start()
        self.assertIn("already", p.stderr)
        self.assertFalse(os.path.exists(self.call))
        self.assertTrue(os.path.isdir(lock), "the lock of the other start stays")

    # ---- starts ----

    def test_claude_call(self):
        call = self.started()
        args = call["args"]
        self.assertEqual(call["cwd"], self.wt)
        self.assertEqual(args[:-1], ["--permission-mode", "plan", "--effort", "high",
                                     "--remote-control", "Things: Fix it",
                                     "--settings", os.path.join(self.devkit, "things-session.json")])
        prompt = args[-1]
        for needle in (TODO, "draft PR", "claude/things-" + TODO, "origin/main", "devkit instructions"):
            self.assertIn(needle, prompt)
        self.assertNotRegex(prompt, r"\{[A-Z]+\}")
        self.assertNotIn("Fix it", prompt)
        self.assertNotIn("earlier", prompt)
        self.assertEqual(os.listdir(self.devkit).count("things-lock-" + TODO), 0)

    def test_todo_under_a_heading(self):
        # The shape that Things 3.26 returns: `list-id` is still the project.
        self.items(todo={"list-id": PROJECT, "heading-id": "Head" + "d" * 18}, project={})
        self.started()

    def test_waits_for_the_sync(self):
        self.started(THINGS_START_WAIT="1", FAKE_LATE=os.path.join(self.tmp, "late"))

    def test_home_folder_in_path(self):
        os.symlink(self.repo, os.path.join(self.home, "repo"))
        self.projects(path="~/repo", delivery="pr")
        self.assertEqual(self.started()["cwd"], self.wt)

    def test_settings_file(self):
        with open(self.started()["args"][-2]) as f:
            s = json.load(f)
        self.assertNotIn("useAutoModeDuringPlan", s)  # the default asks less: a classifier reviews the commands
        self.assertIs(s["inputNeededNotifEnabled"], True)
        self.assertEqual(s["permissions"]["allow"], ["mcp__things__FindItems", "mcp__things__GetListContents"])
        [group] = s["hooks"]["Notification"]
        self.assertEqual(group["matcher"], "idle_prompt|permission_prompt")
        self.assertRegex(group["hooks"][0]["command"], r"/things-start notify$")
        [group] = s["hooks"]["PreToolUse"]
        [hook] = group["hooks"]
        self.assertRegex("Bash", "^(%s)$" % group["matcher"])
        for name in ("Monitor", "mcp__things__DeleteItems", "mcp__Things___DeleteItems"):
            self.assertRegex(name, "^(%s)$" % group["matcher"])
        self.assertEqual((hook["type"], hook["onFailure"]), ("command", "block"))
        event = {"tool_name": "Bash", "tool_input": {"command": "git push origin main"}, "cwd": self.wt}
        p = subprocess.run(["/bin/sh", "-c", hook["command"]], input=json.dumps(event), capture_output=True,
                           text=True, env=dict(os.environ, HOME=self.home))
        self.assertIn('"deny"', p.stdout, p.stderr)

    def test_base_main_without_upstream(self):
        self.started()
        self.assertEqual(self.out("symbolic-ref", "--short", "HEAD"), "claude/things-" + TODO)
        self.assertEqual(self.out("rev-parse", "HEAD"), self.out("rev-parse", "origin/main"))
        self.assertEqual(self.out("config", "branch.claude/things-%s.merge" % TODO), "")

    def test_base_develop_and_fresh(self):
        git(self.seed, "checkout", "-q", "-b", "develop")
        git(self.seed, "commit", "-q", "--allow-empty", "-m", "new on develop")
        git(self.seed, "push", "-q", self.origin, "develop")
        prompt = self.started()["args"][-1]
        self.assertEqual(self.out("log", "-1", "--format=%s"), "new on develop")
        self.assertIn("origin/develop", prompt)

    def test_delivery_text(self):
        for delivery, needle in (("local", "Do not push"), ("develop", "git push origin HEAD:develop"),
                                 (None, "Do not push")):
            with self.subTest(delivery=delivery):
                self.projects(**({"delivery": delivery} if delivery else {}))
                self.assertIn(needle, self.started()["args"][-1])

    def test_local_files_copied(self):
        for name, text in ((".worktreeinclude", ".env\n.env.*\n"), (".env", "A=1"), ("sub dir/.env.dev", "B=2"),
                           ("node_modules/x/.env", "no"), ("notes.txt", "no")):
            path = os.path.join(self.repo, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(text)
        self.started()
        with open(os.path.join(self.wt, ".env")) as f:
            self.assertEqual(f.read(), "A=1")
        self.assertTrue(os.path.exists(os.path.join(self.wt, "sub dir", ".env.dev")))
        for name in ("node_modules", "notes.txt"):
            self.assertFalse(os.path.exists(os.path.join(self.wt, name)), name)

    def test_only_ignored_files_are_copied(self):
        for name, text in ((".worktreeinclude", ".env\ndraft.txt\n"), (".env", "A=1"), ("draft.txt", "not ignored")):
            with open(os.path.join(self.repo, name), "w") as f:
                f.write(text)
        self.started()
        self.assertTrue(os.path.exists(os.path.join(self.wt, ".env")))
        self.assertFalse(os.path.exists(os.path.join(self.wt, "draft.txt")))

    def test_broken_link_does_not_stop_the_start(self):
        with open(os.path.join(self.repo, ".worktreeinclude"), "w") as f:
            f.write(".env*\n")
        os.symlink("/does/not/exist", os.path.join(self.repo, ".env"))
        with open(os.path.join(self.repo, ".env.dev"), "w") as f:
            f.write("B=2")
        self.started()
        self.assertTrue(os.path.exists(os.path.join(self.wt, ".env.dev")))

    def test_other_branch_in_the_worktree_is_named(self):
        self.assertNotIn("find out why", self.started()["args"][-1])
        git(self.wt, "checkout", "-q", "-b", "renamed")
        prompt = self.started()["args"][-1]
        self.assertIn("`renamed`", prompt)
        self.assertIn("find out why", prompt)
        git(self.wt, "checkout", "-q", "--detach")
        self.assertIn("`no branch`", self.started()["args"][-1])

    def test_second_start_keeps_the_work(self):
        self.started()
        os.remove(self.call)
        with open(os.path.join(self.wt, "work.txt"), "w") as f:
            f.write("half done")
        self.assertIn("earlier", self.started()["args"][-1])
        self.assertTrue(os.path.exists(os.path.join(self.wt, "work.txt")))

    def test_branch_without_worktree_is_reused(self):
        self.started()
        git(self.wt, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-q", "--allow-empty",
            "-m", "saved")
        git(self.repo, "worktree", "remove", "--force", self.wt)
        self.assertIn("earlier", self.started()["args"][-1])
        self.assertEqual(self.out("log", "-1", "--format=%s"), "saved")

    def test_stale_lock_is_replaced(self):
        lock = os.path.join(self.devkit, "things-lock-" + TODO)
        os.makedirs(lock)
        with open(os.path.join(lock, "pid"), "w") as f:
            f.write("99999999")
        self.started()

    def test_title_is_never_run(self):
        self.items(todo={"title": "Fix `touch x` $(touch y) \"q\" 'z'; Ціна " + "w" * 90}, project={})
        name = self.started()["args"][5]
        self.assertTrue(name.startswith("Things: Fix touch x touch y"), name)
        self.assertIn("Ціна", name)
        self.assertNotRegex(name, r"[`$\"'();]")
        self.assertLessEqual(len(name), 70)
        self.assertEqual([n for n in ("x", "y") if os.path.exists(os.path.join(self.wt, n))], [])


class NotifyTest(Base):
    """The Notification hook: Claude waits, so the to-do goes to Today with a reminder."""

    def notify(self, folder=None, **env):
        env = dict({"PATH": self.bin + os.pathsep + os.environ["PATH"], "HOME": self.home, "FAKE_CALL": self.call,
                    "THINGSCLI": os.path.join(self.bin, "thingscli"),
                    "FAKE_ITEMS": os.path.join(self.tmp, "items.json")}, **env)
        event = json.dumps({"hook_event_name": "Notification", "notification_type": "idle_prompt",
                            "cwd": folder or self.wt})
        p = subprocess.run([SCRIPT, "notify"], input=event, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual((p.returncode, p.stdout), (0, ""), p.stderr)
        if not os.path.exists(self.call):
            return None
        with open(self.call) as f:
            got = json.load(f)
        os.remove(self.call)
        return got

    def test_reminder_in_the_next_minutes(self):
        before = datetime.datetime.now()
        [item] = self.notify()["items"]
        when = datetime.datetime.strptime(item["attributes"].pop("when"), "%Y-%m-%d@%H:%M")
        self.assertEqual(item, {"type": "to-do", "operation": "update", "id": TODO, "attributes": {}})
        self.assertGreater(when, before)
        self.assertLess(when, before + datetime.timedelta(minutes=3))

    def test_folder_of_the_session(self):
        self.assertTrue(self.notify(os.path.join(self.wt, "src")))
        self.assertTrue(self.notify("/tmp", CLAUDE_PROJECT_DIR=self.wt))
        self.assertIsNone(self.notify("/tmp"))
        self.assertIsNone(self.notify(self.repo))

    def test_finished_items_stay_as_they_are(self):
        for key in ("completed", "canceled", "trashed"):
            self.items(todo={key: True}, project={})
            self.assertIsNone(self.notify(), key)
        self.items()
        self.assertIsNone(self.notify())

    def test_things_closed(self):
        script(os.path.join(self.bin, "thingscli"), "#!/bin/sh\nexit 1\n")
        self.assertIsNone(self.notify())


class LauncherTest(unittest.TestCase):
    def run_launcher(self, home):
        return subprocess.run([LAUNCHER, "a", "b c"], env=dict(os.environ, HOME=home), capture_output=True,
                              text=True, stdin=subprocess.DEVNULL, timeout=20)

    def test_runs_the_installed_version(self):
        home = tempdir(self)
        root = os.path.join(home, "cache", "1.2.3")
        script(os.path.join(root, "bin", "things-start"), '#!/bin/sh\nprintf "%s|" "$@"\n')
        folder = os.path.join(home, ".claude", "plugins")
        os.makedirs(folder)
        with open(os.path.join(folder, "installed_plugins.json"), "w") as f:
            json.dump({"plugins": {"devkit-things@devkit": [{"installPath": root}]}}, f)
        self.assertEqual(self.run_launcher(home).stdout, "a|b c|")

    def test_not_installed(self):
        p = self.run_launcher(tempdir(self))
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("devkit-things", p.stderr)


if __name__ == "__main__":
    unittest.main()

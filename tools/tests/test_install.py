"""tools/install.py --harness kiro: copy and --dev install, idempotency, uninstall, foreign paths.

Every test runs install.py in a subprocess with a temporary HOME and KIRO_HOME (and no
DEVKIT_HOME), so nothing touches the real ~/.kiro or ~/.devkit. Python 3.9 compatible.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
INSTALL = os.path.join(REPO, "tools", "install.py")
KIRO_SRC = os.path.join(REPO, "kiro")
SKILLS = sorted(n for n in os.listdir(os.path.join(KIRO_SRC, "skills")) if not n.startswith("."))
AGENTS = sorted(n for n in os.listdir(os.path.join(KIRO_SRC, "agents")) if n.endswith(".json"))


def tree(root):
    """Map of relative path -> ('link', target) | ('file', bytes) | ('dir',) under root."""
    out = {}
    for base, dirs, files in os.walk(root):
        for name in dirs + files:
            p = os.path.join(base, name)
            rel = os.path.relpath(p, root)
            if os.path.islink(p):
                out[rel] = ("link", os.readlink(p))
            elif os.path.isdir(p):
                out[rel] = ("dir",)
            else:
                with open(p, "rb") as f:
                    out[rel] = ("file", f.read())
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(base, d))]
    return out


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="devkit-install-")
        self.home = os.path.join(self.tmp, "home")
        self.kiro = os.path.join(self.tmp, "kiro-home")
        os.makedirs(self.home)
        self.env = dict(os.environ, HOME=self.home, KIRO_HOME=self.kiro)
        self.env.pop("DEVKIT_HOME", None)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_install(self, *args, env=None):
        return subprocess.run([sys.executable, INSTALL, "--harness", "kiro"] + list(args),
                              env=env or self.env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True, timeout=60)

    def ok(self, *args, env=None):
        r = self.run_install(*args, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def k(self, *parts):
        return os.path.join(self.kiro, *parts)

    def write_global_rules(self, text):
        d = os.path.join(self.home, ".devkit", "rules")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "global.md"), "w") as f:
            f.write(text)

    # ---- copy install ----------------------------------------------------------

    def test_install_puts_parts_into_kiro_global_folders(self):
        self.ok()
        for name in SKILLS:
            self.assertTrue(os.path.isfile(self.k("skills", name, "SKILL.md")), name)
            self.assertFalse(os.path.islink(self.k("skills", name)))
        for name in AGENTS:
            self.assertTrue(os.path.isfile(self.k("agents", name)), name)
        self.assertTrue(os.path.isfile(self.k("hooks", "devkit.json")))
        self.assertTrue(os.path.isfile(self.k("devkit", "hooks", "session_guide.py")))
        self.assertTrue(os.path.isfile(self.k("devkit", "hooks", "rules.py")))
        self.assertTrue(os.path.isfile(self.k("devkit", "references", "routing.md")))
        self.assertFalse(os.path.exists(self.k("devkit", "hooks", "__pycache__")))
        with open(self.k("hooks", "devkit.json")) as f:
            self.assertEqual(json.load(f)["version"], "v1")
        scripts = self.k("skills", "devkit-exec", "scripts", "stage-and-commit.sh")
        self.assertTrue(os.access(scripts, os.X_OK))

    def test_manifest_lists_owned_paths(self):
        self.ok()
        with open(self.k("devkit", "install-manifest.json")) as f:
            m = json.load(f)
        self.assertEqual(m["harness"], "kiro")
        self.assertEqual(m["mode"], "copy")
        paths = set(m["paths"])
        self.assertIn("hooks/devkit.json", paths)
        self.assertIn("devkit/hooks", paths)
        self.assertIn("devkit/references", paths)
        for name in SKILLS:
            self.assertIn("skills/" + name, paths)
        for name in AGENTS:
            self.assertIn("agents/" + name, paths)

    def test_kiro_home_defaults_to_home_dot_kiro(self):
        env = dict(self.env)
        env.pop("KIRO_HOME")
        self.ok(env=env)
        self.assertTrue(os.path.isfile(os.path.join(self.home, ".kiro", "hooks", "devkit.json")))
        self.assertFalse(os.path.exists(self.kiro))

    def test_no_global_rules_no_rule_files(self):
        self.ok()
        self.assertFalse(os.path.exists(self.k("settings", "permissions.yaml")))
        self.assertFalse(os.path.exists(self.k("steering")))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".devkit")))

    def test_install_applies_global_rules(self):
        self.write_global_rules(
            "# devkit global rules\n\n## Permissions\n\n"
            "- deny: `Bash(rm -rf *)` (2026-12-08: test.)\n\n"
            "## Guards\n\n## Lines\n\n- Use short sentences.\n")
        r = self.ok()
        with open(self.k("settings", "permissions.yaml")) as f:
            self.assertIn("rm -rf *", f.read())
        with open(self.k("steering", "devkit-rules.md")) as f:
            self.assertIn("Use short sentences.", f.read())
        self.assertIn("permissions.yaml", r.stdout)

    # ---- dev install -------------------------------------------------------------

    def test_dev_makes_symlinks_into_checkout(self):
        self.ok("--dev")
        cases = [("skills", SKILLS[0])]
        for folder, name in cases:
            p = self.k(folder, name)
            self.assertTrue(os.path.islink(p), p)
            self.assertEqual(os.path.realpath(p),
                             os.path.realpath(os.path.join(KIRO_SRC, folder, name)))
        self.assertEqual(os.path.realpath(self.k("devkit", "hooks")),
                         os.path.realpath(os.path.join(KIRO_SRC, "hooks")))
        # Kiro does not load a symlinked hook file: always a copy
        self.assertFalse(os.path.islink(self.k("hooks", "devkit.json")))
        with open(self.k("hooks", "devkit.json")) as f, \
                open(os.path.join(KIRO_SRC, "hooks", "devkit.json")) as g:
            self.assertEqual(f.read(), g.read())
        with open(self.k("devkit", "install-manifest.json")) as f:
            self.assertEqual(json.load(f)["mode"], "dev")

    def test_dev_links_agents_for_the_default_kiro_home(self):
        env = dict(self.env)
        env.pop("KIRO_HOME")
        self.ok("--dev", env=env)
        p = os.path.join(self.home, ".kiro", "agents", AGENTS[0])
        self.assertTrue(os.path.islink(p), p)
        self.assertEqual(os.path.realpath(p),
                         os.path.realpath(os.path.join(KIRO_SRC, "agents", AGENTS[0])))

    def test_agent_resources_follow_kiro_home(self):
        for args in ((), ("--dev",)):
            with self.subTest(args=args):
                self.ok(*args)
                for name in AGENTS:
                    p = self.k("agents", name)
                    self.assertFalse(os.path.islink(p), p)
                    with open(p) as f:
                        res = json.load(f)["resources"]
                    with open(os.path.join(KIRO_SRC, "agents", name)) as f:
                        src = json.load(f)
                    self.assertIn("skill://" + os.path.abspath(self.kiro)
                                  + "/skills/devkit-*/SKILL.md", res)
                    self.assertFalse(any("~/.kiro" in x for x in res), res)
                    self.assertEqual(len(res), len(src["resources"]))

    def test_switch_between_copy_and_dev(self):
        self.ok("--dev")
        self.ok()
        self.assertFalse(os.path.islink(self.k("skills", SKILLS[0])))
        self.assertTrue(os.path.isfile(self.k("skills", SKILLS[0], "SKILL.md")))
        self.ok("--dev")
        self.assertTrue(os.path.islink(self.k("skills", SKILLS[0])))
        # the checkout was not changed through the old copy
        self.assertTrue(os.path.isfile(os.path.join(KIRO_SRC, "skills", SKILLS[0], "SKILL.md")))

    # ---- idempotency -------------------------------------------------------------

    def test_second_run_is_idempotent(self):
        self.ok()
        before = tree(self.kiro)
        self.ok()
        self.assertEqual(tree(self.kiro), before)

    def test_second_dev_run_is_idempotent(self):
        self.ok("--dev")
        before = tree(self.kiro)
        self.ok("--dev")
        self.assertEqual(tree(self.kiro), before)

    def test_stale_owned_path_is_removed(self):
        self.ok()
        man = self.k("devkit", "install-manifest.json")
        with open(man) as f:
            m = json.load(f)
        os.makedirs(self.k("skills", "devkit-old"))
        m["paths"].append("skills/devkit-old")
        with open(man, "w") as f:
            json.dump(m, f)
        self.ok()
        self.assertFalse(os.path.exists(self.k("skills", "devkit-old")))

    # ---- uninstall ---------------------------------------------------------------

    def test_uninstall_removes_only_owned_paths(self):
        os.makedirs(self.k("skills", "my-skill"))
        os.makedirs(self.k("agents"))
        with open(self.k("agents", "mine.json"), "w") as f:
            f.write("{}")
        os.makedirs(self.k("hooks"))
        with open(self.k("hooks", "other.json"), "w") as f:
            f.write("{}")
        self.ok()
        self.ok("--uninstall")
        for name in SKILLS:
            self.assertFalse(os.path.lexists(self.k("skills", name)), name)
        for name in AGENTS:
            self.assertFalse(os.path.lexists(self.k("agents", name)), name)
        self.assertFalse(os.path.lexists(self.k("hooks", "devkit.json")))
        self.assertFalse(os.path.exists(self.k("devkit")))
        self.assertTrue(os.path.isdir(self.k("skills", "my-skill")))
        self.assertTrue(os.path.isfile(self.k("agents", "mine.json")))
        self.assertTrue(os.path.isfile(self.k("hooks", "other.json")))

    def test_uninstall_dev_keeps_checkout(self):
        self.ok("--dev")
        self.ok("--uninstall")
        self.assertFalse(os.path.lexists(self.k("devkit", "hooks")))
        self.assertTrue(os.path.isfile(os.path.join(KIRO_SRC, "hooks", "devkit.json")))
        self.assertTrue(os.path.isfile(os.path.join(KIRO_SRC, "skills", SKILLS[0], "SKILL.md")))

    def test_uninstall_keeps_rule_files_and_guards(self):
        self.ok()
        os.makedirs(self.k("devkit", "guards"))
        with open(self.k("devkit", "guards", "g.sh"), "w") as f:
            f.write("#!/bin/sh\n")
        self.ok("--uninstall")
        self.assertTrue(os.path.isfile(self.k("devkit", "guards", "g.sh")))
        self.assertFalse(os.path.exists(self.k("devkit", "install-manifest.json")))

    def test_uninstall_without_install_is_a_no_op(self):
        os.makedirs(self.k("skills", "devkit-plan"))
        r = self.ok("--uninstall")
        self.assertIn("nothing", r.stdout)
        self.assertTrue(os.path.isdir(self.k("skills", "devkit-plan")))

    def test_uninstall_refuses_entries_that_are_not_devkit_shapes(self):
        self.ok()
        os.makedirs(self.k("settings"), exist_ok=True)
        with open(self.k("settings", "permissions.yaml"), "w") as f:
            f.write("rules: []\n")
        man = self.k("devkit", "install-manifest.json")
        with open(man) as f:
            good = json.load(f)
        for bad in ("settings", "devkit", "hooks", "skills", "skills/other",
                    "agents/devkit-x.md", "skills/devkit-plan/../../settings", "./settings"):
            with self.subTest(entry=bad):
                m = dict(good, paths=good["paths"] + [bad])
                with open(man, "w") as f:
                    json.dump(m, f)
                r = self.run_install("--uninstall")
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("not a devkit-owned path", r.stderr)
                self.assertTrue(os.path.isfile(self.k("settings", "permissions.yaml")))
                self.assertTrue(os.path.isfile(self.k("hooks", "devkit.json")))

    def test_uninstall_ignores_paths_outside_kiro_home(self):
        self.ok()
        outside = os.path.join(self.tmp, "outside")
        os.makedirs(outside)
        man = self.k("devkit", "install-manifest.json")
        with open(man) as f:
            m = json.load(f)
        m["paths"] += ["../outside", "/" + outside.lstrip("/")]
        with open(man, "w") as f:
            json.dump(m, f)
        r = self.run_install("--uninstall")
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(os.path.isdir(outside))
        self.assertTrue(os.path.isfile(self.k("hooks", "devkit.json")))

    def test_uninstall_refuses_a_symlinked_parent_folder(self):
        self.ok()
        # A foreign devkit-plan folder elsewhere; KIRO_HOME/skills becomes a link to its parent.
        other = os.path.join(self.tmp, "other-skills")
        os.makedirs(os.path.join(other, "devkit-plan"))
        with open(os.path.join(other, "devkit-plan", "keep.txt"), "w") as f:
            f.write("foreign")
        shutil.rmtree(self.k("skills"))
        os.symlink(other, self.k("skills"))
        before = tree(self.kiro)
        r = self.run_install("--uninstall")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("symlink", r.stderr)
        self.assertTrue(os.path.isfile(os.path.join(other, "devkit-plan", "keep.txt")))
        self.assertEqual(tree(self.kiro), before)                 # nothing removed
        r = self.run_install()                                    # install refuses too
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(os.path.isfile(os.path.join(other, "devkit-plan", "keep.txt")))

    def test_uninstall_refuses_a_foreign_symlink_entry(self):
        self.ok()
        target = os.path.join(self.tmp, "mine")
        os.makedirs(target)
        shutil.rmtree(self.k("skills", "devkit-plan"))
        os.symlink(target, self.k("skills", "devkit-plan"))
        r = self.run_install("--uninstall")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("did not make", r.stderr)
        self.assertTrue(os.path.islink(self.k("skills", "devkit-plan")))

    def test_uninstall_dev_links_are_allowed(self):
        self.ok("--dev")
        self.ok("--uninstall")
        self.assertFalse(os.path.lexists(self.k("skills", "devkit-plan")))

    def test_symlinked_devkit_folder_is_refused(self):
        other = os.path.join(self.tmp, "elsewhere")
        os.makedirs(other)
        os.makedirs(self.kiro)
        os.symlink(other, self.k("devkit"))
        r = self.run_install()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(os.listdir(other), [])

    def test_manifest_temp_file_is_unique_and_never_followed(self):
        self.ok()
        victim = os.path.join(self.tmp, "victim.txt")
        with open(victim, "w") as f:
            f.write("user data")
        os.symlink(victim, self.k("devkit", "install-manifest.json.tmp"))
        self.ok()
        with open(victim) as f:
            self.assertEqual(f.read(), "user data")
        self.assertTrue(os.path.islink(self.k("devkit", "install-manifest.json.tmp")))
        leftovers = [n for n in os.listdir(self.k("devkit")) if n.startswith(".install-manifest.")]
        self.assertEqual(leftovers, [])
        with open(self.k("devkit", "install-manifest.json")) as f:
            self.assertIn("paths", json.load(f))

    # ---- foreign paths -----------------------------------------------------------

    def test_foreign_file_is_not_overwritten(self):
        os.makedirs(self.k("agents"))
        foreign = self.k("agents", AGENTS[-1])
        with open(foreign, "w") as f:
            f.write("mine")
        r = self.run_install()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(foreign, r.stderr)
        with open(foreign) as f:
            self.assertEqual(f.read(), "mine")
        # no partial install: nothing else was written
        self.assertEqual(sorted(os.listdir(self.k("agents"))), [AGENTS[-1]])
        self.assertFalse(os.path.exists(self.k("skills")))
        self.assertFalse(os.path.exists(self.k("devkit")))
        self.assertFalse(os.path.exists(self.k("hooks")))

    def test_foreign_dir_is_not_overwritten_on_dev(self):
        os.makedirs(self.k("skills", "devkit-plan"))
        r = self.run_install("--dev")
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(os.path.isdir(self.k("skills", "devkit-plan")))
        self.assertFalse(os.path.islink(self.k("skills", "devkit-plan")))
        self.assertFalse(os.path.exists(self.k("devkit")))

    def test_foreign_path_after_install_stops_rerun(self):
        self.ok()
        self.ok("--uninstall")
        os.makedirs(self.k("hooks"), exist_ok=True)
        with open(self.k("hooks", "devkit.json"), "w") as f:
            f.write("{}")
        r = self.run_install()
        self.assertNotEqual(r.returncode, 0)
        with open(self.k("hooks", "devkit.json")) as f:
            self.assertEqual(f.read(), "{}")

    def test_foreign_path_that_appears_during_the_install_is_kept(self):
        """Race: a foreign path appears after the ownership check. Exclusive creation fails
        on it, the run stops, the path stays and the manifest does not claim it."""
        sys.path.insert(0, os.path.join(REPO, "tools"))
        self.addCleanup(sys.path.remove, os.path.join(REPO, "tools"))
        import install
        from unittest import mock
        for dev in (False, True):
            with self.subTest(dev=dev):
                shutil.rmtree(self.kiro, ignore_errors=True)
                foreign = self.k("agents", AGENTS[-1])
                real = install.write_manifest
                calls = []

                def racing(*args):
                    real(*args)
                    if not calls:                      # after the check, before placement
                        os.makedirs(os.path.dirname(foreign), exist_ok=True)
                        with open(foreign, "w") as f:
                            f.write("mine")
                    calls.append(args)
                with mock.patch.dict(os.environ, self.env), \
                        mock.patch.object(install, "write_manifest", racing):
                    with self.assertRaises(install.InstallError) as ctx:
                        install.install(dev)
                self.assertIn(foreign, str(ctx.exception))
                with open(foreign) as f:
                    self.assertEqual(f.read(), "mine")
                with open(self.k("devkit", "install-manifest.json")) as f:
                    paths = json.load(f)["paths"]
                self.assertNotIn("agents/" + AGENTS[-1], paths)
                for rel in paths:                      # each recorded path was created
                    self.assertTrue(os.path.lexists(self.k(rel)), rel)

    def _module(self):
        sys.path.insert(0, os.path.join(REPO, "tools"))
        self.addCleanup(sys.path.remove, os.path.join(REPO, "tools"))
        import install
        return install

    def test_file_content_never_goes_through_a_link_at_the_target(self):
        """A file target is made in one exclusive step (temp file + os.link): a symlink at
        the target makes it fail, and the link's target keeps its data."""
        install = self._module()
        os.makedirs(self.kiro)
        victim = os.path.join(self.tmp, "victim.txt")
        with open(victim, "w") as f:
            f.write("foreign data")
        dst = self.k("agent.json")
        os.symlink(victim, dst)
        src = os.path.join(KIRO_SRC, "agents", AGENTS[0])
        for text in (None, "new text"):
            with self.subTest(text=text):
                with self.assertRaises(FileExistsError):
                    install.create(src, dst, False, text)
                with open(victim) as f:
                    self.assertEqual(f.read(), "foreign data")
        self.assertEqual([n for n in os.listdir(self.kiro) if n.endswith(".tmp")], [])

    def test_second_run_waits_for_the_lock(self):
        """Two runs never use the manifest at the same time: a run waits for the lock."""
        install = self._module()
        from unittest import mock
        import time
        with mock.patch.dict(os.environ, self.env):
            with install.locked(self.kiro):
                p = subprocess.Popen([sys.executable, INSTALL, "--harness", "kiro"],
                                     env=self.env, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                time.sleep(1.0)
                self.assertIsNone(p.poll())            # blocked on the lock
                self.assertFalse(os.path.exists(self.k("devkit", "install-manifest.json")))
            out, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 0, out + err)
        with open(self.k("devkit", "install-manifest.json")) as f:
            self.assertIn("hooks/devkit.json", json.load(f)["paths"])

    def test_interrupted_dev_switch_keeps_old_links_owned(self):
        """--dev from checkout A to B, interrupted: A's links stay owned (manifest keeps A
        as previous), so a rerun and an uninstall both work."""
        install = self._module()
        from unittest import mock
        other = os.path.join(self.tmp, "checkout-b", "kiro")
        shutil.copytree(KIRO_SRC, other, symlinks=True)
        self.ok("--dev")
        real, count = install.create, []

        def failing(*args):
            if len(count) == 2:
                raise KeyboardInterrupt
            count.append(args)
            real(*args)
        with mock.patch.dict(os.environ, self.env), \
                mock.patch.object(install, "create", failing):
            with self.assertRaises(KeyboardInterrupt):
                install.install(True, other)
        with open(self.k("devkit", "install-manifest.json")) as f:
            m = json.load(f)
        self.assertEqual(m["source"], other)
        self.assertEqual(m["previous"], [KIRO_SRC])
        self.assertTrue(os.readlink(self.k("skills", SKILLS[-1])).startswith(KIRO_SRC))
        with mock.patch.dict(os.environ, self.env):
            install.install(True, other)                  # rerun finishes the switch
        with open(self.k("devkit", "install-manifest.json")) as f:
            self.assertNotIn("previous", json.load(f))
        self.assertTrue(os.readlink(self.k("skills", SKILLS[-1])).startswith(other))
        self.ok("--uninstall")
        self.assertFalse(os.path.lexists(self.k("skills", SKILLS[-1])))

    def test_interrupted_dev_switch_can_be_uninstalled(self):
        install = self._module()
        from unittest import mock
        other = os.path.join(self.tmp, "checkout-b", "kiro")
        shutil.copytree(KIRO_SRC, other, symlinks=True)
        self.ok("--dev")

        def failing(*args):
            raise KeyboardInterrupt
        with mock.patch.dict(os.environ, self.env), \
                mock.patch.object(install, "create", failing):
            with self.assertRaises(KeyboardInterrupt):
                install.install(True, other)
        self.ok("--uninstall")
        self.assertFalse(os.path.exists(self.k("devkit")))
        self.assertTrue(os.path.isfile(os.path.join(KIRO_SRC, "hooks", "devkit.json")))

    # ---- arguments ---------------------------------------------------------------

    def test_unknown_harness_fails(self):
        r = subprocess.run([sys.executable, INSTALL, "--harness", "opencode"], env=self.env,
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(self.kiro))


if __name__ == "__main__":
    unittest.main()

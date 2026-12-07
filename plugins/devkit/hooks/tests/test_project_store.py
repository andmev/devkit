"""Tests for the devkit project store in devkitlib.py (v0.3): project_key, project_dir,
devkit_active, jev_denied and the CLI. All tests use a temporary DEVKIT_HOME."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from _util import HOOKS, activate, git, make_repo, use_store, write
import devkitlib

LIB = os.path.join(HOOKS, "devkitlib.py")


class NormalizeRemoteTest(unittest.TestCase):
    def test_forms(self):
        cases = {
            "git@github.com:Owner/Repo.git": "github.com/Owner/Repo",
            "git@github.com:Owner/Repo": "github.com/Owner/Repo",
            "git@GitHub.COM:Owner/Repo.git": "github.com/Owner/Repo",
            "github.com:Owner/Repo.git": "github.com/Owner/Repo",
            "ssh://git@github.com/Owner/Repo.git": "github.com/Owner/Repo",
            "ssh://git@GitHub.com:2222/Owner/Repo": "github.com/Owner/Repo",
            "https://github.com/Owner/Repo.git": "github.com/Owner/Repo",
            "https://github.com/Owner/Repo": "github.com/Owner/Repo",
            "https://github.com/Owner/Repo/": "github.com/Owner/Repo",
            "HTTPS://GitLab.Example.com/Group/Sub/Repo.git": "gitlab.example.com/Group/Sub/Repo",
            "https://user:s3cret@github.com/Owner/Repo.git": "github.com/Owner/Repo",
        }
        for url, key in cases.items():
            with self.subTest(url=url):
                self.assertEqual(devkitlib.normalize_remote(url), key)

    def test_no_host_or_bad_path_gives_no_key(self):
        for url in ("", "/srv/git/repo.git", "file:///srv/git/repo.git", "../other",
                    "https://github.com/Repo", "https://github.com/../etc/passwd",
                    "git@host:owner/../x", "ssh://git@../owner/repo.git",
                    "ssh://git@./owner/repo.git", "git@..:owner/repo.git",
                    "https://github.com/Owner/Re%00po"):
            with self.subTest(url=url):
                self.assertEqual(devkitlib.normalize_remote(url), "")


class KeyFolderTest(unittest.TestCase):
    def setUp(self):
        self.home = use_store(self)

    def test_valid_key(self):
        self.assertTrue(devkitlib.valid_key("github.com/Owner/Repo"))
        for key in ("", "../owner/repo", "host//repo", "host/./repo", "host/a\\b",
                    "host/a\x00b", "/host/repo", "host/repo/", "host/a b"):
            with self.subTest(key=key):
                self.assertFalse(devkitlib.valid_key(key))
                self.assertEqual(devkitlib.key_folder(key), "")

    def test_folder_is_inside_projects_root(self):
        root = os.path.realpath(devkitlib.projects_root())
        self.assertEqual(devkitlib.key_folder("github.com/Owner/Repo"),
                         os.path.join(root, "github.com", "Owner", "Repo"))
        outside = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, outside, ignore_errors=True)
        os.makedirs(os.path.join(root, "evil.com"))
        os.symlink(outside, os.path.join(root, "evil.com", "owner"))
        self.assertEqual(devkitlib.key_folder("evil.com/owner/repo"), "")

    def test_cli_create_refuses_bad_remote(self):
        d = make_repo(remote="ssh://git@../owner/repo.git")
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        p = subprocess.run([sys.executable, LIB, "project-dir", "--create"], cwd=d,
                           capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL)
        self.assertEqual(p.returncode, 0)          # no remote key: the local key is used
        self.assertTrue(p.stdout.startswith(os.path.join(self.home, "projects", "local") + os.sep))
        self.assertFalse(os.path.exists(os.path.join(self.home, "owner")))


class ProjectKeyTest(unittest.TestCase):
    def setUp(self):
        self.home = use_store(self)

    def repo(self, **kw):
        d = make_repo(**kw)
        self.addCleanup(shutil.rmtree, d, ignore_errors=True)
        return d

    def test_devkit_home_from_env(self):
        self.assertEqual(devkitlib.devkit_home(), self.home)
        self.assertEqual(devkitlib.projects_root(), os.path.join(self.home, "projects"))

    def test_remote_key(self):
        d = self.repo(remote="git@GitHub.com:Owner/Repo.git")
        self.assertEqual(devkitlib.project_key(d), "github.com/Owner/Repo")
        self.assertEqual(devkitlib.project_key(os.path.join(d, ".git")), "")

    def test_local_key_from_root_commit(self):
        d = self.repo()
        root = git(d, "rev-list", "--max-parents=0", "HEAD")
        git(d, "commit", "-q", "--allow-empty", "-m", "second")
        name = os.path.basename(d)
        self.assertEqual(devkitlib.project_key(d), "local/%s-%s" % (name, root[:12]))
        sub = os.path.join(d, "src")
        os.makedirs(sub)
        self.assertEqual(devkitlib.project_key(sub), devkitlib.project_key(d))

    def test_oldest_root_commit_wins(self):
        d = self.repo()
        old = git(d, "rev-parse", "HEAD")
        env = dict(os.environ, GIT_COMMITTER_DATE="2030-01-01T00:00:00", GIT_AUTHOR_DATE="2030-01-01T00:00:00")
        subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@t", "checkout",
                        "-q", "--orphan", "other"], check=True, env=env)
        subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@t", "commit",
                        "-q", "--allow-empty", "-m", "new root"], check=True, env=env)
        git(d, "merge", "-q", "--allow-unrelated-histories", "--no-edit", "feature")
        self.assertEqual(devkitlib.root_commit(d), old)

    def test_no_commit_no_remote_or_no_repo_gives_no_key(self):
        self.assertEqual(devkitlib.project_key(self.repo(commit=False)), "")
        plain = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, plain, ignore_errors=True)
        self.assertEqual(devkitlib.project_key(plain), "")
        self.assertEqual(devkitlib.project_dir(plain), "")
        self.assertFalse(devkitlib.devkit_active(plain))

    def test_linked_worktree_uses_same_folder(self):
        for remote in ("", "https://github.com/Owner/Repo.git"):
            with self.subTest(remote=remote):
                d = self.repo(remote=remote)
                wt = os.path.join(d, ".claude", "worktrees", "x")
                git(d, "worktree", "add", "-q", wt, "-b", "x")
                self.assertEqual(devkitlib.project_key(wt), devkitlib.project_key(d))
                folder = activate(d)
                self.assertEqual(devkitlib.project_dir(wt), folder)
                self.assertTrue(devkitlib.devkit_active(wt))


class ActiveTest(unittest.TestCase):
    def setUp(self):
        use_store(self)
        self.repo = make_repo(remote="https://github.com/Owner/Repo")
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        self.folder = os.path.join(devkitlib.projects_root(), "github.com", "Owner", "Repo")

    def test_no_folder_is_inactive(self):
        self.assertEqual(devkitlib.project_dir(self.repo), "")
        self.assertFalse(devkitlib.devkit_active(self.repo))

    def test_folder_without_project_md_is_inactive(self):
        os.makedirs(self.folder)
        self.assertEqual(devkitlib.project_dir(self.repo), self.folder)
        self.assertFalse(devkitlib.devkit_active(self.repo))

    def test_project_md_is_active(self):
        self.assertEqual(activate(self.repo), self.folder)
        self.assertTrue(devkitlib.devkit_active(self.repo))

    def test_repository_files_are_ignored(self):
        write(os.path.join(self.repo, "AGENTS.md"), "# p\n\n## devkit\n")
        write(os.path.join(self.repo, "CLAUDE.local.md"), "## devkit\n")
        self.assertFalse(devkitlib.devkit_active(self.repo))


class AliasTest(unittest.TestCase):
    """A renamed or moved repository finds its old folder only through "aliases:"."""

    def setUp(self):
        use_store(self)
        self.repo = make_repo(remote="git@github.com:old-owner/Repo.git")
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        self.old = activate(self.repo)
        self.root = devkitlib.root_commit(self.repo)
        git(self.repo, "remote", "set-url", "origin", "git@github.com:new-owner/Repo.git")

    def project_md(self, extra=""):
        write(os.path.join(self.old, "project.md"),
              "- remote: github.com/old-owner/Repo\n- root commit: %s\n%s" % (self.root[:12], extra))

    def test_no_alias_no_guess(self):
        self.assertEqual(devkitlib.alias_candidates(self.repo), [self.old])
        self.assertEqual(devkitlib.project_dir(self.repo), "")
        self.assertFalse(devkitlib.devkit_active(self.repo))

    def test_alias_finds_old_folder(self):
        self.project_md("- aliases: github.com/other/x, github.com/new-owner/Repo\n")
        self.assertEqual(devkitlib.project_dir(self.repo), self.old)
        self.assertTrue(devkitlib.devkit_active(self.repo))

    def test_alias_needs_same_root_commit(self):
        write(os.path.join(self.old, "project.md"),
              "- root commit: %s\n- aliases: github.com/new-owner/Repo\n" % ("0" * 40))
        self.assertEqual(devkitlib.project_dir(self.repo), "")

    def test_renamed_repo_joins_only_with_alias(self):
        # A renamed repo (other name) is a candidate to ask about, and it joins only
        # after the user confirmed it (the alias).
        git(self.repo, "remote", "set-url", "origin", "git@github.com:new-owner/Other.git")
        self.assertEqual(devkitlib.alias_candidates(self.repo), [self.old])
        self.assertEqual(devkitlib.project_dir(self.repo), "")
        self.project_md("- aliases: github.com/new-owner/Other\n")
        self.assertEqual(devkitlib.project_dir(self.repo), self.old)

    def test_existing_key_folder_wins(self):
        self.project_md("- aliases: github.com/new-owner/Repo\n")
        new = activate(self.repo)
        self.assertNotEqual(new, self.old)
        self.assertEqual(devkitlib.project_dir(self.repo), new)

    def test_fork_is_separate(self):
        # A fork: same root commit, other owner, and its own folder.
        fork = make_repo(remote="git@github.com:old-owner/Repo.git")
        self.addCleanup(shutil.rmtree, fork, ignore_errors=True)
        shutil.rmtree(fork)
        subprocess.run(["git", "clone", "-q", self.repo, fork], check=True)
        git(fork, "remote", "set-url", "origin", "https://github.com/forker/Repo.git")
        self.assertEqual(devkitlib.root_commit(fork), self.root)
        self.assertEqual(devkitlib.project_dir(fork), "")
        folder = activate(fork)
        self.assertEqual(devkitlib.project_dir(fork), folder)
        self.assertNotEqual(folder, self.old)


class JevDeniedTest(unittest.TestCase):
    def setUp(self):
        use_store(self)
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        self.folder = activate(self.repo)

    def denied(self, text):
        write(os.path.join(self.folder, "permissions.md"), text)
        return devkitlib.jev_denied(self.repo)

    def test_answers(self):
        item = "- task text to Jev (TypeSafe) for model routing and unhappy detection: %s\n"
        self.assertFalse(self.denied(item % "allow"))
        self.assertTrue(self.denied(item % "ask"))       # a hook cannot ask
        self.assertTrue(self.denied(item % "deny"))
        self.assertTrue(self.denied("- Jev: DENY\n"))

    def test_other_lines_do_not_count(self):
        self.assertFalse(self.denied("- force push: deny\n- diffs to Codex (OpenAI) for review: ask\n"
                                     "- task text to Jev (TypeSafe): allow\n"))

    def test_no_file_or_no_project_is_on(self):
        self.assertFalse(devkitlib.jev_denied(self.repo))
        other = make_repo()
        self.addCleanup(shutil.rmtree, other, ignore_errors=True)
        self.assertFalse(devkitlib.jev_denied(other))

    def test_repository_permissions_section_counts(self):
        for name in ("AGENTS.md", "CLAUDE.md", "CLAUDE.local.md"):
            with self.subTest(name=name):
                path = os.path.join(self.repo, name)
                write(path, "# Rules\n## Permissions\n- task text to Jev: deny\n")
                self.assertTrue(devkitlib.jev_denied(self.repo))
                write(path, "## Permissions\n- Jev: ask\n")
                self.assertTrue(devkitlib.jev_denied(self.repo))
                os.remove(path)
        self.assertFalse(devkitlib.jev_denied(self.repo))

    def test_strictest_answer_wins(self):
        write(os.path.join(self.repo, "AGENTS.md"), "## Permissions\n- Jev: deny\n")
        self.assertTrue(self.denied("- Jev: allow\n"))
        write(os.path.join(self.repo, "AGENTS.md"), "## Permissions\n- Jev: allow\n")
        self.assertTrue(self.denied("- Jev: deny\n"))
        self.assertFalse(self.denied("- Jev: allow\n"))

    def test_jev_line_outside_permissions_section_does_not_count(self):
        write(os.path.join(self.repo, "AGENTS.md"),
              "## Notes\n- Jev: deny\n## Permissions\n- push: deny\n## Other\n- Jev: ask\n")
        self.assertFalse(devkitlib.jev_denied(self.repo))

    def test_main_worktree_rules_count_in_linked_worktree(self):
        wt = os.path.join(self.repo, ".claude", "worktrees", "y")
        git(self.repo, "worktree", "add", "-q", wt, "-b", "y")
        write(os.path.join(self.repo, "CLAUDE.local.md"), "## Permissions\n- Jev: deny\n")
        self.assertTrue(devkitlib.jev_denied(wt))

    def test_linked_worktree_reads_same_file(self):
        wt = os.path.join(self.repo, ".claude", "worktrees", "x")
        git(self.repo, "worktree", "add", "-q", wt, "-b", "x")
        self.denied("- task text to Jev (TypeSafe): deny\n")
        self.assertTrue(devkitlib.jev_denied(wt))


class CliTest(unittest.TestCase):
    def setUp(self):
        self.home = use_store(self)
        self.repo = make_repo(remote="git@github.com:Owner/Repo.git")
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        self.folder = os.path.join(self.home, "projects", "github.com", "Owner", "Repo")

    def run_cli(self, *args, cwd=None):
        return subprocess.run([sys.executable, LIB, *args], capture_output=True, text=True,
                              timeout=10, cwd=cwd or self.repo, stdin=subprocess.DEVNULL)

    def test_project_key(self):
        p = self.run_cli("project-key")
        self.assertEqual((p.returncode, p.stdout), (0, "github.com/Owner/Repo\n"))

    def test_root_commit(self):
        p = self.run_cli("root-commit")
        self.assertEqual((p.returncode, p.stdout.strip()),
                         (0, devkitlib.root_commit(self.repo)))
        self.assertRegex(p.stdout.strip(), r"^[0-9a-f]{40}$")

    def test_project_dir_inactive_then_create_then_active(self):
        p = self.run_cli("project-dir")
        self.assertEqual((p.returncode, p.stdout), (3, self.folder + "\n"))
        self.assertFalse(os.path.exists(self.folder))
        p = self.run_cli("project-dir", "--create")
        self.assertEqual((p.returncode, p.stdout), (0, self.folder + "\n"))
        for sub in ("plans", "plans/completed", "backlog", "runs"):
            self.assertTrue(os.path.isdir(os.path.join(self.folder, sub)), sub)
        self.assertEqual(self.run_cli("project-dir").returncode, 3)   # no project.md yet
        write(os.path.join(self.folder, "project.md"), "- remote: github.com/Owner/Repo\n")
        p = self.run_cli("project-dir", cwd=os.path.join(self.folder))  # not a repo
        self.assertEqual(p.returncode, 2)
        p = self.run_cli("project-dir")
        self.assertEqual((p.returncode, p.stdout), (0, self.folder + "\n"))

    def test_not_a_repo_and_bad_usage(self):
        plain = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, plain, ignore_errors=True)
        for args in (("project-dir",), ("project-key",)):
            p = self.run_cli(*args, cwd=plain)
            self.assertEqual((p.returncode, p.stdout), (2, ""), args)
        p = self.run_cli("root-commit", cwd=plain)
        self.assertEqual((p.returncode, p.stdout), (2, ""))
        for args in ((), ("nope",), ("project-dir", "--force"), ("project-key", "--create"),
                     ("root-commit", "--create")):
            self.assertEqual(self.run_cli(*args).returncode, 2, args)


if __name__ == "__main__":
    unittest.main()


class PermissionFormatsTest(unittest.TestCase):
    def setUp(self):
        self.repo = make_repo()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)

    def test_old_question_format_and_indented_heading(self):
        for text in ("# p\n\n## Permissions\n\n- May task text go to Jev (TypeSafe)? deny\n",
                     "# p\n\n   ## Permissions\n- Jev: ask\n"):
            with self.subTest(text=text):
                write(os.path.join(self.repo, "AGENTS.md"), text)
                self.assertTrue(devkitlib.jev_denied(self.repo))

    def test_codex_permission_cli(self):
        write(os.path.join(self.repo, "CLAUDE.local.md"), "## Permissions\n- diffs to Codex (OpenAI) for review: deny\n")
        p = subprocess.run([sys.executable, os.path.join(HOOKS, "devkitlib.py"), "codex-permission"],
                           cwd=self.repo, capture_output=True, text=True, timeout=10)
        self.assertEqual((p.returncode, p.stdout.strip()), (0, "deny"))

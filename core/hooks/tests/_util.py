"""Test helpers: import the hook modules, make temporary repositories and a temporary
devkit store.

Ported from andmev/dev-kit v1 plugins/kit/hooks/tests/_util.py; changes: temp folder prefix,
the devkit store (DEVKIT_HOME) and activate().

On import, DEVKIT_HOME goes to a new temporary folder, so that no test (and no hook script
that a test starts) reads or writes the real ~/.devkit.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from unittest import mock

# The tests run the hooks from the generated Claude output (plugins/devkit/hooks), not from
# core/hooks: the hooks read their assets (hooks.json, ../references/routing.md) relative to
# their own folder. Run `python3.12 tools/build.py --harness claude` after a change in core/.
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
HOOKS = os.path.join(REPO, "plugins", "devkit", "hooks")
sys.path.insert(0, HOOKS)

os.environ["DEVKIT_HOME"] = os.path.realpath(tempfile.mkdtemp(prefix="devkit-home-"))

GIT_ID = ["-c", "user.name=t", "-c", "user.email=t@t"]


def git(repo: str, *args: str) -> str:
    return subprocess.run(["git", "-C", repo, *GIT_ID, *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def make_repo(branch: str = "feature", commit: bool = True, remote: str = "") -> str:
    """Make a git repository in a new temporary folder. By default it has one empty
    commit (so it has a local store key). `remote` sets the origin URL."""
    d = os.path.realpath(tempfile.mkdtemp(prefix="devkit-hooks-"))
    subprocess.run(["git", "init", "-q", "-b", branch, d], check=True)
    if commit:
        git(d, "commit", "-q", "--allow-empty", "-m", "init")
    if remote:
        git(d, "remote", "add", "origin", remote)
    return d


def use_store(test) -> str:
    """Give the test case its own empty devkit store. Return its root."""
    home = os.path.realpath(tempfile.mkdtemp(prefix="devkit-home-"))
    test.addCleanup(shutil.rmtree, home, ignore_errors=True)
    patch = mock.patch.dict(os.environ, {"DEVKIT_HOME": home})
    patch.start()
    test.addCleanup(patch.stop)
    return home


def activate(repo: str, permissions: str = None, rules: str = None) -> str:
    """Make the store folder of repo with project.md (devkit active). Return the folder."""
    import devkitlib
    key = devkitlib.project_key(repo)
    assert key, "no project key for %s" % repo
    folder = os.path.join(devkitlib.projects_root(), *key.split("/"))
    write(os.path.join(folder, "project.md"),
          "# project\n\n- remote: %s\n- root commit: %s\n" % (key, devkitlib.root_commit(repo)))
    if permissions is not None:
        write(os.path.join(folder, "permissions.md"), permissions)
    if rules is not None:
        write(os.path.join(folder, "rules.md"), rules)
    return folder


def write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)

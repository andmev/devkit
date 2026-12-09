"""Test helpers: temp git repositories and the import path of the hooks."""
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOKS = os.path.join(ROOT, "plugins", "devkit", "hooks")
if HOOKS not in sys.path:
    sys.path.insert(0, HOOKS)


def git(cwd, *args):
    subprocess.run(["git", "-C", cwd, *args], check=True, capture_output=True,
                   stdin=subprocess.DEVNULL)


def make_repo(parent, name="repo", remote=None, commit=True):
    """Make a git repository parent/name. Return its real path."""
    path = os.path.join(parent, name)
    os.makedirs(path)
    git(path, "init", "-q")
    git(path, "config", "user.email", "t@example.com")
    git(path, "config", "user.name", "t")
    if remote:
        git(path, "remote", "add", "origin", remote)
    if commit:
        git(path, "commit", "-q", "--allow-empty", "-m", "init")
    return os.path.realpath(path)


def tempdir(testcase):
    d = tempfile.mkdtemp()
    testcase.addCleanup(lambda: subprocess.run(["rm", "-rf", d]))
    return os.path.realpath(d)

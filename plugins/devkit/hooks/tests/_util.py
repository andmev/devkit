"""Test helpers: import the hook modules and make temporary repositories.

Ported from andmev/dev-kit v1 plugins/kit/hooks/tests/_util.py; changes: temp folder prefix.
"""
import os
import subprocess
import sys
import tempfile

HOOKS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HOOKS)


def make_repo(branch: str = "feature") -> str:
    d = os.path.realpath(tempfile.mkdtemp(prefix="devkit-hooks-"))
    subprocess.run(["git", "init", "-q", "-b", branch, d], check=True)
    return d


def write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)

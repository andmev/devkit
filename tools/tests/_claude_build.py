"""Test helper: build the Claude output of this repository into a temporary folder."""
import shutil
import sys
import tempfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent
REPO = TOOLS.parent
sys.path.insert(0, str(TOOLS))
import build  # noqa: E402

SOURCE_DIRS = ("src", "core", "harness", "adapters")


def build_claude(test):
    """Copy the sources to a temporary root, build claude there, return the output root."""
    tmp = Path(tempfile.mkdtemp(prefix="devkit-build-"))
    test.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
    for name in SOURCE_DIRS:
        if (REPO / name).is_dir():
            shutil.copytree(REPO / name, tmp / name,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    build.build(tmp, ["claude"])
    return tmp / build.OUTPUTS["claude"]

#!/usr/bin/env python3
"""Install the generated devkit output of one harness into its global folders.

Usage: python3 tools/install.py --harness kiro [--dev] [--uninstall]

Kiro CLI (KIRO = $KIRO_HOME, else ~/.kiro):
- kiro/skills/devkit-*      -> KIRO/skills/devkit-*
- kiro/agents/devkit-*.json -> KIRO/agents/
- kiro/hooks/devkit.json    -> KIRO/hooks/devkit.json
- kiro/hooks, kiro/references -> KIRO/devkit/hooks, KIRO/devkit/references (the devkit root
  that the hook commands and skill text name)

The default copies the files. --dev makes symlinks into this checkout's kiro/ folder, so a
rebuild takes effect at once. The agents name their skills as skill://~/.kiro/skills/...; with a
KIRO_HOME that is not ~/.kiro, the installer writes each agent file (also with --dev) with that
path changed to KIRO_HOME, so the agents see the installed skills. The owned paths are listed in KIRO/devkit/install-manifest.json.
A path that exists and is not in the manifest is foreign: the install stops before any write.
--uninstall removes only the paths in the manifest (rule files and guard scripts that
rules.py wrote stay). After an install, when ~/.devkit/rules/global.md exists
($DEVKIT_HOME/rules/global.md in tests), the installed rules.py writes the global Kiro rules.
Python 3.9+, standard library only.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HARNESSES = ("kiro",)
MANIFEST = "devkit/install-manifest.json"
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")
# The only path shapes that devkit owns below KIRO_HOME (a manifest entry must match one).
OWNED = re.compile(r"^(devkit/hooks|devkit/references|hooks/devkit\.json"
                   r"|skills/devkit-[A-Za-z0-9_.-]+|agents/devkit-[A-Za-z0-9_.-]+\.json)$")
DEFAULT_SKILL_URI = "skill://~/.kiro/"


class InstallError(Exception):
    pass


def kiro_home() -> str:
    path = os.environ.get("KIRO_HOME") or os.path.join(os.path.expanduser("~"), ".kiro")
    return os.path.abspath(os.path.expanduser(path))


def devkit_home() -> str:
    return os.environ.get("DEVKIT_HOME") or os.path.join(os.path.expanduser("~"), ".devkit")


def kiro_targets(src: str) -> list:
    """(relative target path, absolute source path) for every owned Kiro path."""
    if not os.path.isdir(src):
        raise InstallError("no Kiro output at %s; run python3.12 tools/build.py --harness kiro"
                           % src)
    out = [("devkit/hooks", os.path.join(src, "hooks")),
           ("devkit/references", os.path.join(src, "references")),
           ("hooks/devkit.json", os.path.join(src, "hooks", "devkit.json"))]
    for folder in ("skills", "agents"):
        base = os.path.join(src, folder)
        for name in sorted(os.listdir(base)):
            if name.startswith("devkit-"):
                out.append(("%s/%s" % (folder, name), os.path.join(base, name)))
    for _, path in out:
        if not os.path.exists(path):
            raise InstallError("missing source: %s" % path)
    return out


def _safe(root: str, rel: str) -> str:
    """Absolute path of a manifest entry; refuse anything outside root."""
    if not isinstance(rel, str) or not rel or os.path.isabs(rel):
        raise InstallError("manifest entry %r is not a relative path; nothing was changed" % rel)
    norm = os.path.normpath(rel)
    if norm == "." or norm.startswith(".." + os.sep) or norm == "..":
        raise InstallError("manifest entry %r is outside %s; nothing was changed" % (rel, root))
    if norm != rel or not OWNED.match(rel):
        raise InstallError("manifest entry %r is not a devkit-owned path; nothing was changed"
                           % rel)
    return os.path.join(root, norm)


def read_manifest(root: str):
    path = os.path.join(root, MANIFEST)
    if not os.path.lexists(path):
        return None
    try:
        with open(path) as f:
            data = json.load(f)
        paths = data["paths"]
        if not isinstance(paths, list):
            raise TypeError
    except (OSError, ValueError, KeyError, TypeError):
        raise InstallError("%s is not a devkit manifest; nothing was changed" % path)
    for rel in paths:
        _safe(root, rel)
    return data


def write_manifest(root: str, mode: str, source: str, paths: list) -> None:
    path = os.path.join(root, MANIFEST)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"harness": "kiro", "mode": mode, "source": source, "paths": paths}, f,
                  indent=2)
        f.write("\n")
    os.replace(tmp, path)


def remove(path: str) -> None:
    if os.path.islink(path) or os.path.isfile(path):
        os.unlink(path)
    elif os.path.isdir(path):
        shutil.rmtree(path)


def place(src: str, dst: str, dev: bool) -> None:
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if dev:
        os.symlink(src, dst)
    elif os.path.isdir(src):
        shutil.copytree(src, dst, ignore=IGNORE)
    else:
        shutil.copy2(src, dst)


def default_home() -> str:
    return os.path.abspath(os.path.join(os.path.expanduser("~"), ".kiro"))


def agent_for_home(src: str, root: str):
    """Agent JSON text with skill://~/.kiro/ changed to root, or None when no change is needed
    (root is ~/.kiro, or the agent has no such resource)."""
    if root == default_home():
        return None
    with open(src, encoding="utf-8") as f:
        data = json.load(f)
    res = data.get("resources")
    if not isinstance(res, list) or not any(
            isinstance(x, str) and x.startswith(DEFAULT_SKILL_URI) for x in res):
        return None
    data["resources"] = ["skill://" + root + "/" + x[len(DEFAULT_SKILL_URI):]
                         if isinstance(x, str) and x.startswith(DEFAULT_SKILL_URI) else x
                         for x in res]
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def install(dev: bool, src: str = os.path.join(REPO, "kiro")) -> list:
    root = kiro_home()
    targets = kiro_targets(src)
    old = read_manifest(root)
    owned = set(old["paths"]) if old else set()
    if os.path.lexists(os.path.join(root, "devkit")) and \
            not os.path.isdir(os.path.join(root, "devkit")):
        raise InstallError("%s is not a folder; nothing was changed"
                           % os.path.join(root, "devkit"))
    foreign = [os.path.join(root, rel) for rel, _ in targets
               if rel not in owned and os.path.lexists(os.path.join(root, rel))]
    if foreign:
        raise InstallError("these paths exist and are not devkit-owned; nothing was changed. "
                           "Move them away and run again:\n  " + "\n  ".join(foreign))
    new = [rel for rel, _ in targets]
    stale = sorted(owned - set(new))
    # Record every path that this run can touch before the first change, so a failed run
    # can be repeated or uninstalled.
    write_manifest(root, "dev" if dev else "copy", src, new + stale)
    for rel in stale:
        remove(_safe(root, rel))
    for rel, path in targets:
        dst = os.path.join(root, rel)
        remove(dst)
        text = agent_for_home(path, root) if rel.startswith("agents/") else None
        if text is None:
            place(os.path.abspath(path), dst, dev)
        else:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "w", encoding="utf-8") as f:
                f.write(text)
    write_manifest(root, "dev" if dev else "copy", src, new)
    return new


def uninstall() -> list:
    root = kiro_home()
    data = read_manifest(root)
    if data is None:
        return []
    paths = [_safe(root, rel) for rel in data["paths"]]
    for path in paths:
        remove(path)
    os.unlink(os.path.join(root, MANIFEST))
    devkit = os.path.join(root, "devkit")
    if os.path.isdir(devkit) and not os.listdir(devkit):
        os.rmdir(devkit)
    return data["paths"]


def apply_rules() -> int:
    """Run the installed rules.py for the global Kiro rules, only when global rules exist."""
    if not os.path.isfile(os.path.join(devkit_home(), "rules", "global.md")):
        print("kiro rules: no global rules (%s); skipped"
              % os.path.join(devkit_home(), "rules", "global.md"))
        return 0
    root = kiro_home()
    env = dict(os.environ, KIRO_HOME=root, PYTHONDONTWRITEBYTECODE="1")
    script = os.path.join(root, "devkit", "hooks", "rules.py")
    r = subprocess.run([sys.executable, script, "apply", "--harness", "kiro", "--scope",
                        "global"], env=env, stdin=subprocess.DEVNULL)
    return r.returncode


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="install.py",
                                description="Install devkit into a harness's global folders")
    p.add_argument("--harness", required=True)
    p.add_argument("--dev", action="store_true", help="symlink into this checkout")
    p.add_argument("--uninstall", action="store_true", help="remove the devkit-owned paths")
    args = p.parse_args(argv)
    if args.harness not in HARNESSES:
        sys.stderr.write("install.py: harness %r is not supported yet (supported: %s)\n"
                         % (args.harness, ", ".join(HARNESSES)))
        return 2
    try:
        if args.uninstall:
            removed = uninstall()
            if not removed:
                print("kiro: nothing to uninstall (no %s)" % os.path.join(kiro_home(), MANIFEST))
            else:
                print("kiro: removed %d devkit path(s) from %s" % (len(removed), kiro_home()))
            return 0
        paths = install(args.dev)
        print("kiro: installed %d path(s) into %s (%s)"
              % (len(paths), kiro_home(), "symlinks" if args.dev else "copies"))
    except InstallError as e:
        sys.stderr.write("install.py: %s\n" % e)
        return 1
    rc = apply_rules()
    if rc:
        sys.stderr.write("install.py: files are installed, but rules.py apply failed (exit %d)\n"
                         % rc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

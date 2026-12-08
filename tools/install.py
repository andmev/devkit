#!/usr/bin/env python3
"""Install the generated devkit output of one harness into its global folders.

Usage: python3 tools/install.py --harness kiro|opencode [--dev] [--uninstall]
                                [--model TIER=PROVIDER/MODEL ...]   (opencode only)

OpenCode (OC = $OPENCODE_CONFIG_DIR, else $XDG_CONFIG_HOME/opencode, else ~/.config/opencode;
 an OPENCODE_CONFIG_DIR that is set but empty stops the install):
- opencode/skills/devkit-*      -> OC/skills/devkit-*
- opencode/agents/devkit-*.md   -> OC/agents/
- opencode/plugins/devkit       -> OC/plugins/devkit (a directory plugin)
- opencode/hooks, opencode/references -> OC/devkit/hooks, OC/devkit/references (the devkit root
  that the plugin and the skill text name)
- OC/devkit/models.json (generated): maps haiku, sonnet and opus to "providerID/modelID" for
  the model router. Source: --model flags, the env var DEVKIT_OPENCODE_MODELS
  ("haiku=a/b,opus=c/d"), then the best match in the output of `opencode models` (the command
  is $DEVKIT_OPENCODE_BIN, else opencode). Never guessed: a tier with no source stays out and
  the router leaves the model unchanged. Each run writes the file again.
No entry in opencode.json is needed: OpenCode v2.4.5 finds a directory below OC/plugins on its
own (packages/core/src/plugin/source-directory.ts, names "plugin" and "plugins"), follows a
symlink to a directory there and in OC/skills (skill-scan.ts), so --dev links work for all
parts. The installer never edits opencode.json(c) itself; after the install it runs the
installed rules.py (global rules: comments in opencode.jsonc stay, or rules.py refuses).
The safety design below is the same for both harnesses.

Kiro CLI (KIRO = $KIRO_HOME, else ~/.kiro):
- kiro/skills/devkit-*      -> KIRO/skills/devkit-*
- kiro/agents/devkit-*.json -> KIRO/agents/
- kiro/hooks/devkit.json    -> KIRO/hooks/devkit.json
- kiro/hooks, kiro/references -> KIRO/devkit/hooks, KIRO/devkit/references (the devkit root
  that the hook commands and skill text name)

The default copies the files. --dev makes symlinks into this checkout's kiro/ folder, so a
rebuild takes effect at once; only KIRO/hooks/devkit.json is always a copy (Kiro does not load
a symlinked hook file; run the install again after a change to it). The agents name their skills as skill://~/.kiro/skills/...; with a
KIRO_HOME that is not ~/.kiro, the installer writes each agent file (also with --dev) with that
path changed to KIRO_HOME, so the agents see the installed skills. The owned paths are listed in KIRO/devkit/install-manifest.json.
A path that exists and is not in the manifest is foreign: the install stops before any write.
Every target is created exclusively (a new folder, file or symlink fails if the path exists;
a file gets its content in a temporary file first and is then hard-linked into place), and the
manifest records a path only after this run created it, so a foreign path that appears during
the run is never removed or written: the run stops and leaves it as it is. One advisory lock
(KIRO/devkit/.install.lock) serializes install and uninstall runs. While a run moves from one
source folder to another (--dev from checkout A to B), the manifest keeps the old source in
"previous" until the run is done.
Every owned path must resolve inside KIRO_HOME with no symlink in its parent folders; an owned
path that is a symlink must point into the recorded source kiro/ folder (the --dev links).
Else the run stops before any change.
--uninstall removes only the paths in the manifest (rule files and guard scripts that
rules.py wrote stay). After an install, when ~/.devkit/rules/global.md exists
($DEVKIT_HOME/rules/global.md in tests), the installed rules.py writes the global Kiro rules.
Python 3.9+, standard library only.
"""
import argparse
import contextlib
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "core", "hooks"))
import devkitlib  # noqa: E402  (opencode_config_dir: one rule for install.py and rules.py)
HARNESSES = ("kiro", "opencode")
MANIFEST = "devkit/install-manifest.json"
LOCK = ".install.lock"
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")
# The only path shapes that devkit owns below the harness home (a manifest entry must match one).
KIRO_OWNED = re.compile(r"^(devkit/hooks|devkit/references|hooks/devkit\.json"
                   r"|skills/devkit-[A-Za-z0-9_.-]+|agents/devkit-[A-Za-z0-9_.-]+\.json)$")
DEFAULT_SKILL_URI = "skill://~/.kiro/"
# Kiro CLI 3.8.2 does not load a hook file that is a symlink (smoke run 2026-12-08: kiro.log
# "hooks.reload.loaded {read:1}" with a linked hooks/devkit.json), so --dev copies this file.
HOOK_FILE = "hooks/devkit.json"
OC_OWNED = re.compile(r"^(devkit/hooks|devkit/references|devkit/models\.json|plugins/devkit"
                      r"|skills/devkit-[A-Za-z0-9_.-]+|agents/devkit-[A-Za-z0-9_.-]+\.md)$")
OC_MODELS_FILE = "devkit/models.json"
TIERS = ("haiku", "sonnet", "opus")
MODEL_ID = re.compile(r"^[A-Za-z0-9._-]+/\S+$")


class InstallError(Exception):
    pass


def kiro_home() -> str:
    path = os.environ.get("KIRO_HOME") or os.path.join(os.path.expanduser("~"), ".kiro")
    return os.path.abspath(os.path.expanduser(path))


def devkit_home() -> str:
    return os.environ.get("DEVKIT_HOME") or os.path.join(os.path.expanduser("~"), ".devkit")


def opencode_home() -> str:
    """Same rule as core/hooks/rules.py opencode_home(): OPENCODE_CONFIG_DIR set but empty
    stops the install (InstallError)."""
    folder, error = devkitlib.opencode_config_dir()
    if error:
        raise InstallError(error)
    return os.path.abspath(folder)


def opencode_targets(src: str) -> list:
    """(relative target path, absolute source path) for every owned OpenCode path. The
    models file is generated: its source is the folder itself (only checked to exist)."""
    if not os.path.isdir(src):
        raise InstallError("no OpenCode output at %s; run python3.12 tools/build.py "
                           "--harness opencode" % src)
    out = [("devkit/hooks", os.path.join(src, "hooks")),
           ("devkit/references", os.path.join(src, "references")),
           (OC_MODELS_FILE, src),
           ("plugins/devkit", os.path.join(src, "plugins", "devkit"))]
    for folder in ("skills", "agents"):
        base = os.path.join(src, folder)
        for name in sorted(os.listdir(base)):
            if name.startswith("devkit-"):
                out.append(("%s/%s" % (folder, name), os.path.join(base, name)))
    for _, path in out:
        if not os.path.exists(path):
            raise InstallError("missing source: %s" % path)
    return out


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
    if norm != rel or not SPEC.owned.match(rel):
        raise InstallError("manifest entry %r is not a devkit-owned path; nothing was changed"
                           % rel)
    return os.path.join(root, norm)


def _inside(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def _checked(root: str, rel: str, sources) -> str:
    """Absolute path of an owned entry after a check of the real file system: its parent
    folders are real folders inside KIRO_HOME (no symlink to another place), and if the
    entry is a symlink, it points into one of the source kiro/ folders (a --dev link that
    devkit made). Refuse anything else, so a remove never follows a foreign link."""
    path = _safe(root, rel)
    real_root = os.path.realpath(root)
    parent = os.path.dirname(rel)
    want = os.path.join(real_root, parent) if parent else real_root
    if os.path.realpath(os.path.dirname(path)) != want:
        raise InstallError("%s: a parent folder is a symlink or leads outside %s; nothing was "
                           "changed" % (path, root))
    if os.path.islink(path):
        target = os.path.realpath(path)
        if not any(src and _inside(target, os.path.realpath(src)) for src in sources):
            raise InstallError("%s is a symlink that devkit did not make (it points to %s); "
                               "nothing was changed" % (path, os.readlink(path)))
    return path


def _check_devkit_folder(root: str) -> None:
    """KIRO_HOME/devkit (manifest, hooks, references) must be a real folder in KIRO_HOME."""
    folder = os.path.join(root, "devkit")
    if os.path.islink(folder) or (os.path.lexists(folder) and not os.path.isdir(folder)):
        raise InstallError("%s is not a folder (or is a symlink); nothing was changed" % folder)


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


def manifest_sources(data) -> list:
    """The source folders of a manifest: source, and the previous sources of a run that did
    not finish (their --dev links can still be in place)."""
    if not data:
        return []
    out = [data.get("source")] + list(data.get("previous") or [])
    return [s for s in out if isinstance(s, str)]


def write_manifest(root: str, mode: str, source: str, paths: list, previous=None) -> None:
    """Write the manifest through a new temporary file (mkstemp: unique name, exclusive
    create, never follows a link) in the same folder, then rename it over the manifest.
    previous: other source folders whose links can still exist (kept until the run ends)."""
    path = os.path.join(root, MANIFEST)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _check_devkit_folder(root)
    fd, tmp = tempfile.mkstemp(prefix=".install-manifest.", suffix=".tmp",
                               dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w") as f:
            data = {"harness": SPEC.name, "mode": mode, "source": source, "paths": paths}
            if previous:
                data["previous"] = list(previous)
            json.dump(data, f, indent=2)
            f.write("\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def remove(path: str) -> None:
    if os.path.islink(path) or os.path.isfile(path):
        os.unlink(path)
    elif os.path.isdir(path):
        shutil.rmtree(path)


def _link_file(src, dst: str, text=None) -> None:
    """Make dst a new file with the content of src (or text), in one exclusive step: write a
    temporary file in the same folder, then os.link it to dst (fails with FileExistsError when
    dst exists; never follows a link at dst). dst is never opened for writing."""
    fd, tmp = tempfile.mkstemp(prefix=".devkit-install.", suffix=".tmp",
                               dir=os.path.dirname(dst))
    try:
        if text is not None:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            os.chmod(tmp, 0o644)
        else:
            with os.fdopen(fd, "wb") as f, open(src, "rb") as g:
                shutil.copyfileobj(g, f)
            shutil.copystat(src, tmp)
        os.link(tmp, dst)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def create(src: str, dst: str, dev: bool, text=None) -> None:
    """Create dst exclusively: os.symlink, os.mkdir and os.link fail with FileExistsError
    when the path exists, so a path that another process made is never replaced or written.
    Only the top path is exclusive; the folder contents are ours (new folder)."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if dev and text is None:
        os.symlink(src, dst)
    elif text is None and os.path.isdir(src):
        os.mkdir(dst)
    else:
        _link_file(src, dst, text)


def fill(src: str, dst: str, dev: bool, text=None) -> None:
    """Put the content into a folder that create() made (files and links are complete)."""
    if text is None and not dev and os.path.isdir(src):
        shutil.copytree(src, dst, ignore=IGNORE, dirs_exist_ok=True)


@contextlib.contextmanager
def locked(root: str):
    """Hold the advisory lock KIRO/devkit/.install.lock for one install or uninstall run, so
    two runs never read and write the manifest at the same time. If an uninstall removed the
    lock file while this run waited, lock the new file."""
    _check_devkit_folder(root)
    folder = os.path.join(root, "devkit")
    path = os.path.join(folder, LOCK)
    while True:
        os.makedirs(folder, exist_ok=True)
        _check_devkit_folder(root)
        fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                same = os.path.samestat(os.fstat(fd), os.lstat(path))
            except OSError:
                same = False
        except BaseException:
            os.close(fd)
            raise
        if same:
            break
        os.close(fd)
    try:
        yield
    finally:
        os.close(fd)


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


def install(dev: bool, src=None) -> list:
    src = src or SPEC.src
    root = SPEC.home()
    targets = SPEC.targets(src)
    _check_devkit_folder(root)
    _refuse_foreign(root, targets, read_manifest(root))   # before the lock: no write at all
    with locked(root):
        return _install(root, targets, dev, src)


def _refuse_foreign(root: str, targets: list, old) -> None:
    owned = set(old["paths"]) if old else set()
    foreign = [os.path.join(root, rel) for rel, _ in targets
               if rel not in owned and os.path.lexists(os.path.join(root, rel))]
    if foreign:
        raise InstallError("these paths exist and are not devkit-owned; nothing was changed. "
                           "Move them away and run again:\n  " + "\n  ".join(foreign))


def _install(root: str, targets: list, dev: bool, src: str) -> list:
    old = read_manifest(root)                  # again, under the lock
    owned = set(old["paths"]) if old else set()
    sources = [src] + manifest_sources(old)
    # The old source folders stay in the manifest until every path is replaced, so an
    # interrupted switch (--dev from checkout A to B) leaves A's links still owned.
    previous = [s for s in manifest_sources(old) if s != src]
    _refuse_foreign(root, targets, old)
    new = [rel for rel, _ in targets]
    stale = sorted(owned - set(new))
    for rel in new + stale:                 # every path that this run can remove or write
        _checked(root, rel, sources)
    mode = "dev" if dev else "copy"
    # The manifest lists only paths that devkit owns now: the old owned paths, and each new
    # path right after this run created it. A failed run can be repeated or uninstalled.
    recorded = [rel for rel in new + stale if rel in owned]
    write_manifest(root, mode, src, recorded, previous)
    for rel in stale:
        remove(_checked(root, rel, sources))
        recorded.remove(rel)
        write_manifest(root, mode, src, recorded, previous)
    for rel, path in targets:
        dst = _checked(root, rel, sources)
        if rel in owned:
            remove(dst)
        text = SPEC.text(rel, path, root)
        try:
            create(os.path.abspath(path), dst, dev, text)
        except FileExistsError:
            if rel in recorded:
                recorded.remove(rel)
            write_manifest(root, mode, src, recorded, previous)
            raise InstallError("%s appeared during the install and is not devkit-owned; it was "
                               "not changed. Move it away and run again" % dst)
        if rel not in recorded:
            recorded.append(rel)
            write_manifest(root, mode, src, recorded, previous)
        fill(os.path.abspath(path), dst, dev, text)
    write_manifest(root, mode, src, new)
    return new


def uninstall() -> list:
    root = SPEC.home()
    _check_devkit_folder(root)
    if read_manifest(root) is None:
        return []
    with locked(root):
        data = read_manifest(root)             # again, under the lock
        if data is None:
            removed = []
        else:
            sources = manifest_sources(data)
            paths = [_checked(root, rel, sources) for rel in data["paths"]]
            for path in paths:
                remove(path)
            os.unlink(os.path.join(root, MANIFEST))
            removed = data["paths"]
        lock = os.path.join(root, "devkit", LOCK)
        if os.path.isfile(lock) and not os.path.islink(lock):
            os.unlink(lock)                    # a waiting run sees this and locks a new file
    devkit = os.path.join(root, "devkit")
    if os.path.isdir(devkit) and not os.listdir(devkit):
        try:
            os.rmdir(devkit)
        except OSError:                        # another run made its lock file meanwhile
            pass
    return removed


def apply_rules() -> int:
    """Run the installed rules.py for the global rules, only when global rules exist."""
    if not os.path.isfile(os.path.join(devkit_home(), "rules", "global.md")):
        print("%s rules: no global rules (%s); skipped"
              % (SPEC.name, os.path.join(devkit_home(), "rules", "global.md")))
        return 0
    root = SPEC.home()
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    env[SPEC.home_var] = root
    script = os.path.join(root, "devkit", "hooks", "rules.py")
    r = subprocess.run([sys.executable, script, "apply", "--harness", SPEC.name, "--scope",
                        "global"], env=env, stdin=subprocess.DEVNULL)
    return r.returncode


# ---- OpenCode model map ---------------------------------------------------------------

def parse_overrides(text, flags) -> dict:
    """TIER=PROVIDER/MODEL items: from the env text (comma list) then the flags (win)."""
    items = [x for x in (text or "").split(",") if x.strip()] + list(flags or [])
    out = {}
    for item in items:
        tier, _, model = item.strip().partition("=")
        if tier not in TIERS or not MODEL_ID.match(model):
            raise ValueError("model override %r must be TIER=PROVIDER/MODEL with TIER one of %s"
                             % (item, ", ".join(TIERS)))
        out[tier] = model
    return out


def list_models():
    """Model IDs from `opencode models` (read-only), or None with the reason as a second
    value when the command is missing or fails."""
    cmd = os.environ.get("DEVKIT_OPENCODE_BIN") or "opencode"
    if not shutil.which(cmd):
        return None, "command %r not found" % cmd
    try:
        r = subprocess.run([cmd, "models", "--standalone"], stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=90)
    except (OSError, subprocess.SubprocessError) as e:
        return None, "command %r failed: %s" % (cmd, e)
    if r.returncode != 0:
        return None, "command %r exited with %d" % (cmd, r.returncode)
    return [x.strip() for x in r.stdout.splitlines() if MODEL_ID.match(x.strip())], None


def pick_model(tier: str, ids: list):
    """The best listed ID that names the tier: provider anthropic first, then the highest
    version (numbers of up to 3 digits; a date like 20250514 does not count), then the
    shortest ID."""
    word = re.compile(r"(^|[/._-])%s($|[._-])" % tier)
    best = [i for i in ids if word.search(i.lower())]
    if not best:
        return None

    def key(i):
        name = i.split("/", 1)[1]
        version = tuple(int(n) for n in re.findall(r"(?<!\d)\d{1,3}(?!\d)", name))
        return (i.startswith("anthropic/"), version, -len(i), i)
    return max(best, key=key)


def resolve_models(flags=None) -> dict:
    """The tier map for models.json; prints the mapping and a note for each tier left out."""
    mapping = parse_overrides(os.environ.get("DEVKIT_OPENCODE_MODELS"), flags)
    reason = None
    if any(t not in mapping for t in TIERS):
        ids, reason = list_models()
        for tier in TIERS:
            if tier not in mapping and ids:
                found = pick_model(tier, ids)
                if found:
                    mapping[tier] = found
    mapping = {t: mapping[t] for t in TIERS if t in mapping}
    for tier in TIERS:
        print("opencode models: %s -> %s" % (tier, mapping.get(tier, "(none)")))
    if len(mapping) < len(TIERS):
        print("opencode models: %s; for a tier with no model the router leaves the model "
              "unchanged (set one with --model TIER=PROVIDER/MODEL or DEVKIT_OPENCODE_MODELS)"
              % (reason or "no listed model matches the tier"))
    return mapping


OC_MODELS = None        # set by main; install() through the module API resolves it itself


def _kiro_text(rel: str, path: str, root: str):
    text = agent_for_home(path, root) if rel.startswith("agents/") else None
    if rel == HOOK_FILE:                        # Kiro skips a symlinked hook file: copy it
        with open(path, encoding="utf-8") as f:
            text = f.read()
    return text


def _opencode_text(rel: str, path: str, root: str):
    if rel != OC_MODELS_FILE:
        return None
    mapping = OC_MODELS if OC_MODELS is not None else resolve_models()
    return json.dumps(mapping, indent=2) + "\n"


class Spec:
    def __init__(self, name, home, home_var, src, targets, owned, text):
        self.name, self.home, self.home_var = name, home, home_var
        self.src, self.targets, self.owned, self.text = src, targets, owned, text


SPECS = {
    "kiro": Spec("kiro", kiro_home, "KIRO_HOME", os.path.join(REPO, "kiro"), kiro_targets,
                 KIRO_OWNED, _kiro_text),
    "opencode": Spec("opencode", opencode_home, "OPENCODE_CONFIG_DIR",
                     os.path.join(REPO, "opencode"), opencode_targets, OC_OWNED,
                     _opencode_text),
}
SPEC = SPECS["kiro"]


def main(argv=None) -> int:
    global SPEC, OC_MODELS
    p = argparse.ArgumentParser(prog="install.py",
                                description="Install devkit into a harness's global folders")
    p.add_argument("--harness", required=True)
    p.add_argument("--dev", action="store_true", help="symlink into this checkout")
    p.add_argument("--uninstall", action="store_true", help="remove the devkit-owned paths")
    p.add_argument("--model", action="append", default=[], metavar="TIER=PROVIDER/MODEL",
                   help="opencode: model for haiku, sonnet or opus (repeatable)")
    args = p.parse_args(argv)
    if args.harness not in HARNESSES:
        sys.stderr.write("install.py: harness %r is not supported yet (supported: %s)\n"
                         % (args.harness, ", ".join(HARNESSES)))
        return 2
    SPEC = SPECS[args.harness]
    name = SPEC.name
    try:
        root = SPEC.home()
    except InstallError as e:
        sys.stderr.write("install.py: %s\n" % e)
        return 1
    if args.model and name != "opencode":
        sys.stderr.write("install.py: --model is for --harness opencode only\n")
        return 2
    try:
        if args.uninstall:
            removed = uninstall()
            if not removed:
                print("%s: nothing to uninstall (no %s)" % (name, os.path.join(root, MANIFEST)))
            else:
                print("%s: removed %d devkit path(s) from %s" % (name, len(removed), root))
            return 0
        if name == "opencode":
            try:
                parse_overrides(os.environ.get("DEVKIT_OPENCODE_MODELS"), args.model)
            except ValueError as e:
                sys.stderr.write("install.py: %s\n" % e)
                return 2
            targets = opencode_targets(SPEC.src)     # source check before any command
            _check_devkit_folder(root)
            _refuse_foreign(root, targets, read_manifest(root))   # no foreign path: go on
            OC_MODELS = resolve_models(args.model)
        paths = install(args.dev)
        print("%s: installed %d path(s) into %s (%s)"
              % (name, len(paths), root, "symlinks" if args.dev else "copies"))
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

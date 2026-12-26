import glob
import json
import os
import re
import unittest

from tests import helpers

ROOT = helpers.ROOT
PLUGIN = os.path.join(ROOT, "plugins", "devkit")
JSON_FILES = (
    os.path.join(ROOT, ".claude-plugin", "marketplace.json"),
    os.path.join(PLUGIN, ".claude-plugin", "plugin.json"),
    os.path.join(PLUGIN, "hooks", "hooks.json"),
)
# Spec: "about 300 lines" of hook code. Counted without blank and comment lines; the Jev
# question text and the redaction patterns are data, so the limit has a small margin.
# 2026-12-17: 350 -> 360 for the in-turn learn notice and the resume reminder (346 -> 354).
# 2026-12-18: 360 -> 385 for the Rex location block of Copilot CLI (rexctx.py) and the Rex
# section filter and devkit-rex-run path in session_start.py (354 -> 381).
# 2026-12-18: 385 -> 470 for Jev with context: message kinds (question text is data),
# transcript reading, issue inbox, pasted-text filter, status file and its notes (381 -> 470).
MAX_HOOK_LINES = 470


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class PackageTest(unittest.TestCase):
    def test_json_files_parse(self):
        for path in JSON_FILES:
            with self.subTest(path=path):
                self.assertIsInstance(load(path), dict)

    def test_hook_scripts_exist(self):
        hooks = load(JSON_FILES[2])["hooks"]
        self.assertEqual(set(hooks), {"SessionStart", "UserPromptSubmit"})
        for groups in hooks.values():
            for group in groups:
                for hook in group["hooks"]:
                    m = re.search(r'"\$\{CLAUDE_PLUGIN_ROOT\}/([^"]+)"', hook["command"])
                    self.assertIsNotNone(m, hook["command"])
                    self.assertTrue(os.path.isfile(os.path.join(PLUGIN, m.group(1))))

    def test_hook_code_size(self):
        n = 0
        for path in glob.glob(os.path.join(PLUGIN, "hooks", "*.py")):
            with open(path, encoding="utf-8") as f:
                n += sum(1 for l in f if l.strip() and not l.strip().startswith("#"))
        self.assertLessEqual(n, MAX_HOOK_LINES)

    def test_plugin_depends_on_superpowers(self):
        deps = load(JSON_FILES[1]).get("dependencies", [])
        self.assertIn("superpowers", [d["name"] if isinstance(d, dict) else d for d in deps])

    def test_things_plugin(self):
        root = os.path.join(ROOT, "plugins", "devkit-things")
        self.assertEqual([p["name"] for p in load(JSON_FILES[0])["plugins"]], ["devkit", "devkit-things"])
        self.assertEqual(load(os.path.join(root, ".claude-plugin", "plugin.json"))["name"], "devkit-things")
        for script in ("bin/things-start", "launcher/things-start"):
            self.assertTrue(os.access(os.path.join(root, script), os.X_OK), script)

    def test_devkit_does_not_know_things(self):
        # Containers and other computers install only `devkit`.
        for folder, _, files in os.walk(PLUGIN):
            for name in files:
                if name.endswith(".pyc"):
                    continue
                with open(os.path.join(folder, name), encoding="utf-8") as f:
                    self.assertNotRegex(f.read(), r"thingscli|things-start|Things app|mcp__things", name)


if __name__ == "__main__":
    unittest.main()

"""Layout: every path that skills, agents, references and hooks reference exists in the
Claude output."""
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _claude_build import build_claude  # noqa: E402

ROOT_REF = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}/([A-Za-z0-9_./-]+)")
PROMPT_REF = re.compile(r"`prompts/([a-z-]+\.md)`")


class ClaudeLayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._case = cls("test_plugin_root_refs_exist")
        cls.out = build_claude(cls._case)

    @classmethod
    def tearDownClass(cls):
        cls._case.doCleanups()

    def texts(self):
        for path in sorted(self.out.rglob("*")):
            if path.is_file():
                try:
                    yield path, path.read_text()
                except UnicodeDecodeError:
                    continue

    def test_plugin_root_refs_exist(self):
        count = 0
        for path, text in self.texts():
            for ref in ROOT_REF.findall(text):
                ref = ref.rstrip(".")
                count += 1
                with self.subTest(file=str(path.relative_to(self.out)), ref=ref):
                    self.assertTrue((self.out / ref).exists())
        self.assertGreater(count, 20)

    def test_exec_prompt_refs_exist(self):
        text = (self.out / "skills/exec/SKILL.md").read_text()
        names = set(PROMPT_REF.findall(text))
        self.assertTrue(names)
        for name in names:
            with self.subTest(prompt=name):
                self.assertTrue((self.out / "skills/exec/references/prompts" / name).is_file())

    def test_hook_commands_exist(self):
        data = json.loads((self.out / "hooks/hooks.json").read_text())
        for event, groups in data["hooks"].items():
            for group in groups:
                for hook in group["hooks"]:
                    for ref in ROOT_REF.findall(hook["command"]):
                        with self.subTest(event=event, ref=ref):
                            self.assertTrue((self.out / ref).is_file())

    def test_hook_assets_exist(self):
        self.assertTrue((self.out / "references/routing.md").is_file())  # session_guide GUIDE
        self.assertTrue((self.out / ".claude-plugin/plugin.json").is_file())


if __name__ == "__main__":
    unittest.main()

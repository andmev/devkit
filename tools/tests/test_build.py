import os
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOLS))
import build  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"


class BuildCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "repo"
        shutil.copytree(FIXTURES, self.root)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def out(self, harness="claude"):
        return self.root / build.OUTPUTS[harness]

    def read(self, rel, harness="claude"):
        return (self.out(harness) / rel).read_text()


class PlaceholderTests(BuildCase):
    def test_plain_placeholder(self):
        build.build(self.root, ["claude"])
        self.assertIn("Use AskUserQuestion to ask.", self.read("skills/demo/SKILL.md"))

    def test_placeholder_with_arg_and_template(self):
        build.build(self.root, ["claude"])
        text = self.read("skills/demo/SKILL.md")
        self.assertIn("Task tool with subagent_type=reviewer", text)
        self.assertIn("/devkit:plan", text)

    def test_sentence_value(self):
        build.build(self.root, ["kiro"])
        text = self.read("skills/demo/SKILL.md", "kiro")
        self.assertIn("ask in plain text with numbered options, then stop", text)
        self.assertIn("invoke_sub_agent with name: reviewer", text)

    def test_non_placeholder_braces_untouched(self):
        build.build(self.root, ["claude"])
        self.assertEqual(
            self.read("skills/demo/plain.txt"),
            "plain text, no placeholder {{ not one }}\n",
        )

    def test_unknown_placeholder_fails_with_file_and_line(self):
        p = self.root / "src/skills/demo/SKILL.md"
        p.write_text(p.read_text() + "\nline {{nope}}\n")
        with self.assertRaises(build.BuildError) as cm:
            build.build(self.root, ["claude"])
        msg = str(cm.exception)
        self.assertIn("SKILL.md:8", msg)
        self.assertIn("nope", msg)

    def test_missing_arg_fails(self):
        p = self.root / "src/agents/reviewer.md"
        p.write_text("x {{subagent}}\n")
        with self.assertRaises(build.BuildError):
            build.build(self.root, ["claude"])

    def test_missing_toml_fails_only_for_requested(self):
        build.build(self.root, ["claude"])  # no opencode.toml: fine
        with self.assertRaises(build.BuildError) as cm:
            build.build(self.root, ["opencode"])
        self.assertIn("opencode.toml", str(cm.exception))


class HarnessBlockTests(BuildCase):
    """{{if:<harness>[,<harness>]}} ... {{end}} on their own lines: the lines between them go
    only into the named harnesses. The marker lines never go into an output."""

    def write(self, text):
        p = self.root / "src/skills/demo/SKILL.md"
        p.write_text("---\nname: demo\ndescription: Demo skill\n---\n" + text)
        return p

    def body(self, harness):
        build.build(self.root, [harness])
        text = self.read("skills/demo/SKILL.md", harness).split("\n---\n", 1)[1]
        return text.split("-->\n", 1)[1] if text.startswith("<!-- GENERATED") else text

    def test_block_kept_only_for_its_harness(self):
        self.write("a\n{{if:claude}}\nclaude {{ask}}\n{{end}}\n{{if:kiro}}\nkiro {{ask}}\n{{end}}\nz\n")
        self.assertEqual(self.body("claude"), "a\nclaude AskUserQuestion\nz\n")
        self.assertEqual(self.body("kiro"),
                         "a\nkiro ask in plain text with numbered options, then stop and wait for the reply\nz\n")

    def test_block_with_harness_list_and_indented_markers(self):
        self.write("- item\n  {{if:claude,kiro}}\n  both\n  {{end}}\nz\n")
        self.assertEqual(self.body("claude"), "- item\n  both\nz\n")
        self.assertEqual(self.body("kiro"), "- item\n  both\nz\n")

    def test_block_in_frontmatter(self):
        p = self.root / "src/skills/demo/SKILL.md"
        p.write_text("---\nname: demo\n{{if:claude}}\ndescription: C\n{{end}}\n{{if:kiro}}\n"
                     "description: K\n{{end}}\n---\nbody\n")
        build.build(self.root, ["claude", "kiro"])
        self.assertTrue(self.read("skills/demo/SKILL.md").startswith("---\nname: demo\ndescription: C\n---\n"))
        self.assertIn("description: K\n", self.read("skills/demo/SKILL.md", "kiro"))

    def test_comment_markers_keep_frontmatter_yaml(self):
        p = self.root / "src/skills/demo/SKILL.md"
        p.write_text("---\nname: demo\n# {{if:claude}}\ndescription: C\n# {{end}}\n#{{if:kiro}}\n"
                     "description: K\n  # {{end}}\n---\nbody\n")
        build.build(self.root, ["claude", "kiro"])
        self.assertTrue(self.read("skills/demo/SKILL.md").startswith("---\nname: demo\ndescription: C\n---\n"))
        kiro = self.read("skills/demo/SKILL.md", "kiro")
        self.assertIn("description: K\n", kiro)
        self.assertNotIn("{{", kiro)

    def test_blocks_alone_add_no_header(self):
        p = self.root / "src/references/note.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("a\n{{if:kiro}}\nk\n{{end}}\nz\n")
        build.build(self.root, ["claude", "kiro"])
        self.assertEqual(self.read("references/note.md"), "a\nz\n")
        self.assertEqual(self.read("references/note.md", "kiro"), "a\nk\nz\n")

    def test_errors_name_file_and_line(self):
        cases = {
            "x\n{{if:claude}}\na\n": ("SKILL.md:6", "not closed"),
            "x\n{{end}}\n": ("SKILL.md:6", "without"),
            "{{if:claude}}\n{{if:kiro}}\n{{end}}\n": ("SKILL.md:6", "nested"),
            "{{if:claud}}\n{{end}}\n": ("SKILL.md:5", "unknown harness"),
            "text {{if:claude}} more\n": ("SKILL.md:5", "own line"),
        }
        for text, (where, words) in cases.items():
            with self.subTest(text=text):
                self.write(text)
                with self.assertRaises(build.BuildError) as cm:
                    build.build(self.root, ["claude"])
                self.assertIn(where, str(cm.exception))
                self.assertIn(words, str(cm.exception))


class HeaderTests(BuildCase):
    def test_markdown_frontmatter_header_after_frontmatter(self):
        build.build(self.root, ["claude"])
        lines = self.read("skills/demo/SKILL.md").splitlines()
        self.assertEqual(lines[:4], ["---", "name: demo", "description: Demo skill", "---"])
        self.assertTrue(lines[4].startswith("<!-- GENERATED"))

    def test_markdown_without_frontmatter_header_first(self):
        build.build(self.root, ["claude"])
        first = self.read("agents/reviewer.md").splitlines()[0]
        self.assertTrue(first.startswith("<!-- GENERATED"))

    def test_script_header_after_shebang(self):
        build.build(self.root, ["claude"])
        lines = self.read("skills/demo/run.sh").splitlines()
        self.assertEqual(lines[0], "#!/bin/bash")
        self.assertTrue(lines[1].startswith("# GENERATED"))

    def test_js_with_shebang_gets_slash_header(self):
        text = build.add_header("#!/usr/bin/env node\nconsole.log(1)\n", "x/run.js", "src/x/run.js")
        lines = text.splitlines()
        self.assertEqual(lines[0], "#!/usr/bin/env node")
        self.assertTrue(lines[1].startswith("// GENERATED"))

    def test_routing_guide_has_no_header(self):
        text = "# devkit routing guide\n"
        self.assertEqual(build.add_header(text, "references/routing.md", "src/references/routing.md"), text)

    def test_json_has_no_header(self):
        build.build(self.root, ["claude"])
        self.assertEqual(self.read("skills/demo/data.json"), '{"tool": "AskUserQuestion"}\n')

    def test_exec_bit_kept(self):
        build.build(self.root, ["claude"])
        self.assertTrue(os.access(self.out() / "skills/demo/run.sh", os.X_OK))

    def test_binary_copied_byte_for_byte(self):
        build.build(self.root, ["claude"])
        self.assertEqual(
            (self.out() / "skills/demo/blob.bin").read_bytes(),
            (self.root / "src/skills/demo/blob.bin").read_bytes(),
        )


class CheckTests(BuildCase):
    def test_check_ok_when_up_to_date(self):
        build.build(self.root, ["claude"])
        self.assertEqual(build.check(self.root, ["claude"]), [])

    def test_check_lists_stale_and_orphan(self):
        build.build(self.root, ["claude"])
        (self.out() / "skills/demo/plain.txt").write_text("edited\n")
        (self.out() / "skills/demo/extra.txt").write_text("orphan\n")
        joined = "\n".join(build.check(self.root, ["claude"]))
        self.assertIn("stale", joined)
        self.assertIn("skills/demo/plain.txt", joined)
        self.assertIn("orphan", joined)
        self.assertIn("skills/demo/extra.txt", joined)

    def test_check_reports_missing_output(self):
        problems = build.check(self.root, ["claude"])
        self.assertTrue(any("missing" in p for p in problems))

    def test_check_writes_nothing(self):
        build.check(self.root, ["claude"])
        self.assertFalse(self.out().exists())

    def test_build_removes_orphans(self):
        build.build(self.root, ["claude"])
        orphan = self.out() / "skills/demo/extra.txt"
        orphan.write_text("orphan\n")
        build.build(self.root, ["claude"])
        self.assertFalse(orphan.exists())

    def test_build_replaces_output_dir_with_file(self):
        build.build(self.root, ["claude"])
        target = self.out() / "skills/demo/plain.txt"
        target.unlink()
        target.mkdir()
        (target / "inner.txt").write_text("x\n")
        build.build(self.root, ["claude"])
        self.assertTrue(target.is_file())
        self.assertEqual(build.check(self.root, ["claude"]), [])

    def test_build_replaces_output_dir_with_ignored_junk(self):
        build.build(self.root, ["claude"])
        target = self.out() / "skills/demo/plain.txt"
        target.unlink()
        target.mkdir()
        (target / ".DS_Store").write_text("x\n")
        (target / "__pycache__").mkdir()
        (target / "__pycache__/m.pyc").write_bytes(b"x")
        build.build(self.root, ["claude"])
        self.assertTrue(target.is_file())
        self.assertEqual(build.check(self.root, ["claude"]), [])

    def test_build_replaces_output_file_with_dir(self):
        build.build(self.root, ["claude"])
        stale = self.out() / "skills/demo/sub"
        stale.write_text("x\n")
        src = self.root / "src/skills/demo/sub"
        src.mkdir()
        (src / "n.txt").write_text("n\n")
        build.build(self.root, ["claude"])
        self.assertTrue((stale / "n.txt").is_file())

    def test_harness_claude_ignores_other_outputs(self):
        build.build(self.root, ["claude"])
        stray = self.root / build.OUTPUTS["kiro"] / "junk.txt"
        stray.parent.mkdir(parents=True)
        stray.write_text("x")
        self.assertEqual(build.check(self.root, ["claude"]), [])

    def test_cli_exit_codes(self):
        script = str(TOOLS / "build.py")

        def run(*args):
            return subprocess.run(
                [sys.executable, script, "--root", str(self.root), *args],
                capture_output=True, text=True)

        self.assertEqual(run("--harness", "claude").returncode, 0)
        self.assertEqual(run("--harness", "claude", "--check").returncode, 0)
        (self.out() / "skills/demo/plain.txt").write_text("edited\n")
        r = run("--harness", "claude", "--check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("skills/demo/plain.txt", r.stdout + r.stderr)

    def test_check_hint_names_checked_harnesses(self):
        r = subprocess.run(
            [sys.executable, str(TOOLS / "build.py"), "--root", str(self.root),
             "--harness", "claude", "--check"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("--harness claude", r.stderr)

    def test_junk_sources_not_copied(self):
        base = self.root / "src/skills/demo"
        (base / ".pytest_cache").mkdir()
        (base / ".pytest_cache/README.md").write_text("x\n")
        (base / "notes.txt~").write_text("x\n")
        (base / "plain.txt.swp").write_text("x\n")
        build.build(self.root, ["claude"])
        self.assertFalse((self.out() / "skills/demo/.pytest_cache").exists())
        self.assertFalse((self.out() / "skills/demo/notes.txt~").exists())
        self.assertFalse((self.out() / "skills/demo/plain.txt.swp").exists())
        self.assertEqual(build.check(self.root, ["claude"]), [])

    def test_cli_unknown_placeholder_exit_1(self):
        (self.root / "src/agents/reviewer.md").write_text("{{nope}}\n")
        r = subprocess.run(
            [sys.executable, str(TOOLS / "build.py"), "--root", str(self.root),
             "--harness", "claude"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("reviewer.md:1", r.stderr)


class AdapterTests(BuildCase):
    """Harness-only files (adapters/<h>/) and dev-only files (core/hooks/tests)."""

    def setUp(self):
        super().setUp()
        files = {
            "adapters/claude/plugin.json": '{"name": "devkit"}\n',
            "adapters/claude/hooks.json": '{"hooks": {}}\n',
            "core/hooks/lib.py": "x = 1\n",
            "core/hooks/tests/test_lib.py": "import lib\n",
        }
        for rel, text in files.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

    def test_claude_adapters_mapped(self):
        build.build(self.root, ["claude"])
        self.assertEqual(self.read(".claude-plugin/plugin.json"), '{"name": "devkit"}\n')
        self.assertEqual(self.read("hooks/hooks.json"), '{"hooks": {}}\n')

    def test_adapters_only_for_their_harness(self):
        build.build(self.root, ["kiro"])
        self.assertFalse((self.out("kiro") / ".claude-plugin").exists())
        self.assertFalse((self.out("kiro") / "hooks/hooks.json").exists())

    def test_hook_tests_not_in_output(self):
        build.build(self.root, ["claude"])
        self.assertTrue((self.out() / "hooks/lib.py").is_file())
        self.assertFalse((self.out() / "hooks/tests").exists())

    def test_check_clean_with_adapters(self):
        build.build(self.root, ["claude"])
        self.assertEqual(build.check(self.root, ["claude"]), [])


class HarnessShapeTests(BuildCase):
    """[build] options of a harness toml: skill rename, frontmatter drop, agent JSON, skip."""

    TOML = """
[placeholders]
ask = "plain question"
todo = "a checklist"
[placeholders.subagent]
template = "agent devkit-{arg}"
[placeholders.skill]
template = "/devkit-{arg}"
[build]
skip = ["agents/skipped.md"]
skill_prefix = "devkit-"
drop_frontmatter = ["allowed-tools", "argument-hint"]
agent_format = "kiro-json"
agent_prefix = "devkit-"
agent_default_tools = ["*"]
agent_resources = ["skill://~/.kiro/skills/devkit-*/SKILL.md"]
[build.agent_tools]
Read = "read"
Glob = "read"
Bash = "shell"
[build.agent_models]
opus = "model-opus"
sonnet = "model-sonnet"
"""

    def setUp(self):
        super().setUp()
        (self.root / "harness" / "kiro.toml").write_text(self.TOML)
        skill = self.root / "src/skills/demo"
        (skill / "SKILL.md").write_text(
            '---\nname: demo\ndescription: "Demo, {{skill:plan}}"\n'
            'allowed-tools: Read, {{ask}}\n  - continued\nargument-hint: x\n---\n\nBody {{ask}}.\n')
        (skill / "plain.md").write_text("no placeholder\n")
        (self.root / "src/skills/bare").mkdir()
        (self.root / "src/skills/bare/SKILL.md").write_text(
            "---\nname: bare\ndescription: d\nallowed-tools: Bash\n---\nText.\n")
        agents = self.root / "src/agents"
        (agents / "reviewer.md").write_text(
            '---\nname: reviewer\ndescription: "Say \\"hi\\" {{skill:plan}}"\nmodel: opus\n'
            "tools: Read, Glob, Bash\n---\nBody {{todo}}.\n")
        (agents / "worker.md").write_text(
            "---\nname: worker\ndescription: w\nmodel: sonnet\n---\nWork.\n")
        (agents / "skipped.md").write_text("---\nname: skipped\ndescription: s\n---\nx\n")
        adapter = self.root / "adapters/kiro"
        adapter.mkdir(parents=True, exist_ok=True)
        (adapter / "hooks.json").write_text('{"version": "v1", "hooks": []}\n')
        oc = self.root / "adapters/opencode"
        oc.mkdir(parents=True, exist_ok=True)
        (oc / "devkit.js").write_text("export default {}\n")
        (oc / "package.json").write_text('{"name": "devkit"}\n')
        (oc / "learn_unhandled.py").write_text("print()\n")

    def build(self):
        build.build(self.root, ["kiro"])

    def test_skill_folder_and_name_get_the_prefix(self):
        self.build()
        self.assertTrue((self.out("kiro") / "skills/devkit-demo/SKILL.md").is_file())
        self.assertFalse((self.out("kiro") / "skills/demo").exists())
        text = self.read("skills/devkit-demo/SKILL.md", "kiro")
        self.assertIn("\nname: devkit-demo\n", text)
        self.assertEqual(self.read("skills/devkit-demo/plain.md", "kiro"), "no placeholder\n")

    def test_dropped_frontmatter_keys_and_continuation_lines(self):
        self.build()
        text = self.read("skills/devkit-demo/SKILL.md", "kiro")
        self.assertNotIn("allowed-tools", text)
        self.assertNotIn("argument-hint", text)
        self.assertNotIn("continued", text)
        self.assertIn('description: "Demo, /devkit-plan"', text)
        self.assertIn("Body plain question.", text)

    def test_skill_without_placeholder_is_still_transformed(self):
        self.build()
        text = self.read("skills/devkit-bare/SKILL.md", "kiro")
        self.assertIn("name: devkit-bare", text)
        self.assertNotIn("allowed-tools", text)
        self.assertIn("GENERATED by tools/build.py from src/skills/bare/SKILL.md", text)

    def test_agent_json(self):
        self.build()
        data = json.loads(self.read("agents/devkit-reviewer.json", "kiro"))
        self.assertEqual(data["name"], "devkit-reviewer")
        self.assertEqual(data["description"], 'Say "hi" /devkit-plan')
        self.assertEqual(data["tools"], ["read", "shell"])
        self.assertEqual(data["model"], "model-opus")
        self.assertEqual(data["resources"], ["skill://~/.kiro/skills/devkit-*/SKILL.md"])
        self.assertIn("Body a checklist.", data["prompt"])
        self.assertFalse((self.out("kiro") / "agents/reviewer.md").exists())

    def test_agent_without_tools_gets_the_default(self):
        self.build()
        data = json.loads(self.read("agents/devkit-worker.json", "kiro"))
        self.assertEqual(data["tools"], ["*"])
        self.assertEqual(data["model"], "model-sonnet")

    def test_skip_list(self):
        self.build()
        self.assertFalse((self.out("kiro") / "agents/devkit-skipped.json").exists())
        self.assertFalse((self.out("kiro") / "agents/skipped.md").exists())

    def test_unknown_tool_or_model_fails(self):
        (self.root / "src/agents/bad.md").write_text(
            "---\nname: bad\ndescription: d\ntools: Write\n---\nx\n")
        with self.assertRaises(build.BuildError):
            build.render(self.root, "kiro")
        (self.root / "src/agents/bad.md").write_text(
            "---\nname: bad\ndescription: d\nmodel: other\n---\nx\n")
        with self.assertRaises(build.BuildError):
            build.render(self.root, "kiro")

    def test_check_clean_and_adapter(self):
        self.build()
        self.assertEqual(build.check(self.root, ["kiro"]), [])
        self.assertEqual(self.read("hooks/devkit.json", "kiro"), '{"version": "v1", "hooks": []}\n')

    def test_vendored_copy_is_built_and_checked(self):
        src = self.root / "core/hooks/shell_analyze.py"
        src.parent.mkdir(parents=True)
        src.write_text("#!/usr/bin/env python3\nX = 1\n")
        target = self.root / "plugins/devkit-cloudflare/hooks/shell_analyze.py"
        self.assertIn("vendored: missing plugins/devkit-cloudflare/hooks/shell_analyze.py",
                      build.check(self.root, ["kiro"]))
        build.build(self.root, ["kiro"])
        self.assertEqual(target.read_text(), "#!/usr/bin/env python3\n# GENERATED by tools/build.py "
                         "from core/hooks/shell_analyze.py. Do not edit.\nX = 1\n")
        self.assertEqual(build.check(self.root, ["kiro"]), [])
        target.write_text(target.read_text() + "# edited\n")
        self.assertIn("vendored: stale plugins/devkit-cloudflare/hooks/shell_analyze.py",
                      build.check(self.root, ["kiro"]))

    def test_comma_list(self):
        self.assertEqual(build.parse_harnesses("claude,kiro"), ["claude", "kiro"])


class OpenCodeAgentTests(HarnessShapeTests):
    """agent_format opencode-md: agents/<prefix><name>.md with OpenCode v2 frontmatter."""

    OC_TOML = HarnessShapeTests.TOML.replace('agent_format = "kiro-json"', (
        'agent_format = "opencode-md"\nagent_mode = "subagent"')).split("[build.agent_models]")[0] + """
[build.agent_deny]
universe = ["edit", "read", "shell", "subagent"]
always = ["question"]
default = ["question", "subagent"]
[build.agent_models]
"""

    def setUp(self):
        super().setUp()
        (self.root / "harness" / "opencode.toml").write_text(self.OC_TOML)

    def oc(self, rel):
        build.build(self.root, ["opencode"])
        return self.read(rel, "opencode")

    def test_agent_markdown_with_mode_and_deny_rules(self):
        text = self.oc("agents/devkit-reviewer.md")
        head, body = text.split("\n---\n", 1)
        lines = dict(line.split(": ", 1) for line in head[4:].split("\n"))
        self.assertEqual(json.loads(lines["description"]), 'Say "hi" /devkit-plan')
        self.assertEqual(lines["mode"], "subagent")
        self.assertNotIn("model", lines)                  # empty agent_models: no model key
        self.assertNotIn("tools", lines)
        self.assertEqual(json.loads(lines["permissions"]),
                         [{"action": a, "resource": "*", "effect": "deny"}
                          for a in ("question", "edit", "subagent")])
        self.assertIn("GENERATED by tools/build.py from src/agents/reviewer.md", body)
        self.assertIn("Body a checklist.", body)
        self.assertFalse((self.out("opencode") / "agents/devkit-reviewer.json").exists())

    def test_agent_without_tools_gets_the_default_deny(self):
        lines = self.oc("agents/devkit-worker.md").split("\n---\n", 1)[0]
        self.assertIn('permissions: [{"action": "question", "resource": "*", "effect": "deny"}, '
                      '{"action": "subagent", "resource": "*", "effect": "deny"}]', lines)

    def test_mapped_model_is_written(self):
        (self.root / "harness" / "opencode.toml").write_text(
            self.OC_TOML + 'opus = "anthropic/model-opus"\nsonnet = "anthropic/model-sonnet"\n')
        self.assertIn('\nmodel: "anthropic/model-opus"\n', self.oc("agents/devkit-reviewer.md"))
        (self.root / "src/agents/bad.md").write_text(
            "---\nname: bad\ndescription: d\nmodel: other\n---\nx\n")
        with self.assertRaises(build.BuildError):
            build.render(self.root, "opencode")


if __name__ == "__main__":
    unittest.main()

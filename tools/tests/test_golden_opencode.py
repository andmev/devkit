"""OpenCode output: golden files, naming rules, layout and the Claude/Kiro-name ban.

The golden files in tools/tests/golden/opencode/ are the expected build output for one skill
(devkit-plan), two agents (plan-review and worker) and the routing guide.
To refresh them after an intended change: build opencode, review the diff, copy the files.
Facts (OpenCode v2.4.5): notes/20261208-harness-facts.md section 2.
"""
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _claude_build import REPO, SOURCE_DIRS  # noqa: E402
import build  # noqa: E402

GOLDEN = Path(__file__).resolve().parent / "golden" / "opencode"
BANNED = ("AskUserQuestion", "CLAUDE_PLUGIN_ROOT")
# Claude and Kiro names and shapes that must not be in OpenCode text (the user wants the exact
# native text per harness). OpenCode tools: question, subagent, skill, shell, read, edit, write,
# glob, grep; todowrite is off by default (checklist text); skills are called as @devkit-<name>.
OPENCODE_BANNED = tuple(re.compile(p) for p in (
    r"(~|\$HOME|<ABS_HOME>)/\.claude\b",
    r"\.claude/settings",
    r"multiSelect",
    r"\bTaskCreate\b",
    r"\bTaskUpdate\b",
    r"\bTaskList\b",
    r"\bEnterWorktree\b",
    r"\bEnterPlanMode\b",
    r"\bsubagent_type\b",
    r"\bgeneral-purpose\b",
    r"\brun_in_background\b",
    r"/devkit:",
    # Claude tool names (OpenCode IDs are lower case: shell, read, edit, write, glob, grep,
    # subagent, skill; OpenCode has no Explore agent of that name).
    r"\b(Read|Write|Edit|Glob|Grep|Bash|Agent|Skill|Task) tool\b",
    r"\bAgent calls?\b",
    r"\bGlob\b",
    r"\bGrep\b",
    r"\bExplore agent\b",
    r"\(Read, Glob, Grep\)",
    r"code\.claude\.com",
    # Claude as the agent that reads the text.
    r"Claude Code's memory",
    r"\bClaude (follows|and Codex)\b",
    r"Read project's `CLAUDE\.md`",
    # Kiro CLI mechanisms.
    r"\bexecute_bash\b",
    r"\binvoke_sub_agent\b",
    r"\bfs_write\b",
    r"\bstr_replace\b",
    r"\bread_file\b",
    r"\bKIRO_HOME\b",
    r"~/\.kiro\b",
    r"\.kiro/",
    r"(?<![\w./-])/devkit-",
    r"a plain-text question",
    r"--harness kiro\b",
))
# (file, line up to the first " @ ") that may keep a banned text: the copied-source
# attribution lines (Source line, cut, not rewrite).
BAN_ALLOWED = {
    ("skills/devkit-backlog/SKILL.md",
     "<!-- Source: umputun/cc-thingz plugins/workflow/skills/backlog/SKILL.md"),
    ("skills/devkit-plan/SKILL.md",
     "<!-- Source: umputun/cc-thingz plugins/planning/commands/make.md"),
    ("skills/devkit-learn/SKILL.md",
     "<!-- Source: umputun/cc-thingz plugins/workflow/skills/learn/SKILL.md"),
    # OpenCode itself reads ~/.claude/CLAUDE.md while its global AGENTS.md is missing
    # (S/core/src/config/plugin/instruction.ts), so Codex must read it too (external review).
    ("skills/devkit-ask-codex/SKILL.md",
     "First read these project guidance files if present: <ABS_OPENCODE_CONFIG>/AGENTS.md, "
     "<ABS_HOME>/.claude/CLAUDE.md, <ABS_OPENCODE_CONFIG>/devkit/global-rules.md, CLAUDE.md"),
    ("skills/devkit-ask-codex/SKILL.md",
     "Keep `<ABS_HOME>/.claude/CLAUDE.md` only when `<ABS_OPENCODE_CONFIG>/AGENTS.md` does not "
     "exist: OpenCode reads the Claude Code file only in that case."),
}
ROOT_REF = re.compile(r"\$\{OPENCODE_CONFIG_DIR:-\$\{XDG_CONFIG_HOME:-\$HOME/\.config\}/opencode\}/(devkit/)?([A-Za-z0-9_./*-]+)")
TOOL_IDS = ("question", "subagent", "skill", "shell", "read", "edit", "write", "glob", "grep",
            "webfetch", "websearch")


def build_opencode(test):
    tmp = Path(tempfile.mkdtemp(prefix="devkit-build-opencode-"))
    test.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
    for name in SOURCE_DIRS:
        if (REPO / name).is_dir():
            shutil.copytree(REPO / name, tmp / name,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    build.build(tmp, ["opencode"])
    return tmp / build.OUTPUTS["opencode"]


def frontmatter(text):
    head = text.split("\n---\n", 1)[0]
    assert head.startswith("---\n"), "no frontmatter"
    return dict(line.split(": ", 1) for line in head[4:].split("\n") if ": " in line)


class OpenCodeGoldenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._case = cls("test_committed_output_is_current")
        cls.out = build_opencode(cls._case)

    @classmethod
    def tearDownClass(cls):
        cls._case.doCleanups()

    def files(self):
        return sorted(p for p in self.out.rglob("*") if p.is_file())

    def text(self, rel):
        return (self.out / rel).read_text()

    def test_committed_output_is_current(self):
        self.assertEqual(build.check(REPO, ["opencode"]), [])

    def test_golden_skill(self):
        self.assertEqual(self.text("skills/devkit-plan/SKILL.md"),
                         (GOLDEN / "skills/devkit-plan/SKILL.md").read_text())

    def test_golden_agents(self):
        for name in ("devkit-plan-review.md", "devkit-worker.md"):
            with self.subTest(agent=name):
                self.assertEqual(self.text(f"agents/{name}"),
                                 (GOLDEN / "agents" / name).read_text())

    def test_golden_guide(self):
        self.assertEqual(self.text("references/routing.md"), (GOLDEN / "routing.md").read_text())

    def test_skill_folder_equals_name_equals_prefix(self):
        skills = sorted(p for p in (self.out / "skills").iterdir() if p.is_dir())
        self.assertEqual(len(skills), 7)
        for folder in skills:
            with self.subTest(skill=folder.name):
                head = (folder / "SKILL.md").read_text().split("\n---\n", 1)[0]
                name = re.search(r"^name: (.+)$", head, re.M).group(1)
                self.assertEqual(name, folder.name)
                self.assertTrue(re.fullmatch(r"devkit-[a-z0-9-]{1,56}", name))
                self.assertRegex(head, r"(?m)^description: ")
                for key in ("allowed-tools", "argument-hint"):
                    self.assertNotRegex(head, rf"(?m)^{key}:")

    def test_no_claude_names_anywhere(self):
        for path in self.files():
            try:
                text = path.read_text()
            except UnicodeDecodeError:
                continue
            for word in BANNED:
                with self.subTest(file=str(path.relative_to(self.out)), word=word):
                    self.assertNotIn(word, text)

    def test_no_claude_names_in_committed_opencode_folder(self):
        for path in sorted((REPO / "opencode").rglob("*")):
            if path.is_file() and path.suffix != ".pyc" and "__pycache__" not in path.parts:
                text = path.read_text()
                for word in BANNED:
                    with self.subTest(file=str(path.relative_to(REPO)), word=word):
                        self.assertNotIn(word, text)

    def opencode_text_files(self, root):
        """Text that the OpenCode model reads: skills, agents and references.
        opencode/hooks/*.py is shared Python code with a branch per harness, so it is not text."""
        for path in sorted(root.rglob("*")):
            rel = path.relative_to(root).as_posix()
            if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
                continue
            if rel.startswith(("hooks/", "plugins/")):
                continue
            yield rel, path.read_text()

    def assert_no_foreign_mechanisms(self, root):
        for rel, text in self.opencode_text_files(root):
            for number, line in enumerate(text.split("\n"), 1):
                if (rel, line.split(" @ ")[0]) in BAN_ALLOWED:
                    continue
                for pattern in OPENCODE_BANNED:
                    with self.subTest(file=rel, line=number, pattern=pattern.pattern):
                        self.assertIsNone(pattern.search(line), line[:200])

    def test_no_claude_or_kiro_mechanisms(self):
        self.assert_no_foreign_mechanisms(self.out)

    def test_no_claude_or_kiro_mechanisms_in_committed_opencode_folder(self):
        self.assert_no_foreign_mechanisms(REPO / "opencode")

    def test_ban_patterns_catch_examples(self):
        for sample in ("read ~/.claude/feedback/x", "cp .claude/settings.local.json x",
                       '"multiSelect": false', "TaskCreate(subject=", "TaskUpdate(",
                       "call EnterWorktree", "subagent_type=x", "general-purpose",
                       "run /devkit:plan", "<ABS_HOME>/.claude/CLAUDE.md", "$HOME/.claude/x",
                       "with the Write tool", "with the Edit tool", "on Agent calls",
                       "1. Glob `<store>/backlog/*.md`", "(use Grep/Glob instead)",
                       "NOT an Explore agent", "Claude Code's memory files",
                       "context Claude follows", "Claude and Codex obey it.",
                       "Read project's `CLAUDE.md` for conventions", "with `run_in_background: true`",
                       "the execute_bash tool", "invoke_sub_agent with name: x", "fs_write tool",
                       "str_replace tool", "~/.kiro/steering/x.md", "${KIRO_HOME:-$HOME/.kiro}",
                       "run /devkit-plan", "`/devkit-exec`", "ask a plain-text question",
                       "rules.py apply --harness kiro --scope project", ".kiro/steering/*.md",
                       "see https://code.claude.com/docs/en/sub-agents"):
            with self.subTest(sample=sample):
                self.assertTrue(any(p.search(sample) for p in OPENCODE_BANNED))
        for sample in ("run @devkit-plan", "~/.config/opencode/AGENTS.md",
                       "$main_tree/.claude/worktrees/x", ".claude/rules/testing.md",
                       "with the `write` tool", "`subagent` calls", "read AGENTS.md, CLAUDE.md",
                       "### Phase 2: Explore Approaches", "OpenCode and Codex obey it.",
                       "${OPENCODE_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/opencode}/skills/devkit-exec/scripts/x.sh",
                       "the `question` tool", "`multiple`: false"):
            with self.subTest(sample=sample):
                self.assertFalse(any(p.search(sample) for p in OPENCODE_BANNED))

    def test_config_dir_env_in_learn_reader_and_ask_codex(self):
        # External review (PR3): the feedback reader and the Codex preamble must honour
        # OPENCODE_CONFIG_DIR, as the plugin, install.py and rules.py do.
        # External review (PR3-6): the reader is a script file, not a here-document (the
        # plugin blocks a here-document while a shell rule exists).
        learn = self.text("skills/devkit-learn/SKILL.md")
        self.assertIn('python3 -I "${OPENCODE_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/opencode}'
                      '/devkit/hooks/learn_unhandled.py"', learn)
        self.assertNotIn("<<'EOF'", learn)
        self.assertIn('os.environ.get("OPENCODE_CONFIG_DIR") or',
                      self.text("hooks/learn_unhandled.py"))
        ask = self.text("skills/devkit-ask-codex/SKILL.md")
        self.assertIn('echo "${OPENCODE_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/opencode}"', ask)
        self.assertIn("<ABS_HOME>/.claude/CLAUDE.md", ask)

    def test_ask_and_todo_use_exact_opencode_text(self):
        text = self.text("skills/devkit-plan/SKILL.md")
        self.assertIn("the `question` tool", text)
        self.assertIn('"multiple": false', text)
        self.assertIn("@devkit-exec", text)
        exec_text = self.text("skills/devkit-exec/SKILL.md")
        self.assertIn("- [ ] Review - one fresh review agent + fixer", exec_text)
        self.assertIn("`subagent` tool", exec_text)
        self.assertIn('`agent: "devkit-worker"`', exec_text)
        self.assertIn('<background-result kind="subagent">', exec_text)
        self.assertIn("@devkit-...", self.text("references/routing.md"))
        for word in ("EnterWorktree", "TaskCreate", "todowrite"):
            self.assertNotIn(word, exec_text)

    def test_question_json_blocks_parse(self):
        """Each ```json block with "questions" is a valid `question` tool input."""
        count = 0
        for path in sorted((self.out / "skills").rglob("*.md")):
            for block in re.findall(r"```json\n(.*?)```", path.read_text(), re.S):
                if '"questions"' not in block:
                    continue
                data = json.loads(re.sub(r"<[^>]*>", "x", block))
                count += 1
                for q in data["questions"]:
                    with self.subTest(file=path.name, question=q.get("question")):
                        self.assertEqual(set(q) - {"multiple"}, {"question", "header", "options"})
                        self.assertLessEqual(len(q["header"]), 30)
                        for option in q["options"]:
                            self.assertEqual(set(option), {"label", "description"})
        self.assertGreater(count, 3)

    def test_exec_always_runs_the_stats_step(self):
        """Step 9 runs before Step 10 also when the push or the PR fails; Step 11 shows the
        stats or the failure reason."""
        text = self.text("skills/devkit-exec/SKILL.md")
        self.assertIn("Always run this step before Step 10, also when the push or the PR will "
                      "fail. Step 10 does not decide whether this step runs.", text)
        self.assertIn('record "stats failed: <reason>" and continue with Step 10', text)
        self.assertIn('- Show the Stats report from Step 9 here, or "stats failed: <reason>".', text)
        self.assertNotIn("best-effort — if the stats agent fails", text)

    def test_exec_external_review_loop_has_two_iterations(self):
        text = self.text("skills/devkit-exec/SKILL.md")
        self.assertIn("- external review iterations: 2", text)
        self.assertIn("Loop up to 2 times", text)
        self.assertNotIn("Loop up to 10 times", text)
        # The last iteration does not start the fixer for blocking findings: they stay open.
        self.assertIn("skip this item and item 7 when this is iteration 2", text)
        self.assertIn("`[open] <severity>: <file:line> - <description>`", text)
        self.assertIn("**Report open findings**", text)
        self.assertIn("[open] <severity>: <file:line> - <description>",
                      self.text("skills/devkit-exec/references/prompts/progress-file.md"))

    def test_exec_worker_briefs_name_the_worktree(self):
        """OpenCode subagents start in the session folder, not the worktree: every code
        subagent brief names the worktree path and the shell workdir rule."""
        text = self.text("skills/devkit-exec/SKILL.md")
        self.assertIn("Work only in the git worktree WORKTREE_PATH. Your shell starts in another "
                      'folder: give every shell call workdir: "WORKTREE_PATH"', text)
        self.assertIn("absolute paths under WORKTREE_PATH", text)
        self.assertIn("At its start, the worktree text", text)

    def test_agents_are_subagents_with_native_frontmatter(self):
        agents = sorted((self.out / "agents").glob("*.md"))
        self.assertEqual([a.name for a in agents],
                         ["devkit-external-plan-review.md", "devkit-plan-review.md",
                          "devkit-worker.md"])
        allowed_keys = {"description", "mode", "permissions", "model"}
        for path in agents:
            with self.subTest(agent=path.name):
                text = path.read_text()
                fm = frontmatter(text)
                self.assertLessEqual(set(fm), allowed_keys)      # no color, tools, name
                self.assertEqual(fm["mode"], "subagent")
                self.assertTrue(json.loads(fm["description"]))
                self.assertNotIn("model", fm)                    # inherits the session model
                self.assertTrue(text.split("\n---\n", 1)[1].strip())
        # The worker is the native `general` agent equivalent: no question, no subagent.
        worker = json.loads(frontmatter(self.text("agents/devkit-worker.md"))["permissions"])
        self.assertEqual(worker, [{"action": a, "resource": "*", "effect": "deny"}
                                  for a in ("question", "subagent")])
        review = frontmatter(self.text("agents/devkit-plan-review.md"))
        rules = json.loads(review["permissions"])
        self.assertEqual({r["action"] for r in rules},
                         {"question", "edit", "subagent", "webfetch", "websearch"})
        for rule in rules:
            self.assertEqual((rule["resource"], rule["effect"]), ("*", "deny"))
        for rule in json.loads(frontmatter(self.text("agents/devkit-external-plan-review.md"))
                               ["permissions"]):
            self.assertNotIn(rule["action"], ("read", "edit", "shell"))

    def test_layout_every_referenced_path_exists(self):
        """Each ${OPENCODE_CONFIG_DIR:-...}/devkit/... or .../skills/devkit-x/...
        path in a skill, agent or reference points to a file of the output (installed layout)."""
        count = 0
        for path in self.files():
            try:
                text = path.read_text()
            except UnicodeDecodeError:
                continue
            for devkit, rel in ROOT_REF.findall(text):
                rel = rel.rstrip(".,:;)`'\"")
                if rel == "devkit":
                    continue
                if "*" in rel or rel.endswith("/"):
                    ok = (self.out / rel.split("*")[0].rstrip("/")).exists()
                else:
                    ok = (self.out / rel).exists()
                count += 1
                with self.subTest(file=str(path.relative_to(self.out)), ref=rel):
                    self.assertTrue(ok)
        self.assertGreater(count, 20)

    def test_skill_refs_name_existing_skills(self):
        names = {p.name for p in (self.out / "skills").iterdir()}
        for path in self.files():
            try:
                text = path.read_text()
            except UnicodeDecodeError:
                continue
            for ref in re.findall(r"@(devkit-[a-z0-9][a-z0-9-]*)", text):
                with self.subTest(file=str(path.relative_to(self.out)), ref=ref):
                    self.assertIn(ref, names)

    def test_session_guide_assets_exist(self):
        self.assertTrue((self.out / "references/routing.md").is_file())
        for script in ("session_guide.py", "jev_prompt.py", "jev_router.py", "rules.py",
                       "sessions.py", "harness_io.py", "devkitlib.py"):
            self.assertTrue((self.out / "hooks" / script).is_file(), script)
        self.assertFalse((self.out / "hooks/tests").exists())


if __name__ == "__main__":
    unittest.main()

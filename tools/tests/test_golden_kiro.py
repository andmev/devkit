"""Kiro CLI output: golden files, naming rules, layout and the Claude-name ban.

The golden files in tools/tests/golden/kiro/ are the expected build output for one skill
(devkit-plan), two agents (plan-review and worker), the hooks file and the routing guide.
To refresh them after an intended change: build kiro, review the diff, copy the files.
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

GOLDEN = Path(__file__).resolve().parent / "golden" / "kiro"
BANNED = ("AskUserQuestion", "CLAUDE_PLUGIN_ROOT")
# Claude paths and Claude tool shapes that must not be in Kiro text (the user wants the exact
# native text per harness). Kiro has no ask tool (numbered options in plain text), no todo tool,
# no worktree tool; its sub-agent call is invoke_sub_agent; skills are called as /devkit-<name>.
KIRO_BANNED = tuple(re.compile(p) for p in (
    r"(~|\$HOME|<ABS_HOME>)/\.claude\b",
    r"\.claude/settings",
    r'"questions"\s*:',
    r"multiSelect",
    r"\bTaskCreate\b",
    r"\bTaskUpdate\b",
    r"\bEnterWorktree\b",
    r"\bsubagent_type\b",
    r"\bgeneral-purpose\b",
    r"/devkit:",
    # Claude tool names (Kiro V3 IDs: read_file, fs_write, str_replace, execute_bash,
    # invoke_sub_agent; Kiro has no Glob, Grep or Explore agent).
    r"\b(Read|Write|Edit|Glob|Grep|Bash|Agent|Skill|Task) tool\b",
    r"\bAgent calls?\b",
    r"\bGlob\b",
    r"\bGrep\b",
    r"\bExplore agent\b",
    r"\(Read, Glob, Grep\)",
    # Claude as the agent that reads the text.
    r"Claude Code's memory",
    r"\bClaude (follows|and Codex)\b",
    r"Read project's `CLAUDE\.md`",
    # A whole-sentence {{ask}} value used as a noun.
    r"(call|no|inside the `?) a plain-text question",
))
# (file, line up to the first " @ ") that may keep a banned text. Only the copied-source
# attribution lines: the project rule keeps them as they are (Source line, cut, not rewrite).
BAN_ALLOWED = {
    ("skills/devkit-backlog/SKILL.md",
     "<!-- Source: umputun/cc-thingz plugins/workflow/skills/backlog/SKILL.md"),
    ("skills/devkit-plan/SKILL.md",
     "<!-- Source: umputun/cc-thingz plugins/planning/commands/make.md"),
    ("skills/devkit-learn/SKILL.md",
     "<!-- Source: umputun/cc-thingz plugins/workflow/skills/learn/SKILL.md"),
}
ROOT_REF =re.compile(r"\$\{KIRO_HOME:-\$HOME/\.kiro\}/(devkit/)?([A-Za-z0-9_./*-]+)")


def build_kiro(test):
    tmp = Path(tempfile.mkdtemp(prefix="devkit-build-kiro-"))
    test.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
    for name in SOURCE_DIRS:
        if (REPO / name).is_dir():
            shutil.copytree(REPO / name, tmp / name,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    build.build(tmp, ["kiro"])
    return tmp / build.OUTPUTS["kiro"]


class KiroGoldenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._case = cls("test_committed_output_is_current")
        cls.out = build_kiro(cls._case)

    @classmethod
    def tearDownClass(cls):
        cls._case.doCleanups()

    def files(self):
        return sorted(p for p in self.out.rglob("*") if p.is_file())

    def text(self, rel):
        return (self.out / rel).read_text()

    def test_committed_output_is_current(self):
        self.assertEqual(build.check(REPO, ["kiro"]), [])

    def test_golden_skill(self):
        self.assertEqual(self.text("skills/devkit-plan/SKILL.md"),
                         (GOLDEN / "skills/devkit-plan/SKILL.md").read_text())

    def test_skills_have_no_forced_exec_rule(self):
        for rel in ("skills/devkit-plan/SKILL.md", "skills/devkit-brainstorm/SKILL.md"):
            with self.subTest(skill=rel):
                t = self.text(rel)
                self.assertNotIn("no in-session implementation path", t)
                self.assertNotIn("Code changes always go through", t)

    def test_golden_agents(self):
        for name in ("devkit-plan-review.json", "devkit-worker.json"):
            with self.subTest(agent=name):
                self.assertEqual(self.text(f"agents/{name}"),
                                 (GOLDEN / "agents" / name).read_text())

    def test_golden_hooks_file_and_guide(self):
        self.assertEqual(self.text("hooks/devkit.json"), (GOLDEN / "hooks/devkit.json").read_text())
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
                desc = re.search(r"^description: (.+)$", head, re.M).group(1)
                self.assertLessEqual(len(desc), 1024 + 2)   # Kiro limit, quotes included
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

    def test_no_claude_names_in_committed_kiro_folder(self):
        for path in sorted((REPO / "kiro").rglob("*")):
            if path.is_file() and path.suffix != ".pyc" and "__pycache__" not in path.parts:
                text = path.read_text()
                for word in BANNED:
                    with self.subTest(file=str(path.relative_to(REPO)), word=word):
                        self.assertNotIn(word, text)

    def kiro_text_files(self, root):
        """Text that the Kiro model reads: skills, agents, references and the hooks JSON.
        kiro/hooks/*.py is shared Python code with a branch per harness, so it is not text."""
        for path in sorted(root.rglob("*")):
            rel = path.relative_to(root).as_posix()
            if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
                continue
            if rel.startswith("hooks/") and not rel.endswith(".json"):
                continue
            yield rel, path.read_text()

    def assert_no_claude_mechanisms(self, root):
        for rel, text in self.kiro_text_files(root):
            for number, line in enumerate(text.split("\n"), 1):
                if (rel, line.split(" @ ")[0]) in BAN_ALLOWED:
                    continue
                for pattern in KIRO_BANNED:
                    with self.subTest(file=rel, line=number, pattern=pattern.pattern):
                        self.assertIsNone(pattern.search(line), line[:200])

    def test_no_claude_paths_or_tool_shapes(self):
        self.assert_no_claude_mechanisms(self.out)

    def test_no_claude_paths_or_tool_shapes_in_committed_kiro_folder(self):
        self.assert_no_claude_mechanisms(REPO / "kiro")

    def test_ban_patterns_catch_examples(self):
        for sample in ("read ~/.claude/feedback/x", "cp .claude/settings.local.json x",
                       '  "questions": [{', '"multiSelect": false', "TaskCreate(subject=",
                       "TaskUpdate(", "call EnterWorktree", "subagent_type=x", "general-purpose",
                       "run /devkit:plan", "<ABS_HOME>/.claude/CLAUDE.md", "$HOME/.claude/x",
                       "with the Write tool", "with the Edit tool", "on Agent calls",
                       "1. Glob `<store>/backlog/*.md`", "(use Grep/Glob instead)",
                       "NOT an Explore agent", "Claude Code's memory files",
                       "context Claude follows", "Claude and Codex obey it.",
                       "Read project's `CLAUDE.md` for conventions",
                       "do NOT call a plain-text question", "(no a plain-text question"):
            with self.subTest(sample=sample):
                self.assertTrue(any(p.search(sample) for p in KIRO_BANNED))
        for sample in ("run /devkit-plan", "~/.kiro/steering/devkit-rules.md",
                       "$main_tree/.claude/worktrees/x", ".claude/rules/testing.md",
                       "with the fs_write tool", "invoke_sub_agent calls", "read AGENTS.md, CLAUDE.md",
                       "### Phase 2: Explore Approaches", "Kiro CLI and Codex obey it."):
            with self.subTest(sample=sample):
                self.assertFalse(any(p.search(sample) for p in KIRO_BANNED))

    def test_ask_examples_are_numbered_text(self):
        for skill in ("devkit-plan", "devkit-brainstorm"):
            with self.subTest(skill=skill):
                text = self.text(f"skills/{skill}/SKILL.md")
                self.assertRegex(text, r"(?m)^ *1\. .+\n *2\. ")
                self.assertNotIn("```json\n{\n  \"questions\"", text)

    def test_ask_and_todo_use_exact_kiro_text(self):
        text = self.text("skills/devkit-plan/SKILL.md")
        self.assertIn("a plain-text question with numbered options, then stop and wait for the answer",
                      text)
        exec_text = self.text("skills/devkit-exec/SKILL.md")
        self.assertIn("- [ ] Review - one fresh review agent + fixer", exec_text)
        self.assertIn("invoke_sub_agent tool", exec_text)
        self.assertIn('`name: "devkit-worker"`', exec_text)
        self.assertIn("/devkit-exec", text)
        self.assertIn("/devkit-...", self.text("references/routing.md"))
        self.assertNotIn("EnterWorktree", exec_text)
        self.assertNotIn("TaskCreate", exec_text)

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
        self.assertIn("`[open] <severity>: <file:line> - <description>`", text)
        self.assertIn("**Report open findings**", text)
        # The last iteration does not start the fixer for blocking findings: they stay open.
        self.assertIn("skip this item and item 7 when this is iteration 2", text)
        self.assertIn("[open] <severity>: <file:line> - <description>",
                      self.text("skills/devkit-exec/references/prompts/progress-file.md"))

    def test_exec_worker_briefs_name_the_worktree(self):
        """Kiro subagents start in the session workspace, not the worktree: every code
        subagent brief names the worktree path and the cd rule."""
        text = self.text("skills/devkit-exec/SKILL.md")
        self.assertIn('Work only in the git worktree WORKTREE_PATH. Your shell starts in another '
                      'folder: start every shell command with cd "WORKTREE_PATH" &&', text)
        self.assertIn("absolute paths under WORKTREE_PATH", text)
        self.assertIn("(task, review,\nfixer, CI fix)", text)
        self.assertIn("At its start, the worktree text", text)

    def test_learn_catch_up_runs_without_unhappy_records(self):
        claude = (Path(__file__).resolve().parents[2] / "plugins" / "devkit" / "skills" / "learn"
                  / "SKILL.md").read_text()
        self.assertIn('report "no new unhappy records" and skip the **Steps**, but still do the\n'
                      "catch-up: `R migrate --harness claude`, then the apply", claude)
        # migrate runs on every Claude learn run, not only when global.md is missing
        self.assertNotIn("only if ~/.devkit/rules/global.md does not exist", claude)
        self.assertIn("At the end of this job, run `R migrate --harness claude`", claude)
        self.assertNotIn('"no new unhappy records" and stop this job', claude)

    def test_agents_are_valid_json_with_static_model_and_skills(self):
        agents = sorted((self.out / "agents").glob("*.json"))
        self.assertEqual([a.name for a in agents],
                         ["devkit-external-plan-review.json", "devkit-plan-review.json",
                          "devkit-worker.json"])
        for path in agents:
            with self.subTest(agent=path.name):
                data = json.loads(path.read_text())
                self.assertEqual(path.stem, data["name"])
                self.assertIn("skill://~/.kiro/skills/devkit-*/SKILL.md", data["resources"])
                self.assertTrue(data["prompt"].strip())
        worker = json.loads((self.out / "agents/devkit-worker.json").read_text())
        self.assertEqual(worker["model"], "claude-sonnet-5.5")
        self.assertEqual(worker["tools"], ["*"])
        review = json.loads((self.out / "agents/devkit-plan-review.json").read_text())
        self.assertEqual(review["tools"], ["read", "shell"])
        self.assertEqual(review["model"], "claude-opus-5.5")

    def test_hooks_file_commands_exist(self):
        data = json.loads(self.text("hooks/devkit.json"))
        self.assertEqual(data["version"], "v1")
        triggers = {h["trigger"] for h in data["hooks"]}
        self.assertEqual(triggers, {"SessionStart", "UserPromptSubmit", "PreToolUse"})
        # the project rules hook has no matcher: Kiro runs it for every tool
        (pre,) = [h for h in data["hooks"] if h["trigger"] == "PreToolUse"]
        self.assertNotIn("matcher", pre)
        self.assertIn("/devkit/hooks/project_rules_hook.py", pre["action"]["command"])
        for hook in data["hooks"]:
            command = hook["action"]["command"]
            self.assertIn("--harness kiro", command)
            self.assertTrue(command.startswith('python3 "${KIRO_HOME:-$HOME/.kiro}/devkit/hooks/'))
            for devkit, rel in ROOT_REF.findall(command):
                with self.subTest(hook=hook["name"], ref=rel):
                    self.assertTrue((self.out / rel.split('"')[0]).is_file())

    def test_layout_every_referenced_path_exists(self):
        """Each ${KIRO_HOME:-$HOME/.kiro}/devkit/... or .../skills/devkit-x/... path in a
        skill, agent or reference points to a file of the output (installed layout)."""
        count = 0
        for path in self.files():
            try:
                text = path.read_text()
            except UnicodeDecodeError:
                continue
            for devkit, rel in ROOT_REF.findall(text):
                rel = rel.rstrip(".,:;)`'\"")
                if rel == "devkit":                      # the install root itself
                    continue
                if "*" in rel or rel.endswith("/"):
                    folder = rel.split("*")[0].rstrip("/")
                    target = self.out / folder
                    ok = target.exists()
                else:
                    ok = (self.out / rel).exists()
                count += 1
                with self.subTest(file=str(path.relative_to(self.out)), ref=rel):
                    self.assertTrue(ok)
        self.assertGreater(count, 20)

    def test_exec_does_not_write_workspace_roots_for_worktrees(self):
        """The project rules hook covers worktrees and subfolders; exec no longer writes
        workspace-roots files for worktree paths (they stayed after the worktree was gone)."""
        text = self.text("skills/devkit-exec/SKILL.md")
        self.assertNotIn("--harness kiro --scope project", text)
        self.assertNotIn("workspace-roots", text)
        self.assertIn("project_rules_hook.py", text)

    def test_session_guide_assets_exist(self):
        self.assertTrue((self.out / "references/routing.md").is_file())
        for script in ("session_guide.py", "jev_prompt.py", "jev_router.py", "rules.py",
                       "project_rules_hook.py",
                       "sessions.py", "harness_io.py", "devkitlib.py"):
            self.assertTrue((self.out / "hooks" / script).is_file(), script)
        self.assertFalse((self.out / "hooks/tests").exists())

    def test_worker_is_only_in_kiro(self):
        self.assertTrue((self.out / "agents/devkit-worker.json").is_file())
        claude = REPO / "plugins/devkit/agents"
        self.assertFalse((claude / "worker.md").exists())


if __name__ == "__main__":
    unittest.main()

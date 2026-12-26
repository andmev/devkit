"""The PreToolUse guard of the sessions that things-start opens."""
import importlib.util
import json
import os
import subprocess
import sys
import time
import unittest

from tests import helpers
from tests.helpers import git, make_repo, tempdir

GUARD = os.path.join(helpers.ROOT, "plugins", "devkit-things", "hooks", "guard.py")
spec = importlib.util.spec_from_file_location("things_guard", GUARD)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

PROJECTS = {
    "A": {"repo": "github.com/o/pr", "path": "/r", "delivery": "pr"},
    "B": {"repo": "github.com/o/local", "path": "/l", "delivery": "local"},
    "C": {"repo": "github.com/o/dev", "path": "/d", "delivery": "develop"},
}


def verdict(command, repo="pr", branch="claude/things-x", tool="Bash"):
    event = {"tool_name": tool, "tool_input": {"command": command}, "cwd": "/work"}
    got = guard.decide(event, PROJECTS, lambda folder: ("github.com/o/" + repo, branch))
    return got[0] if got else None


class GuardTest(unittest.TestCase):
    def check(self, want, commands, **kw):
        for c in commands:
            with self.subTest(command=c):
                self.assertEqual(verdict(c, **kw), want)

    def test_push_denied(self):
        self.check("deny", [
            "git push origin main", "git push origin HEAD:main", "git push origin x:refs/heads/master",
            "git push origin develop", "git push -f", "git push -uf origin x", "git push --force-with-lease",
            "git push --force-with-lease=x origin x", "git push origin +x", "git push origin :x",
            "git push --delete origin x", "git push --all", "git push --mirror", "git push --tags",
            "git -C /r push origin main", "git -c a=b push origin main", "cd a && git push origin main",
            "true; git push origin main", "true\ngit push origin main", "(git push origin main)",
            "FOO=1 git push origin main", "/usr/bin/git push origin main", "timeout 9 git push origin main",
            "time git push origin main", "for b in x; do git push origin main; done", "{ git push origin main; }",
            "git push origin x main", "git push -o ci.skip origin main", "git push >/dev/null origin main",
            "git push origin \\\n  main"])

    def test_nested_commands_denied(self):
        self.check("deny", [
            'bash -c "git push origin main"', "sh -c 'cd x && gh pr merge 5'", 'eval "git push -f"',
            'echo "$(git push origin main)"', "echo $(git push origin main)", "echo `git push origin main`"])

    def test_unbalanced_quotes_are_still_checked(self):
        self.check("deny", ["cat <<E\ndon't\nE\ngit push origin main"])

    def test_bare_push_uses_the_current_branch(self):
        self.check(None, ["git push", "git push origin", "git push -u origin HEAD", "git push origin 2>&1"])
        self.check("deny", ["git push", "git push origin", "git push origin HEAD", "git push origin 2>&1"],
                   branch="main")
        self.check("deny", ["git push"], branch="")

    def test_merge_release_and_deploy_denied(self):
        self.check("deny", [
            "gh pr merge 5", "gh -R o/r pr merge 5 --squash", "gh api -X PUT repos/o/r/pulls/5/merge",
            "gh api graphql -f query='mutation{mergePullRequest(input:{})}'", "gh workflow run x",
            "gh release create v1", "npx wrangler deploy", "npx wrangler@4 deploy --env dev",
            "wrangler versions deploy", "wrangler pages deploy dist", "wrangler rollback", "cf deploy",
            "npm run deploy:dev", "npm --prefix a run deploy", "pnpm deploy:main", "yarn deploy", "make deploy",
            "node scripts/deploy-prod.mjs", "./scripts/deploy.sh", "bash scripts/deploy.sh"])

    def test_normal_work_allowed(self):
        self.check(None, [
            "git push -u origin claude/things-x", 'git commit -m "git push origin main"',
            "git commit -m 'deploy: fix'", "gh pr create --draft --title 'merge main'", "gh pr view 5",
            "git status", "npm run guard:deploy -- --env dev", "npm test", "cat scripts/deploy-dev.mjs",
            "wrangler deploy --dry-run", "wrangler deployments list", "git log main..HEAD", "", "ls"])

    def test_text_is_not_a_command(self):
        # Commit messages and PR bodies in the forms that Claude Code writes.
        body = ("## Test\n- [ ] Run `npm run deploy:dev` after the merge, don't do it now\n"
                "It denies `gh pr merge` and `git push --force` (see scripts/deploy-preview.mjs)\n"
                "scripts/deploy-preview.mjs now checks the name\ngit push origin main\n")
        self.check(None, [
            "gh pr create --draft --title \"x\" --body \"$(cat <<'EOF'\n%sEOF\n)\"" % body,
            "git commit -m \"$(cat <<'EOF'\n%sEOF\n)\"" % body,
            "git commit -m \"$(cat <<'EOF'\n%sEOF\n)\" && git push -u origin HEAD" % body,
            "git commit -F - <<'EOF'\n%sEOF" % body, "cat > notes.md <<'EOF'\n%sEOF\nls" % body,
            "cat <<-\\EOF > a\n%s\tEOF\nls" % body,
            "gh pr create --body 'Run `npm run deploy` and $(git push origin main)'",
            'gh pr create --body "Run \\`npm run deploy\\` later"', "git commit -m 'a\ngit push origin main\nb'",
            "echo git push origin main", "ls # git push origin main", "grep -rn 'gh pr merge' .",
            "rg gh pr merge", "printf '%s' deploy"])
        self.check(None, ["git commit -m \"$(cat <<'EOF'\nThe `git push origin HEAD` in CI now retries\nEOF\n)\""],
                   repo="local")

    def test_commands_after_and_inside_heredocs(self):
        self.check("deny", [
            "cat <<'EOF' > a\nx\nEOF\ngit push origin main", "cat <<EOF\n$(git push origin main)\nEOF",
            "cat <<EOF\n`gh pr merge 5`\nEOF", "bash <<'EOF'\ngit push origin main\nEOF",
            "bash <<< 'git push origin main'", "cat <<'A' <<'B'\nx\nA\ny\nB\ngh pr merge 5",
            "git commit -m \"$(cat <<'EOF'\nx\nEOF\n)\" && git push origin main",
            'echo "${X:-$(git push origin main)}"', "diff <(git push origin main) x",
            "echo 'git push origin main' | sh", "ssh host 'git push origin main'",
            "case x in a) git push origin main;; esac", "f() { git push origin main; }; f",
            "cat <<EOF\ngit push origin main", "find . -exec git push origin main \\;",
            "x=$(( 1 + 2 )); git push origin main", "cat <<EOF | bash\ngit push origin main\nEOF"])

    def test_branch_change_in_the_same_command(self):
        self.check("deny", [
            "git checkout main && git pull && git merge --no-ff claude/things-x && git push",
            "git switch develop && git merge --ff-only claude/things-x && git push",
            "git checkout -q main; git push origin HEAD", "git checkout - && git push",
            "git checkout --track origin/develop && git push", "git checkout -B main && git push",
            "git branch -M main && git push -u origin HEAD", "git checkout --detach && git push",
            "(git checkout main && ls); git push", "bash -c 'git checkout main' && git push",
            "git checkout -b x && git checkout main && git push", "gh pr checkout 5 && git push"])
        self.check(None, [
            "git checkout -b fix/x && git push -u origin HEAD", "git switch -c fix/x origin/main && git push",
            "git checkout -- main && git push", "git checkout main -- a.txt && git push",
            "git checkout main && git pull && git checkout -b fix/y && git push", "git checkout package.json && git push"])

    def test_folder_with_expansion(self):
        self.check(None, [
            'cd "$(git rev-parse --show-toplevel)" && git push -u origin HEAD', "R=/path; cd $R && git push",
            'git -C "$PWD" push', "(cd /tmp && ls); git push", 'cd "$(pwd)" && git push', "cd ${PWD}/a && git push"])
        got = guard.decide({"tool_name": "Bash", "tool_input": {"command": "cd $NOPE && git push"}, "cwd": "/"},
                           PROJECTS, lambda folder: ("github.com/o/pr", "x"))
        self.assertEqual(got[0], "deny")
        self.assertIn("literal", got[1])

    def test_branch_name_with_expansion(self):
        self.check(None, [
            "git push -u origin $(git branch --show-current)", 'git push -u origin "$(git rev-parse --abbrev-ref HEAD)"',
            "B=$(git branch --show-current); git push -u origin \"$B\"", "B=fix/x && git push origin ${B}"])
        self.check("deny", [
            "git push origin HEAD:$BASE", "B=main; git push origin $B", "export B=main; git push origin HEAD:$B",
            "git push origin $(git branch --show-current):main", "git push origin 'refs/heads/*:refs/heads/*'",
            "git push origin HEAD:heads/main", "git push --repo=origin main", "echo main | xargs -I{} git push origin {}"])
        self.check("deny", ["git push -u origin $(git branch --show-current)"], branch="main")

    def test_tags_and_other_merge_forms_denied(self):
        self.check("deny", [
            "git push origin v1.0.0", "git push origin 2.3", "git push origin tag nice", "git push origin refs/tags/x",
            "gh pr -R o/r merge 5", "gh pr --repo o/r merge 5", "gh api -X PATCH repos/o/r/git/refs/heads/main -f sha=x",
            "gh api -XPUT repos/o/r/pulls/5/merge", "gh api --method=POST repos/o/r/merges -f base=main",
            "gh api -X POST repos/o/r/actions/workflows/deploy-dev.yml/dispatches -f ref=develop",
            "gh api repos/o/r/releases -f tag_name=v1"])
        self.check(None, ["gh api repos/o/r/pulls/5", "gh api repos/o/r/releases", "gh api repos/o/r/git/refs/heads/main"])

    def test_more_deploy_forms_denied(self):
        self.check("deny", [
            "pnpm --filter web deploy:dev", "npm run --workspace a deploy:dev", "npm run -w a deploy",
            "npm run --prefix a deploy:dev", "yarn workspace a deploy", "npm run-script deploy", "node --run deploy",
            "npm run build:deploy", "npm run deploy-prod", "turbo run deploy", "source deploy.sh", ". ./deploy.sh",
            "time ./deploy.sh", "timeout 60 ./scripts/deploy.sh", "bash scripts/release.sh", "npx vercel --prod",
            "npm publish", "npm test && npm run deploy", "CI=1 npm run deploy"])

    def test_harmless_deploy_words_allowed(self):
        self.check(None, [
            "node --check scripts/deploy-prod.mjs", "bash -n scripts/deploy.sh",
            "node --test scripts/deploy-preview.test.mjs", "npx vitest run scripts/deploy-preview.test.mjs",
            "npx wrangler deploy --help", "make -n deploy", "npm run release-notes", "npm run deploy-check",
            "gh pr merge --help", "npm run test -- deploy", "npm install release", "chmod +x scripts/deploy.sh",
            "git add scripts/deploy.sh", "git push --dry-run origin main", "npx prettier --check scripts/deploy.mjs",
            "node scripts/deploy-preview.mjs --dry-run", "npm run deploy:preview -- --dry-run", "find . -name deploy.sh",
            "pnpm vitest run deploy", "command -v gh git", "npm run lint && node scripts/a.mjs --only deploy"])

    def test_long_text_is_fast(self):
        text = "- `a` (b) \"c\" 'd' $(e)\n" * 6000
        t = time.time()
        self.check(None, ["gh pr create --body \"$(cat <<'EOF'\n%sEOF\n)\"" % text])
        self.check(None, ["cat <<EOF\n%s\nEOF" % text])
        self.assertLess(time.time() - t, 5)

    def test_monitor_is_checked_like_bash(self):
        self.check("deny", ["git push origin main"], tool="Monitor")

    def test_local_delivery_denies_every_push(self):
        for repo in ("local", "unknown"):
            self.check("deny", ["git push", "git push origin claude/things-x", "gh pr create --draft"], repo=repo)
            self.check(None, ["git commit -m x", "npm test"], repo=repo)

    def test_develop_delivery_asks_for_develop_only(self):
        self.check("ask", ["git push origin HEAD:develop", "git push origin x:refs/heads/develop"], repo="dev")
        self.check("deny", ["git push", "git push origin claude/things-x", "git push origin main",
                            "git push -f origin HEAD:develop", "gh pr create --draft",
                            "git push origin HEAD:develop && git push origin main"], repo="dev")

    def test_folder_of_the_push_decides(self):
        seen = []

        def info(folder):
            seen.append(folder)
            return "github.com/o/pr", "x"
        for c in ("git push", "cd sub && git push", "git -C /abs push"):
            guard.decide({"tool_name": "Bash", "tool_input": {"command": c}, "cwd": "/work"}, PROJECTS, info)
        self.assertEqual(seen, ["/work", "/work/sub", "/abs"])

    def things(self, name, **tool_input):
        got = guard.decide({"tool_name": name, "tool_input": tool_input, "cwd": "/"}, PROJECTS, None)
        return got[0] if got else None

    def test_things_tools(self):
        for prefix in ("mcp__things__", "mcp__Things___"):
            with self.subTest(prefix=prefix):
                self.assertEqual(self.things(prefix + "DeleteItems", items=[]), "deny")
                for key, value in (("completed", True), ("canceled", True), ("trashed", True),
                                   ("archived", True), ("completion-date", "2026-12-26T10:00:00Z")):
                    item = {"type": "to-do", "operation": "update", "id": "x", "attributes": {key: value}}
                    self.assertEqual(self.things(prefix + "CreateOrUpdateItems", items=[item]), "deny", key)
                note = {"type": "to-do", "operation": "update", "id": "x",
                        "attributes": {"append-notes": "completed", "completed": False}}
                self.assertIsNone(self.things(prefix + "CreateOrUpdateItems", items=[note]))
                self.assertIsNone(self.things(prefix + "FindItems", ids=["x"]))

    def test_repo_key(self):
        for url in ("git@github.com:O/r.git", "https://u:t@GitHub.com/O/r.git", "ssh://git@github.com:22/O/r",
                    "https://github.com/O/r/"):
            self.assertEqual(guard.repo_key(url), "github.com/O/r", url)
        self.assertEqual(guard.repo_key(""), "")


class GuardProcessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempdir(self)
        self.repo = make_repo(self.tmp, remote="git@github.com:O/Pr.git")
        git(self.repo, "checkout", "-q", "-b", "work")

    def run_guard(self, text, projects=PROJECTS):
        if projects is not None:
            with open(os.path.join(self.tmp, "things.json"), "w") as f:
                json.dump({"projects": projects}, f)
        env = dict(os.environ, DEVKIT_HOME=self.tmp)
        return subprocess.run([sys.executable, GUARD], input=text, env=env, capture_output=True, text=True,
                              timeout=20)

    def event(self, command):
        return json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": self.repo})

    def test_allowed_prints_nothing(self):
        p = self.run_guard(self.event("git push"))
        self.assertEqual((p.returncode, p.stdout), (0, ""), p.stderr)

    def test_deny_output(self):
        p = self.run_guard(self.event("git push origin main"))
        out = json.loads(p.stdout)["hookSpecificOutput"]
        self.assertEqual((out["hookEventName"], out["permissionDecision"]), ("PreToolUse", "deny"))
        self.assertIn("main", out["permissionDecisionReason"])

    def test_no_projects_file_denies_push(self):
        p = self.run_guard(self.event("git push"), projects=None)
        self.assertEqual(json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_broken_input_fails(self):
        # onFailure: "block" in the settings file turns this failure into a block.
        self.assertNotEqual(self.run_guard("{broken").returncode, 0)


if __name__ == "__main__":
    unittest.main()

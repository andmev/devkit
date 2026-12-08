"""Tests of the devkit-cloudflare guard hook.

Source: plugins/cloudflare-stack/hooks/tests/test_red_list_cf.py in andmev/dev-kit @ 74e6faf (local repo).
Changed: reason text is the devkit text; removed BothHooksTest (loaded another plugin) and
HooksFilesTest (read the Codex files); added cases for rollback, secrets, Pages secrets, --env/-e, bad stdin;
added tests of this plugin's own hooks.json and of the rule that the hook never prints "allow".
Added cases for --profile, the Pages deploy aliases, Pages production branches, wrappers and
wrangler outside a command position; line continuations, unresolved and empty targets, shell
keywords, repeated flags and `--` outside execution wrappers. Fail-safe design: comments,
redirections before wrangler, prefix commands, unknown options before the subcommand, quoted
operators and pipes into a shell are denied as unreadable; `delete` as an option value passes.

Run from the repository root: python3 -m unittest discover -s plugins/devkit-cloudflare/hooks/tests -v
"""
import json
import os
import subprocess
import sys
import unittest

HOOKS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HOOKS)
import red_list_cf  # noqa: E402

SCRIPT = os.path.join(HOOKS, "red_list_cf.py")


def event(command, cwd="/tmp"):
    return {"tool_name": "Bash", "cwd": cwd, "tool_input": {"command": command}}


def is_deny(out):
    hso = (out or {}).get("hookSpecificOutput") or {}
    return (hso.get("permissionDecision") == "deny"
            and "needs the user's yes in chat" in hso.get("permissionDecisionReason", ""))


class RedListCfTest(unittest.TestCase):
    def run_hook(self, command):
        return red_list_cf.decide(event(command))

    def assert_deny(self, cmd):
        self.assertTrue(is_deny(self.run_hook(cmd)), "expected deny: %s" % cmd)

    def assert_allow(self, cmd):
        self.assertEqual(self.run_hook(cmd), {}, "expected allow: %s" % cmd)

    def test_deny(self):
        for cmd in ["wrangler deploy", "npx wrangler deploy --env production", "npx wrangler deploy -e prod",
                    "wrangler publish", "wrangler versions deploy", "wrangler pages deploy dist",
                    "wrangler pages deploy dist --branch main",
                    "wrangler d1 execute DB --remote --env production --command 'select 1'",
                    "wrangler d1 migrations apply DB --remote", "wrangler delete",
                    "wrangler d1 delete DB", "wrangler kv namespace delete --namespace-id abc",
                    "wrangler r2 bucket delete my-bucket", "wrangler deploy --env main",
                    "wrangler deploy --env shop-prod", "wrangler d1 migrations apply DB --remote --env prod_eu",
                    "bash -c 'npx wrangler deploy'", "eval wrangler deploy", "CI=1 timeout 60 wrangler deploy",
                    "npm ci && npx wrangler deploy --env production"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)

    def test_allow(self):
        for cmd in ["wrangler deploy --env dev", "wrangler deploy --env=staging",
                    "wrangler pages deploy dist --branch preview",
                    "wrangler d1 execute DB --local --command 'select 1'",
                    "wrangler d1 migrations apply DB --remote --env dev", "wrangler tail --env dev",
                    "wrangler secret put KEY --env dev", "git commit -m 'wrangler deploy'",
                    "git push origin main", "rm -rf /", "ls -la"]:
            with self.subTest(cmd=cmd):
                self.assert_allow(cmd)

    def test_env_forms(self):
        self.assert_allow("npx wrangler deploy --env dev")
        self.assert_allow("npx wrangler deploy -e dev")
        self.assert_deny("npx wrangler deploy --env prod")
        self.assert_deny("npx wrangler deploy")
        self.assert_allow("npx wrangler d1 migrations apply DB --env dev --remote")
        self.assert_deny("npx wrangler d1 migrations apply DB --env prod --remote")

    def test_rollback(self):
        self.assert_deny("wrangler rollback")
        self.assert_deny("npx wrangler rollback --env prod")
        self.assert_allow("wrangler rollback --env dev")

    def test_secrets(self):
        for cmd in ["wrangler secret put X", "wrangler secret delete X", "wrangler secret bulk secrets.json",
                    "wrangler secret put X --env prod", "wrangler secret put X -e production",
                    "wrangler versions secret put X", "npx wrangler secret put X"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)
        for cmd in ["wrangler secret put X --env dev", "wrangler secret put X -e dev",
                    "wrangler secret delete X --env dev", "wrangler secret bulk f.json --env=staging",
                    "wrangler secret list", "wrangler secret list --env prod"]:
            with self.subTest(cmd=cmd):
                self.assert_allow(cmd)

    def test_pages_secrets(self):
        for cmd in ["wrangler pages secret put X", "wrangler pages secret delete X",
                    "wrangler pages secret bulk f.json --project-name app",
                    "wrangler pages secret put X --env production", "pnpm wrangler pages secret put X -e=production",
                    "npx wrangler pages secret put X --env dev"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)
        for cmd in ["wrangler pages secret put X --env preview", "wrangler pages secret delete X --env=preview",
                    "wrangler pages secret bulk f.json -e preview", "wrangler pages secret list"]:
            with self.subTest(cmd=cmd):
                self.assert_allow(cmd)

    def test_versions_deploy(self):
        self.assert_deny("wrangler versions deploy")
        self.assert_deny("wrangler versions deploy --env prod")
        self.assert_allow("wrangler versions deploy --env dev")

    def test_deny_shell_flag_group_with_c(self):
        for cmd in ['bash -lc "wrangler deploy"', "sh -ec 'wrangler deploy'", "zsh -xc 'wrangler deploy'",
                    "bash -l -c 'wrangler deploy'"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)
        # Fail-safe: the guard does not read into `sh -c`; it denies the unreadable form.
        self.assert_deny("bash -lc 'wrangler deploy --env dev'")

    def test_deny_global_options_before_subcommand(self):
        for cmd in ["wrangler --config infra/main/wrangler.json deploy",
                    "wrangler -c x d1 migrations apply DB --remote",
                    "wrangler --config=x.json deploy", "wrangler --cwd apps/api deploy",
                    "wrangler --env-file .env.prod deploy", "wrangler --experimental-json-config deploy",
                    "wrangler -c x versions deploy", "wrangler -c x pages deploy dist"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)
        self.assert_allow("wrangler --config infra/dev/wrangler.json deploy --env dev")
        self.assert_allow("wrangler -c x d1 execute DB --local --command 'select 1'")

    def test_profile_option(self):
        for cmd in ["wrangler --profile corp deploy", "npx wrangler --profile corp deploy",
                    "wrangler --profile=corp deploy", "wrangler --profile corp d1 migrations apply DB --remote",
                    "wrangler --profile corp versions deploy"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)
        self.assert_allow("wrangler --profile corp deploy --env dev")

    def test_pages_deploy_aliases(self):
        for cmd in ["wrangler pages publish dist", "wrangler pages deployment create dist",
                    "npx wrangler pages publish dist --branch main",
                    "wrangler pages deployment create dist --branch production"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)
        self.assert_allow("wrangler pages publish dist --branch preview")
        self.assert_allow("wrangler pages deployment create dist --branch feature-x")
        self.assert_allow("wrangler pages deployment list")

    def test_pages_production_branch_names(self):
        for branch in ["main", "master", "production", "prod", "Main"]:
            with self.subTest(branch=branch):
                self.assert_deny("wrangler pages deploy dist --branch %s" % branch)
                self.assert_deny("wrangler pages deploy dist --branch=%s" % branch)

    def test_wrangler_only_in_command_position(self):
        for cmd in ["echo wrangler deploy", "echo 'npx wrangler deploy'", "grep -r 'wrangler deploy' docs",
                    "printf '%s' wrangler deploy", "cat wrangler.jsonc", "pnpm add -D wrangler",
                    "npm run build", "git log -- wrangler deploy"]:
            with self.subTest(cmd=cmd):
                self.assert_allow(cmd)

    def test_wrappers_still_deny(self):
        for cmd in ["pnpm wrangler deploy", "pnpm exec wrangler deploy", "pnpm --filter api exec wrangler deploy",
                    "pnpm -C apps/api wrangler deploy", "yarn wrangler deploy", "yarn dlx wrangler deploy",
                    "yarn workspace api wrangler deploy", "bunx wrangler deploy", "bun x wrangler deploy",
                    "npm exec wrangler deploy", "npm exec -- wrangler deploy", "npx --yes wrangler deploy",
                    "npx -p wrangler@4 wrangler deploy", "npx -c 'wrangler deploy'",
                    "sudo wrangler deploy", "sudo -u ci wrangler deploy", "sudo -E env A=1 npx wrangler deploy",
                    "env -i PATH=/bin wrangler deploy", "cross-env NODE_ENV=production wrangler deploy",
                    "sh -c 'npx wrangler deploy'", "dotenv -e .env -- wrangler deploy",
                    "doppler run -- npx wrangler deploy", "./node_modules/.bin/wrangler deploy",
                    "echo hi && wrangler deploy", "echo hi; npx wrangler pages publish dist"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)
        self.assert_allow("pnpm exec wrangler deploy --env dev")
        self.assert_allow("yarn wrangler tail --env dev")

    def test_deny_versioned_wrangler_package(self):
        for cmd in ["npx -y wrangler@4 deploy", "pnpm dlx wrangler@latest deploy", "bunx wrangler deploy",
                    "npx wrangler@4.20.0 d1 migrations apply DB --remote"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)
        self.assert_allow("npx -y wrangler@4 deploy --env dev")

    def test_deny_remote_with_value(self):
        self.assert_deny('wrangler d1 execute DB --remote=true --command "DELETE FROM orders"')
        self.assert_deny("wrangler d1 migrations apply DB --remote=1")
        self.assert_allow("wrangler d1 execute DB --remote=false --command 'select 1'")

    def test_line_continuation(self):
        self.assert_deny("wrangler d1 execute DB \\\n  --remote --command 'select 1'")
        self.assert_deny("npx wrangler d1 migrations apply DB \\\r\n  --remote")
        self.assert_allow("wrangler deploy \\\n  --env dev")
        self.assert_allow("npx wrangler d1 migrations apply DB \\\n  --remote \\\n  --env dev")

    def test_unresolved_target_denied(self):
        for cmd in ['wrangler deploy --env "$TARGET_ENV"', "wrangler deploy --env=$TARGET_ENV",
                    "wrangler deploy --env ${ENV:-dev}", "wrangler deploy --env $(cat env.txt)",
                    "wrangler deploy --env `cat env.txt`", "wrangler deploy --env 'dev*'",
                    'wrangler d1 migrations apply DB --remote --env "$E"',
                    'wrangler secret put KEY --env "$E"', 'wrangler rollback --env "$E"',
                    'wrangler pages deploy dist --branch "$TARGET_BRANCH"',
                    "wrangler pages deploy dist --branch=$(git branch --show-current)",
                    'wrangler pages secret put KEY --env "$E"',
                    "wrangler d1 execute DB --remote=$REMOTE --env prod"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)

    def test_empty_env_denied(self):
        for cmd in ['wrangler deploy --env "" --name prod-worker', "wrangler deploy --env ''",
                    'wrangler deploy --env=""', "wrangler deploy -e ''", "wrangler deploy --env --name x",
                    'wrangler d1 migrations apply DB --remote --env ""',
                    "wrangler pages deploy dist --branch ''"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)

    def test_shell_keywords_are_prefixes(self):
        for cmd in ["if true; then wrangler deploy; fi", "if wrangler deploy; then echo ok; fi",
                    "if false; then :; else npx wrangler deploy; fi",
                    "if a; then :; elif b; then wrangler deploy; fi",
                    "for i in 1 2; do wrangler deploy; done", "while true; do wrangler deploy; done",
                    "until wrangler deploy; do sleep 1; done", "{ wrangler deploy; }",
                    "( wrangler deploy )", "! wrangler deploy", "time -p wrangler deploy",
                    "case $x in prod) wrangler deploy;; esac"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)
        self.assert_allow("if true; then wrangler deploy --env dev; fi")

    def test_repeated_flags(self):
        self.assert_deny("wrangler d1 execute DB --remote=false --remote --command 'select 1'")
        self.assert_deny("wrangler d1 execute DB --remote=false --remote=true")
        self.assert_deny("wrangler d1 execute DB --no-remote --remote")
        self.assert_allow("wrangler d1 execute DB --remote --remote=false --command 'select 1'")
        self.assert_allow("wrangler d1 execute DB --remote false --command 'select 1'")
        self.assert_allow("wrangler d1 execute DB --remote --no-remote")
        # A repeated string option is an array in yargs: every value must be safe.
        self.assert_deny("wrangler deploy --env dev --env production")
        self.assert_deny("wrangler deploy --env production --env dev")
        self.assert_deny("wrangler pages deploy dist --branch preview --branch main")
        self.assert_allow("wrangler deploy --env dev -e staging")

    def test_double_dash_only_for_exec_wrappers(self):
        for cmd in ["printf -- wrangler deploy", "echo -- wrangler deploy", "grep -- 'wrangler deploy' x"]:
            with self.subTest(cmd=cmd):
                self.assert_allow(cmd)
        # Fail-safe: a runner that starts another program before wrangler is unreadable.
        for cmd in ["pnpm exec echo -- wrangler deploy", "npx cowsay -- wrangler deploy"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)
        for cmd in ["dotenv -e .env -- wrangler deploy", "doppler run -- npx wrangler deploy",
                    "op run --env-file .env -- wrangler deploy", "infisical run -- wrangler deploy",
                    "npm exec -- wrangler deploy", "npx -- wrangler deploy"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)

    def test_deny_time_travel_restore(self):
        for cmd in ["wrangler d1 time-travel restore DB --env main",
                    "wrangler d1 time-travel restore DB --remote",
                    "wrangler d1 time-travel restore DB --bookmark abc",
                    "wrangler d1 time-travel restore DB --env dev"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)
        self.assert_allow("wrangler d1 time-travel info DB --env dev")

    def test_review3_bypasses_denied(self):
        for cmd in ["wrangler deploy # --env dev", "wrangler deploy --env dev #x",
                    "wrangler pages --branch main deploy dist", "wrangler pages --foo main deploy dist",
                    "command -- wrangler deploy", "command wrangler deploy --env dev",
                    "env -u NO_COLOR wrangler deploy", "env -u NO_COLOR wrangler deploy --env dev",
                    "2>/dev/null wrangler deploy", "2>/dev/null wrangler deploy --env dev",
                    "> log wrangler deploy --env dev", "npx 2>/dev/null wrangler deploy --env dev",
                    "CI=1 wrangler deploy --env dev", "npx wr''angler deploy", "npx w\\rangler deploy",
                    "echo 'wrangler deploy' | sh", "echo wrangler deploy > d.sh",
                    "echo $(wrangler deploy)", "wrangler deploy --env dev && wrangler deploy --env staging",
                    "wrangler d1 execute DB ';' --remote", "wrangler d1 execute DB \\; --remote",
                    "wrangler deploy --env dev -- --env prod", "npx --package x wrangler deploy --env dev"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)

    def test_plain_forms_pass(self):
        for cmd in ["wrangler deploy --name delete --env dev", "npx wrangler deploy --env dev",
                    "pnpm wrangler d1 migrations apply DB --env dev --remote",
                    "wrangler pages --branch preview deploy dist", "wrangler --env dev deploy",
                    "wrangler deploy --env dev 2>&1 | tee deploy.log", "npm run build && npx wrangler deploy --env dev",
                    "bun x wrangler deploy --env dev", "npm exec -- wrangler deploy --env dev",
                    "wrangler d1 execute DB --remote --env dev --command 'select 1; select 2'",
                    "wrangler d1 execute DB --remote --env dev --command 'select 1' && echo 'done'",
                    "cat wrangler.toml | grep deploy", "git show HEAD -- wrangler.toml | grep pages"]:
            with self.subTest(cmd=cmd):
                self.assert_allow(cmd)

    def test_delete_only_for_deletion_commands(self):
        for cmd in ["wrangler queues delete q", "wrangler pages project delete app",
                    "wrangler versions secret delete X", "wrangler kv key delete k --namespace-id abc",
                    "wrangler r2 object delete bucket/key", "wrangler hyperdrive delete id",
                    "wrangler r2 bucket cors delete b", "wrangler pages deployment delete id"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)
        for cmd in ["wrangler deploy --name delete --env dev", "wrangler secret delete X --env dev",
                    "wrangler d1 execute delete --remote --env dev", "wrangler pages deploy delete --branch feat"]:
            with self.subTest(cmd=cmd):
                self.assert_allow(cmd)

    def test_review4_escapes_and_exec_tools_denied(self):
        for cmd in ["sed -n '1e wrangler deploy' README.md", "wrangler $'depl\\x6fy'",
                    "npx wrangler $'deploy' --env dev", 'wrangler $"deploy" --env dev',
                    "wrangler depl\\oy", "npx wrangler deploy --env d\\ev",
                    'wrangler "depl\\oy" --env dev', "wrang$'l'er deploy",
                    "rg --pre ./x wrangler deploy", "less '+!wrangler deploy' f",
                    "grep wrangler\\.toml -r ."]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)
        for cmd in ["npx wrangler deploy --env dev", "echo wrangler deploy",
                    "grep -r 'wrangler\\.toml' .", "git log -- wrangler.toml"]:
            with self.subTest(cmd=cmd):
                self.assert_allow(cmd)

    def test_unreadable_reason(self):
        hso = self.run_hook("wrangler deploy # --env dev")["hookSpecificOutput"]
        self.assertIn("cannot read this command; run it in a plain form", hso["permissionDecisionReason"])

    def test_other_tool_ignored(self):
        self.assertEqual(red_list_cf.decide({"tool_name": "Read", "tool_input": {"command": "wrangler deploy"}}), {})

    def test_process_output_and_exit(self):
        p = subprocess.run([sys.executable, SCRIPT], input=json.dumps(event("wrangler deploy")),
                           capture_output=True, text=True, timeout=5)
        self.assertEqual(p.returncode, 0)
        self.assertTrue(is_deny(json.loads(p.stdout)))

    def test_broken_stdin_prints_nothing(self):
        for bad in ["not json", "", "[1, 2]", "null"]:
            with self.subTest(stdin=bad):
                p = subprocess.run([sys.executable, SCRIPT], input=bad, capture_output=True, text=True, timeout=5)
                self.assertEqual((p.returncode, p.stdout), (0, ""))

    def test_never_prints_allow(self):
        cmds = ["wrangler deploy", "wrangler deploy --env dev", "ls", "wrangler secret put X --env dev",
                "wrangler rollback", "wrangler pages deploy dist --branch preview", ""]
        for cmd in cmds:
            with self.subTest(cmd=cmd):
                out = self.run_hook(cmd)
                decision = (out.get("hookSpecificOutput") or {}).get("permissionDecision")
                self.assertIn(decision, (None, "deny", "ask"))
                self.assertNotIn('"allow"', json.dumps(out))
        with open(SCRIPT) as f:
            self.assertNotIn('"allow"', f.read().replace('never prints "allow"', ""))


class HooksFileTest(unittest.TestCase):
    def test_only_pretooluse_on_bash(self):
        with open(os.path.join(HOOKS, "hooks.json")) as f:
            data = json.load(f)
        self.assertEqual(list(data["hooks"]), ["PreToolUse"])
        group = data["hooks"]["PreToolUse"][0]
        self.assertEqual(group["matcher"], "Bash")
        self.assertEqual(group["hooks"][0]["command"], 'python3 "${CLAUDE_PLUGIN_ROOT}/hooks/red_list_cf.py"')


if __name__ == "__main__":
    unittest.main()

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
Added PackageScriptTest (deploys behind npm/pnpm/yarn/bun scripts and local script files) and
DynamicNameTest (a command name built at run time).

Run from the repository root: python3 -m unittest discover -s plugins/devkit-cloudflare/hooks/tests -v
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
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
                    "command -- wrangler deploy", "command wrangler deploy --env prod",
                    "env -u NO_COLOR wrangler deploy", "env -S 'wrangler deploy' --env prod",
                    "2>/dev/null wrangler deploy", "2>/dev/null wrangler deploy --env main",
                    "> log wrangler deploy", "npx 2>/dev/null wrangler deploy --env production",
                    "CI=1 wrangler deploy", "npx wr''angler deploy", "npx w\\rangler deploy",
                    "echo 'wrangler deploy' | sh", "echo wrangler deploy > d.sh",
                    "echo $(wrangler deploy)", "wrangler deploy --env dev && wrangler deploy --env staging",
                    "wrangler d1 execute DB ';' --remote", "wrangler d1 execute DB \\; --remote",
                    "wrangler deploy --env dev -- --env prod", "npx --package x wrangler deploy --env dev"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)

    def test_shared_analyzer_reads_wrappers_and_redirections(self):
        # The shared shell analyzer (shell_analyze.py) reads these forms as bash does, so a
        # non-production target passes (before 2026-12-08 the strict shape denied them).
        for cmd in ["command wrangler deploy --env dev", "env -S 'wrangler deploy' --env dev",
                    "2>/dev/null wrangler deploy --env dev", "> log wrangler deploy --env dev",
                    "npx 2>/dev/null wrangler deploy --env dev", "env -S 'wrangler deploy --env dev'",
                    "if true; then wrangler deploy --env dev; fi"]:
            with self.subTest(cmd=cmd):
                self.assert_allow(cmd)

    def test_env_prefixes(self):
        # NAME=value words and env loaders before wrangler are skipped; CLOUDFLARE_ENV counts as
        # --env when there is no --env (--env wins). Docs:
        # https://developers.cloudflare.com/workers/wrangler/system-environment-variables/
        for cmd in ["CI=1 wrangler deploy --env dev", "env -u NO_COLOR wrangler deploy --env dev",
                    "CLOUDFLARE_ENV=dev wrangler deploy --env dev", "CLOUDFLARE_ENV=staging wrangler deploy",
                    "CLOUDFLARE_ENV=production wrangler deploy --env dev",
                    "env CLOUDFLARE_ENV=dev wrangler deploy", "env -i A=1 wrangler deploy --env dev",
                    "cross-env CLOUDFLARE_ENV=dev wrangler deploy", "cross-env A=1 wrangler deploy --env dev",
                    "npx cross-env A=1 wrangler deploy --env dev", "dotenv -e .env.dev -- wrangler deploy --env dev",
                    "npx dotenv -e .env.dev -- npx wrangler deploy --env dev",
                    "dotenv -v CLOUDFLARE_ENV=dev -- wrangler deploy", "dotenv-cli -o -e .env -- wrangler deploy --env dev"]:
            with self.subTest(cmd=cmd):
                self.assert_allow(cmd)
        for cmd in ["CLOUDFLARE_ENV=production wrangler deploy", "CLOUDFLARE_ENV=prod npx wrangler deploy",
                    "env CLOUDFLARE_ENV=main wrangler deploy", "cross-env CLOUDFLARE_ENV=production wrangler deploy",
                    "cross-env A=1 wrangler deploy", "dotenv -e .env.dev -- wrangler deploy",
                    "dotenv -e .env.production -- wrangler deploy", "dotenv -c production -- wrangler deploy",
                    "dotenv -v CLOUDFLARE_ENV=prod -- wrangler deploy", "env -S 'wrangler deploy --env main'",
                    "dotenv --what -- wrangler deploy --env dev", "CLOUDFLARE_ENV= wrangler deploy"]:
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


DEPLOY_MAIN_MJS = """import { execSync } from "node:child_process";
execSync("npm run build", { stdio: "inherit" });
execSync("npx wrangler deploy --env main", { stdio: "inherit" });
"""


class ProjectCase(unittest.TestCase):
    """A temporary git project with a package.json."""

    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        os.mkdir(os.path.join(self.root, ".git"))

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def scripts(self, scripts, rel="package.json"):
        self.write(rel, json.dumps({"name": "app", "scripts": scripts}))

    def run_in(self, command, cwd=None):
        return red_list_cf.decide(event(command, cwd or self.root))

    def assert_deny(self, cmd, cwd=None):
        out = self.run_in(cmd, cwd)
        reason = ((out or {}).get("hookSpecificOutput") or {}).get("permissionDecisionReason", "")
        self.assertTrue(is_deny(out) or "cannot read this command" in reason, "expected deny: %s" % cmd)

    def assert_allow(self, cmd, cwd=None):
        self.assertEqual(self.run_in(cmd, cwd), {}, "expected allow: %s" % cmd)

    def assert_ask(self, cmd, cwd=None):
        out = self.run_in(cmd, cwd)
        self.assertTrue(is_ask(out), "expected ask: %s -> %r" % (cmd, out))


def is_ask(out):
    hso = (out or {}).get("hookSpecificOutput") or {}
    return (hso.get("permissionDecision") == "ask"
            and "cannot resolve" in hso.get("permissionDecisionReason", ""))


HELPER_MJS = """import { spawnSync } from 'node:child_process';
const wrangler = '../node_modules/wrangler/bin/wrangler.js';
// `wrangler secret put` is set by hand
export function runWrangler(args) {
  return spawnSync(process.execPath, [wrangler, ...args]);
}
export const runDev = (args) =>
  spawnSync('npx', ['wrangler', ...args, '--env', 'dev']);
export function cloudflareGet(path) {
  return fetch(path);
}
"""


class HelperTest(ProjectCase):
    """Deploy files that call a wrangler helper from a local module (one import level)."""

    def setUp(self):
        super().setUp()
        self.scripts({
            "build": "vite build", "test": "vitest run", "dev": "astro dev",
            "deploy:dev": "node scripts/deploy-dev.mjs",
            "deploy:preview": "node scripts/deploy-preview.mjs",
            "deploy:preview:main": "npm run build && node scripts/deploy-preview.mjs --env main",
            "deploy:main": "node scripts/deploy-main.mjs",
            "deploy:staging": "node scripts/deploy-staging.mjs",
            "deploy:hdev": "node scripts/deploy-hdev.mjs",
            "deploy:x": "node scripts/deploy-x.mjs",
            "deploy:ext": "node scripts/deploy-ext.mjs",
            "deploy:turbo": "turbo run deploy",
        })
        self.write("scripts/cf.mjs", HELPER_MJS)
        imp = "import { runWrangler, cloudflareGet } from './cf.mjs';\n"
        self.write("scripts/deploy-dev.mjs", imp + "const v = cloudflareGet('/v');\n"
                   "runWrangler(['versions', 'upload', '--config', cfg, '--tag', tag]);\n"
                   "runWrangler(['versions', 'deploy', `${v}@100`, '--config', cfg, '--yes']);\n")
        self.write("scripts/deploy-preview.mjs", imp + "const target = 'dev';\n"
                   "runWrangler(['deploy', '--config', cfg, '--message', 'Preview']);\n")
        self.write("scripts/deploy-main.mjs", imp + "runWrangler(['deploy', '--config', cfg]);\n")
        self.write("scripts/deploy-staging.mjs", "import {\n  runWrangler as rw,\n} from './cf';\n"
                   "rw(['deploy', '--env', 'staging']);\n")
        self.write("scripts/deploy-hdev.mjs", "import { runDev } from './cf.mjs';\nrunDev(['deploy']);\n")
        self.write("scripts/deploy-x.mjs", imp + "runWrangler(['deploy', '--env', 'production']);\n")
        self.write("scripts/deploy-ext.mjs", "import { deploy } from '@acme/cf-tools';\ndeploy('dev');\n")

    def test_unresolved_nonprod_deploys_ask(self):
        for cmd in ["npm run deploy:dev", "npm run deploy:preview", "node scripts/deploy-dev.mjs",
                    "pnpm deploy:preview", "npm run deploy:ext", "npm run deploy:turbo"]:
            with self.subTest(cmd=cmd):
                self.assert_ask(cmd)

    def test_production_names_deny(self):
        for cmd in ["npm run deploy:main", "npm run deploy:preview:main", "node scripts/deploy-main.mjs",
                    "node scripts/deploy-preview.mjs --env main", "npm run deploy:x"]:
            with self.subTest(cmd=cmd):
                out = self.run_in(cmd)
                self.assertEqual((out.get("hookSpecificOutput") or {}).get("permissionDecision"), "deny", cmd)

    def test_resolved_nonprod_helper_allows(self):
        for cmd in ["npm run deploy:staging", "npm run deploy:hdev", "npm run build", "npm test", "npm run dev"]:
            with self.subTest(cmd=cmd):
                self.assert_allow(cmd)

    def test_missing_deploy_script_asks_unless_production(self):
        self.assert_ask("npm run deploy")
        self.assert_ask("yarn run publish:site")
        self.assert_deny("pnpm deploy:prod")

    def test_ask_reason_names_the_script(self):
        reason = self.run_in("npm run deploy:dev")["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("deploy:dev", reason)


class PackageScriptTest(ProjectCase):
    def setUp(self):
        super().setUp()
        self.scripts({
            "build": "vite build", "test": "vitest run", "dev": "wrangler dev",
            "deploy:main": "node scripts/deploy-main.mjs",
            "deploy:direct": "npm run build && wrangler deploy --env main",
            "deploy:chain": "npm run deploy:direct",
            "deploy:dev": "wrangler deploy --env dev",
            "deploy:devfile": "node ./scripts/deploy-dev.mjs",
            "deploy:args": "wrangler deploy",
            "ship:sh": "bash scripts/deploy.sh",
            "ship:spawn": "tsx scripts/spawn.ts",
            "ship:tpl": "node scripts/tpl.mjs main",
            "ship:secret": "wrangler secret put KEY",
            "release": "echo release", "prerelease": "wrangler deploy",
            "deploy:turbo": "turbo run deploy",
            "loop:a": "npm run loop:b", "loop:b": "npm run loop:a",
            "deep1": "npm run deep2", "deep2": "npm run deep3", "deep3": "npm run deep4",
            "deep4": "npm run deep5", "deep5": "npm run deep6", "deep6": "vite build",
            "check": "node scripts/check.mjs",
            "deploy:helper": "node scripts/deploy-helper.mjs",
            "deploy:helper2": "node scripts/deploy-helper2.mjs",
        })
        self.write("scripts/deploy-helper2.mjs", "const deploy = env => runWrangler(['deploy', '--env', env]);\n"
                   "deploy(process.argv[2]);\n")
        self.write("scripts/check.mjs", "/**\n * Secrets are set by hand (`wrangler secret put KEY`).\n */\n"
                   "// then `npm run deploy:main` deploys\nconst cfg = '../wrangler.json';\n")
        self.write("scripts/deploy-helper.mjs", "const deploy = env => runWrangler(['deploy', '--env', env]);\n"
                   "deploy('main');\n")
        self.write("scripts/deploy-main.mjs", DEPLOY_MAIN_MJS)
        self.write("scripts/deploy-dev.mjs", 'execSync("npx wrangler deploy --env dev");\n')
        self.write("scripts/deploy.sh", "#!/bin/sh\nset -e\nnpx wrangler deploy \\\n  --env production\n")
        self.write("scripts/spawn.ts", "spawnSync('npx', [\n  'wrangler', 'deploy',\n  '--env', 'main',\n]);\n")
        self.write("scripts/tpl.mjs", "const env = process.argv[2];\nexecSync(`wrangler deploy --env ${env}`);\n")

    def test_package_managers_deny_prod_deploy_script(self):
        for cmd in ["npm run deploy:main", "npm run-script deploy:main", "npm rum deploy:main",
                    "npm urn deploy:main", "npm --silent run deploy:main", "pnpm deploy:main",
                    "pnpm run deploy:main", "yarn deploy:main", "yarn run deploy:main",
                    "bun run deploy:main", "bun deploy:main", "npm run build && npm run deploy:main",
                    "CI=1 npm run deploy:main", "sh -c 'npm run deploy:main'"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)

    def test_script_forms_deny(self):
        for cmd in ["npm run deploy:direct", "npm run deploy:chain", "npm run ship:sh",
                    "pnpm ship:spawn", "npm run ship:tpl", "npm run ship:secret",
                    "npm run release", "node scripts/deploy-main.mjs", "bash scripts/deploy.sh", "./scripts/deploy.sh",
                    "bun scripts/spawn.ts", "bun run scripts/deploy-main.mjs"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)
        # Unresolved, and no production name: the user approves by hand.
        for cmd in ["npm run deploy:turbo", "npm run deploy:helper2"]:
            with self.subTest(cmd=cmd):
                self.assert_ask(cmd)
        # deploy-helper.mjs passes the literals '--env', ..., 'main' to wrangler: production.
        self.assert_deny("npm run deploy:helper")

    def test_ordinary_scripts_pass(self):
        for cmd in ["npm run build", "npm test", "npm run test", "pnpm test", "yarn build", "bun run test",
                    "npm run dev", "pnpm dev", "wrangler dev", "npm run deploy:dev", "pnpm deploy:devfile",
                    "npm run deploy:args -- --env dev", "yarn deploy:args --env dev",
                    "pnpm install", "npm ci", "yarn", "node scripts/deploy-dev.mjs",
                    "echo npm run deploy:main", "git commit -m 'npm run deploy:main'"]:
            with self.subTest(cmd=cmd):
                self.assert_allow(cmd)

    def test_cycles_and_depth(self):
        self.assert_allow("npm run loop:a")   # a cycle adds nothing new
        self.assert_ask("npm run deep1")      # deeper than MAX_DEPTH: unresolved, the user approves
        self.assert_allow("npm run deep4")

    def test_comments_in_script_files_ignored(self):
        self.assert_allow("npm run check")
        self.assert_allow("node scripts/check.mjs")

    def test_args_reach_only_the_main_script(self):
        self.assert_deny("npm run deploy:args")
        self.assert_deny("npm run deploy:args -- --env main")

    def test_script_resolved_from_subfolder_and_git_root(self):
        os.makedirs(os.path.join(self.root, "src", "lib"))
        self.assert_deny("npm run deploy:main", os.path.join(self.root, "src", "lib"))
        self.assert_allow("npm run build", os.path.join(self.root, "src", "lib"))

    def test_cd_and_dir_options(self):
        self.scripts({"go": "wrangler deploy --env main"}, "apps/api/package.json")
        self.assert_deny("cd apps/api && npm run go")
        self.assert_deny("npm --prefix apps/api run go")
        self.assert_deny("pnpm -C apps/api go")
        self.assert_deny("pnpm --dir=apps/api run go")
        self.assert_deny("bun --cwd apps/api run go")
        self.assert_allow("cd apps/api && npm run build")

    def test_workspace_selection_checks_every_package(self):
        self.scripts({"go": "wrangler deploy --env main", "lint": "eslint ."}, "apps/api/package.json")
        for cmd in ["pnpm --filter api go", "pnpm -F api run go", "pnpm -r go", "npm run go -w api",
                    "npm run go --workspaces", "yarn workspace api go", "yarn workspace api run go",
                    "yarn workspaces foreach -A run go"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)
        self.assert_allow("pnpm --filter api lint")

    def test_reason_names_the_script(self):
        out = self.run_in("npm run deploy:main")
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("production deploy", reason)
        self.assertIn("deploy:main", reason)


class EnvPrefixScriptTest(ProjectCase):
    """Script bodies with env prefixes or loaders; unreadable bodies ask (or deny for prod)."""

    def setUp(self):
        super().setUp()
        self.scripts({
            "deploy:dev": "CLOUDFLARE_ENV=dev wrangler deploy --env dev",
            "deploy:dotenv": "dotenv -e .env.dev -- wrangler deploy --env dev",
            "deploy:cross": "cross-env NODE_ENV=production wrangler deploy --env staging",
            "deploy:cfenv": "CLOUDFLARE_ENV=staging wrangler deploy",
            "deploy:prodenv": "CLOUDFLARE_ENV=production wrangler deploy",
            "deploy:var": "wrangler deploy --env $TARGET",
            "deploy:varprod": "TARGET=production wrangler deploy --env $TARGET",
            "deploy:split": "env -S 'wrangler deploy' --env dev",
            "deploy:x": "node scripts/x.mjs",
            "deploy:y": "node scripts/y.mjs",
            "deploy:z": "node scripts/z.mjs",
            "deploy:w": "node scripts/w.mjs",
        })
        self.write("scripts/x.mjs", "import { spawnSync } from 'node:child_process';\n"
                   "const args = [\n  'deploy',\n  '--env',\n  'production',\n];\n"
                   "spawnSync('wrangler', args);\n")
        self.write("scripts/y.mjs", "import { spawnSync } from 'node:child_process';\n"
                   "const args = ['deploy', '--env', 'staging'];\n"
                   "// --env production is only in this comment\n"
                   "console.log('use --env dev or --env main');\n"
                   "spawnSync('wrangler', args);\n")
        self.write("scripts/z.mjs", "import { execSync } from 'node:child_process';\n"
                   "process.env.CLOUDFLARE_ENV = 'production';\n"
                   "execSync('npx wrangler ' + 'deploy');\n")
        self.write("scripts/w.mjs", "const cmd = 'wrangler deploy --env prod';\n"
                   "const run = c => require('child_process').execSync(c);\nrun(cmd);\n")

    def test_env_prefixed_bodies_pass(self):
        for cmd in ["npm run deploy:dev", "pnpm deploy:dotenv", "yarn deploy:cross", "npm run deploy:cfenv",
                    "npm run deploy:split"]:   # env -S 'wrangler deploy' --env dev: readable
            with self.subTest(cmd=cmd):
                self.assert_allow(cmd)

    def test_unreadable_body_asks(self):
        for cmd in ["npm run deploy:var", "npm run deploy:y"]:
            with self.subTest(cmd=cmd):
                self.assert_ask(cmd)

    def test_production_denies(self):
        for cmd in ["npm run deploy:prodenv", "npm run deploy:varprod", "npm run deploy:var -- --env prod",
                    "npm run deploy:x", "npm run deploy:z", "npm run deploy:w"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)


class ScriptFileDecisionTest(ProjectCase):
    """One decision for a local script file: any runner, behind any stripped wrapper, a fixed
    production env in the file or helper wins over the caller's env, multi-line calls."""

    def setUp(self):
        super().setUp()
        cp = "import { execSync, spawnSync } from 'node:child_process';\n"
        self.write("ship.mjs", cp + 'execSync("wrangler deploy --env production");\n')
        self.write("ship-dev.mjs", cp + 'execSync("wrangler deploy --env dev");\n')
        self.write("release.mjs", cp + 'spawnSync("wrangler", [\n  "deploy",\n  "--env",\n'
                   '  "production",\n]);\n')
        self.write("release-stg.mjs", cp + 'spawnSync("wrangler", [\n  "deploy",\n'
                   '  "--env", "staging",\n]);\n')
        self.write("release-var.mjs", cp + 'spawnSync("wrangler", [\n  "deploy", "--env", target,\n]);\n')
        self.write("lib/cf.mjs", "import { spawnSync } from 'node:child_process';\n"
                   "export function shipProd(args) {\n"
                   "  return spawnSync('wrangler', [...args, '--env', 'production']);\n}\n"
                   "export function shipFixed(args) {\n"
                   "  return spawnSync('wrangler', ['deploy', '--env', 'production']);\n}\n")
        self.write("helper-env.mjs", "import { shipProd } from './lib/cf.mjs';\n"
                   "shipProd(['deploy', '--env', 'staging']);\n")
        self.write("helper-fixed.mjs", "import { shipFixed } from './lib/cf.mjs';\nshipFixed(['--env', 'dev']);\n")
        self.write("ship.py", "import subprocess\n# wrangler deploy --env dev in a comment\n"
                   "subprocess.run([\n    'wrangler', 'deploy',\n    '--env', 'production',\n])\n")
        self.write("ship_dev.py", "import subprocess\nsubprocess.run(['wrangler', 'deploy', '--env', 'dev'])\n")
        self.write("ship.sh", "#!/bin/sh\nwrangler deploy --env production\n")
        # names wrangler.json and guarded words in messages, runs no wrangler: not a deploy
        self.write("check.mjs", "// `wrangler secret put X --env production` is set by hand\n"
                   "const p = new URL('../dist/server/wrangler.json', import.meta.url);\n"
                   "assert.ok(x, 'Unexpected secret names before a deploy to production');\n")

    def test_table(self):
        cases = [
            # wrappers before a local file (finding: env CI=1 node ship.mjs passed)
            ("node ship.mjs", "deny"),
            ("env CI=1 node ship.mjs", "deny"),
            ("CI=1 node ship.mjs", "deny"),
            ("cross-env CI=1 node ship.mjs", "deny"),
            ("dotenv -e .env.dev -- node ship.mjs", "deny"),
            ("npx tsx ship.mjs", "deny"),
            ("pnpm exec tsx ship.mjs", "deny"),
            ("bunx tsx ship.mjs", "deny"),
            ("nohup node ship.mjs", "deny"),
            ("time env -u X deno run -A ship.mjs", "deny"),
            ("env CI=1 bun ship.mjs", "deny"),
            ("env CI=1 python3 ship.py", "deny"),
            ("env CI=1 bash ship.sh", "deny"),
            ("env CI=1 node ship-dev.mjs", "allow"),
            ("python3 ship_dev.py", "allow"),
            # multi-line calls (finding: release.mjs passed)
            ("node release.mjs", "deny"),
            ("node release-stg.mjs", "allow"),
            ("node release-var.mjs", "ask"),
            # a fixed production env in a helper wins over the caller's env
            ("node helper-env.mjs", "deny"),
            ("node helper-fixed.mjs", "deny"),
            ("env CI=1 node check.mjs", "allow"),
        ]
        for cmd, want in cases:
            with self.subTest(cmd=cmd):
                {"deny": self.assert_deny, "allow": self.assert_allow, "ask": self.assert_ask}[want](cmd)


class PackageTargetTest(ProjectCase):
    """--prefix/-C/--dir/--cwd and workspace selectors pick the target package.json; only that
    package's script is checked (npm options also after the script name)."""

    def setUp(self):
        super().setUp()
        self.write("package.json", json.dumps({"name": "root", "workspaces": ["app", "web"],
                                               "scripts": {"release": "vite build",
                                                           "ship": "wrangler deploy --env production"}}))
        self.write("app/package.json", json.dumps({"name": "@acme/app", "scripts": {
            "release": "wrangler deploy --env production", "ship": "wrangler deploy --env staging"}}))
        self.write("web/package.json", json.dumps({"name": "@acme/web", "scripts": {
            "release": "vite build", "ship": "wrangler deploy --env staging"}}))

    def test_table(self):
        cases = [
            # the app release deploys to production (finding: post-script --prefix was dropped)
            ("npm run release --prefix app", "deny"),
            ("npm run release --prefix=app", "deny"),
            ("npm run release -C app", "deny"),
            ("npm --prefix app run release", "deny"),
            ("npm run release -w app", "deny"),
            ("npm run release --workspace=@acme/app", "deny"),
            ("pnpm --filter @acme/app release", "deny"),
            ("pnpm -C app release", "deny"),
            ("pnpm --dir app run release", "deny"),
            ("yarn --cwd app release", "deny"),
            ("yarn workspace @acme/app release", "deny"),
            ("bun run --filter '@acme/a*' release", "deny"),
            ("bun --cwd app run release", "deny"),
            ("npm run release --workspaces", "deny"),          # every package
            ("pnpm -r release", "deny"),
            ("pnpm --filter '...@acme/web' release", "deny"),  # not plain: every package
            ("npm run release", "allow"),                      # root: vite build
            ("npm run release --prefix web", "allow"),
            ("pnpm --filter @acme/web release", "allow"),
            # only the target's script (finding: the root production ship denied)
            ("npm --prefix app run ship", "allow"),
            ("npm run ship --prefix app", "allow"),
            ("pnpm -C web ship", "allow"),
            ("yarn workspace @acme/web ship", "allow"),
            ("npm run ship", "deny"),                          # root ship: production
        ]
        for cmd, want in cases:
            with self.subTest(cmd=cmd):
                {"deny": self.assert_deny, "allow": self.assert_allow}[want](cmd)

    def test_options_after_the_script_go_to_the_script(self):
        # pnpm, yarn and bun pass options after the script name to the script
        # (https://pnpm.io/cli/run "Options", https://bun.com/docs/cli/run): root release
        self.assert_allow("pnpm run release --filter @acme/app")
        self.assert_allow("bun run release --cwd app")


class SharedAnalyzerTest(ProjectCase):
    """External review 2026-12-08 (ext-findings-klf-2): wrappers, env -C, the depth limit and
    the command word."""

    def setUp(self):
        super().setUp()
        self.write("package.json", json.dumps({"name": "root", "scripts": {
            "release": "vite build", "a": "npm run b", "b": "npm run c", "c": "npm run d",
            "d": "node deploy.mjs", "deploy:main": "wrangler deploy --env production"}}))
        self.write("app/package.json", json.dumps({"name": "app", "scripts": {
            "release": "wrangler deploy --env production", "ship": "wrangler deploy --env dev"}}))
        self.write("deploy.mjs", 'execSync("npx wrangler deploy --env production");\n')

    def test_wrappers_hide_nothing(self):
        for cmd in ["env CI=1 sh -c 'npm --prefix app run release'",
                    "bash -c 'cd app && npm run release'", "sh -c \"env -C app npm run release\"",
                    "env -S'npm --prefix app run release'", "sudo -u me bash -lc 'npm run release --prefix app'",
                    "timeout 60 sh -c 'npm --prefix app run release'",
                    "eval 'npm --prefix app run release'"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)

    def test_env_chdir_sets_the_package(self):
        self.assert_deny("env -C app npm run release")
        self.assert_deny("env --chdir=app npm run release")
        self.assert_allow("env -C app npm run ship")
        self.assert_allow("npm run release")
        self.assert_allow("(cd app); npm run release")      # a subshell cd stays inside
        self.assert_deny("cd app && npm run release")

    def test_depth_limit_never_passes(self):
        self.assert_deny("npm run a")        # a -> b -> c -> d -> node deploy.mjs (production)
        self.assert_deny("npm run b")
        self.write("deploy.mjs", 'execSync("npx wrangler deploy --env dev");\n')
        self.write("package.json", json.dumps({"name": "root", "scripts": {
            "a": "npm run b", "b": "npm run c", "c": "npm run d", "d": "npm run e",
            "e": "npm run deploy", "deploy": "node deploy.mjs"}}))
        self.assert_ask("npm run a")         # past the limit, no production name: ask

    def test_package_manager_only_as_the_command_word(self):
        for cmd in ["git status -- npm run deploy:main", "echo npm run deploy:main",
                    "git log --grep 'npm run deploy:main'", "grep -r 'npm run deploy:main' ."]:
            with self.subTest(cmd=cmd):
                self.assert_allow(cmd)
        self.assert_deny("npm run deploy:main")
        self.assert_deny("FOO=1 npm run deploy:main")
        self.assert_deny("npx cross-env FOO=1 npm run deploy:main")

    def test_deep_nesting_is_unresolved(self):
        self.assert_deny("eval " * 12 + "'npm run deploy:main'")
        self.assert_ask("eval " * 12 + "'npm run deploy:dev'")


class ReviewFindings3Test(ProjectCase):
    """External review ext-findings-klf-3: eval and shell options, shell files with cd, pnpm
    scripts that win over a built-in, pre/post scripts per package manager."""

    def setUp(self):
        super().setUp()
        self.write("package.json", json.dumps({"name": "root", "scripts": {
            "release": "vite build"}}))
        self.write("app/package.json", json.dumps({"name": "app", "scripts": {
            "release": "wrangler deploy --env production"}}))

    def test_eval_and_shell_options(self):
        self.assert_deny('eval "cd app"; npm run release')
        self.assert_deny("eval -- 'cd app'; npm run release")
        self.assert_deny("bash --rcfile /dev/null -c 'cd app && npm run release'")
        self.assert_deny("bash --norc -eo pipefail -c 'npm --prefix app run release'")
        self.assert_allow("bash -c 'cd app'; npm run release")   # a child shell: cd stays there

    def test_shell_file_keeps_cd(self):
        self.write("check.sh", "#!/bin/sh\nset -e\ncd app\nnpm run release\n")
        self.assert_deny("sh check.sh")
        self.write("check.sh", "#!/bin/sh\n(cd app && npm test)\nnpm run release\n")
        self.assert_allow("sh check.sh")
        self.write("check.sh", "#!/bin/sh\ncd app\ncd ..\nnpm run release\n")
        self.assert_allow("sh check.sh")

    def test_pnpm_script_wins_over_builtin(self):
        # https://pnpm.io/scripts#built-in-command-and-script-name-conflicts
        self.write("package.json", json.dumps({"name": "root", "scripts": {
            "deploy": "wrangler deploy --env production", "clean": "wrangler delete"}}))
        self.assert_deny("pnpm deploy")
        self.assert_deny("pnpm run deploy")
        self.assert_deny("pnpm clean")
        self.write("package.json", json.dumps({"name": "root", "scripts": {"build": "vite"}}))
        self.assert_allow("pnpm deploy --filter app out")   # the built-in: no script of that name
        self.assert_allow("pnpm rebuild")

    def test_pre_post_scripts_per_package_manager(self):
        self.write("package.json", json.dumps({"name": "root", "scripts": {
            "build": "vite build", "prebuild": "wrangler deploy --env production"}}))
        self.assert_deny("npm run build")
        self.assert_deny("pnpm build")
        self.assert_deny("bun run build")
        self.assert_deny("yarn build")                 # no Yarn version found: Yarn 1 runs them
        self.write(".yarnrc.yml", "nodeLinker: node-modules\n")
        self.assert_allow("yarn build")                # Yarn Berry has no pre/post scripts
        self.assert_allow("yarn run build")
        os.remove(os.path.join(self.root, ".yarnrc.yml"))
        self.write("package.json", json.dumps({"name": "root", "packageManager": "yarn@4.5.0",
                                               "scripts": {"build": "vite build",
                                                           "prebuild": "wrangler deploy --env production"}}))
        self.assert_allow("yarn build")
        self.write("package.json", json.dumps({"name": "root", "packageManager": "yarn@1.22.22",
                                               "scripts": {"build": "vite build",
                                                           "prebuild": "wrangler deploy --env production"}}))
        self.assert_deny("yarn build")
        self.write("package.json", json.dumps({"name": "root", "scripts": {
            "build": "vite build", "prebuild": "wrangler deploy --env production"}}))
        self.write(".npmrc", "enable-pre-post-scripts=false\n")
        self.assert_allow("pnpm build")
        self.assert_deny("npm run build")              # npm always runs them
        os.remove(os.path.join(self.root, ".npmrc"))
        self.write("pnpm-workspace.yaml", "packages:\n  - app\nenablePrePostScripts: false\n")
        self.assert_allow("pnpm build")


class UnreadablePackageTest(ProjectCase):
    def test_no_package_json(self):
        for cmd in ["npm run deploy:main", "pnpm deploy:prod", "bun run rollback:production"]:
            with self.subTest(cmd=cmd):
                self.assert_deny(cmd)
        for cmd in ["yarn run publish:site", "bun run rollback"]:
            with self.subTest(cmd=cmd):
                self.assert_ask(cmd)
        for cmd in ["npm run build", "npm test", "pnpm dev", "yarn lint"]:
            with self.subTest(cmd=cmd):
                self.assert_allow(cmd)

    def test_broken_package_json(self):
        self.write("package.json", "{ not json")
        self.assert_deny("npm run deploy:main")
        self.assert_allow("npm run build")

    def test_deploy_named_script_missing(self):
        self.scripts({"build": "vite build"})
        self.assert_ask("npm run deploy")
        self.assert_allow("pnpm deploy out")   # pnpm's built-in `deploy` command, no script


class DynamicNameTest(unittest.TestCase):
    def test_dynamic_names_deny(self):
        for cmd in ["W=wrangler; $W deploy", "$'\\167rangler' deploy", '"$W" deploy --env main',
                    "${W} deploy", "$(printf wrangler) deploy", "`echo wrangler` deploy",
                    "w$'\\x72'angler deploy", "sudo $W deploy", "bash -c '$W deploy'",
                    "eval \"$W publish\"", "$PM run deploy:main", "$W d1 execute DB --remote",
                    "$W rollback", "$W secret put X"]:
            with self.subTest(cmd=cmd):
                self.assertTrue(red_list_cf.check_command(cmd), "expected deny: %s" % cmd)

    def test_ordinary_dynamic_commands_pass(self):
        for cmd in ["echo $HOME", "$EDITOR notes.txt", "cd $DIR && ls", "$PM run build",
                    'echo "deploy $VERSION"', "export A=1; $CMD test", "git commit -m 'deploy'; $EDITOR x",
                    '"$PYTHON" manage.py delete_stale', '"$PYTHON" manage.py publish_post',
                    "rm -rf $TMP/deploy", "$W whoami", "$PM run test -- --grep deploy"]:
            with self.subTest(cmd=cmd):
                red_list_cf.STATE.update(ask=[], context=[], files=[])
                self.assertEqual(red_list_cf.check_command(cmd), "", cmd)
                self.assertEqual(red_list_cf.STATE["ask"], [], cmd)

    def test_unclear_dynamic_commands_ask(self):
        for cmd in ["$W deploy --env dev", "$W deploy --env $E", "$PM run deploy:dev",
                    "$W $ARGS deploy-notes", "sudo $W wrangler whoami",
                    "$W pages deploy dist --branch preview", "$W r2 object delete b/k --env dev"]:
            with self.subTest(cmd=cmd):
                out = red_list_cf.decide(event(cmd))
                self.assertTrue(is_ask(out), "expected ask: %s -> %r" % (cmd, out))


class VendoredAnalyzerTest(unittest.TestCase):
    def test_copy_matches_core(self):
        # tools/build.py writes hooks/shell_analyze.py from core/hooks/shell_analyze.py (the
        # plugin is installed on its own and cannot import core/); --check fails on a stale copy.
        core = os.path.join(HOOKS, "..", "..", "..", "core", "hooks", "shell_analyze.py")
        if not os.path.isfile(core):
            self.skipTest("not in the devkit repository")
        with open(core) as f:
            want = f.read()
        with open(os.path.join(HOOKS, "shell_analyze.py")) as f:
            got = f.read()
        lines = got.split("\n", 2)
        self.assertEqual(lines[1], "# GENERATED by tools/build.py from core/hooks/shell_analyze.py. "
                                   "Do not edit.")
        self.assertEqual(lines[0] + "\n" + lines[2], want, "run: python3.12 tools/build.py --harness all")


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

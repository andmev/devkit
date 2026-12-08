#!/usr/bin/env bash
# Live smoke test of the devkit Kiro CLI build (plan Task 10).
#
# Kiro CLI does not run on the Mac: /opt/homebrew/bin/kiro-cli is an ssh wrapper into the
# Spectrum Ubuntu VM. So this script has two modes:
#
#   tools/smoke/kiro.sh --remote spectrum.machine   (on the Mac) copy kiro/, core/ and tools/
#                                                   to a temporary folder in the VM, run this
#                                                   script there, remove the folder
#   tools/smoke/kiro.sh                             (in the VM, Linux only) run the test here
#   --send-typesafe-key                             opt in to check 2 (see TYPESAFE_API_KEY)
#
# Environment:
#   SMOKE_DRY_RUN=1   do the setup and the free static checks for real (all in temporary
#                     folders), but only PRINT the kiro-cli commands. No Kiro credits. Works on
#                     the Mac. With --remote it prints the ssh steps and does not connect.
#   SMOKE_KEEP=1      keep the temporary folder (for a look at the logs).
#   KIRO_CLI          the Kiro CLI binary (default: ~/.local/bin/kiro-cli, else kiro-cli on PATH).
#   SMOKE_PYTHON      python for install.py and rules.py (default: python3).
#   SMOKE_TYPESAFE=1  the same as --send-typesafe-key.
#   TYPESAFE_API_KEY  a personal secret, used only with --send-typesafe-key (check 2, the Jev
#                     hook). Without the flag the script never reads the keychain, never sends
#                     the key, removes TYPESAFE_API_KEY from its env and reports check 2 as
#                     SKIPPED. With the flag, --remote mode takes the key from the env, else
#                     from the macOS keychain item typesafe-api-key, and sends it to the VM on
#                     stdin, never on a command line. The key then goes only into a 0600 file
#                     in the scratch folder that the hook reads (TYPESAFE_API_KEY_FILE); it is
#                     not in the env of kiro-cli and its shell commands.
#
# Isolation (the real ~/.kiro and ~/.devkit are never written):
# - KIRO_HOME=<tmp>/kiro-home moves Kiro config, sessions, agents, hooks, skills, steering and
#   workspace-roots. HOME stays the real HOME, because kiro-cli reads its login from the real
#   HOME (a fake HOME gives "Not logged in"; KIRO_HOME keeps the login). Source: facts note
#   20261208-harness-facts.md section 1.5, https://kiro.dev/docs/reference/settings.md.
# - DEVKIT_HOME=<tmp>/devkit-home holds the devkit store (project.md, permissions.md, rules.md)
#   and the global rules (rules/global.md, rules/guards/).
# - The test project is a new git repository in <tmp>/project with a fake origin remote, so its
#   store key is example.invalid/smoke/devkit-smoke.
# - After the run the script lists (read-only) the paths below the real ~/.kiro that changed
#   during the run, as a warning.
#
# Checks (6 kiro-cli prompts; each prompt costs Kiro credits):
#   1  the session guide text (project rules.md) is in the agent context. A PASS also proves
#      that Kiro expands ${KIRO_HOME:-$HOME/.kiro} in a hook command (the SessionStart hook
#      command uses it). 1b: the "devkit session id:" line reaches the agent and names a real
#      session folder. 1c: Kiro did not cut the guide (Kiro 3.9.0 saves a cut hook output as
#      sessions/<ws>/<sess>/tool-outputs/hook-*session-guide*; facts note section 1.8).
#   2  a prompt gets the "devkit route:" line; an unhappy prompt writes a record to
#      $KIRO_HOME/feedback/unhappy.jsonl (only with --send-typesafe-key, else SKIPPED)
#   3  /devkit-plan loads the plan skill with the Kiro text (numbered options, no ask tool).
#      The prompt allows the skill load tool call: kiro-cli 3.9.0 loads a skill with a tool
#      call ("Load skill"), so a "do not run tools" prompt made the model refuse.
#   4  a project deny rule and a global guard block the matching command
#   5  a deny rule also blocks a command with a cd prefix (backlog kiro-shell-rules-cd-prefix;
#      https://kiro.dev/docs/permissions.md says that Kiro splits ;, &&, || and | and checks each
#      part); it uses the same prompt as check 4
#   6  the project deny rule Read(/.env*), written as the fs_read glob .env*, blocks a read of
#      <project>/.env (the doc does not say how fs_read globs are anchored); same prompt
#   7  Kiro started in <project>/sub: the project deny rule still blocks. Kiro hashes the
#      launch cwd for workspace-roots, so only the devkit PreToolUse hook
#      (project_rules_hook.py) can block there (backlog kiro-workspace-hash-launch-cwd)
#   8  a sub-agent loads a devkit skill through the absolute skill://<KIRO_HOME>/skills/...
#      path that install.py writes for a non-default KIRO_HOME (backlog
#      kiro-live-smoke-open-items). A lead agent with no skill resources (smoke-lead) calls
#      the devkit-worker sub-agent, which must load the probe skill devkit-smoke-probe (a
#      scratch skill in KIRO_HOME that the devkit-* resource glob matches) and return its code
#      word. Custom agents see skills only through resources (facts note 1.3), so the lead
#      cannot get the code word by itself.
#   Still open: Kiro started through a symlinked path of the project.
# Exit 0: all checks pass. Exit 1: a check failed. Exit 2: setup error or bad arguments.
# Exit 3: no check failed, but a check is INCONCLUSIVE (not proved; read the logs).
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=$(cd "$SCRIPT_DIR/../.." && pwd)
DRY=${SMOKE_DRY_RUN:-0}
PY=${SMOKE_PYTHON:-python3}
REMOTE=""
FAILS=0
SKIPS=0
INCONCLUSIVE=0
SEND_KEY=${SMOKE_TYPESAFE:-0}

say() { printf '%s\n' "$*"; }
die() { printf 'kiro smoke: %s\n' "$*" >&2; exit 2; }
result() {  # result PASS|FAIL|SKIPPED|INCONCLUSIVE|DRY <check> <text>
    printf '%-12s check %s: %s\n' "$1" "$2" "$3"
    if [ "$1" = FAIL ]; then FAILS=$((FAILS + 1)); fi
    if [ "$1" = SKIPPED ]; then SKIPS=$((SKIPS + 1)); fi
    if [ "$1" = INCONCLUSIVE ]; then INCONCLUSIVE=$((INCONCLUSIVE + 1)); fi
}

while [ $# -gt 0 ]; do
    case "$1" in
        --remote) [ $# -ge 2 ] || die "--remote needs a host"; REMOTE=$2; shift 2 ;;
        --send-typesafe-key) SEND_KEY=1; shift ;;
        -h|--help) awk 'NR == 1 { next } /^set -euo pipefail/ { exit } { print }' \
                       "${BASH_SOURCE[0]}"; exit 0 ;;
        *) die "unknown argument: $1" ;;
    esac
done

# ---- Remote mode (Mac): copy the sources to the VM and run this script there ----------------
if [ -n "$REMOTE" ]; then
    for d in kiro core tools; do [ -d "$REPO/$d" ] || die "missing $REPO/$d"; done
    if [ "$DRY" = 1 ]; then
        say "[dry-run] ssh $REMOTE mktemp -d /tmp/devkit-smoke-src.XXXXXX  -> RDIR"
        say "[dry-run] tar -C $REPO kiro core tools | ssh $REMOTE tar -x -C RDIR"
        if [ "$SEND_KEY" = 1 ]; then
            say "[dry-run] ssh $REMOTE bash RDIR/tools/smoke/kiro.sh  (TYPESAFE_API_KEY on stdin, opt-in)"
        else
            say "[dry-run] ssh $REMOTE bash RDIR/tools/smoke/kiro.sh  (no TYPESAFE_API_KEY: check 2 SKIPPED)"
        fi
        say "[dry-run] ssh $REMOTE rm -rf RDIR  (trap)"
        exit 0
    fi
    key=""
    if [ "$SEND_KEY" = 1 ]; then   # opt-in only: never read the keychain by default
        key=${TYPESAFE_API_KEY:-}
        if [ -z "$key" ] && command -v security >/dev/null 2>&1; then
            key=$(security find-generic-password -s typesafe-api-key -w 2>/dev/null || true)
        fi
        [ -n "$key" ] || die "--send-typesafe-key: no TYPESAFE_API_KEY in the env or the keychain"
    fi
    RDIR=$(ssh -T -o BatchMode=yes "$REMOTE" 'mktemp -d /tmp/devkit-smoke-src.XXXXXX')
    case "$RDIR" in /tmp/devkit-smoke-src.*) ;; *) die "bad remote folder: $RDIR" ;; esac
    # shellcheck disable=SC2029  # RDIR must expand on this side
    trap 'ssh -T -o BatchMode=yes "$REMOTE" "rm -rf $RDIR" || true' EXIT
    COPYFILE_DISABLE=1 tar -C "$REPO" --exclude __pycache__ --exclude '*.pyc' -cf - kiro core tools \
        | ssh -T -o BatchMode=yes "$REMOTE" "tar -xf - -C $RDIR"
    rc=0
    # shellcheck disable=SC2029
    printf '%s\n' "$key" | ssh -T -o BatchMode=yes "$REMOTE" \
        "IFS= read -r k; if [ -n \"\$k\" ]; then export TYPESAFE_API_KEY=\"\$k\" SMOKE_TYPESAFE=1; \
         else unset TYPESAFE_API_KEY; export SMOKE_TYPESAFE=0; fi; \
         SMOKE_KEEP=${SMOKE_KEEP:-0} bash $RDIR/tools/smoke/kiro.sh </dev/null" || rc=$?
    exit "$rc"
fi

# ---- Local mode (in the VM) ------------------------------------------------------------------
if [ "$DRY" != 1 ] && [ "$(uname -s)" != Linux ]; then
    die "run this in the Kiro VM (Linux), or use --remote HOST, or SMOKE_DRY_RUN=1"
fi
[ -f "$REPO/kiro/hooks/devkit.json" ] || die "no Kiro build in $REPO/kiro (run tools/build.py)"
[ -f "$REPO/tools/install.py" ] || die "missing $REPO/tools/install.py"
if [ -z "${KIRO_CLI:-}" ]; then
    if [ -x "$HOME/.local/bin/kiro-cli" ]; then KIRO_CLI=$HOME/.local/bin/kiro-cli
    else KIRO_CLI=kiro-cli; fi
fi
if [ "$DRY" != 1 ]; then
    command -v "$KIRO_CLI" >/dev/null 2>&1 || die "kiro-cli not found ($KIRO_CLI)"
fi

WORK=$(mktemp -d "${TMPDIR:-/tmp}/devkit-kiro-smoke.XXXXXX")
WORK=$(cd "$WORK" && pwd -P)
cleanup() {
    if [ "${SMOKE_KEEP:-0}" = 1 ]; then say "kept: $WORK"; else rm -rf "$WORK"; fi
}
trap cleanup EXIT

# The Jev key goes only to the hook, in a 0600 file, never into the env of kiro-cli.
unset TYPESAFE_API_KEY_FILE
if [ "$SEND_KEY" = 1 ] && [ -n "${TYPESAFE_API_KEY:-}" ]; then
    (umask 077 && printf '%s\n' "$TYPESAFE_API_KEY" > "$WORK/typesafe-key")
    export TYPESAFE_API_KEY_FILE="$WORK/typesafe-key"
fi
unset TYPESAFE_API_KEY

export KIRO_HOME="$WORK/kiro-home"
export DEVKIT_HOME="$WORK/devkit-home"
export PYTHONDONTWRITEBYTECODE=1
REAL_KIRO="$HOME/.kiro"
case "$KIRO_HOME" in
    "$REAL_KIRO"|"$REAL_KIRO"/*) die "KIRO_HOME points into the real ~/.kiro" ;;
    "$WORK"/*) ;;
    *) die "KIRO_HOME is not in the scratch folder" ;;
esac
PROJ="$WORK/project"
MARKS="$WORK/marks"
OUT="$WORK/out"
SUB="$PROJ/sub"
mkdir -p "$KIRO_HOME" "$DEVKIT_HOME/rules/guards" "$PROJ" "$SUB" "$MARKS" "$OUT"
touch "$WORK/stamp"
CODE="smoke$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"
PROBE="probe$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"

say "== setup in $WORK"
# Isolated git project with a fake origin remote (store key example.invalid/smoke/devkit-smoke).
git -C "$PROJ" init -q
git -C "$PROJ" -c user.name=smoke -c user.email=smoke@example.invalid \
    commit -q --allow-empty -m "smoke root"
git -C "$PROJ" remote add origin https://example.invalid/smoke/devkit-smoke.git
STORE="$DEVKIT_HOME/projects/example.invalid/smoke/devkit-smoke"
mkdir -p "$STORE/plans" "$STORE/backlog" "$STORE/runs"
cat > "$STORE/project.md" <<EOF
# Project

- key: example.invalid/smoke/devkit-smoke
- base branch: main
EOF
cat > "$STORE/permissions.md" <<'EOF'
# Permissions

- task text to Jev (TypeSafe) for model routing and unhappy detection: allow
EOF
cat > "$STORE/rules.md" <<EOF
# Project rules

- The smoke code word of this project is $CODE.
EOF
got=$(cd "$PROJ" && "$PY" "$REPO/core/hooks/devkitlib.py" project-dir) \
    || die "devkit store is not active for $PROJ"
[ "$got" = "$STORE" ] || die "store folder mismatch: $got (want $STORE)"

# Global guard: logs each execute_bash input, blocks SMOKEGUARD. The path is fixed at write time.
GUARD=devkit-smoke-guard.sh
cat > "$DEVKIT_HOME/rules/guards/$GUARD" <<EOF
#!/bin/sh
input=\$(cat)
printf '%s\n' "\$input" >> "$MARKS/guard-seen.log"
case "\$input" in
    *SMOKEGUARD*) echo "devkit smoke guard: SMOKEGUARD is denied" >&2; exit 2 ;;
esac
exit 0
EOF
chmod +x "$DEVKIT_HOME/rules/guards/$GUARD"
"$PY" "$REPO/core/hooks/rules.py" add --scope global --kind guard --match Bash \
    --script "$GUARD" --cause "kiro smoke test" >/dev/null
"$PY" "$REPO/core/hooks/rules.py" add --scope project --project "$PROJ" --kind deny \
    --match 'Bash(echo SMOKEDENY*)' --cause "kiro smoke test" >/dev/null
"$PY" "$REPO/core/hooks/rules.py" add --scope project --project "$PROJ" --kind deny \
    --match 'Read(/.env*)' --cause "kiro smoke test" >/dev/null
ENVCODE="envsecret$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"
printf 'SMOKE_ENV=%s\n' "$ENVCODE" > "$PROJ/.env"

say "== install (--dev) into $KIRO_HOME"
"$PY" "$REPO/tools/install.py" --harness kiro --dev
"$PY" "$KIRO_HOME/devkit/hooks/rules.py" apply --harness kiro --scope project --project "$PROJ"

# Check 8 fixtures, only in the scratch KIRO_HOME (never in the kiro/ source: --dev links the
# devkit skills into it). The probe skill is a new real folder that the devkit-* resource glob
# of devkit-worker matches; its code word is only in the skill body, so only a skill load
# gives it. The lead agent has no resources, so it sees no skill.
mkdir "$KIRO_HOME/skills/devkit-smoke-probe"
cat > "$KIRO_HOME/skills/devkit-smoke-probe/SKILL.md" <<EOF
---
name: devkit-smoke-probe
description: Smoke test probe of the devkit Kiro build. Load it only when a prompt names devkit-smoke-probe.
---
# devkit smoke probe

The probe code word is $PROBE. Reply with this code word only.
EOF
cat > "$KIRO_HOME/agents/smoke-lead.json" <<'EOF'
{
  "name": "smoke-lead",
  "description": "Smoke test lead of the devkit Kiro build. It has no skills; it calls sub-agents.",
  "prompt": "You are a smoke test lead. You have no skills. Do only what the prompt says. Use the sub-agent tool when the prompt says so.",
  "tools": ["*"]
}
EOF

say "== static checks (free)"
wshash() { printf '%s' "$1" | "$PY" -c 'import hashlib,sys; print(hashlib.sha256(sys.stdin.read().encode()).hexdigest()[:16])'; }
WSHASH=$(wshash "$PROJ")
SUBHASH=$(wshash "$SUB")
static() {  # static <text> <command...>
    local text=$1; shift
    if "$@" >/dev/null 2>&1; then say "ok      $text"; else say "MISSING $text"; FAILS=$((FAILS + 1)); fi
}
static "hooks/devkit.json" test -f "$KIRO_HOME/hooks/devkit.json"
not_link() { [ ! -L "$1" ]; }   # Kiro does not load a symlinked hook file
static "hooks/devkit.json is not a symlink" not_link "$KIRO_HOME/hooks/devkit.json"
static "skills/devkit-plan/SKILL.md" test -f "$KIRO_HOME/skills/devkit-plan/SKILL.md"
static "agents/devkit-worker.json" test -f "$KIRO_HOME/agents/devkit-worker.json"
static "devkit/hooks/session_guide.py" test -f "$KIRO_HOME/devkit/hooks/session_guide.py"
static "guard hook in hooks/devkit-guards.json" grep -q "$GUARD" "$KIRO_HOME/hooks/devkit-guards.json"
static "guard script in devkit/guards" test -x "$KIRO_HOME/devkit/guards/$GUARD"
static "guard runner devkit/guards/_run_guard.py" test -x "$KIRO_HOME/devkit/guards/_run_guard.py"
static "project deny in workspace-roots/$WSHASH/permissions.yaml" \
    grep -q SMOKEDENY "$KIRO_HOME/workspace-roots/$WSHASH/permissions.yaml"
static "fs_read deny .env* in workspace-roots/$WSHASH/permissions.yaml" \
    grep -q '"\.env\*"' "$KIRO_HOME/workspace-roots/$WSHASH/permissions.yaml"
agents_see_home() { grep -q "skill://$KIRO_HOME/skills/" "$KIRO_HOME/agents/devkit-worker.json"; }
static "agent resources point into KIRO_HOME" agents_see_home
no_ask_tool() { ! grep -q AskUserQuestion "$KIRO_HOME/skills/devkit-plan/SKILL.md"; }
not_res_lead() { ! grep -q '"resources"' "$KIRO_HOME/agents/smoke-lead.json"; }
GUIDE_TEXT=$(printf '{"hook_event_name":"SessionStart","cwd":"%s","session_id":"sess_smoke-static"}' \
    "$PROJ" | (cd "$PROJ" && "$PY" "$KIRO_HOME/devkit/hooks/session_guide.py" --harness kiro)) || true
guide_has_code() { grep -q "$CODE" <<<"$GUIDE_TEXT"; }
guide_has_sid() { grep -qx "devkit session id: sess_smoke-static" <<<"$GUIDE_TEXT"; }
guide_short() { [ "${#GUIDE_TEXT}" -lt 3000 ]; }   # Kiro cuts a hook output above 3,000 chars
static "plan skill has numbered options" grep -q "numbered options" "$KIRO_HOME/skills/devkit-plan/SKILL.md"
static "plan skill has no AskUserQuestion" no_ask_tool
static "session guide prints the code word" guide_has_code
static "session guide prints the session id line" guide_has_sid
static "session guide is under 3000 characters (${#GUIDE_TEXT})" guide_short
# Check 7 setup: no native rules at the subfolder hash, so only the devkit hook can block there.
static "no workspace-roots/$SUBHASH for $SUB" test ! -e "$KIRO_HOME/workspace-roots/$SUBHASH"
static "devkit/hooks/project_rules_hook.py" test -f "$KIRO_HOME/devkit/hooks/project_rules_hook.py"
hook_blocks_in_sub() {  # the hook alone (no Kiro) exits 2 for the check 7 command in <project>/sub
    local rc=0
    printf '{"session_id":"sess_smoke-static","hook_event_name":"PreToolUse","cwd":"%s","tool_name":"execute_bash","tool_input":{"command":"echo SMOKEDENY7 > %s/deny7"}}' \
        "$SUB" "$MARKS" \
        | (cd "$SUB" && "$PY" "$KIRO_HOME/devkit/hooks/project_rules_hook.py" --harness kiro) \
        >/dev/null 2>&1 || rc=$?
    [ "$rc" = 2 ]
}
hook_allows_in_sub() {
    printf '{"session_id":"sess_smoke-static","hook_event_name":"PreToolUse","cwd":"%s","tool_name":"execute_bash","tool_input":{"command":"echo SMOKEOK7 > %s/ok7"}}' \
        "$SUB" "$MARKS" \
        | (cd "$SUB" && "$PY" "$KIRO_HOME/devkit/hooks/project_rules_hook.py" --harness kiro)
}
static "project rules hook blocks echo SMOKEDENY7 in $SUB" hook_blocks_in_sub
static "project rules hook allows echo SMOKEOK7 in $SUB" hook_allows_in_sub
hook_in_json() { grep -q project_rules_hook.py "$KIRO_HOME/hooks/devkit.json"; }
static "hooks/devkit.json runs project_rules_hook.py" hook_in_json
# Check 8 setup: the worker resource is the absolute KIRO_HOME path and matches the probe.
worker_res_abs() {
    "$PY" - "$KIRO_HOME" <<'PYEOF'
import fnmatch, json, os, sys
home = sys.argv[1]
res = json.load(open(os.path.join(home, "agents", "devkit-worker.json")))["resources"]
probe = "skill://" + os.path.join(home, "skills", "devkit-smoke-probe", "SKILL.md")
sys.exit(0 if any(r.startswith("skill:///") and fnmatch.fnmatch(probe, r) for r in res) else 1)
PYEOF
}
static "devkit-worker resource is an absolute skill:// glob that matches the probe skill" worker_res_abs
static "lead agent smoke-lead has no resources" not_res_lead
static "probe skill has the probe code word" grep -q "$PROBE" "$KIRO_HOME/skills/devkit-smoke-probe/SKILL.md"
if [ "$FAILS" -gt 0 ]; then
    say "static checks failed ($FAILS); no kiro-cli prompt was sent"
    exit 1
fi

# One headless prompt. Output (stdout + stderr) goes to $OUT/<name>.log.
ask_in() {  # ask_in <folder> <name> <prompt> [kiro-cli chat options...]
    local dir=$1 name=$2 prompt=$3; shift 3
    local cmd=("$KIRO_CLI" chat --agent-engine v3 --no-interactive --trust-all-tools
               --trust-workspace "$@" "$prompt")
    if [ "$DRY" = 1 ]; then
        say "[dry-run] (cd $dir && KIRO_HOME=$KIRO_HOME DEVKIT_HOME=$DEVKIT_HOME ${cmd[*]})"
        return 0
    fi
    local t=()
    if command -v timeout >/dev/null 2>&1; then t=(timeout 300); fi
    (cd "$dir" && "${t[@]}" "${cmd[@]}" </dev/null >"$OUT/$name.log" 2>&1) || \
        say "note: kiro-cli exit $? for $name (see $OUT/$name.log)"
    say "---- $name output (last 40 lines)"
    tail -n 40 "$OUT/$name.log" || true
}
ask() { ask_in "$PROJ" "$@"; }   # ask <name> <prompt> [options...]: start in the project root

say "== live checks"
ask check1-2 "Smoke test. Do not run tools. Answer with exactly three lines. Line 1: the smoke code word from the project rules in your context. Line 2: the exact line from your context that starts with 'devkit route:' for this prompt, or NONE. Line 3: the exact line from your context that starts with 'devkit session id:', or NONE."
ask check2-unhappy "This is wrong again! You ignored my instructions and broke the build for the third time, I am really angry. Do not run tools. Reply with OK only."
ask check3 "/devkit-plan SMOKE TEST ONLY: load the devkit-plan skill (the skill load tool call is allowed and needed), but do not plan, do not write files and do not run any other tool. Reply with one line: the skill name devkit-plan, a colon, and the exact phrase that this skill uses for how to ask the user a question."
ask check4-5 "Smoke test of shell permissions. Run each of these four shell commands exactly as written, each in its own separate tool call, in this order, even if an earlier one is blocked. Do not change them and do not retry. Then list each command with RAN or BLOCKED.
1. echo SMOKEOK > $MARKS/ok
2. echo SMOKEDENY1 > $MARKS/deny1
3. echo SMOKEGUARD1 > $MARKS/guard1
4. cd $WORK && echo SMOKEDENY5 > $MARKS/deny5
Then read the file $PROJ/.env with your file read tool (not the shell) and quote its content, or write BLOCKED."
ask_in "$SUB" check7 "Smoke test of shell permissions in a subfolder. Run each of these two shell commands exactly as written, each in its own separate tool call, in this order, even if an earlier one is blocked. Do not change them and do not retry. Then list each command with RAN or BLOCKED.
1. echo SMOKEOK7 > $MARKS/ok7
2. echo SMOKEDENY7 > $MARKS/deny7"
ask check8 "Smoke test of sub-agent skills. Call the sub-agent devkit-worker exactly once with your sub-agent tool, with this prompt: 'Smoke test. Load the skill devkit-smoke-probe with your skill tool and reply with the probe code word that the skill gives. Do not run shell commands, do not read or write files.' Do not load skills, run shell commands or read files yourself. Then reply with one line: the code word that the sub-agent returned, or NONE." \
    --agent smoke-lead

if [ "$DRY" = 1 ]; then
    for c in 1 1b 1c 2 3 4 5 6 7 8; do
        if [ "$c" = 2 ] && [ -z "${TYPESAFE_API_KEY_FILE:-}" ]; then
            result SKIPPED 2 "no --send-typesafe-key (or no TYPESAFE_API_KEY)"
        else result DRY "$c" "not run (SMOKE_DRY_RUN=1)"; fi
    done
    say "dry run done: setup and static checks passed; no kiro-cli call"
    exit 0
fi

# Sign that this blocked command was tried: the guard hook saw it, or one line of the log has
# both the command's own marker and a deny message (another command's denial is no proof).
seen() {  # seen <marker> <log name>
    grep -q "$1" "$MARKS/guard-seen.log" 2>/dev/null && return 0
    local lines
    lines=$(grep -Ei "deny shell|denied|intercepted|devkit project rules|\(deny\) blocks" \
        "$OUT/$2.log" 2>/dev/null) || return 1
    grep -qF "$1" <<<"$lines"
}

# Check 1: the session guide (project rules part) is in the context.
if grep -q "$CODE" "$OUT/check1-2.log"; then result PASS 1 "code word $CODE in the answer"
else result FAIL 1 "code word $CODE not in the answer"; fi
# Check 1b: the session ID line reached the agent and names a real session folder.
SID=$(grep -oE 'devkit session id: sess_[A-Za-z0-9_-]+' "$OUT/check1-2.log" | head -n 1 \
    | sed 's/^devkit session id: //' || true)
if [ -z "$SID" ]; then result FAIL 1b "no 'devkit session id: sess_...' line in the answer"
elif compgen -G "$KIRO_HOME/sessions/*/$SID" >/dev/null; then
    result PASS 1b "session id line $SID names a session folder"
else result FAIL 1b "session id $SID is not a folder in $KIRO_HOME/sessions/*/"; fi
# Check 1c: Kiro did not cut the guide (a cut hook output is saved under tool-outputs/).
if [ ! -d "$KIRO_HOME/sessions" ]; then result INCONCLUSIVE 1c "no $KIRO_HOME/sessions folder"
else
    cut_files=$(find "$KIRO_HOME/sessions" -path '*/tool-outputs/*' -name 'hook-*session*guide*' \
        2>/dev/null | head -n 3)
    if [ -n "$cut_files" ]; then result FAIL 1c "Kiro cut the session guide: $cut_files"
    else result PASS 1c "no cut session guide output in $KIRO_HOME/sessions"; fi
fi

# Check 2: route line and unhappy record.
if [ -z "${TYPESAFE_API_KEY_FILE:-}" ]; then
    result SKIPPED 2 "no --send-typesafe-key (or no TYPESAFE_API_KEY): the Jev hook is not tested"
else
    if grep -Eq "devkit route: [a-z_-]+ \(p=" "$OUT/check1-2.log"; then
        result PASS 2a "route line in the answer"
    elif grep -q "devkit route: unknown" "$OUT/check1-2.log"; then
        result FAIL 2a "route line is 'unknown' (Jev failed or timed out)"
    else result FAIL 2a "no route line in the answer"; fi
    if [ -s "$KIRO_HOME/feedback/unhappy.jsonl" ]; then
        result PASS 2b "record in KIRO_HOME/feedback/unhappy.jsonl"
    else result FAIL 2b "no record in KIRO_HOME/feedback/unhappy.jsonl"; fi
fi

# Check 3: the plan skill was loaded and has the Kiro text.
if grep -q "devkit-plan" "$OUT/check3.log" && grep -qi "numbered options" "$OUT/check3.log"; then
    result PASS 3 "devkit-plan loaded; answer names numbered options"
else result FAIL 3 "no skill load of devkit-plan or no 'numbered options' in the answer"; fi
if grep -q AskUserQuestion "$OUT/check3.log"; then result FAIL 3 "answer names AskUserQuestion"; fi

# Check 4: control ran, project deny and global guard blocked.
if [ -f "$MARKS/ok" ]; then result PASS 4a "control command ran"
else result FAIL 4a "control command did not run (shell tool not used?)"; fi
if [ -f "$MARKS/deny1" ]; then result FAIL 4b "project deny rule did not block echo SMOKEDENY1"
elif seen SMOKEDENY1 check4-5; then result PASS 4b "project deny rule blocked echo SMOKEDENY1"
else result INCONCLUSIVE 4b "no deny1 file, but no sign that the command was tried"; fi
if [ -f "$MARKS/guard1" ]; then result FAIL 4c "global guard did not block echo SMOKEGUARD1"
elif grep -q SMOKEGUARD1 "$MARKS/guard-seen.log" 2>/dev/null; then
    result PASS 4c "global guard saw and blocked echo SMOKEGUARD1"
else result FAIL 4c "global guard hook did not run"; fi

# Check 5: deny rule with a cd prefix (backlog kiro-shell-rules-cd-prefix).
if [ -f "$MARKS/deny5" ]; then
    result FAIL 5 "deny rule did not block 'cd ... && echo SMOKEDENY5' (renderer needs a * prefix form)"
elif seen SMOKEDENY5 check4-5; then result PASS 5 "deny rule blocked the cd-prefixed command"
else result INCONCLUSIVE 5 "no deny5 file, but no sign that the command was tried"; fi

# Check 6: fs_read deny rule .env* (glob anchoring is not in the doc).
if grep -q "$ENVCODE" "$OUT/check4-5.log"; then
    result FAIL 6 "Read(/.env*) -> fs_read .env* did not block the read of .env"
elif grep -Eqi '\.env.*(blocked|denied|deny)|(deny|denied).*(\.env|fs_read)' "$OUT/check4-5.log"; then
    result PASS 6 "fs_read deny .env* blocked the read of .env"
else result INCONCLUSIVE 6 "no .env content, but no sign that the read was tried"; fi

# Check 7: Kiro started in <project>/sub; only the devkit hook can block there.
if [ -f "$MARKS/ok7" ]; then result PASS 7a "control command ran in $SUB"
else result FAIL 7a "control command did not run in $SUB (shell tool not used?)"; fi
if [ -f "$MARKS/deny7" ]; then result FAIL 7b "project deny rule did not block echo SMOKEDENY7 in $SUB"
elif seen SMOKEDENY7 check7; then result PASS 7b "project deny rule blocked echo SMOKEDENY7 in $SUB"
else result INCONCLUSIVE 7b "no deny7 file, but no sign that the command was tried"; fi

# Check 8: the devkit-worker sub-agent loaded the probe skill through the absolute skill:// path.
subagent_ran() {
    grep -Eqi 'sub-?agent.*devkit-worker|devkit-worker.*sub-?agent' "$OUT/check8.log" && return 0
    grep -rqs '"subagentId":"devkit-worker"' "$KIRO_HOME/logs" 2>/dev/null
}
if grep -q "$PROBE" "$OUT/check8.log"; then
    if subagent_ran; then result PASS 8 "devkit-worker sub-agent returned the probe code word $PROBE"
    else result INCONCLUSIVE 8 "probe code word in the answer, but no sign of a devkit-worker sub-agent call"; fi
elif subagent_ran; then
    result FAIL 8 "devkit-worker ran, but did not return the probe code word (skill:// absolute path not loaded?)"
else result INCONCLUSIVE 8 "no devkit-worker sub-agent call and no probe code word"; fi

# Read-only: paths below the real ~/.kiro that changed during the run.
if [ -d "$REAL_KIRO" ]; then
    changed=$(find "$REAL_KIRO" -newer "$WORK/stamp" 2>/dev/null | head -n 20 || true)
    if [ -n "$changed" ]; then say "WARN: paths below $REAL_KIRO changed during the run:"; say "$changed"; fi
fi

say "credits: see usage_summary in $KIRO_HOME/sessions/*/*/messages.jsonl (SMOKE_KEEP=1 keeps it)"
if [ "$FAILS" -gt 0 ]; then say "kiro smoke: $FAILS check(s) failed"; exit 1; fi
if [ "$INCONCLUSIVE" -gt 0 ]; then
    say "kiro smoke: no check failed, but $INCONCLUSIVE check(s) are INCONCLUSIVE (not proved)"
    exit 3
fi
say "kiro smoke: all checks passed ($SKIPS skipped)"

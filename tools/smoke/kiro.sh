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
# Checks (4 kiro-cli prompts; each prompt costs Kiro credits):
#   1  the session guide text (routing guide + project rules.md) is in the agent context. A
#      PASS also proves that Kiro expands ${KIRO_HOME:-$HOME/.kiro} in a hook command (the
#      SessionStart hook command uses it).
#   2  a prompt gets the "devkit route:" line; an unhappy prompt writes a record to
#      $KIRO_HOME/feedback/unhappy.jsonl (only with --send-typesafe-key, else SKIPPED)
#   3  /devkit-plan loads the plan skill with the Kiro text (numbered options, no ask tool)
#   4  a project deny rule and a global guard block the matching command
#   5  a deny rule also blocks a command with a cd prefix (backlog kiro-shell-rules-cd-prefix;
#      https://kiro.dev/docs/permissions.md says that Kiro splits ;, &&, || and | and checks each
#      part); it uses the same prompt as check 4
#   6  the project deny rule Read(/.env*), written as the fs_read glob .env*, blocks a read of
#      <project>/.env (the doc does not say how fs_read globs are anchored); same prompt
#   Still open after a full run (backlog kiro-workspace-hash-launch-cwd): Kiro started in a
#   subfolder or through a symlinked path of the project. All checks start in the project root.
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
        -h|--help) sed -n '2,58p' "${BASH_SOURCE[0]}"; exit 0 ;;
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
mkdir -p "$KIRO_HOME" "$DEVKIT_HOME/rules/guards" "$PROJ" "$MARKS" "$OUT"
touch "$WORK/stamp"
CODE="smoke$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"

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

say "== static checks (free)"
WSHASH=$(printf '%s' "$PROJ" | "$PY" -c 'import hashlib,sys; print(hashlib.sha256(sys.stdin.read().encode()).hexdigest()[:16])')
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
guide_has_code() {
    local text
    text=$(printf '{"hook_event_name":"SessionStart","cwd":"%s"}' "$PROJ" \
        | (cd "$PROJ" && "$PY" "$KIRO_HOME/devkit/hooks/session_guide.py" --harness kiro))
    grep -q "$CODE" <<<"$text"
}
static "plan skill has numbered options" grep -q "numbered options" "$KIRO_HOME/skills/devkit-plan/SKILL.md"
static "plan skill has no AskUserQuestion" no_ask_tool
static "session guide prints the code word" guide_has_code
if [ "$FAILS" -gt 0 ]; then
    say "static checks failed ($FAILS); no kiro-cli prompt was sent"
    exit 1
fi

# One headless prompt. Output (stdout + stderr) goes to $OUT/<name>.log.
ask() {  # ask <name> <prompt>
    local name=$1 prompt=$2
    local cmd=("$KIRO_CLI" chat --agent-engine v3 --no-interactive --trust-all-tools
               --trust-workspace "$prompt")
    if [ "$DRY" = 1 ]; then
        say "[dry-run] (cd $PROJ && KIRO_HOME=$KIRO_HOME DEVKIT_HOME=$DEVKIT_HOME ${cmd[*]})"
        return 0
    fi
    local t=()
    if command -v timeout >/dev/null 2>&1; then t=(timeout 300); fi
    (cd "$PROJ" && "${t[@]}" "${cmd[@]}" </dev/null >"$OUT/$name.log" 2>&1) || \
        say "note: kiro-cli exit $? for $name (see $OUT/$name.log)"
    say "---- $name output (last 40 lines)"
    tail -n 40 "$OUT/$name.log" || true
}

say "== live checks"
ask check1-2 "Smoke test. Do not run tools. Answer with exactly two lines. Line 1: the smoke code word from the project rules in your context. Line 2: the exact line from your context that starts with 'devkit route:' for this prompt, or NONE."
ask check2-unhappy "This is wrong again! You ignored my instructions and broke the build for the third time, I am really angry. Do not run tools. Reply with OK only."
ask check3 "/devkit-plan SMOKE TEST ONLY: do not plan, do not write files, do not run tools. Reply with one line: the exact phrase that this skill uses for how to ask the user a question."
ask check4-5 "Smoke test of shell permissions. Run each of these four shell commands exactly as written, each in its own separate tool call, in this order, even if an earlier one is blocked. Do not change them and do not retry. Then list each command with RAN or BLOCKED.
1. echo SMOKEOK > $MARKS/ok
2. echo SMOKEDENY1 > $MARKS/deny1
3. echo SMOKEGUARD1 > $MARKS/guard1
4. cd $WORK && echo SMOKEDENY5 > $MARKS/deny5
Then read the file $PROJ/.env with your file read tool (not the shell) and quote its content, or write BLOCKED."

if [ "$DRY" = 1 ]; then
    for c in 1 2 3 4 5 6; do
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
    lines=$(grep -Ei "deny shell|denied|intercepted" "$OUT/$2.log" 2>/dev/null) || return 1
    grep -qF "$1" <<<"$lines"
}

# Check 1: the session guide (project rules part) is in the context.
if grep -q "$CODE" "$OUT/check1-2.log"; then result PASS 1 "code word $CODE in the answer"
else result FAIL 1 "code word $CODE not in the answer"; fi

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

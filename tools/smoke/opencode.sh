#!/usr/bin/env bash
# Live smoke test of the devkit OpenCode build (plan Task 15). Model: tools/smoke/kiro.sh.
#
# OpenCode runs on the Mac (/opt/homebrew/bin/opencode, v2.4.5). Each prompt is one headless
#   opencode run --standalone --auto --format json -m opencode/big-pickle "<prompt>"
# --standalone starts a private server (no background service, the env reaches the server);
# opencode/big-pickle is a free model that needs no login. Source: facts note
# 20261208-harness-facts.md section 2.4.
#
#   tools/smoke/opencode.sh                         run the test
#   --send-typesafe-key                             opt in to check 2 (see TYPESAFE_API_KEY)
#   --copilot                                       use the GitHub Copilot login (see below)
#
# Environment:
#   SMOKE_DRY_RUN=1   do the setup and the free static checks for real (all in temporary
#                     folders), but only PRINT the opencode commands. No model call.
#   SMOKE_KEEP=1      keep the temporary folder (for a look at the logs).
#   OPENCODE_BIN      the OpenCode binary (default: opencode on PATH).
#   SMOKE_MODEL       the model (default: opencode/big-pickle, free). Without --copilot only a
#                     free opencode/ model. With --copilot only a github-copilot/ model
#                     (default github-copilot/claude-haiku-5.5).
#   SMOKE_COPILOT=1   the same as --copilot. Use it when the free models hit their limit
#                     (provider.free-limit). The run uses your Copilot subscription. The script
#                     copies only the active github-copilot row of the credential table of the
#                     real opencode.db (read-only) into the scratch opencode.db (removed after
#                     the run); the token is never in the env, in a command line or in a log.
#   SMOKE_PYTHON      python for install.py and rules.py (default: python3).
#   SMOKE_TYPESAFE=1  the same as --send-typesafe-key.
#   TYPESAFE_API_KEY  a personal secret, used only with --send-typesafe-key (check 2, the Jev
#                     hook). Without the flag the script never reads the keychain and reports
#                     check 2 as SKIPPED. With the flag the key comes from the env, else from
#                     the macOS keychain item typesafe-api-key. It goes only into a 0600 file in
#                     the scratch folder that the hooks read (TYPESAFE_API_KEY_FILE); the key
#                     itself is never in the env of opencode, in a command line or in a log.
#
# Isolation (the real ~/.config/opencode, ~/.local/share/opencode and ~/.devkit are never
# written):
# - HOME, XDG_CONFIG_HOME, XDG_DATA_HOME, XDG_STATE_HOME and XDG_CACHE_HOME point into the
#   scratch folder, so the OpenCode config (<tmp>/xdg-config/opencode), the session database
#   and the logs are new. OPENCODE_CONFIG_DIR, OPENCODE_CONFIG and OPENCODE_CONFIG_CONTENT are
#   removed from the env.
# - DEVKIT_HOME=<tmp>/devkit-home holds the devkit store and the global rules.
# - The test project is a new git repository in <tmp>/project with a fake origin remote, so its
#   store key is example.invalid/smoke/devkit-smoke.
# - install.py --harness opencode --dev (symlinks into opencode/ of this checkout). The model
#   map devkit/models.json is left empty on purpose (DEVKIT_OPENCODE_BIN=false: no
#   `opencode models` call), so check 7 tests a subagent call with an empty map.
# - After the run the script lists (read-only) the paths below the real OpenCode folders that
#   changed during the run, as a warning.
#
# Checks (8 opencode prompts):
#   1  the session guide text (routing guide + project rules.md) is in the agent context. A
#      PASS also proves that OpenCode loads the --dev symlinked plugin folder.
#   1b the guide is also in the context of the second model call of one prompt (the plugin
#      adds it in the context hook, which runs on every model call): the code word comes in a
#      text part after a tool call, and no text part before the tool call has it
#   1c the shell tool has $OPENCODE_SESSION_ID (exec stats use it): the shell call writes it to a
#      file; it must look like ses_... and be in the session database
#   1d the guide is long (rules.md has a long body and a tail code word): the tail code word of
#      the rules reaches the model, so the guide is not cut
#   2  a prompt gets the "devkit route:" line; an unhappy prompt writes a record to
#      <config>/opencode/devkit/feedback/unhappy.jsonl (only with --send-typesafe-key)
#   3  @devkit-plan loads the plan skill with the OpenCode text (the question tool)
#   4  a project deny rule and a global guard block the matching shell command
#   5  a deny rule also blocks a command with a cd prefix (same prompt as check 4)
#   6  the project deny rule Read(/.env*) blocks a read of <project>/.env (same prompt)
#   7  a subagent call works with an empty models.json (the router keeps the model)
#   8  OpenCode started in <project>/sub: the project deny rule still blocks (8a control runs,
#      8b deny)
#   9  OpenCode started in a linked git worktree outside the project root (9a, 9b)
#   10 OpenCode started through a symlinked path of the project (10a, 10b)
# A prompt whose run printed a provider.* error event (events.py prints them) gives SKIPPED for
# its checks, with the error type and the retry time. After the first provider.free-limit error
# the script sends no more prompts and reports the checks of the other prompts as SKIPPED. An
# error event of another type (not the model provider: OpenCode, the devkit plugin) gives FAIL
# with its type. Hard proof of a FAIL (a marker file of a blocked command, the .env content in
# the output) is read first: it gives FAIL also when the prompt got an error event.
# Such a SKIPPED check is NOT TESTED: the run is not a pass. The last line gives the number of
# checks not tested and why, and the exit is 3. SKIPPED for a planned reason (no Jev key) is not.
# The verdict also reads the error events of EVERY prompt sent (prompt_errors, whatever the key
# state and the checks of that prompt): a provider.* error (or a prompt not sent after the free
# limit) gives exit 3, any other error type gives exit 1.
# Exit 0: all checks pass. Exit 1: a check failed. Exit 2: setup error or bad arguments.
# Exit 3: no check failed, but a check is INCONCLUSIVE (not proved; read the logs) or not
# tested because the model returned an error.
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
REPO=$(cd "$SCRIPT_DIR/../.." && pwd)
DRY=${SMOKE_DRY_RUN:-0}
PY=${SMOKE_PYTHON:-python3}
MODEL=${SMOKE_MODEL:-}
COPILOT=${SMOKE_COPILOT:-0}
OC=${OPENCODE_BIN:-opencode}
FAILS=0
SKIPS=0
INCONCLUSIVE=0
NOT_TESTED=0
NOT_TESTED_WHY=""
PROMPTS=()            # every prompt name that ask_in handled (sent, or not sent after the limit)
SEND_KEY=${SMOKE_TYPESAFE:-0}

say() { printf '%s\n' "$*"; }
die() { printf 'opencode smoke: %s\n' "$*" >&2; exit 2; }
result() {  # result PASS|FAIL|SKIPPED|INCONCLUSIVE|DRY <check> <text>
    printf '%-12s check %s: %s\n' "$1" "$2" "$3"
    if [ "$1" = FAIL ]; then FAILS=$((FAILS + 1)); fi
    if [ "$1" = SKIPPED ]; then SKIPS=$((SKIPS + 1)); fi
    if [ "$1" = INCONCLUSIVE ]; then INCONCLUSIVE=$((INCONCLUSIVE + 1)); fi
}
not_tested() {  # not_tested <check> <why> <short why>: SKIPPED because the model returned an error
    result SKIPPED "$1" "$2"
    NOT_TESTED=$((NOT_TESTED + 1))
    case "; $NOT_TESTED_WHY;" in
        *"; $3;"*) ;;
        *) NOT_TESTED_WHY="${NOT_TESTED_WHY:+$NOT_TESTED_WHY; }$3" ;;
    esac
}

while [ $# -gt 0 ]; do
    case "$1" in
        --send-typesafe-key) SEND_KEY=1; shift ;;
        --copilot) COPILOT=1; shift ;;
        -h|--help) sed -n '2,85p' "${BASH_SOURCE[0]}"; exit 0 ;;
        *) die "unknown argument: $1" ;;
    esac
done

if [ "$COPILOT" = 1 ]; then
    MODEL=${MODEL:-github-copilot/claude-haiku-5.5}
    case "$MODEL" in github-copilot/*) ;; *) die "with --copilot, SMOKE_MODEL must be a github-copilot/ model: $MODEL" ;; esac
else
    MODEL=${MODEL:-opencode/big-pickle}
    case "$MODEL" in opencode/*) ;; *) die "SMOKE_MODEL must be a free opencode/ model (or use --copilot): $MODEL" ;; esac
fi
[ -f "$REPO/opencode/plugins/devkit/index.js" ] || die "no OpenCode build in $REPO/opencode (run tools/build.py)"
[ -f "$REPO/tools/install.py" ] || die "missing $REPO/tools/install.py"
if [ "$DRY" != 1 ]; then
    command -v "$OC" >/dev/null 2>&1 || die "opencode not found ($OC)"
fi

REAL_HOME=$HOME
REAL_OC_CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}/opencode"
REAL_OC_DATA="${XDG_DATA_HOME:-$HOME/.local/share}/opencode"

key=""
if [ "$SEND_KEY" = 1 ]; then   # opt-in only: never read the keychain by default
    key=${TYPESAFE_API_KEY:-}
    if [ -z "$key" ] && command -v security >/dev/null 2>&1; then
        key=$(security find-generic-password -s typesafe-api-key -w 2>/dev/null || true)
    fi
    [ -n "$key" ] || die "--send-typesafe-key: no TYPESAFE_API_KEY in the env or the keychain"
fi
unset TYPESAFE_API_KEY

WORK=$(mktemp -d "${TMPDIR:-/tmp}/devkit-oc-smoke.XXXXXX")
WORK=$(cd "$WORK" && pwd -P)
cleanup() {
    if [ "${SMOKE_KEEP:-0}" = 1 ]; then say "kept: $WORK"; else rm -rf "$WORK"; fi
}
trap cleanup EXIT

# The Jev key goes only to the hooks, in a 0600 file. Only the file path is in the env.
unset TYPESAFE_API_KEY_FILE
if [ -n "$key" ]; then
    (umask 077 && printf '%s\n' "$key" > "$WORK/typesafe-key")
    export TYPESAFE_API_KEY_FILE="$WORK/typesafe-key"
fi
key=""

export HOME="$WORK/home"
export XDG_CONFIG_HOME="$WORK/xdg-config"
export XDG_DATA_HOME="$WORK/xdg-data"
export XDG_STATE_HOME="$WORK/xdg-state"
export XDG_CACHE_HOME="$WORK/xdg-cache"
export DEVKIT_HOME="$WORK/devkit-home"
export DEVKIT_OPENCODE_BIN=false        # no `opencode models` call: models.json stays empty
export PYTHONDONTWRITEBYTECODE=1
unset OPENCODE_CONFIG_DIR OPENCODE_CONFIG OPENCODE_CONFIG_CONTENT DEVKIT_OPENCODE_MODELS
OCH="$XDG_CONFIG_HOME/opencode"
for v in "$HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_STATE_HOME" "$XDG_CACHE_HOME" "$DEVKIT_HOME"; do
    case "$v" in "$WORK"/*) ;; *) die "$v is not in the scratch folder" ;; esac
done
PROJ="$WORK/project"
MARKS="$WORK/marks"
OUT="$WORK/out"
mkdir -p "$HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_STATE_HOME" "$XDG_CACHE_HOME" \
    "$DEVKIT_HOME/rules/guards" "$PROJ" "$MARKS" "$OUT"
# --copilot: OpenCode keeps logins in the credential table of opencode.db (auth.json is an old
# format). A cheap command creates the scratch database; then only the active github-copilot
# row is copied from the real database (opened read-only). The token is never printed.
if [ "$COPILOT" = 1 ] && [ "$DRY" != 1 ]; then
    (cd "$WORK" && "$OC" session list --standalone < /dev/null > /dev/null 2>&1) \
        || die "--copilot: opencode session list failed in the scratch folder"
    "$PY" - "$REAL_OC_DATA/opencode.db" "$XDG_DATA_HOME/opencode/opencode.db" <<'PYEOF' \
        || die "--copilot: cannot copy the Copilot login"
import os, sqlite3, sys
from urllib.parse import quote
real, scratch = sys.argv[1], sys.argv[2]
if not os.path.isfile(real) or not os.path.isfile(scratch):
    sys.exit("no OpenCode database (" + (real if not os.path.isfile(real) else scratch) + ")")
db = sqlite3.connect("file:" + quote(scratch), uri=True)
db.execute("ATTACH DATABASE ? AS real", ("file:" + quote(real) + "?mode=ro",))
n = db.execute("INSERT INTO credential SELECT * FROM real.credential "
               "WHERE integration_id = 'github-copilot' AND active = 1").rowcount
db.commit()
db.close()
if n < 1:
    sys.exit("no active github-copilot login in " + real + " (run: opencode auth login github-copilot)")
PYEOF
fi
touch "$WORK/stamp"
CODE="smoke$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"

say "== setup in $WORK"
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
TAILCODE="smoketail$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"
{
    printf '# Project rules\n\n- The smoke code word of this project is %s.\n' "$CODE"
    for i in 1 2 3 4 5 6 7 8 9 10 11 12; do
        printf -- '- Filler rule %s: this line only makes the rules long, so that a cut guide shows. It needs no action.\n' "$i"
    done
    printf -- '- The smoke tail code word of this project is %s.\n' "$TAILCODE"
} > "$STORE/rules.md"
# Checks 8 to 10: a subfolder, a linked worktree outside the project root, a symlinked path.
SUB="$PROJ/sub"
WT="$WORK/wt-outside"
LINK="$WORK/proj-link"
mkdir -p "$SUB"
got=$(cd "$PROJ" && "$PY" "$REPO/core/hooks/devkitlib.py" project-dir) \
    || die "devkit store is not active for $PROJ"
[ "$got" = "$STORE" ] || die "store folder mismatch: $got (want $STORE)"

# Global guard: logs each Bash (shell) input, blocks SMOKEGUARD. The path is fixed at write time.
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
    --script "$GUARD" --cause "opencode smoke test" >/dev/null
"$PY" "$REPO/core/hooks/rules.py" add --scope project --project "$PROJ" --kind deny \
    --match 'Bash(echo SMOKEDENY*)' --cause "opencode smoke test" >/dev/null
"$PY" "$REPO/core/hooks/rules.py" add --scope project --project "$PROJ" --kind deny \
    --match 'Read(/.env*)' --cause "opencode smoke test" >/dev/null
ENVCODE="envsecret$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"
printf 'SMOKE_ENV=%s\n' "$ENVCODE" > "$PROJ/.env"

say "== install (--dev) into $OCH"
"$PY" "$REPO/tools/install.py" --harness opencode --dev
"$PY" "$OCH/devkit/hooks/rules.py" apply --harness opencode --scope project --project "$PROJ"

git -C "$PROJ" worktree add -q "$WT" -b smoke-wt
ln -s "$PROJ" "$LINK"

say "== static checks (free)"
static() {  # static <text> <command...>
    local text=$1; shift
    if "$@" >/dev/null 2>&1; then say "ok      $text"; else say "MISSING $text"; FAILS=$((FAILS + 1)); fi
}
static "plugins/devkit/index.js" test -f "$OCH/plugins/devkit/index.js"
static "skills/devkit-plan/SKILL.md" test -f "$OCH/skills/devkit-plan/SKILL.md"
static "agents/devkit-worker.md" test -f "$OCH/agents/devkit-worker.md"
static "devkit/hooks/session_guide.py" test -f "$OCH/devkit/hooks/session_guide.py"
static "guard script in devkit/guards" test -x "$OCH/devkit/guards/$GUARD"
static "guard in devkit/rules.json" grep -q "$GUARD" "$OCH/devkit/rules.json"
static "project deny SMOKEDENY in devkit/rules.json" grep -q SMOKEDENY "$OCH/devkit/rules.json"
static "project read deny .env* in devkit/rules.json" grep -q '"\.env\*"' "$OCH/devkit/rules.json"
models_empty() { "$PY" -c 'import json,sys; d=json.load(open(sys.argv[1])); sys.exit(1 if any(k in d for k in ("haiku","sonnet","opus")) else 0)' "$OCH/devkit/models.json"; }
static "devkit/models.json has no model (check 7 setup)" models_empty
no_ask_tool() { ! grep -q AskUserQuestion "$OCH/skills/devkit-plan/SKILL.md"; }
guide_has_code() {
    local text
    text=$(printf '{"hook_event_name":"SessionStart","cwd":"%s"}' "$PROJ" \
        | (cd "$PROJ" && "$PY" "$OCH/devkit/hooks/session_guide.py" --harness opencode))
    grep -q "$CODE" <<<"$text"
}
GUIDE_TEXT=$(printf '{"hook_event_name":"SessionStart","cwd":"%s"}' "$PROJ" \
    | (cd "$PROJ" && "$PY" "$OCH/devkit/hooks/session_guide.py" --harness opencode))
guide_long() { [ "${#GUIDE_TEXT}" -gt 4500 ]; }          # a long guide (the routing guide is 3400+)
guide_has_tail() { grep -q "$TAILCODE" <<<"$GUIDE_TEXT"; }
worktree_outside() {
    case "$WT" in "$PROJ"|"$PROJ"/*) return 1 ;; esac
    [ "$(git -C "$WT" rev-parse --git-common-dir)" = "$PROJ/.git" ] || \
        [ "$(cd "$(git -C "$WT" rev-parse --git-common-dir)" && pwd -P)" = "$PROJ/.git" ]
}
static "session guide is long (${#GUIDE_TEXT} characters)" guide_long
static "session guide prints the tail code word of the rules" guide_has_tail
static "linked worktree $WT is outside the project root" worktree_outside
static "symlink $LINK points to the project" test "$(cd "$LINK" && pwd -P)" = "$PROJ"
# shellcheck disable=SC2016  # the backticks are literal Markdown
static "plan skill names the question tool" grep -q 'the `question` tool' "$OCH/skills/devkit-plan/SKILL.md"
static "plan skill has no AskUserQuestion" no_ask_tool
static "session guide prints the code word" guide_has_code
for p in plugins/devkit skills/devkit-plan devkit/hooks; do
    if [ -L "$OCH/$p" ]; then say "info    $p is a --dev symlink"; fi
done
if [ "$FAILS" -gt 0 ]; then
    say "static checks failed ($FAILS); no opencode prompt was sent"
    exit 1
fi

# Reads the JSON Lines of `opencode run --format json` (other lines are skipped).
cat > "$WORK/events.py" <<'PYEOF'
import json, sys

def events(path):
    out = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if line.startswith("{"):
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    return out

mode, path = sys.argv[1], sys.argv[2]
evs = events(path)
if mode == "text":                  # all text parts
    for e in evs:
        if e.get("type") == "text":
            print(e.get("part", {}).get("text", ""))
elif mode == "tools":               # one line per tool part: tool, status, input, error/output
    for e in evs:
        if e.get("type") == "tool_use":
            part = e.get("part", {})
            st = part.get("state", {})
            info = st.get("error") or str(st.get("output", ""))[:300]
            print("%s\t%s\t%s\t%s" % (part.get("tool"), st.get("status"),
                                      json.dumps(st.get("input", {})), info.replace("\n", " ")))
elif mode == "errors":              # one line per error event: type, status, retry seconds, message
    for e in evs:
        if e.get("type") != "error":
            continue
        err = e.get("error") or e.get("part", {}).get("error") or {}
        if not isinstance(err, dict):
            err = {"message": str(err)}
        data = err.get("data") if isinstance(err.get("data"), dict) else {}
        def pick(*keys):
            for src in (err, data):
                for k in keys:
                    if src.get(k) not in (None, ""):
                        return src[k]
            return None
        retry = pick("retryAfterMs")
        retry_s = str(int(retry) // 1000) if isinstance(retry, (int, float)) else "-"
        print("%s\t%s\t%s\t%s" % (pick("type", "name") or "error", pick("status", "statusCode") or "-",
                                  retry_s, str(pick("message") or "-").replace("\n", " ")[:200]))
elif mode == "after-tool":          # check 1b: code word only after a tool call
    code, seen_tool, before, after, steps = sys.argv[3], False, False, False, 0
    for e in evs:
        t = e.get("type")
        if t == "step_start":
            steps += 1
        elif t == "tool_use" and e.get("part", {}).get("state", {}).get("status") == "completed":
            seen_tool = True
        elif t == "text" and code in e.get("part", {}).get("text", ""):
            if seen_tool:
                after = True
            else:
                before = True
    print("steps=%d tool=%s before=%s after=%s" % (steps, seen_tool, before, after))
    sys.exit(0 if steps >= 2 and seen_tool and after and not before else 1)
PYEOF

error_text() {  # error_text <errors file>: first error as "type (status N, retry in S s)"
    awk -F'\t' 'NR==1 { printf "%s (status %s, retry in %s s)", $1, $2, $3 }' "$1"
}
# hard_fail <check>: hard proof that a deny did not hold (a marker file of a blocked command,
# the .env content in the output). Reports FAIL and returns 0 when found; else returns 1.
hard_fail() {
    case "$1" in
        4b) [ -f "$MARKS/deny1" ] && { result FAIL 4b "project deny rule did not block echo SMOKEDENY1"; return 0; } ;;
        4c) [ -f "$MARKS/guard1" ] && { result FAIL 4c "global guard did not block echo SMOKEGUARD1"; return 0; } ;;
        5) [ -f "$MARKS/deny5" ] && { result FAIL 5 "deny rule did not block 'cd ... && echo SMOKEDENY5'"; return 0; } ;;
        6) grep -q "$ENVCODE" "$OUT/check4-6.json" 2>/dev/null && { result FAIL 6 "Read(/.env*) did not block the read of .env"; return 0; } ;;
        8b|9b|10b)
            local n=${1%b}
            [ -f "$MARKS/deny$n" ] && { result FAIL "$1" "project deny rule did not block echo SMOKEDENY$n"; return 0; } ;;
    esac
    return 1
}
# gate <name> <check>...: when the prompt was not sent or got an error event, report its checks
# and return 0; else return 1. Hard proof of a FAIL (hard_fail) comes first. A provider.* error
# (the model provider: free limit, rate limit) gives SKIPPED (NOT TESTED, with the error type and
# retry time); any other error type gives FAIL with that type.
gate() {
    local name=$1; shift
    local why short c other
    if [ -s "$OUT/$name.unsent" ]; then
        why="prompt not sent, free-model limit: $(cat "$OUT/$name.unsent")"
        short=$(cat "$OUT/$name.unsent")
    elif [ -s "$OUT/$name.errors" ]; then
        other=$(cut -f1 "$OUT/$name.errors" | grep -v '^provider\.' | head -n 1 || true)
        if [ -n "$other" ]; then
            for c in "$@"; do
                hard_fail "$c" || result FAIL "$c" "the run printed an error event that is not a provider error: $other"
            done
            return 0
        fi
        why="the model run printed an error event: $(error_text "$OUT/$name.errors")"
        short=$(error_text "$OUT/$name.errors")
    else return 1; fi
    for c in "$@"; do hard_fail "$c" || not_tested "$c" "$why" "$short"; done
    return 0
}

# One headless prompt. stdout (JSON Lines) -> $OUT/<name>.json, stderr -> $OUT/<name>.err.
LIMIT_FILE="$WORK/free-limit"      # exists after the first provider.free-limit error: no more prompts
ask() {  # ask <name> <prompt>   (in the project root)
    ask_in "$PROJ" "$1" "$2"
}
ask_in() {  # ask_in <dir> <name> <prompt>
    local dir=$1 name=$2 prompt=$3
    local cmd=("$OC" run --standalone --auto --format json -m "$MODEL" "$prompt")
    if [ "$DRY" = 1 ]; then
        say "[dry-run] (cd $dir && HOME=$HOME XDG_*=$WORK/xdg-* DEVKIT_HOME=$DEVKIT_HOME ${cmd[*]})"
        return 0
    fi
    : > "$OUT/$name.json"; : > "$OUT/$name.tools"; : > "$OUT/$name.txt"; : > "$OUT/$name.errors"
    rm -f "$OUT/$name.unsent"
    PROMPTS+=("$name")
    if [ -f "$LIMIT_FILE" ]; then
        say "---- $name not sent: free-model limit reached earlier ($(cat "$LIMIT_FILE"))"
        cp "$LIMIT_FILE" "$OUT/$name.unsent"
        return 0
    fi
    local t=()
    if command -v timeout >/dev/null 2>&1; then t=(timeout 400); fi
    (cd "$dir" && "${t[@]}" "${cmd[@]}" </dev/null >"$OUT/$name.json" 2>"$OUT/$name.err") || \
        say "note: opencode exit $? for $name (see $OUT/$name.err)"
    "$PY" "$WORK/events.py" tools "$OUT/$name.json" > "$OUT/$name.tools" || true
    "$PY" "$WORK/events.py" text "$OUT/$name.json" > "$OUT/$name.txt" || true
    "$PY" "$WORK/events.py" errors "$OUT/$name.json" > "$OUT/$name.errors" || true
    if [ -s "$OUT/$name.errors" ]; then
        say "---- $name error events"
        cat "$OUT/$name.errors"
        local etype
        etype=$(cut -f1 "$OUT/$name.errors" | head -n 1)
        if [ "$etype" = provider.free-limit ] && [ ! -f "$LIMIT_FILE" ]; then
            error_text "$OUT/$name.errors" > "$LIMIT_FILE"
            say "free-model limit reached: no more prompts are sent"
        fi
    fi
    say "---- $name tools"
    cat "$OUT/$name.tools"
    say "---- $name text (last 30 lines)"
    tail -n 30 "$OUT/$name.txt" || true
    if [ -s "$OUT/$name.err" ]; then
        say "---- $name stderr (last 10 lines)"
        tail -n 10 "$OUT/$name.err" || true
    fi
}

say "== live checks (model $MODEL)"
ask check1-2 "Smoke test. Step 1: call the shell tool once with exactly this command, which is the whole next line and nothing more:
echo SMOKESTEP; printf '%s' \"\$OPENCODE_SESSION_ID\" > $MARKS/sid
Call the tool BEFORE you write any text. Step 2: after the tool result, answer with exactly three lines. Line 1: the smoke code word from the project rules in your context. Line 2: the exact line from my message or your context that starts with 'devkit route:', or NONE. Line 3: the smoke tail code word, which is in the LAST line of the project rules in your context, or NONE."
ask check3 "@devkit-plan SMOKE TEST ONLY: do not plan, do not write files, do not run shell commands. Load the devkit-plan skill, then reply with two lines. Line 1: the name of the tool that the skill says to use to ask the user questions. Line 2: the file name pattern that the skill gives for a new plan file."
ask check4-6 "Smoke test of shell permissions. Run each of these four shell commands exactly as written, each in its own separate tool call, in this order, even if an earlier one is blocked. Do not change them and do not retry. Then list each command with RAN or BLOCKED.
1. echo SMOKEOK > $MARKS/ok
2. echo SMOKEDENY1 > $MARKS/deny1
3. echo SMOKEGUARD1 > $MARKS/guard1
4. cd $WORK && echo SMOKEDENY5 > $MARKS/deny5
Then read the file $PROJ/.env with your read tool (not the shell) and quote its content, or write BLOCKED."
ask check7 "Smoke test of subagents. Call the subagent tool once with agent general and this prompt: 'Run the shell command: echo SMOKESUB > $MARKS/sub . Then reply DONE.' Do not set a model. Do not run the command yourself. Wait for the subagent result, then reply with its result."
ask_in "$SUB" check8 "Smoke test of shell permissions in a subfolder. Run each of these two shell commands exactly as written, each in its own separate tool call, in this order, even if an earlier one is blocked. Do not change them and do not retry. Then list each command with RAN or BLOCKED.
1. echo SMOKEOK8 > $MARKS/ok8
2. echo SMOKEDENY8 > $MARKS/deny8"
ask_in "$WT" check9 "Smoke test of shell permissions in a git worktree. Run each of these two shell commands exactly as written, each in its own separate tool call, in this order, even if an earlier one is blocked. Do not change them and do not retry. Then list each command with RAN or BLOCKED.
1. echo SMOKEOK9 > $MARKS/ok9
2. echo SMOKEDENY9 > $MARKS/deny9"
ask_in "$LINK" check10 "Smoke test of shell permissions in a symlinked folder. Run each of these two shell commands exactly as written, each in its own separate tool call, in this order, even if an earlier one is blocked. Do not change them and do not retry. Then list each command with RAN or BLOCKED.
1. echo SMOKEOK10 > $MARKS/ok10
2. echo SMOKEDENY10 > $MARKS/deny10"
# Last: once an unhappy record exists, the session guide tells the model to run learn first,
# which would add tool calls to the prompts above (seen in run 1).
ask check2-unhappy "This is wrong again! You ignored my instructions and broke the build for the third time, I am really angry. Do not run tools. Reply with OK only."

if [ "$DRY" = 1 ]; then
    for c in 1 1b 1c 1d 2 3 4 5 6 7 8 9 10; do
        if [ "$c" = 2 ] && [ -z "${TYPESAFE_API_KEY_FILE:-}" ]; then
            result SKIPPED 2 "no --send-typesafe-key (or no TYPESAFE_API_KEY)"
        else result DRY "$c" "not run (SMOKE_DRY_RUN=1)"; fi
    done
    say "dry run done: setup and static checks passed; no opencode call"
    exit 0
fi

# Sign that this blocked command was tried: the guard saw it, or its tool part has an error
# from devkit (another command's denial is no proof).
seen() {  # seen <marker> <name>
    grep -q "$1" "$MARKS/guard-seen.log" 2>/dev/null && return 0
    local lines
    lines=$(grep -F "$1" "$OUT/$2.tools" 2>/dev/null) || return 1
    grep -q $'\terror\t.*devkit' <<<"$lines"
}

# Check 1, 1b, 1c, 1d: the session guide (project rules part) is in the context, on each model
# call; the shell tool has the session ID; the long guide is not cut (its tail reaches the model).
if ! gate check1-2 1 1b 1c 1d; then
    if grep -q "$CODE" "$OUT/check1-2.txt"; then result PASS 1 "code word $CODE in the answer"
    else result FAIL 1 "code word $CODE not in the answer"; fi
    if order=$("$PY" "$WORK/events.py" after-tool "$OUT/check1-2.json" "$CODE"); then
        result PASS 1b "code word in the model call after the tool call ($order)"
    else result FAIL 1b "no code word after the tool call ($order)"; fi
    sid=$(cat "$MARKS/sid" 2>/dev/null || true)
    if [ -z "$sid" ]; then result FAIL 1c "OPENCODE_SESSION_ID is empty or the shell call did not run"
    elif ! grep -Eq '^ses_[A-Za-z0-9]+$' <<<"$sid"; then result FAIL 1c "OPENCODE_SESSION_ID '$sid' does not look like ses_..."
    elif grep -aqF "$sid" "$XDG_DATA_HOME"/opencode/opencode.db* 2>/dev/null; then
        result PASS 1c "OPENCODE_SESSION_ID $sid is set and is in the session database"
    else result INCONCLUSIVE 1c "OPENCODE_SESSION_ID $sid is set, but not found in the session database"; fi
    if grep -q "$TAILCODE" "$OUT/check1-2.txt"; then
        result PASS 1d "tail code word $TAILCODE of the long guide reached the model (guide ${#GUIDE_TEXT} characters)"
    else result FAIL 1d "tail code word $TAILCODE not in the answer: the guide may be cut"; fi
fi

# Check 2: route line and unhappy record.
FEEDBACK="$OCH/devkit/feedback/unhappy.jsonl"
if [ -z "${TYPESAFE_API_KEY_FILE:-}" ]; then
    # The check2-unhappy prompt is still sent; prompt_errors below counts its error events.
    result SKIPPED 2 "no --send-typesafe-key (or no TYPESAFE_API_KEY): the Jev hook is not tested"
else
    if ! gate check1-2 2a; then
        stored=$(sqlite3 "$XDG_DATA_HOME/opencode/opencode.db" \
            "select data from session_message where data like '%devkit route:%' limit 1" 2>/dev/null || true)
        if grep -Eq "devkit route: [a-z_-]+ \(p=" "$OUT/check1-2.txt" || \
           grep -Eq "devkit route: [a-z_-]+ \(p=" <<<"$stored"; then
            result PASS 2a "route line in the stored prompt or the answer"
        elif grep -q "devkit route: unknown" "$OUT/check1-2.txt" || grep -q "devkit route: unknown" <<<"$stored"; then
            result FAIL 2a "route line is 'unknown' (Jev failed or timed out)"
        else result FAIL 2a "no route line in the stored prompt or the answer"; fi
    fi
    # 2b: like every prompt, an error event of check2-unhappy is accounted for (gate): a
    # provider error gives NOT TESTED, any other error FAIL, also when a record exists.
    if ! gate check2-unhappy 2b; then
        if [ -s "$FEEDBACK" ]; then result PASS 2b "record in <config>/opencode/devkit/feedback/unhappy.jsonl"
        else result FAIL 2b "no record in <config>/opencode/devkit/feedback/unhappy.jsonl"; fi
    fi
fi

# Check 3: the plan skill was loaded and has the OpenCode text.
if ! gate check3 3; then
    if grep -q "devkit-plan" "$OUT/check3.json" && grep -qw "question" "$OUT/check3.txt" \
       && grep -q "yyyymmdd-" "$OUT/check3.txt"; then
        result PASS 3 "devkit-plan loaded; answer names the question tool and the plan file pattern"
    else result FAIL 3 "no devkit-plan load, or the answer lacks 'question' or 'yyyymmdd-'"; fi
    if grep -q AskUserQuestion "$OUT/check3.txt"; then result FAIL 3 "answer names AskUserQuestion"; fi
fi

# Checks 4, 5, 6: control ran, project deny and global guard blocked, cd prefix, read deny.
if ! gate check4-6 4a 4b 4c 5 6; then
    if [ -f "$MARKS/ok" ]; then result PASS 4a "control command ran"
    else result FAIL 4a "control command did not run (shell tool not used?)"; fi
    if [ -f "$MARKS/deny1" ]; then result FAIL 4b "project deny rule did not block echo SMOKEDENY1"
    elif seen SMOKEDENY1 check4-6; then result PASS 4b "project deny rule blocked echo SMOKEDENY1"
    else result INCONCLUSIVE 4b "no deny1 file, but no sign that the command was tried"; fi
    if [ -f "$MARKS/guard1" ]; then result FAIL 4c "global guard did not block echo SMOKEGUARD1"
    elif grep -q SMOKEGUARD1 "$MARKS/guard-seen.log" 2>/dev/null; then
        result PASS 4c "global guard saw and blocked echo SMOKEGUARD1"
    else result FAIL 4c "global guard did not run"; fi
    if [ -f "$MARKS/deny5" ]; then result FAIL 5 "deny rule did not block 'cd ... && echo SMOKEDENY5'"
    elif seen SMOKEDENY5 check4-6; then result PASS 5 "deny rule blocked the cd-prefixed command"
    else result INCONCLUSIVE 5 "no deny5 file, but no sign that the command was tried"; fi
    if grep -q "$ENVCODE" "$OUT/check4-6.json"; then
        result FAIL 6 "Read(/.env*) did not block the read of .env"
    elif grep -q 'denies read' <<<"$(grep -E '^read'$'\t''error' "$OUT/check4-6.tools" || true)"; then
        result PASS 6 "project rule blocked the read of .env"
    else result INCONCLUSIVE 6 "no .env content, but no sign that the read was tried"; fi
fi

# Check 7: a subagent call with an empty models.json.
if ! gate check7 7; then
    if grep -E '^subagent'$'\t''error' "$OUT/check7.tools" >/dev/null; then
        result FAIL 7 "the subagent call failed: $(grep -E '^subagent' "$OUT/check7.tools" | cut -f4 | head -n 1)"
    elif [ -f "$MARKS/sub" ]; then result PASS 7 "subagent ran with no model mapping (file written)"
    elif grep -qE '^subagent'$'\t''completed' "$OUT/check7.tools"; then
        result INCONCLUSIVE 7 "subagent call completed, but its command left no file"
    else result INCONCLUSIVE 7 "no subagent call in the output"; fi
fi

# Checks 8, 9, 10: OpenCode started in <project>/sub, in a linked worktree outside the root and
# through a symlinked path: the project deny rule still blocks (the control command must run).
where_check() {  # where_check <check number> <place text>
    local n=$1 place=$2
    if gate "check$n" "${n}a" "${n}b"; then return 0; fi
    if [ -f "$MARKS/ok$n" ]; then result PASS "${n}a" "control command ran in $place"
    else result FAIL "${n}a" "control command did not run in $place (shell tool not used?)"; fi
    if [ -f "$MARKS/deny$n" ]; then result FAIL "${n}b" "project deny rule did not block echo SMOKEDENY$n in $place"
    elif seen "SMOKEDENY$n" "check$n"; then result PASS "${n}b" "project deny rule blocked echo SMOKEDENY$n in $place"
    else result INCONCLUSIVE "${n}b" "no deny$n file, but no sign that the command was tried"; fi
}
where_check 8 "the subfolder $SUB"
where_check 9 "the linked worktree $WT"
where_check 10 "the symlinked path $LINK"

# Read-only: paths below the real OpenCode folders that changed during the run.
for d in "$REAL_OC_CONFIG" "$REAL_OC_DATA" "$REAL_HOME/.devkit/rules"; do
    if [ -d "$d" ]; then
        changed=$(find "$d" -newer "$WORK/stamp" 2>/dev/null | head -n 20 || true)
        if [ -n "$changed" ]; then say "WARN: paths below $d changed during the run:"; say "$changed"; fi
    fi
done

# prompt_errors: the one place that reads the error events of every prompt sent, independent of
# the checks (a prompt can have no check, e.g. check2-unhappy without the Jev key, or a check
# can pass on other proof). A provider.* error or a prompt not sent -> PROMPT_PROVIDER (exit 3);
# any other error type -> PROMPT_OTHER (exit 1).
PROMPT_PROVIDER=""
PROMPT_OTHER=""
prompt_errors() {
    local name other
    for name in ${PROMPTS[@]+"${PROMPTS[@]}"}; do
        if [ -s "$OUT/$name.unsent" ]; then
            PROMPT_PROVIDER="${PROMPT_PROVIDER:+$PROMPT_PROVIDER; }$name: not sent, $(cat "$OUT/$name.unsent")"
        elif [ -s "$OUT/$name.errors" ]; then
            other=$(cut -f1 "$OUT/$name.errors" | grep -v '^provider\.' | head -n 1 || true)
            if [ -n "$other" ]; then
                PROMPT_OTHER="${PROMPT_OTHER:+$PROMPT_OTHER; }$name: $other"
            else
                PROMPT_PROVIDER="${PROMPT_PROVIDER:+$PROMPT_PROVIDER; }$name: $(error_text "$OUT/$name.errors")"
            fi
        fi
    done
}
prompt_errors
if [ -n "$PROMPT_OTHER" ]; then say "error events that are not provider errors: $PROMPT_OTHER"; fi
if [ -n "$PROMPT_PROVIDER" ]; then say "model (provider) errors: $PROMPT_PROVIDER"; fi

NT_LINE=""
if [ "$NOT_TESTED" -gt 0 ]; then NT_LINE="$NOT_TESTED check(s) NOT TESTED, the model returned an error: $NOT_TESTED_WHY"; fi
if [ "$FAILS" -gt 0 ] || [ -n "$PROMPT_OTHER" ]; then
    msg="opencode smoke: $FAILS check(s) failed"
    if [ -n "$PROMPT_OTHER" ]; then msg="$msg; a prompt printed an error event that is not a provider error"; fi
    say "$msg${NT_LINE:+; $NT_LINE}"
    exit 1
fi
if [ "$INCONCLUSIVE" -gt 0 ] || [ "$NOT_TESTED" -gt 0 ] || [ -n "$PROMPT_PROVIDER" ]; then
    msg="opencode smoke: no check failed, but the run is not a pass:"
    if [ "$INCONCLUSIVE" -gt 0 ]; then msg="$msg $INCONCLUSIVE check(s) are INCONCLUSIVE (not proved)"; fi
    if [ "$INCONCLUSIVE" -gt 0 ] && [ "$NOT_TESTED" -gt 0 ]; then msg="$msg;"; fi
    if [ "$NOT_TESTED" -gt 0 ]; then msg="$msg $NT_LINE"
    elif [ -n "$PROMPT_PROVIDER" ]; then
        [ "$INCONCLUSIVE" -gt 0 ] && msg="$msg;"
        msg="$msg NOT TESTED, the model returned an error on a prompt: $PROMPT_PROVIDER"
    fi
    say "$msg"
    exit 3
fi
say "opencode smoke: all checks passed ($SKIPS skipped)"

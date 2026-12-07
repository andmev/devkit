#!/bin/bash
# Source: umputun/cc-thingz plugins/planning/skills/exec/scripts/run-external-review.sh @ 4dda38e, MIT. Changed: configurable review command removed; codex only.
# run external code review and return findings on stdout
# usage: run-external-review.sh "<prompt>"
#
# delegates to run-codex.sh (codex-specific sandbox/model flags).
#
# exits 127 when codex is not on PATH so the caller can skip the phase rather
# than treat it as a review failure. that message, and only that message, carries
# the marker "run-external-review:" on stderr, so a 127 raised by the reviewer
# itself (a wrapper script whose inner tool is missing) stays distinguishable from
# this one. nothing else written here may carry the marker -- an informational note
# that did would make a reviewer's own 127 read as "no tool installed" and silently
# skip the phase

set -e

prompt="$1"

if [ -z "$prompt" ]; then
    echo "error: usage: run-external-review.sh '<prompt>'" >&2
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

if ! command -v codex > /dev/null 2>&1; then
    echo "error: run-external-review: codex not on PATH" >&2
    exit 127
fi
exec bash "$SCRIPT_DIR/run-codex.sh" "$prompt"

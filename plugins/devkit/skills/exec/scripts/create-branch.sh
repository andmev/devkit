#!/bin/bash
# Source: umputun/cc-thingz plugins/planning/skills/exec/scripts/create-branch.sh @ 4dda38e, MIT. Changed: only --print-name is kept (exec always uses a worktree); hg removed.
# derive a feature branch name from the plan file name
# usage: create-branch.sh --print-name <plan-file-path>
# outputs branch name to stdout; makes no git changes
#
# strips leading YYYYMMDD- date prefix from branch name since plan files
# use date prefixes (e.g., 20260329-feature-name.md) but branch names should not

set -e

# derive branch name from plan file path
# e.g., ~/.devkit/projects/<key>/plans/20260329-feature-name.md -> feature-name
derive_branch_name() {
    local name
    name=$(basename "$1" .md)
    # strip leading date prefix if present (YYYYMMDD- or YYYY-MM-DD-)
    # shellcheck disable=SC2001 # regex too complex for ${var//pattern}
    name=$(echo "$name" | sed 's/^[0-9]\{4\}-\{0,1\}[0-9]\{2\}-\{0,1\}[0-9]\{2\}-//')
    echo "$name"
}

# --print-name mode: derive and print the branch name only, with NO VCS side effects.
# the exec SKILL uses this to name the worktree/branch without ever
# running `git checkout -b` in the main working tree (which would break isolation).
if [ "${1:-}" = "--print-name" ]; then
    if [ -z "${2:-}" ]; then
        echo "error: plan file path required" >&2
        exit 1
    fi
    derive_branch_name "$2"
    exit 0
fi

echo "error: usage: create-branch.sh --print-name <plan-file-path>" >&2
exit 1

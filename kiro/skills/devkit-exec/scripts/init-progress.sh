#!/bin/bash
# Source: umputun/cc-thingz plugins/planning/skills/exec/scripts/init-progress.sh @ 4dda38e, MIT. Changed: makes the parent folder.
# initialize the progress file with a header
# usage: init-progress.sh <progress-file> <plan-path> <branch-name>

set -e

file="$1"
plan="$2"
branch="$3"

if [ -z "$file" ] || [ -z "$plan" ] || [ -z "$branch" ]; then
    echo "error: usage: init-progress.sh <progress-file> <plan-path> <branch-name>" >&2
    exit 1
fi

mkdir -p "$(dirname "$file")"

cat > "$file" <<EOF
# progress
Plan: $plan
Branch: $branch
Started: $(date '+%Y-%m-%d %H:%M:%S')
---
EOF

echo "$file"

#!/usr/bin/env bash
# Unlocks the saved files of an earlier run into kit/runs, to grade them again.
# Usage: fetch_run.sh RUN_ID TASK    (needs GH_TOKEN and RESULTS_PASSWORD)
set -euo pipefail
RUN=$1 TASK=$2
[[ "$RUN" =~ ^[0-9]+$ && "$TASK" =~ ^[a-z0-9-]+$ ]] || { echo "::error::regrade_run must be a run number"; exit 1; }
OLD="$RUNNER_TEMP/old"; mkdir -p "$OLD"
gh run download "$RUN" --repo "$GITHUB_REPOSITORY" --name "locked-$TASK" --dir "$OLD"
7z x -y -p"$RESULTS_PASSWORD" -o"$OLD" "$OLD/ple-$TASK.7z" >/dev/null
unzip -qo "$OLD/ple-$TASK.zip" 'kit/runs/*' -d "$GITHUB_WORKSPACE"
rm -r "$OLD"
cd "$GITHUB_WORKSPACE/kit"
[ "$(ls -d runs/*/ | wc -l)" = 1 ] || { echo "::error::expected one saved run"; exit 1; }
ls runs/*/results.json >/dev/null
echo "saved run restored"

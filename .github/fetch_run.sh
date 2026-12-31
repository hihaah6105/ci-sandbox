#!/usr/bin/env bash
# Unlocks the saved files of an earlier run into DEST/kit/runs. To grade them again,
# DEST is the workspace, the default.
# Usage: fetch_run.sh RUN_ID TASK [DEST]    (needs GH_TOKEN and RESULTS_PASSWORD)
set -euo pipefail
RUN=$1 TASK=$2 DEST=${3:-$GITHUB_WORKSPACE}
[[ "$RUN" =~ ^[0-9]+$ && "$TASK" =~ ^[a-z0-9-]+$ ]] || { echo "::error::the earlier run must be a run number"; exit 1; }
OLD="$RUNNER_TEMP/old"; mkdir -p "$OLD"
gh run download "$RUN" --repo "$GITHUB_REPOSITORY" --name "locked-$TASK" --dir "$OLD"
7z x -y -p"$RESULTS_PASSWORD" -o"$OLD" "$OLD/ple-$TASK.7z" >/dev/null
unzip -qo "$OLD/ple-$TASK.zip" 'kit/runs/*' -d "$DEST"
rm -r "$OLD"
[ "$DEST" = "$GITHUB_WORKSPACE" ] || { echo "saved run fetched"; exit 0; }
cd "$DEST/kit"
[ "$(ls -d runs/*/ | wc -l)" = 1 ] || { echo "::error::expected one saved run"; exit 1; }
ls runs/*/results.json >/dev/null
echo "saved run restored"

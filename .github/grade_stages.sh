#!/usr/bin/env bash
# Grades the files saved at each stage of a finished run. The agent does not run.
# Usage (from the kit folder, after run_task.sh): grade_stages.sh TASK
# Everything it prints here is numbers; the graders' own output goes to the locked log.
set -uo pipefail
TASK=$1
ENTRY="$GITHUB_WORKSPACE/entry"
LOG=$(grep -rls "PLE_STAGE {" "$RUNNER_TEMP/run.log" runs 2>/dev/null | head -1)
if [ -z "$LOG" ]; then echo "no saved stages in this run"; exit 0; fi
python3 "$ENTRY/tools/stages.py" table "$LOG" || exit 0
OUT="$RUNNER_TEMP/stages"
python3 "$ENTRY/tools/stages.py" build "$LOG" "$ENTRY" "$TASK" "$OUT" >> "$RUNNER_TEMP/run.log" 2>&1 \
  || { echo "::warning::could not rebuild the saved stages"; exit 0; }
# At most 6 copies: always the last ones, which hold the review and the revision.
for dir in $(ls -d "$OUT"/stage_* | sort -t_ -k2 -V | tail -6); do
  name=$(basename "$dir")
  rc=0
  timeout -s INT -k 60 25m uv run python eval/run.py --artifacts "$dir" --tasks "$TASK" \
    > "$OUT/$name.log" 2>&1 || rc=$?
  echo "graded $name (exit code $rc)"
  { echo "=== $name"; cat "$OUT/$name.log"; } >> "$RUNNER_TEMP/run.log"
done
exit 0

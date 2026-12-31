#!/usr/bin/env bash
# Grades every version that the improvement rounds of a finished run went through.
# The agent does not run. Usage (from the kit folder): grade_rounds.sh TASK
# Prints numbers only; what the graders say goes to the locked log.
set -uo pipefail
TASK=$1
ENTRY="$GITHUB_WORKSPACE/entry" OUT="$RUNNER_TEMP/rounds"
LOG=$(grep -rls "PLE_VERSIONS 1/" "$RUNNER_TEMP/run.log" runs 2>/dev/null | head -1)
if [ -z "$LOG" ]; then echo "no kept versions in this run"; exit 0; fi
mkdir -p "$OUT/built" "$OUT/graded"
cp "$LOG" "$OUT/versions.log"
python3 "$ENTRY/tools/rounds.py" build "$OUT/versions.log" "$ENTRY" "$TASK" "$OUT/built" >> "$RUNNER_TEMP/run.log" 2>&1 \
  || echo "::warning::could not rebuild every kept version"
for dir in "$OUT"/built/version_*; do
  [ -d "$dir" ] || continue
  name=$(basename "$dir") before=$(ls -d runs/*/ 2>/dev/null)
  rc=0
  timeout -s INT -k 60 25m uv run python eval/run.py --artifacts "$dir" --tasks "$TASK" >> "$RUNNER_TEMP/run.log" 2>&1 || rc=$?
  new=$(comm -13 <(sort <<< "$before") <(ls -d runs/*/ 2>/dev/null | sort) | head -1)
  mkdir -p "$OUT/graded/$name"
  [ -n "$new" ] && cp "$new/results.json" "$OUT/graded/$name/" 2>/dev/null
  echo "graded $name (exit code $rc)"
done
python3 "$ENTRY/tools/rounds.py" table "$OUT/versions.log" "$OUT/graded"
exit 0

#!/usr/bin/env bash
# Runs the offline tests. Those that use /tmp/ple_notes run one after another.
# Usage: bash tests/all.sh [PI]     PI: path to pi, if it is not in node_modules
cd "$(dirname "$0")/.." || exit 1
PI=$(realpath "${1:-node_modules/.bin/pi}")
failed=0
run() {
  local log
  if log=$("$@" 2>&1); then echo "ok      $*"; else echo "FAILED  $*"; echo "$log" | grep -A2 -E "^FAIL|Error" | head -20; failed=1; fi
}
for t in smoke_extensions robustness_scenarios stress_scenarios opened_scenarios value_scenarios gaps_scenarios consistency_scenarios citation_scenarios improve_scenarios; do
  run node --experimental-strip-types "tests/$t.mjs"
done
run python3 tests/whole_run.py "$PI"
run python3 tests/inspect_saved.py "$PI"
for t in delivery_formats convert_cases picture_reaches_model gateway cost_limit apps_note judge_audit rounds_grading shared_limit stage2_config; do run python3 "tests/$t.py"; done
exit $failed

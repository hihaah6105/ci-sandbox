#!/usr/bin/env bash
# Runs one task with the kit and makes sure a grading fault does not cost the run.
# Usage (from the kit folder): run_task.sh TASK AGENT_MINUTES MAX_COST
#
# Trial 3 finished in 3 minutes, but its grader containers could not look up the
# judge's address, so four gradings failed over 1 h 46 min and gave no score.
#   1. Before the agent starts, a container behind the grader's own network
#      filter must get an answer from the judge (.github/judge_check.sh).
#      Trial 6 passed an easier check, without the filter, and lost its grade.
#   2. If grading still fails, Docker is restarted and the saved files are graded
#      again, once. The agent does not run again.
# With PLE_REGRADE=on the agent never runs: the files in runs/ are graded again.
set -uo pipefail
TASK=$1 MINUTES=${2:-0} COST=${3:-0}
LOG="$RUNNER_TEMP/run.log"
PAUSE=${PLE_PROBE_PAUSE:-20}
. "$(dirname "$0")/judge_check.sh"

judge_reachable() {
  [ -n "$HOST" ] || return 0
  if ! docker pull -q busybox:1.37 >/dev/null 2>&1 || ! build_filter; then
    echo "::warning::could not get the test images, so the judge was not checked"
    return 0
  fi
  for try in 1 2 3 4 5; do
    if probe; then echo "judge through the grader's filter: ok (try $try)"; return 0; fi
    echo "judge through the grader's filter: failed (try $try); restarting Docker"
    sudo systemctl restart docker || true
    sleep "$PAUSE"
  done
  return 1
}
grader_failed() {
  python3 - "$TASK" <<'PY'
import glob, json, sys
rows = [r for p in glob.glob("runs/*/results.json") for r in json.load(open(p)).get("tasks") or []]
sys.exit(0 if any(r.get("id") == sys.argv[1] and r.get("kind") == "grader failed" for r in rows) else 1)
PY
}

if ! judge_reachable; then
  echo "::error::the grader could not reach the judge, so nothing was started or spent"
  exit 1
fi
# The kit reruns a task up to 3 times after an evaluator fault, each time with a
# fresh time and cost limit. With a cost limit set, allow one run only.
ATTEMPTS=$(python3 -c 'import sys; print(1 if float(sys.argv[1] or 0) > 0 else 3)' "$COST")
# Leave an hour for building and grading. INT makes the kit save what it has.
LIMIT=$(python3 -c 'import sys; m = float(sys.argv[1] or 0); print(int(min(m + 60, 240)) if m > 0 else 240)' "$MINUTES")
if [ "${PLE_REGRADE:-off}" = on ]; then
  if ! grader_failed; then echo "::error::the saved run has no failed grading to repeat"; exit 1; fi
  rc=0
  timeout -s INT -k 180 60m uv run python eval/run.py --regrade "$(ls -d runs/*/ | tail -1)" > "$LOG" 2>&1 || rc=$?
  echo "regrade exit code: $rc"
  if grader_failed; then echo "::warning::still no grade; the files are in the locked results"; fi
  exit 0
fi
rc=0
timeout -s INT -k 180 "${LIMIT}m" uv run python eval/run.py "$GITHUB_WORKSPACE/entry" \
  --tasks "$TASK" --attempts "$ATTEMPTS" > "$LOG" 2>&1 || rc=$?
echo "eval/run.py exit code: $rc"
if ls runs/*/results.json >/dev/null 2>&1 && grader_failed; then
  echo "::warning::grading failed; grading the saved files once more"
  sudo systemctl restart docker || true
  sleep "$PAUSE"
  if judge_reachable; then
    rc=0
    timeout -s INT -k 180 60m uv run python eval/run.py --regrade "$(ls -d runs/*/ | tail -1)" >> "$LOG" 2>&1 || rc=$?
    echo "regrade exit code: $rc"
  fi
  if grader_failed; then echo "::warning::still no grade; the files are in the locked results"; fi
fi
exit 0

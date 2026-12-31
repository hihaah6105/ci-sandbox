# SPDX-License-Identifier: Apache-2.0
"""One cost limit for several tasks that run one after another.

  python3 tools/shared_limit.py left LIMIT TASKS_BEFORE SPENT_DIR
  python3 tools/shared_limit.py spent TASK LOG_DIR

spent: what a task cost, agent and judge, from the logs of tools/gateway.py. Every
job of the workflow saves this as an artifact, also when it fails.
left: reads what the tasks before this one saved and prints what the agent of this
task may use. It ends with an error, and the task does not start, if a task before
it did not say what it cost, or if too little is left to be worth a start.
"""
import json
import pathlib
import re
import sys

# Kept back from the agent: 0.50 to grade the run and each round (the judge's own limit
# is 0.40, because its last calls can cross it; one grading has cost under 0.01), and
# 0.50 for one call whose cache was lost (see tools/gateway.py).
KEPT_BACK = 1.00
# The official Pi starter spent about 2.30 a task on Gemini Helium; a run cut off early is wasted.
WORTH_A_START = 2.00
BILL = re.compile(r'^PLE_GATEWAY (\{.*"cost".*\})', re.M)


def cost(log):
  """The last bill in a gateway's log. 0 if the gateway never started or served."""
  bills = BILL.findall(log.read_text(errors="replace")) if log.is_file() else []
  return json.loads(bills[-1])["cost"] if bills else 0.0


def left(limit, before, folder):
  saved = [json.loads(p.read_text()) for p in sorted(folder.glob("**/spent.json"))]
  if len(saved) != before:
    raise ValueError(f"{before} tasks ran before this one, but {len(saved)} said what they cost")
  usable = limit - sum(s["agent"] + s["judge"] for s in saved) - KEPT_BACK
  if usable < WORTH_A_START:
    raise ValueError(f"only ${max(usable, 0):.2f} of the shared ${limit:g} is left for the agent")
  return usable


if __name__ == "__main__":
  if len(sys.argv) == 5 and sys.argv[1] == "left":
    try:
      print(f"{left(float(sys.argv[2]), int(sys.argv[3]), pathlib.Path(sys.argv[4])):.2f}")
    except (ValueError, KeyError) as e:
      sys.exit(f"::error::not started: {e}")
  elif len(sys.argv) == 4 and sys.argv[1] == "spent":
    logs = pathlib.Path(sys.argv[3])
    print(json.dumps({"task": sys.argv[2], "agent": cost(logs / "gateway.log"), "judge": cost(logs / "judge.log")}))
  else:
    sys.exit(__doc__)

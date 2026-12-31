"""One limit for several tasks: the workflow's own steps, one job after another.

Usage: python3 tests/shared_limit.py     No model, no network.
"""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
job = yaml.safe_load((ROOT / ".github/workflows/ple-dev-run.yml").read_text())["jobs"]["run-task"]
steps = {s.get("name"): s for s in job["steps"]}
top = pathlib.Path(tempfile.mkdtemp(prefix="ple-shared-"))
shutil.copytree(ROOT / "tools", top / "entry/tools")
fails = 0


def check(name, ok, more=""):
  global fails
  fails += not ok
  print(("PASS " if ok else "FAIL ") + name, "" if ok else more)


def step(name, temp, env=(), **given):
  values = {"inspect_run": "", "regrade_run": "", "grade_rounds": "on", "shared_cost": "10", "config": "submission.helium.yaml", "max_cost": "1.00"} | given
  text = steps[name]["run"].replace("${{ inputs.grade_rounds == 'on' && '2.00' || '0.50' }}", "0.50")
  text = re.sub(r"\$\{\{ inputs\.(\w+) \}\}", lambda m: values[m[1]], text)
  (temp / "env").write_text("")
  r = subprocess.run(["bash", "-e", "-c", text], cwd=top, capture_output=True, text=True, check=False,
                     env={**os.environ, "RUNNER_TEMP": str(temp), "GITHUB_ENV": str(temp / "env"), "ATTEMPT": "1", **dict(env)})
  return r, dict(line.split("=", 1) for line in (temp / "env").read_text().splitlines())


def bill(cost):
  return "PLE_GATEWAY serving x\nPLE_GATEWAY " + json.dumps({"calls": 1, "cost": cost / 2}) + "\nPLE_GATEWAY " + json.dumps({"calls": 2, "cost": cost}) + "\nPLE_GATEWAY stopped: x\n"


def run(bills, lose=None):
  """Runs the jobs in order. Returns what each agent was allowed, or None if it did not start."""
  saved, allowed = [], []
  for i, (agent, judge) in enumerate(bills):
    temp = pathlib.Path(tempfile.mkdtemp(dir=top))
    for name, text in saved:
      (temp / "spent-before" / name).mkdir(parents=True)
      (temp / "spent-before" / name / "spent.json").write_text(text)
    r, env = step("Work out what this task may cost", temp, {"BEFORE": str(i)})
    allowed.append(float(env["AGENT_LIMIT"]) if r.returncode == 0 else None)
    if r.returncode == 0:
      (temp / "gateway.log").write_text(bill(agent))
      (temp / "judge.log").write_text(bill(judge))
    step("Show the score", temp, {"TASK": f"t{i}"})
    if i != lose:
      saved.append((f"spent-t{i}", (temp / "score/spent.json").read_text()))
  return allowed


check("each task may use what the ones before it left", run([(3, .2), (2.5, .1), (1, .2), (1, .1)]) == [9.0, 5.8, 3.2, 2.0])
check("a task does not start with too little left", run([(6, .5), (2, .1), (1, .1), (1, .1)]) == [9.0, 2.5, None, None])
check("nor after a task that did not say what it cost", run([(1, .1), (1, .1), (1, .1)], lose=1) == [9.0, 7.9, None])
temp = pathlib.Path(tempfile.mkdtemp(dir=top))
r, env = step("Work out what this task may cost", temp, {"BEFORE": "0"})
check("the judge has its own limit and the agent's is strict", env.get("JUDGE_LIMIT") == "0.40" and env.get("PLE_STRICT") == "on", env)
r, env = step("Work out what this task may cost", temp, {"BEFORE": "2"}, shared_cost="0")
check("without a shared limit the limit for each task holds", env == {"AGENT_LIMIT": "1.00", "JUDGE_LIMIT": "0.50"}, env)
for name, more, given in (("a repeated job", {"ATTEMPT": "2"}, {}), ("another model", {}, {"config": "submission.yaml"}), ("more than 20", {}, {"shared_cost": "25"})):
  check(f"refused: {name}", step("Work out what this task may cost", temp, {"BEFORE": "0", **more}, **given)[0].returncode != 0)
check("one task at a time", job["strategy"]["max-parallel"] == "${{ fromJson(inputs.shared_cost == '0' && inputs.parallel || '1') }}")
names = [s.get("name") for s in job["steps"]]
check("the limit is known before anything is built", names.index("Work out what this task may cost") < names.index("Check out the PLE competition kit"))
check("the cost is saved also after a failure", steps["Upload what the task cost"]["if"] == "always()")
shutil.rmtree(top)
sys.exit(1 if fails else 0)

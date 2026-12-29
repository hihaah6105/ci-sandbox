"""The workflow's stage2 choice: the entry stays exactly as committed, the
gateway starts, and the official kit accepts the settings.

Usage: python3 tests/stage2_config.py [KIT_DIR]     No model, no network.
"""
import os, pathlib, re, shutil, socket, subprocess, sys, tempfile, time

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
flow = yaml.safe_load((ROOT / ".github/workflows/ple-dev-run.yml").read_text())
inputs = flow[True]["workflow_dispatch"]["inputs"]
step = next(s for s in flow["jobs"]["run-task"]["steps"] if s.get("name") == "Choose the model config")["run"]
fails = 0


def check(name, ok, more=""):
  global fails
  fails += not ok
  print(("PASS " if ok else "FAIL ") + name, "" if ok else more)


def choose(**given):
  top = pathlib.Path(tempfile.mkdtemp())
  (top / "entry").mkdir()
  for f in ROOT.glob("submission*.yaml"):
    shutil.copy(f, top / "entry")
  vals = {k: str(v.get("default", "")) for k, v in inputs.items()} | {"config": "submission.stage2.yaml"} | given
  script = re.sub(r"\$\{\{ inputs\.(\w+) \}\}", lambda m: vals[m[1]], step)
  r = subprocess.run(["bash", "-e", "-c", script], env={**os.environ, "GITHUB_WORKSPACE": str(top)}, capture_output=True, text=True)
  return top, r


top, r = choose()
same = (top / "entry/submission.yaml").read_bytes() == (ROOT / "submission.stage2.yaml").read_bytes()
check("the entry is byte for byte the one we would submit", r.returncode == 0 and same, r.stderr)
check("the price reaches the gateway", re.fullmatch(r"[\d.]+,[\d.]+,[\d.]+", (top / "gateway.price").read_text()))
for bad in ({"max_cost": "0"}, {"ledger": "on"}, {"grade_stages": "on"}, {"agent_minutes": "300"}):
  check(f"refused: {bad}", choose(**bad)[1].returncode != 0)
other, r = choose(config="submission.flash38.yaml")
check("other choices still get their settings", "PLE_MAX_COST_USD=1 " in (other / "entry/submission.yaml").read_text(), r.stderr)

temp = tempfile.mkdtemp()
(top / "entry/tools").symlink_to(ROOT / "tools")
script = f'set -eo pipefail; source {ROOT}/.github/start_gateway.sh 0.75,0.075,3.75 1 60; curl -s --noproxy localhost -o /dev/null -w "%{{http_code}}" -d "{{}}" $MODEL_PROXY_URL/v1/chat/completions'
r = subprocess.run(["bash", "-c", script], env={**os.environ, "GITHUB_WORKSPACE": str(top), "RUNNER_TEMP": temp, "GEMINI_API_KEY": "x", "PLE_GATEWAY_PORT": "4017"}, capture_output=True, text=True, timeout=60)
time.sleep(0.5)
with socket.socket() as probe:
  gone = probe.connect_ex(("127.0.0.1", 4017)) != 0
check("the gateway starts, wants its key, and stops with the step", "is up" in r.stdout and "401" in r.stdout and gone, (r.stdout, r.stderr))

if len(sys.argv) > 1:
  sys.path.insert(0, sys.argv[1])
  from kit import check as kit_check, spec
  sub = spec.load(top / "entry") if hasattr(spec, "load") else None
  run = kit_check.runtime(sub, {"MODEL_PROXY_URL": "http://localhost:4000", "MODEL_PROXY_KEY": "k" * 48})
  check("the kit sends Pi to the gateway, by the official name",
        run.env["GOOGLE_GEMINI_BASE_URL"] == "http://host.docker.internal:4000" and run.env["MODEL_NAME"] == "gemini-3.8-flash" and run.exceptions == ["host.docker.internal:4000"], run)
sys.exit(1 if fails else 0)

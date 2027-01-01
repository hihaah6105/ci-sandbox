"""The workflow's paid entries (Helium, Neon): the entry stays exactly as committed, the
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
  shutil.copy(ROOT / "harness.py", top / "entry")
  vals = {k: str(v.get("default", "")) for k, v in inputs.items()} | {"config": "submission.stage2.yaml"} | given
  script = re.sub(r"\$\{\{ inputs\.(\w+) \}\}", lambda m: vals[m[1]], step)
  r = subprocess.run(["bash", "-e", "-c", script], env={**os.environ, "GITHUB_WORKSPACE": str(top), "PARTS_OFF": vals["parts_off"], "AGENT_LIMIT": vals["max_cost"]}, capture_output=True, text=True)
  return top, r


top, r = choose()
same = (top / "entry/submission.yaml").read_bytes() == (ROOT / "submission.stage2.yaml").read_bytes()
check("the entry is byte for byte the one we would submit", r.returncode == 0 and same, r.stderr)
named = lambda t: ((t / "gateway.model").read_text(), (t / "gateway.price").read_text())
check("Neon's name and price reach the gateway", named(top) == ("gemini-4-neon", "3.00,0.15,15.00"), named(top))
low, r = choose(config="submission.helium.yaml")
check("Helium runs unchanged too, at its own price", named(low) == ("gemini-helium", "1.50,0.075,7.50") and (low / "entry/submission.yaml").read_bytes() == (ROOT / "submission.helium.yaml").read_bytes(), r.stderr)
lines = lambda name: [l for l in (ROOT / name).read_text().splitlines() if not l.startswith("#")]
check("the two entries differ in the model only", [a.split(":")[0] for a, b in zip(lines("submission.helium.yaml"), lines("submission.stage2.yaml"), strict=True) if a != b] == ["model_api"])
low, r = choose(config="submission.helium.yaml", parts_off="improve", grade_rounds="on")
check("a test can switch a part off, and says so", "serve: env PLE_IMPROVE=off /opt" in (low / "entry/submission.yaml").read_text() and "cannot be submitted" in r.stdout, r.stdout + r.stderr)
for bad in ({"max_cost": "0"}, {"parts_off": "ruels"}, {"agent_minutes": "300"}, {"rate_rpm": "5"}):
  check(f"refused: {bad}", choose(**bad)[1].returncode != 0)
def serve_line(**given):
  top, r = choose(config="submission.flash38.yaml", **given)
  return next(l for l in (top / "entry/submission.yaml").read_text().splitlines() if l.startswith("serve:")), r


limits = next(s for s in flow["jobs"]["run-task"]["steps"] if s.get("name") == "Work out what this task may cost")["run"]
def limit(**given):
  vals = {k: str(v.get("default", "")) for k, v in inputs.items()} | given
  out = pathlib.Path(tempfile.mkdtemp()) / "env"
  script = re.sub(r"\$\{\{ inputs\.(\w+) \}\}", lambda m: vals[m[1]], limits)
  r = subprocess.run(["bash", "-e", "-c", script], cwd=ROOT.parent, env={**os.environ, "GITHUB_ENV": str(out), "ATTEMPT": "1"}, capture_output=True, text=True)
  return r.returncode, out.read_text() if out.exists() else r.stdout


saved = {"inspect_run": "123", "config": "submission.helium.yaml", "max_cost": "1.50"}
check("inspecting a saved design has a hard limit", limit(**saved) == (0, "AGENT_LIMIT=1.50\nJUDGE_LIMIT=0.05\nPLE_STRICT=on\n"), limit(**saved))
check("and refuses other modes and models", all(limit(**saved | bad)[0] == 1 for bad in ({"shared_cost": "3"}, {"grade_rounds": "on"}, {"regrade_run": "1"}, {"config": "submission.yaml"})))


switches = set(re.findall(r"'(PLE_[A-Z_]+)'", (ROOT / "extension/settings.ts").read_text()))
line, r = serve_line(parts_off="all")
off = set(re.findall(r"(PLE_\w+)=off", line)) - {"PLE_REQUIRE_PAID"}
want = switches - {"PLE_KEEP_VERSIONS"} | {"PLE_APPS", "PLE_IMPROVE", "PLE_OPENED"}  # keeping versions changes nothing for the model
check("all = every part that settings.ts can switch off, and the note about apps", off == want, off ^ want)
line, r = serve_line(parts_off="rules, cases")
check("two parts off, the others untouched", set(re.findall(r"(PLE_\w+)=off", line)) - {"PLE_REQUIRE_PAID"} == {"PLE_SHOW_RULES", "PLE_CASES"}, line)
check("refused: an unknown part", choose(config="submission.flash38.yaml", parts_off="ruels")[1].returncode != 0)
other, r = choose(config="submission.flash38.yaml")
check("other choices still get their settings", "PLE_MAX_COST_USD=1 " in (other / "entry/submission.yaml").read_text(), r.stderr)

temp = tempfile.mkdtemp()
(top / "entry/tools").symlink_to(ROOT / "tools")
script = f"""set -eo pipefail; source {ROOT}/.github/start_gateway.sh
start_gateway judge 0.30,0.03,2.50 0.5 gemini-3.5-flash-lite; start_gateway model 1.50,0.075,7.50 1 60 gemini-helium
code() {{ curl -s --noproxy localhost -o /dev/null -w "%{{http_code}} " -H "Authorization: Bearer $2" -d '{{"model":"other"}}' $1/chat/completions; }}
code $MODEL_PROXY_URL/v1 wrong; code $JUDGE_BASE_URL wrong; code $MODEL_PROXY_URL/v1 $MODEL_PROXY_KEY; code $JUDGE_BASE_URL $JUDGE_API_KEY
echo; echo $JUDGE_BASE_URL $JUDGE_MODEL"""
r = subprocess.run(["bash", "-c", script], env={**os.environ, "GITHUB_WORKSPACE": str(top), "RUNNER_TEMP": temp, "GEMINI_API_KEY": "x", "PLE_GATEWAY_PORT": "4017", "PLE_JUDGE_PORT": "4018"}, capture_output=True, text=True, timeout=60)
time.sleep(0.5)
gone = all(socket.socket().connect_ex(("127.0.0.1", p)) for p in (4017, 4018))
check("both gateways start, want their own keys, and stop with the step", "401 401 404 404" in r.stdout and "http://localhost:4018/v1 gemini-3.5-flash-lite" in r.stdout and gone, (r.stdout, r.stderr))

if len(sys.argv) > 1:
  sys.path.insert(0, sys.argv[1])
  from kit import check as kit_check, spec
  sub = spec.load(top / "entry") if hasattr(spec, "load") else None
  run = kit_check.runtime(sub, {"MODEL_PROXY_URL": "http://localhost:4000", "MODEL_PROXY_KEY": "k" * 48})
  check("the kit sends Pi to the gateway, by the official name",
        run.env["GOOGLE_GEMINI_BASE_URL"] == "http://host.docker.internal:4000" and run.env["MODEL_NAME"] == "gemini-4-neon" and run.exceptions == ["host.docker.internal:4000"], run)
sys.exit(1 if fails else 0)

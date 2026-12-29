"""The run form's switches reach the harness, and each saved stage is graded once.

No model, judge or Docker: `uv` is a stand-in that records what it was asked.
Run from the repo root:  python3 tests/stage_grading.py
"""
import base64, io, json, os, pathlib, re, shutil, subprocess, sys, tarfile, tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
top = pathlib.Path(tempfile.mkdtemp(prefix="ple-stage-"))
failed = 0


def ok(name, cond, info=""):
  global failed
  failed += not cond
  print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"\n     -> {str(info)[:1200]}"))


flow = (ROOT / ".github/workflows/ple-dev-run.yml").read_text()
code = re.search(r"<<'PY'\n(          import datetime, io, re, sys\n.*?)\n          PY\n", flow, re.S).group(1)
code = "\n".join(l[10:] for l in code.split("\n"))


def config(*args):
  shutil.copy(ROOT / "submission.yaml", top / "submission.yaml")
  p = subprocess.run([sys.executable, "-", *args], input=code, cwd=top, text=True, capture_output=True)
  return p, (top / "submission.yaml").read_text()


base = ["160", "40", "transcript", "0", "off", "submission.yaml", "off", "off", "0.9", "off", "off", "off", "off"]
p, got = config(*base)
want = "PLE_CHECKLIST=off PLE_INVENTORY=off PLE_LEDGER=off PLE_REVIEW=off PLE_WRITECHECK=off PLE_DRAFT=off PLE_APPS=off PLE_STAGES=on".split()
ok("1 base setup: every switch reaches the harness", p.returncode == 0 and all(w in got for w in want), p.stderr + got)
p, got = config(*base[:10], "on", "on", "on")
ok("2 the three new switches can be on", all(w in got for w in ("PLE_WRITECHECK=on", "PLE_DRAFT=on", "PLE_APPS=on")), got)
p, _ = config(*base[:10], "maybe", "on", "on")
ok("3 a wrong value stops the run before anything is spent", p.returncode != 0 and "must be on or off" in p.stderr, p.stderr)
shutil.copy(ROOT / "submission.flash38.yaml", top / "submission.flash38.yaml")
flash = base[:5] + ["submission.flash38.yaml"] + base[6:]
p, got = config(*flash)
ok("3b Gemini 3.8 Flash has its own price, so the cost limit works", "PLE_MAX_COST_USD=0.9" in got and ("PLE_PRICE=0.75,0.075,3.75" in got or "PLE_PRICE=1.50,0.15,7.50" in got), p.stderr + got)
p, _ = config(*flash[:8], "0", *flash[9:])
ok("3c Gemini 3.8 Flash without a cost limit is refused", p.returncode != 0 and "max_cost above 0" in p.stderr, p.stderr)
order = re.findall(r"inputs\.(\w+)", re.search(r'python3 - ("\$\{\{ inputs.*?) <<', flow).group(1))
ok("4 the form passes its values in the order the script reads", order == "max_steps agent_minutes state_mode rate_rpm checklist config inventory ledger max_cost review write_check draft_nudge apps_note grade_stages".split(), order)


def tgz(text):
  buf = io.BytesIO()
  with tarfile.open(fileobj=buf, mode="w:gz") as t:
    info = tarfile.TarInfo("r.csv"); info.size = len(text)
    t.addfile(info, io.BytesIO(text.encode()))
  return buf.getvalue()


def save(name, data):
  b = base64.b64encode(data).decode(); n = max(1, -(-len(b) // 50))
  return [f"x PLE_SAVE {name} {i + 1}/{n} {b[i * 50:(i + 1) * 50]}" for i in range(n)]


lines = []
for i, (text, before) in enumerate([("one", "checklist"), ("two", "reviewer"), ("two", "revision"), ("three", "end")], 1):
  if i != 3:
    lines += save(f"stage_{i}.tgz", tgz(text))
  lines += save(f"stage_{i}_message.md", b"hello" if i < 4 else b"")
  lines.append("x PLE_STAGE " + json.dumps({"stage": i, "before": before, "seconds": i * 10, "cost": i * 0.1, "calls": i, "input": i, "cached": 0, "output": i, "out": "/app/output", "files": 1, "saved_as": f"stage_{2 if i == 3 else i}.tgz"}))
kit, bin_ = top / "kit", top / "bin"
(kit / "runs/a").mkdir(parents=True); bin_.mkdir()
(top / "run.log").write_text("\n".join(lines) + "\n")
art = top / "entry/artifacts/demo"
(art / "files/app/output").mkdir(parents=True)
(art / "files/app/output/old.txt").write_text("last")
(top / "entry/artifacts/other").mkdir()
shutil.copytree(ROOT / "tools", top / "entry/tools")
(bin_ / "uv").write_text(f'#!/bin/bash\necho "$*" >> {top}/calls\ncat "$5"/artifacts/demo/files/app/output/* >> {top}/calls\necho GRADER-TEXT\n')
(bin_ / "uv").chmod(0o755)
p = subprocess.run(["bash", str(ROOT / ".github/grade_stages.sh"), "demo"], cwd=kit, text=True, capture_output=True,
                   env={**os.environ, "GITHUB_WORKSPACE": str(top), "RUNNER_TEMP": str(top), "PATH": f"{bin_}:{os.environ['PATH']}"})
calls = (top / "calls").read_text() if (top / "calls").exists() else ""
ok("5 each different version is graded once, with its own files only", calls.count("--artifacts") == 3 and [w for w in re.findall(r"one|two|three|last", calls)] == ["one", "two", "three"], calls + p.stderr + p.stdout)
ok("6 the grader's own words stay out of the public output", "GRADER-TEXT" not in p.stdout + p.stderr and "GRADER-TEXT" in (top / "run.log").read_text(), p.stdout)
ok("7 the cost of each stage is shown", "reviewer\t0.1\t1\t10" in p.stdout, p.stdout)
broken = "\n".join(l for l in lines if "stage_4.tgz 2/" not in l)
(top / "b.log").write_text(broken)
r = subprocess.run([sys.executable, str(ROOT / "tools/stages.py"), "build", str(top / "b.log"), str(top / "entry"), "demo", str(top / "b")], text=True, capture_output=True)
ok("8 a copy with a missing piece is not graded", "stage_2" in r.stdout and "stage_4" not in r.stdout, r.stdout + r.stderr)
shutil.rmtree(top)
print("ALL PASSED" if not failed else f"{failed} FAILED")
sys.exit(bool(failed))

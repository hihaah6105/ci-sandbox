"""Every version of a run is graded once, and only numbers reach the public log.

Usage: python3 tests/rounds_grading.py     `uv` is a stand-in. No model, judge or Docker.
"""
import base64
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
top = pathlib.Path(tempfile.mkdtemp(prefix="ple-rounds-"))
fails = 0


def check(name, ok, more=""):
  global fails
  fails += not ok
  print(("PASS " if ok else "FAIL ") + name, "" if ok else more)


def log_of(rows, lose=None):
  """What harness.py prints for these versions, without piece `lose`."""
  data = io.BytesIO()
  with tarfile.open(fileobj=data, mode="w:xz") as archive:
    def add(name, text):
      info = tarfile.TarInfo(name)
      info.size = len(text)
      archive.addfile(info, io.BytesIO(text.encode()))
    for n, _, text in rows:
      if text:
        add(f"./{n:02d}/app/output/r.csv", text)
    add("./index.jsonl", "".join(json.dumps(
        {"version": n, "label": label, "usd": n / 2, "message": f"message {n}", "too_large": not text}) + "\n" for n, label, text in rows))
  code = base64.b64encode(data.getvalue()).decode()
  pieces = [code[i:i + 80] for i in range(0, len(code), 80)]
  return "\n".join(f"PLE_VERSIONS {i}/{len(pieces)} {p}" for i, p in enumerate(pieces, 1) if i != lose)


(top / "kit/runs/main").mkdir(parents=True)
(top / "kit/runs/main/results.json").write_text('{"tasks": []}')
ROWS = [(1, "first", "0.25"), (2, "round 1, sources, kept", "0.75"), (3, "round 2, goal, undone", "")]
(top / "run.log").write_text(log_of(ROWS))
shutil.copytree(ROOT / "tools", top / "entry/tools")
(top / "entry/artifacts/demo/files").mkdir(parents=True)
(top / "entry/artifacts/demo/files/old.csv").write_text("9")
(top / "bin").mkdir()
(top / "bin/uv").write_text("""#!/bin/bash
echo GRADER-TEXT
d=$5/artifacts/demo; [ -f $d/files/old.csv ] && exit 9
r=runs/$(basename $5)-artifacts-x; mkdir $r
echo "{\\"tasks\\": [{\\"id\\": \\"demo\\", \\"measured\\": true, \\"reward\\": $(cat $d/files/app/output/r.csv)}]}" > $r/results.json
""")
(top / "bin/uv").chmod(0o755)
r = subprocess.run(["bash", str(ROOT / ".github/grade_rounds.sh"), "demo"], cwd=top / "kit", capture_output=True, text=True, check=False,
                   env={**os.environ, "GITHUB_WORKSPACE": str(top), "RUNNER_TEMP": str(top), "PATH": f"{top}/bin:{os.environ['PATH']}"})
check("each version gets its own score", "1\tfirst\t0.50\t0.2500" in r.stdout and "2\tround 1, sources, kept\t1.00\t0.7500" in r.stdout, r.stdout + r.stderr)
check("a version that was too large is listed without a score", "3\tround 2, goal, undone\t1.50\t-" in r.stdout, r.stdout)
check("the grader's words stay out of the public log", "GRADER-TEXT" not in r.stdout + r.stderr and "GRADER-TEXT" in (top / "run.log").read_text())
(top / "part.log").write_text(log_of(ROWS, lose=2))
r = subprocess.run([sys.executable, str(ROOT / "tools/rounds.py"), "table", str(top / "part.log")], capture_output=True, text=True, check=False)
check("a log with a missing piece gives no versions, and no fault", r.returncode == 0 and r.stdout.strip() == "version\twhat\tusd\tscore", r.stdout + r.stderr)
(top / "run.log").write_text("nothing")
shutil.rmtree(top / "kit/runs")
r = subprocess.run(["bash", str(ROOT / ".github/grade_rounds.sh"), "demo"], cwd=top / "kit", capture_output=True, text=True, check=False,
                   env={**os.environ, "GITHUB_WORKSPACE": str(top), "RUNNER_TEMP": str(top)})
check("a run without kept versions is no error", r.returncode == 0 and "no kept versions" in r.stdout, r.stdout + r.stderr)
shutil.rmtree(top)
sys.exit(1 if fails else 0)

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


def version(n, label, text, complete=True):
  data = io.BytesIO()
  with tarfile.open(fileobj=data, mode="w:gz") as archive:
    info = tarfile.TarInfo("app/output/r.csv")
    info.size = len(text)
    archive.addfile(info, io.BytesIO(text.encode()))
  code = base64.b64encode(data.getvalue()).decode()
  pieces = [code[i:i + 80] for i in range(0, len(code), 80)]
  lines = [f"harness: PLE_SAVE {n:02d} {i}/{len(pieces)} {p}" for i, p in enumerate(pieces, 1)]
  row = {"version": n, "label": label, "usd": n / 2, "message": f"message {n}"}
  return (lines if complete else lines[:-1]) + ["harness: PLE_VERSION " + json.dumps(row)]


(top / "kit/runs/main").mkdir(parents=True)
(top / "kit/runs/main/results.json").write_text('{"tasks": []}')
(top / "run.log").write_text("\n".join(version(1, "first", "0.25") + version(2, "round 1, sources, kept", "0.75") + version(3, "round 2, goal, undone", "0.5", complete=False)))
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
check("a version with a missing piece is listed without a score", "3\tround 2, goal, undone\t1.50\t-" in r.stdout, r.stdout)
check("the grader's words stay out of the public log", "GRADER-TEXT" not in r.stdout + r.stderr and "GRADER-TEXT" in (top / "run.log").read_text())
(top / "run.log").write_text("nothing")
shutil.rmtree(top / "kit/runs")
r = subprocess.run(["bash", str(ROOT / ".github/grade_rounds.sh"), "demo"], cwd=top / "kit", capture_output=True, text=True, check=False,
                   env={**os.environ, "GITHUB_WORKSPACE": str(top), "RUNNER_TEMP": str(top)})
check("a run without kept versions is no error", r.returncode == 0 and "no kept versions" in r.stdout, r.stdout + r.stderr)
shutil.rmtree(top)
sys.exit(1 if fails else 0)

"""The inspection of a saved design: the real harness and Pi, a scripted model.

Usage: python3 tests/inspect_saved.py [path to pi]    (after npm ci)
"""
import asyncio
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
from stand_ins import QUOTA, SCRIPT, SEEN, Session, serve  # noqa: E402

fails = 0
ASK = "Write output/lines.csv with the head loss of each line."
CHECK = """import csv, sys
for r in csv.DictReader(open(sys.argv[1] + '/output/lines.csv')):
    print('HEAD:' + r['line'], '|', 'PASS' if float(r['head_ft']) <= 15 else 'FAIL', '|', r['head_ft'])
"""


def ok(name, condition, info=""):
  global fails
  fails += not condition
  print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"\n     -> {str(info)[-2500:]}"))


top = pathlib.Path(tempfile.mkdtemp(prefix="ple-inspect-"))
work, entry = top / "app", top / "entry"
# A saved run: what the solver delivered, and a grader's folder that must stay out.
trial = top / "runs/r1/attempt1/jobs/dev/demo__x1"
saved = trial / "deliverables/files" / str(work).lstrip("/") / "output"
saved.mkdir(parents=True)
(saved / "lines.csv").write_text("line,head_ft\nP-1,18.2\nP-2,12.5\n")
with zipfile.ZipFile(saved / "all.zip", "w") as z:
  z.writestr("sheet/duct.csv", "duct,fill_pct\nD-1,41.7\n")
(saved / "design.py").write_text("print('the way of the maker')\n")
(trial / "deliverables/capture.json").write_text('{"files": {}}')
(trial / "deliverables/final_message.md").write_text("I took 20 ft as the limit.")
call = lambda tool, args, said: {"tool_calls": [{"function_name": tool, "arguments": args}], "observation": {"results": [{"content": said}]}}
(trial / "agent").mkdir()
(trial / "agent/trajectory.json").write_text(json.dumps({"steps": [
    {"message": ASK}, call("exec", {"command": "python3 /tmp/ple_harness/convert.py"}, "HARNESS-TEXT"),
    call("write_file", {"path": "/tmp/ple_notes/notes.md", "bytes": 9}, ""), call("read_file", {"path": "/tmp/ple_notes/notes.md"}, "limit: about 20 ft"),
    call("read_file", {"path": "/app/spec.txt"}, "PROJECT-TEXT"), call("exec", {"command": "python3 calc.py"}, "P-1 18.2")]}))
(trial / "verifier").mkdir()
(trial / "verifier/grade.json").write_text("GRADER-TEXT")
shutil.copytree(ROOT, entry, ignore=shutil.ignore_patterns(".git", "node_modules", "artifacts"))
(entry / "node_modules").symlink_to(ROOT / "node_modules")
run = subprocess.run([sys.executable, str(ROOT / "tools/inspect_saved.py"), str(entry), str(top / "runs"), "demo"], capture_output=True, text=True, check=False)
ok("1 only the design and the way it was made are taken", run.returncode == 0 and "5 saved files" in run.stdout and all(w not in
   "".join(p.read_text(errors="ignore") for p in (entry / "saved").rglob("*") if p.is_file()) for w in ("GRADER", "HARNESS", "PROJECT")), run)

serve()
sys.path.insert(0, str(entry))
import harness  # noqa: E402  the changed copy

if len(sys.argv) > 1:
  harness.PI = sys.argv[1]


def inspect(blind, script):
  for folder in ("/tmp/ple_notes", "/tmp/ple_harness", str(work)):
    shutil.rmtree(folder, ignore_errors=True)
  work.mkdir()
  (work / "spec.txt").write_text("The head loss of a pump line shall not exceed 15 ft.\n")
  os.environ["PLE_BLIND"] = "on" if blind else "off"
  SEEN.clear()
  SCRIPT[:] = script
  session = Session(work, ASK)
  asyncio.run(harness.solve(session))
  return "\n".join(session.logs)


write = ("write", {"path": "/tmp/ple_notes/check.py", "content": CHECK})
rules = ("write", {"path": "/tmp/ple_notes/inspector.md", "content": "HEAD: 15 ft, spec.txt"})
logs = inspect(True, [("read", {"path": "output/lines.csv"}), "Too early.", rules, write, "Both are written."])
(top / "log.txt").write_text(logs)
run = subprocess.run([sys.executable, str(ROOT / "tools/inspect_saved.py"), "--results", str(top / "log.txt"), str(top / "out")], capture_output=True, text=True, check=False)
told = json.loads((top / "out/verdicts.json").read_text())
ok("2 the inspector starts at once, blind, with the task and the rules", "You are the inspector" in SEEN[0] and ASK in SEEN[0] and "shall not exceed 15 ft" in SEEN[0]
   and "18.2" not in "".join(SEEN) and "20 ft" not in "".join(SEEN), SEEN[0])
ok("2b it gets the layout of files in an archive too", "output/sheet/duct.csv: columns: duct, fill_pct" in SEEN[0] and "41.7" not in "".join(SEEN), SEEN[0])
ok("3 the design is not listed as a project file", "design.py" not in SEEN[0].split("You are the inspector")[0].split("Working method")[0], SEEN[0])
ok("4 results stay closed, and a missing check is asked for", "Closed until your rules" in SEEN[1] and "There is no /tmp/ple_notes/check.py" in SEEN[2], SEEN[-1])
ok("5 there is a verdict for each item", told["blind"] is True and told["checks"]["verdicts"] == [["HEAD:P-1", "FAIL", "18.2"], ["HEAD:P-2", "PASS", "12.5"]], told)
ok("6 it ends there, and the design is as it was", len(SEEN) == 5 and "18.2" in (work / "output/lines.csv").read_text() and " failed:" not in logs, (len(SEEN), logs))
ok("7 blind: no trace of the maker is in the container", not pathlib.Path("/tmp/ple_notes/maker").exists())
ok("8 the rules and the check are kept", "15 ft" in (top / "out/inspector.md").read_text() and (top / "out/check.py").read_text() == CHECK, run)
logs = inspect(True, [rules, write, QUOTA, QUOTA, QUOTA])
(top / "log.txt").write_text(logs)
subprocess.run([sys.executable, str(ROOT / "tools/inspect_saved.py"), "--results", str(top / "log.txt"), str(top / "cut")], check=True, capture_output=True)
told = json.loads((top / "cut/verdicts.json").read_text())
ok("8b stopped at the cost limit after the check is written: the verdict is still there", told["cut"] is True and len(told["checks"]["verdicts"]) == 2 and (top / "cut/check.py").read_text() == CHECK, logs)
zipped = CHECK.replace("lines.csv", "sheet/duct.csv").replace("'HEAD:' + r['line']", "'FILL:' + r['duct']").replace("head_ft", "fill_pct").replace("15", "40")
crash = "print('FILE | PASS | there')\n" + zipped.replace("sheet/duct", "gone")
logs = inspect(True, [rules, ("write", {"path": "/tmp/ple_notes/check.py", "content": crash}), "Both are written.", ("write", {"path": "/tmp/ple_notes/check.py", "content": zipped}), "Mended."])
(top / "log.txt").write_text(logs)
subprocess.run([sys.executable, str(ROOT / "tools/inspect_saved.py"), "--results", str(top / "log.txt"), str(top / "zip")], check=True, capture_output=True)
told = json.loads((top / "zip/verdicts.json").read_text())
ok("8c a crash after the first line is seen, and files in an archive are checked", "did not finish" in SEEN[3] and "stopped after 1 checks" in SEEN[3] and told["checks"]["verdicts"] == [["FILL:D-1", "FAIL", "41.7"]], (told, SEEN[-1]))
own = subprocess.run([sys.executable, "/tmp/ple_harness/recheck.py"], capture_output=True, text=True, check=False).stdout
ok("8d the model can run its check itself, archive included", "FILL:D-1 | FAIL | 41.7" in own and "exit code 0" in own, own)
logs = inspect(False, [("read", {"path": "output/lines.csv"}), rules, write, "Both are written."])
ok("9 informed: the work of the maker is shown and open", "about 20 ft" in SEEN[0] and "I took 20 ft" in SEEN[0]
   and "$ python3 calc.py" in pathlib.Path("/tmp/ple_notes/maker/commands.txt").read_text() and "design.py" in SEEN[0] and "18.2" in SEEN[1] and " failed:" not in logs and "PLE_INSPECTION_FILE verdicts.json" in logs, logs)
shutil.rmtree(top)
sys.exit(1 if fails else 0)

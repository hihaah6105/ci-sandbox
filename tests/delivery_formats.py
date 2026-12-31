"""Every way of delivering files, through the scripts of an improvement round.

Each case is a set of files as a solver could deliver them: loose, in a zip, or
both, in each format that the tasks ask for. The scripts must find the files, show
their layout without results, run a check that sees them, and put them back.

Usage: python3 tests/delivery_formats.py
Everything here is invented. No model, no network. Needs openpyxl, python-docx,
ezdxf and pymupdf.
"""
import base64
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import zipfile

import docx
import ezdxf
import openpyxl
import pymupdf

ROOT = pathlib.Path(__file__).resolve().parent.parent
TOP = pathlib.Path(tempfile.mkdtemp(prefix="ple_formats_"))
SCRIPTS, NOTES = TOP / "scripts", pathlib.Path("/tmp/ple_notes")
shutil.copytree(ROOT / "container", SCRIPTS)
failed = 0


def ok(name, condition, info=""):
  global failed
  failed += not condition
  print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"\n     -> {str(info)[:900]}"))


def bytes_of(save):
  out = io.BytesIO()
  save(out)
  return out.getvalue()


def workbook():
  book = openpyxl.Workbook()
  book.active.title = "Lines"
  for row in (["Pump line schedule"], ["Line", "Head loss ft"], ["P-2", 12.5], ["P-3", 14.25]):
    book.active.append(row)
  return bytes_of(book.save)


def drawing():
  doc = ezdxf.new()
  doc.modelspace().add_text("P-2 12.5 ft")
  out = io.StringIO()
  doc.write(out)
  return out.getvalue().encode()


def document():
  doc = docx.Document()
  doc.add_paragraph("Line P-2 loses 12.5 ft, below the limit of 15 ft. " * 8)
  return bytes_of(doc.save)


def pdf():
  doc = pymupdf.open()
  doc.new_page().insert_text((72, 72), "Line P-2 loses 12.5 ft")
  return doc.tobytes()


IFC = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n#1=IFCWALL('12.5');\nENDSEC;\nEND-ISO-10303-21;\n"
FORMATS = {
    "lines.csv": b"line,head_ft\nP-2,12.5\nP-3,14.25\n",
    "latin.csv": "line,note,head_ft\nP-2,caf\xe9 12.5 \xb0,12.5\n".encode("cp1252"),
    "result.json": json.dumps({"lines": [{"id": "P-2", "head_ft": 12.5}]}).encode(),
    "table.xlsx": workbook(), "plan.dxf": drawing(), "memo.docx": document(), "memo.pdf": pdf(), "model.ifc": IFC,
    "memo.md": b"Line P-2 loses 12.5 ft, below the limit of 15 ft. " * 8, "solution.py": b"HEAD = 12.5\n",
    "input.fds": b"&HEAD CHID='run' /\n&MESH IJK=10,10,10 /\n", "sheet.svg": b"<svg xmlns='http://www.w3.org/2000/svg'><text>12.5</text></svg>",
}


def packed(files):
  out = io.BytesIO()
  with zipfile.ZipFile(out, "w") as z:
    for name, data in files.items():
      z.writestr(name, data)
  return out.getvalue()


def script(name, action, **more):
  args = {"workdir": str(TOP / "task"), "since": 0, "required": REQUIRED, "paths": [], "bare": [], "instruction": "", "action": action, **more}
  done = subprocess.run([sys.executable, str(SCRIPTS / f"{name}.py"), base64.b64encode(json.dumps(args).encode()).decode()],
                        capture_output=True, text=True, check=False)
  try:
    return json.loads(done.stdout.strip().splitlines()[-1])
  except (IndexError, ValueError):
    return {"crash": done.stderr[-600:]}


# Prints one line for every file it is given, with its size.
LISTS = """import os, sys
for root, _, files in os.walk(sys.argv[1]):
    for f in files:
        p = os.path.join(root, f)
        print(os.path.relpath(p, sys.argv[1]), '| PASS |', os.path.getsize(p))
"""
REQUIRED = []


def deliver(files, check=LISTS):
  """Starts afresh with these files in output/."""
  global REQUIRED
  for folder in (TOP / "task", NOTES, SCRIPTS / "versions", SCRIPTS / "work"):
    shutil.rmtree(folder, ignore_errors=True)
  NOTES.mkdir()
  (NOTES / "check.py").write_text(check)
  for name, data in files.items():
    path = TOP / "task/output" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
  REQUIRED = [str(TOP / "task/output" / name) for name in files]


def goes_through(name, files, expected):
  """Save, layout, check, spoil and restore. Returns the layout."""
  deliver(files)
  saved, shape = script("versions", "save"), script("layout", "")
  seen = script("recheck", "run", current=True)
  found = {v[0] for v in seen.get("verdicts", [])}
  wanted = {f"output/{e}" for e in expected}
  ok(f"{name}: the check gets the files", wanted <= found and not seen.get("error") and not seen.get("blind"), (sorted(wanted - found), seen))
  ok(f"{name}: the layout names them and holds no result", isinstance(shape, list) and wanted <= {s[0] for s in shape} and "12.5" not in json.dumps(shape), shape)
  spoiled = script("spoil", "")
  ok(f"{name}: the trial with wrong numbers ends", "runs" in spoiled, spoiled)
  same = script("versions", "compare")
  for file in files:
    (TOP / "task/output" / file).write_bytes(b"broken")
  changed, back = script("versions", "compare"), script("versions", "restore")
  whole = all((TOP / "task/output" / f).read_bytes() == data for f, data in files.items())
  ok(f"{name}: a broken round is seen and undone", saved.get("ok") and same.get("changed") == [] and len(changed.get("changed", [])) == len(files)
     and back.get("ok") and whole, (saved, same, changed, back))
  return dict(shape) if isinstance(shape, list) else {}


shape = goes_through("loose files", FORMATS, FORMATS)
ok("layout: columns, keys and the header row", "head_ft" in shape["output/lines.csv"] and "head_ft: number" in shape["output/result.json"] and "Head loss ft" in shape["output/table.xlsx"], shape)
for name, data in FORMATS.items():
  goes_through(f"one {name} in a zip", {"submission.zip": packed({name: data})}, ["submission.zip", name])
goes_through("a zip with a folder", {"submission.zip": packed({f"submission/{n}": d for n, d in FORMATS.items()})}, [f"submission/{n}" for n in FORMATS])
goes_through("a zip made on Windows", {"submission.zip": packed({"calc\\lines.csv": FORMATS["lines.csv"]})}, ["calc/lines.csv"])
goes_through("a zip in a zip", {"submission.zip": packed({"part/inner.zip": packed({"lines.csv": FORMATS["lines.csv"]})})}, ["part/inner.zip", "part/lines.csv"])
goes_through("a file and a folder of one name", {"submission.zip": packed({"calc": b"a note", "calc/lines.csv": FORMATS["lines.csv"]})}, ["submission.zip"])
goes_through("a damaged zip beside a table", {"submission.zip": b"PK\x03\x04 cut off", "lines.csv": FORMATS["lines.csv"]}, ["submission.zip", "lines.csv"])
goes_through("names with spaces and letters of other scripts", {"Bericht \xfc 1.csv": FORMATS["lines.csv"]}, ["Bericht \xfc 1.csv"])

# The grader opens the archive. A newer table beside it must not hide an old one inside.
deliver({"submission.zip": packed({"lines.csv": FORMATS["lines.csv"]}), "lines.csv": FORMATS["lines.csv"].replace(b"12.5", b"9.125")},
        "import sys, os\nfor r, _, fs in os.walk(sys.argv[1]):\n  for f in fs:\n    if f == 'lines.csv':\n      t = open(os.path.join(r, f)).read()\n      print('L', '| PASS |' if '9.125' in t else '| FAIL |', t[13:22].strip())\n")
script("versions", "save")
seen = script("recheck", "run", current=True)
ok("an old table in the zip is not hidden by a newer one beside it", seen.get("verdicts", [["", ""]])[0][1] == "FAIL", seen)

os.utime(TOP / "task/output/lines.csv", (2e9, 2e9))
told = script("check_consistency", "")
ok("the solver is told to pack the archive again", len(told) == 1 and "submission.zip still holds an old lines.csv" in told[0], told)
own = subprocess.run([sys.executable, str(SCRIPTS / "recheck.py")], capture_output=True, text=True, check=False).stdout
ok("... also when it runs the check itself", "pack it again" in own and "FAIL" in own, own)
deliver({"submission.zip": packed({"lines.csv": FORMATS["lines.csv"]}), "lines.csv": FORMATS["lines.csv"]})
os.utime(TOP / "task/output/lines.csv", (2e9, 2e9))
ok("an archive with the same table is left alone", script("check_consistency", "") == [], script("check_consistency", ""))

shutil.rmtree(TOP)
sys.exit(1 if failed else 0)

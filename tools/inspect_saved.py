# SPDX-License-Identifier: Apache-2.0
"""Turns a copy of the entry into one that only inspects a saved design.

  python3 tools/inspect_saved.py ENTRY RUNS_DIR TASK
  python3 tools/inspect_saved.py --results RUN_LOG OUT_DIR    after the run

RUNS_DIR holds one unlocked run of the kit. Taken from it are the files that the
solver delivered and, for the informed inspector, what is left of how it worked: its
last message, its commands with their output, and its own scripts and notes where a
tool call read them back. The kit cuts long commands and texts, so this is not all of
it. The grader's folder is never read. The entry can no longer be submitted after this.
See tools/inspect_saved.ts for what the inspection does.
"""
import base64
import json
import pathlib
import posixpath
import re
import shutil
import sys

# What the kit's capture.py writes beside the grader's folder.
CAPTURE = "deliverables"
OURS = "/tmp/ple_harness"  # scripts of the harness, not of the solver
MAX_OUTPUT, MAX_LOG = 1_500, 150_000  # characters
SWAPS = {
    "task-tools.ts": [
        ("import {registerStopCheck} from './extension/stop_check.ts';", "import {registerInspection} from './tools/inspect_saved.ts';"),
        ("registerStopCheck(pi, task);", "registerInspection(pi, task);"),
    ],
}


def saved_design(runs, task):
  """The folder with the captured files of the only finished trial of `task`."""
  found = [p.parent for p in pathlib.Path(runs).glob(f"**/{task}__*/{CAPTURE}/capture.json")]
  whole = [p for p in found if not json.loads((p / "capture.json").read_text(encoding="utf8")).get("error") and (p / "files").is_dir()]
  # Later gradings of the same run replay kept versions. The first folder is the run itself.
  if not whole:
    sys.exit(f"no saved files of {task} in {runs}")
  return sorted(whole)[0]


def way_of_working(design):
  """({name: text the solver wrote and read back}, log of its commands)."""
  path = design.parent / "agent/trajectory.json"
  steps = json.loads(path.read_text(encoding="utf8"))["steps"] if path.is_file() else []
  written, texts, log = set(), {}, []
  for step in steps:
    for call in step.get("tool_calls") or []:
      args = call.get("arguments") or {}
      said = "\n".join(str(r.get("content") or "") for r in (step.get("observation") or {}).get("results") or [])
      kind, name = call.get("function_name"), str(args.get("path") or "")
      if OURS in name or OURS in str(args.get("command") or ""):
        continue
      if kind == "write_file":
        written.add(name)
      elif kind == "read_file" and name in written and said:
        texts[posixpath.basename(name)] = said
      elif kind == "exec":
        log.append(f"$ {args.get('command')}\n{said[:MAX_OUTPUT]}\n")
  return texts, "\n".join(log)[-MAX_LOG:]


def prepare(entry, runs, task):
  entry = pathlib.Path(entry)
  design, saved = saved_design(runs, task), entry / "saved"
  shutil.rmtree(saved, ignore_errors=True)
  shutil.copytree(design / "files", saved / "files", symlinks=False)
  (saved / "notes").mkdir()
  texts, log = way_of_working(design)
  message = design / "final_message.md"
  last = message.read_text(encoding="utf8", errors="replace") if message.is_file() else ""
  others = "".join(f"- /tmp/ple_notes/maker/{name}\n" for name in sorted(texts) if name != "notes.md")
  # The end of notes.md is shown to the informed inspector, the rest is there to open.
  parts = {"notes.md": f"{texts.pop('notes.md', '')}\n\nThe maker's last message:\n{last}\n\nHow the maker worked, as far as it was saved:\n- /tmp/ple_notes/maker/commands.txt\n{others}",
           **{f"maker/{name}": text for name, text in texts.items()}, "maker/commands.txt": log}
  for name, text in parts.items():
    (saved / "notes" / name).parent.mkdir(exist_ok=True)
    (saved / "notes" / name).write_text(text, encoding="utf8")
  for name, swaps in SWAPS.items():
    code = (entry / name).read_text(encoding="utf8")
    for old, new in swaps:
      if code.count(old) != 1:
        sys.exit(f"{name} has changed: {old}")
      code = code.replace(old, new)
    (entry / name).write_text(code, encoding="utf8")
  return sorted(str(p.relative_to(saved)) for p in saved.rglob("*") if p.is_file())


def results(log, out):
  """Writes the inspector's verdicts, check and rules from the log of the run to `out`."""
  found = {}
  for name, i, n, piece in re.findall(r"PLE_INSPECTION_FILE (\S+) (\d+)/(\d+) ([\w+/=]+)", pathlib.Path(log).read_text(encoding="utf8", errors="replace")):
    if int(i) == 1:  # a later copy of the same file replaces the earlier one
      found[name] = (int(n), {})
    found.setdefault(name, (int(n), {}))[1][int(i)] = piece
  pathlib.Path(out).mkdir(parents=True, exist_ok=True)
  for name, (n, pieces) in found.items():
    if len(pieces) != n:
      sys.exit(f"{name}: {n - len(pieces)} of {n} pieces are missing")
    (pathlib.Path(out) / name).write_bytes(base64.b64decode("".join(pieces[i] for i in sorted(pieces))))
  return sorted(found)


if __name__ == "__main__":
  if len(sys.argv) != 4:
    sys.exit(__doc__)
  if sys.argv[1] == "--results":
    print("\n".join(results(*sys.argv[2:])) or "no inspection in this log")
    sys.exit(0)
  files = prepare(*sys.argv[1:])
  print(f"{len(files)} saved files are ready to inspect")

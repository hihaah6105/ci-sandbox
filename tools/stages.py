"""Shows what each stage of a dev run cost and prepares its files for grading.

  python3 tools/stages.py table RUN_LOG
  python3 tools/stages.py build RUN_LOG ENTRY TASK OUT_DIR

table: one row per stage with the cost and tokens that stage added.
build: one copy of ENTRY per different set of files, OUT_DIR/stage_N, holding the
files and final message as they were then. Grade a copy, without running the
agent, from the kit folder:  uv run python eval/run.py --artifacts OUT_DIR/stage_N --tasks TASK
"""
import base64, io, json, pathlib, re, shutil, sys, tarfile

LINE = re.compile(r"PLE_SAVE (\S+) (\d+)/(\d+) ?(\S*)")
STAGE = re.compile(r"PLE_STAGE (\{.*\})")
SUMS = ("cost", "calls", "seconds", "input", "cached", "output")


def read(log):
  parts, rows = {}, {}
  for line in open(log, encoding="utf8", errors="replace"):
    if m := LINE.search(line):
      name, i, n, data = m.groups()
      if name.startswith("stage_"):
        parts.setdefault(name, {"n": int(n)})[int(i)] = data
    elif m := STAGE.search(line):
      row = json.loads(m.group(1))
      rows[row["stage"]] = row
  files = {}
  for name, p in parts.items():
    n = p.pop("n")
    if len(p) == n:  # a copy with a missing line is not used
      files[name] = base64.b64decode("".join(p[i] for i in range(1, n + 1)))
  return [rows[k] for k in sorted(rows)], files


def table(rows):
  """Each row: what ran, what it added, and which copy holds the result."""
  out, last, ran = [], dict.fromkeys(SUMS, 0), "first work"
  for r in rows:
    out.append({"stage": r["stage"], "ran": ran, **{k: round(r.get(k, 0) - last[k], 5) for k in SUMS},
                "files": r["files"], "copy": r["saved_as"] or ("too large" if r.get("too_large") else "none")})
    last, ran = {k: r.get(k, 0) for k in SUMS}, r["before"]
  return out


def build(rows, files, entry, task, out):
  made, seen = [], set()
  for r in rows:
    data = files.get(r["saved_as"])
    message = files.get(f"stage_{r['stage']}_message.md", b"")
    if data is None or (r["saved_as"], message) in seen:
      continue
    seen.add((r["saved_as"], message))
    top = out / f"stage_{r['stage']}"
    shutil.copytree(entry, top, ignore=shutil.ignore_patterns(".git", "node_modules"))
    art = top / "artifacts" / task
    if not art.is_dir():
      sys.exit(f"{entry} has no artifacts/{task}")
    for other in (top / "artifacts").iterdir():
      if other.is_dir() and other.name != task:
        shutil.rmtree(other)
    target = art / "files" / r["out"].lstrip("/")
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as t:
      t.extractall(target, filter="data")
    (art / "final_message.md").write_bytes(message)
    made.append(top)
  return made


if __name__ == "__main__":
  if len(sys.argv) < 3 or sys.argv[1] not in ("table", "build"):
    sys.exit(__doc__)
  rows, files = read(sys.argv[2])
  if sys.argv[1] == "table":
    t = table(rows)
    print("\t".join(t[0]) if t else "no stages in this log")
    for r in t:
      print("\t".join(str(v) for v in r.values()))
  else:
    entry, task, out = pathlib.Path(sys.argv[3]), sys.argv[4], pathlib.Path(sys.argv[5])
    for p in build(rows, files, entry, task, out):
      print(p)

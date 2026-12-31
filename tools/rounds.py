# SPDX-License-Identifier: Apache-2.0
"""What each improvement round of a dev run did to the score.

  python3 tools/rounds.py table RUN_LOG [RUNS_DIR]
  python3 tools/rounds.py build RUN_LOG ENTRY TASK OUT_DIR

build: one copy of ENTRY for each version in the log, OUT_DIR/version_NN, with the
files and the final message as they were then. .github/grade_rounds.sh grades them.
table: one row per version: what it is, the dollars spent by then and, once graded,
its score. All versions come from one run, so chance between runs plays no part;
an AI judge can still give the same files a slightly different score.
"""
import base64
import io
import json
import pathlib
import re
import shutil
import sys
import tarfile

PIECE = re.compile(r"PLE_SAVE (\d+) (\d+)/(\d+) (\S+)")
VERSION = re.compile(r"PLE_VERSION (\{.*\})")


def read(log):
  """The rows of all versions, and the archives that are complete in the log."""
  pieces, rows = {}, {}
  with open(log, encoding="utf8", errors="replace") as lines:
    for line in lines:
      if m := PIECE.search(line):
        pieces.setdefault(int(m[1]), {})[int(m[2])] = (int(m[3]), m[4])
      elif m := VERSION.search(line):
        row = json.loads(m[1])
        rows[row["version"]] = row
  archives = {}
  for n, parts in pieces.items():
    if len(parts) == next(iter(parts.values()))[0]:
      archives[n] = base64.b64decode("".join(parts[i][1] for i in sorted(parts)))
  return [rows[n] for n in sorted(rows)], archives


def build(rows, archives, entry, task, out):
  made = []
  for row in rows:
    data = archives.get(row["version"])
    if data is None:
      continue
    top = out / f"version_{row['version']:02d}"
    shutil.copytree(entry, top, ignore=shutil.ignore_patterns(".git", "node_modules", "artifacts"))
    folder = top / "artifacts" / task
    (folder / "files").mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
      archive.extractall(folder / "files", filter="data")
    if row["message"]:
      (folder / "final_message.md").write_text(row["message"], encoding="utf8")
    made.append(top)
  return made


def scores(runs):
  """{version: score} from the results that grade_rounds.sh sorted by version."""
  out = {}
  for path in pathlib.Path(runs).glob("version_*/results.json"):
    for row in json.loads(path.read_text()).get("tasks") or []:
      if row.get("measured") and isinstance(row.get("reward"), (int, float)):
        out[int(path.parent.name.split("_")[1])] = row["reward"]
  return out


def table(rows, graded):
  yield "version\twhat\tusd\tscore"
  for row in rows:
    score = graded.get(row["version"])
    yield f"{row['version']}\t{row['label']}\t{row['usd']:.2f}\t{'-' if score is None else f'{score:.4f}'}"


if __name__ == "__main__":
  if len(sys.argv) < 3 or sys.argv[1] not in ("table", "build"):
    sys.exit(__doc__)
  found, saved = read(sys.argv[2])
  if sys.argv[1] == "table":
    print("\n".join(table(found, scores(sys.argv[3]) if len(sys.argv) > 3 else {})))
  else:
    for folder in build(found, saved, pathlib.Path(sys.argv[3]), sys.argv[4], pathlib.Path(sys.argv[5])):
      print(folder)

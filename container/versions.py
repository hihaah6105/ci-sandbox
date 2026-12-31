# SPDX-License-Identifier: Apache-2.0
"""Keeps the best version of the deliverables while the model tries to improve it.

The first argument is an object with `action`:
  save     the files as they are now become the best version
  open     a round of changes begins: until `save`, `restore` or `close`, the
           files count as unproven
  compare  what a round changed, and whether its record of changes holds up
  restore  puts the best version back
  close    the round ends and the files stay
  settle   `restore`, but only if a round is still open: for a run that was cut off

  bundle   packs all versions of the run into one file, for harness.py to log
With `keep` every version is also copied to HISTORY, so that each can be graded.
Prints one JSON object. This can tell that a file vanished, broke or shrank, and
that a change names no source. It cannot tell a right method from a wrong one.
"""
import hashlib
import json
import lzma
import os
import re
import shutil
import tarfile
import time

import common
import file_faults

STATE = os.path.join(common.HERE, "versions")
BEST = os.path.join(STATE, "best")
ASIDE = os.path.join(STATE, "undone")
MANIFEST = os.path.join(STATE, "manifest.json")
HISTORY = os.path.join(STATE, "history")
BUNDLE = os.path.join(STATE, "history.tar.xz")
RECORD = common.NOTES + "/improvements.json"

MAX_BYTES = 150_000_000  # /tmp holds 1 GB, and there are up to four copies
MAX_HISTORY = 60_000_000  # all versions together: about as much as xz packs in 30 s
# Versions repeat most of their files. xz stores a repeat once if it is this near.
WINDOW = 32 << 20
PICTURES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")
SHORTEST_QUOTE = 20  # characters
MATCH = 0.6  # share of a quote's 4-word runs that must be in the source
SETTLE_PAUSE = 4  # seconds, for a command that the cut-off left running


def content_id(path, depth=0):
    """Equal for two files that say the same.

    Office files, PDFs and zips differ in their bytes each time they are written,
    so their text is compared where they have any.
    """
    low = path.lower()
    if low.endswith(".zip") and not depth:
        members = sorted((name, content_id(copy, 1)) for name, copy in common.unpack(path))
        if members:
            return hashlib.sha256(json.dumps(members).encode()).hexdigest()
    text = common.text_of(path) if low.endswith((".docx", ".xlsx", ".pptx", ".pdf")) else ""
    if text.strip():
        return hashlib.sha256(text.encode("utf8", "replace")).hexdigest()
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def fault_of(path):
    with open(path, "rb") as f:
        return file_faults.fault(os.path.basename(path), f.read())


def manifest():
    return common.read_json(MANIFEST, {})


def best_files():
    """The best version as [(where the file belongs, its copy)]."""
    state = manifest()
    return [(r["path"], os.path.join(state["folder"], str(i))) for i, r in enumerate(state.get("files", []))]


def write_manifest(data):
    common.store(MANIFEST, json.dumps(data).encode())


def set_open(value):
    data = manifest()
    if data:
        write_manifest({**data, "open": value})


def save(args):
    paths = common.deliverable_files(args)
    total = sum(os.path.getsize(p) for p in paths)
    if not paths or total > MAX_BYTES:
        return {"ok": False, "files": len(paths), "bytes": total}
    # The new copy is complete before the old one goes.
    fresh = BEST + ".new"
    shutil.rmtree(fresh, ignore_errors=True)
    os.makedirs(fresh)
    rows = []
    for i, path in enumerate(paths):
        shutil.copy2(path, os.path.join(fresh, str(i)))
        rows.append({"path": path, "size": os.path.getsize(path), "id": content_id(path), "fault": fault_of(path)})
    folder = f"{BEST}.{time.time_ns()}"
    os.replace(fresh, folder)
    old = manifest().get("folder")
    asked = {k: args.get(k) for k in ("workdir", "since", "required", "paths", "bare")}
    write_manifest({"folder": folder, "files": rows, "open": False, "asked": asked})
    if old:
        shutil.rmtree(old, ignore_errors=True)
    return {"ok": True, "files": len(rows), "bytes": total, "names": [shown(r["path"], args) for r in rows]}


def shown(path, args):
    return os.path.relpath(path, args["workdir"]) if common.under(path, args["workdir"]) else path


def normal(text):
    return re.sub(r"[^a-z0-9.%]+", " ", text.lower()).strip()


class Sources:
    """The task and the project files, to look quotes up in."""

    def __init__(self, instruction):
        self.texts = [f" {normal(instruction)} "]
        known = {r["path"] for r in common.read_json(common.NOTES + "/inventory.json", [])}
        for root, _, files in os.walk(common.TEXT):
            for f in files:
                path = os.path.join(root, f)
                # Only files of the project: the model can add texts of its own.
                if known and os.path.relpath(path, common.TEXT)[:-4] not in known:
                    continue
                with open(path, errors="ignore") as text:
                    self.texts.append(f" {normal(text.read(3_000_000))} ")

    def hold(self, quote):
        words = normal(quote).split()
        if len(" ".join(words)) < SHORTEST_QUOTE:
            return False
        if len(words) < 5:
            return any(f" {' '.join(words)} " in t for t in self.texts)
        runs = [f" {' '.join(words[i:i + 4])} " for i in range(len(words) - 3)]
        return any(sum(r in t for r in runs) >= MATCH * len(runs) for t in self.texts)


def as_text(value):
    return value if isinstance(value, str) else "" if value is None else json.dumps(value)


def number(value):
    found = common.stated(as_text(value))
    return found[0] if found else None


def near(value, numbers):
    return any(abs(n - value) <= max(1e-9, 5e-4 * abs(value)) for n in numbers)


def improves_goal(entry, before, after):
    """An entry for a design goal: both values are in the files, and the new one is better."""
    was, now = number(entry.get("was")), number(entry.get("now"))
    if was is None or now is None or entry.get("better") not in ("lower", "higher"):
        return False
    return (now < was if entry["better"] == "lower" else now > was) and near(was, before) and near(now, after)


def verified(entries, sources, before, after):
    """The entries whose source, or whose gain, can be found again."""
    out = []
    for entry in entries:
        if entry.get("better"):
            if improves_goal(entry, before, after):
                out.append(entry)
            continue
        now = number(entry.get("now"))
        if sources.hold(as_text(entry.get("quote"))) and (now is None or near(now, after)):
            out.append(entry)
    return out


def record():
    data = common.read_json(RECORD, {})
    rows = data.get("changes") if isinstance(data, dict) else data
    return [r for r in rows if isinstance(r, dict)][:200] if isinstance(rows, list) else []


def numbers_in(paths):
    return {n for p in paths if not p.lower().endswith(common.TEXTLESS) for n in common.present(common.content_of(p))}


def compare(args):
    state = manifest()
    saved = {path: (copy, row) for (path, copy), row in zip(best_files(), state["files"])}
    now = common.deliverable_files(args)
    removed = [p for p in saved if not os.path.isfile(p) or not os.path.getsize(p)]
    added = [p for p in now if p not in saved]
    changed = [p for p in now if p in saved and content_id(p) != saved[p][1]["id"]]
    shrunk = [p for p in changed if os.path.getsize(p) < saved[p][1]["size"] / 2]
    faults = [[shown(p, args), problem] for p in added + changed
              if (problem := fault_of(p)) and (p in added or problem != saved[p][1]["fault"])]
    entries, good, unexplained = record(), [], []
    if added or changed:
        before = numbers_in(copies_with_names(saved, changed))
        good = verified(entries, Sources(args.get("instruction") or ""), before, numbers_in(added + changed))
        told = " ".join(as_text(e.get("file")) for e in entries).lower()
        unexplained = [p for p in added + changed if os.path.basename(p).lower() not in told
                       and not p.lower().endswith((".zip",) + PICTURES + common.SOURCE_EXT)]
    names = lambda paths: [shown(p, args) for p in paths][:20]
    return {"changed": names(changed), "added": names(added), "removed": names(removed), "shrunk": names(shrunk),
            "faults": faults[:10], "unexplained": names(unexplained), "entries": len(entries), "verified": len(good),
            "kept": [{k: as_text(e.get(k))[:200] for k in ("file", "was", "now", "source", "check")} for e in good[:20]]}


def copies_with_names(saved, paths):
    """The saved copies under their own names: the converter goes by the ending."""
    out = []
    for p in paths:
        copy, row = saved[p]
        to = os.path.join(common.WORK, "was_" + row["id"][:16], os.path.basename(p))
        if not os.path.exists(to):
            os.makedirs(os.path.dirname(to), exist_ok=True)
            shutil.copy2(copy, to)
        out.append(to)
    return out


def restore(args):
    state = manifest()
    if not state:
        return {"ok": False}
    since = float(args.get("since") or 0)
    saved = {r["path"] for r in state["files"]}
    # What the round added goes too, but never a file that was there before the run.
    for i, path in enumerate(p for p in common.deliverable_files(args) if p not in saved):
        if os.path.getmtime(path) >= since:
            os.makedirs(ASIDE, exist_ok=True)
            shutil.move(path, os.path.join(ASIDE, f"{time.time_ns()}_{i}_{os.path.basename(path)}"))
    failed = []
    for path, copy in best_files():
        part = f"{path}.part"
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            shutil.copy2(copy, part)
            os.replace(part, path)
        except OSError as e:
            failed.append(f"{path}: {e}")
    set_open(False)
    return {"ok": not failed, "files": len(saved), "failed": failed[:5]}


def settle(args):
    state = manifest()
    if not state.get("open"):
        return {"ok": True, "restored": False}
    args = state["asked"]  # the caller may not know which files are inputs
    restore(args)
    time.sleep(SETTLE_PAUSE)
    return {**restore(args), "restored": True}


def size_of(folder):
    return sum(os.path.getsize(os.path.join(root, f)) for root, _, files in os.walk(folder) for f in files)


def keep_version(args, action):
    """A copy of the files as they are, with a line about them."""
    os.makedirs(HISTORY, exist_ok=True)
    n = sum(os.path.isdir(os.path.join(HISTORY, f)) for f in os.listdir(HISTORY)) + 1
    folder, paths = os.path.join(HISTORY, f"{n:02d}"), common.deliverable_files(args)
    os.makedirs(folder)
    whole = size_of(HISTORY) + sum(map(os.path.getsize, paths)) <= MAX_HISTORY
    for path in paths if whole else []:
        to = os.path.join(folder, path.lstrip("/"))
        os.makedirs(os.path.dirname(to), exist_ok=True)
        shutil.copy2(path, to)
    row = {"version": n, "label": args.get("label") or action, "usd": args.get("usd") or 0,
           "message": args.get("message") or "", "too_large": not whole}
    with open(os.path.join(HISTORY, "index.jsonl"), "a", encoding="utf8") as f:
        f.write(json.dumps(row) + "\n")


def bundle():
    if not os.path.isdir(HISTORY):
        return {"ok": False}
    how = [{"id": lzma.FILTER_LZMA2, "preset": 6, "dict_size": WINDOW}]
    with lzma.open(BUNDLE, "wb", filters=how) as packed, tarfile.open(fileobj=packed, mode="w|") as archive:
        archive.add(HISTORY, arcname=".")
    return {"ok": True, "file": BUNDLE}


def main():
    args = common.arguments()
    action = args["action"]
    # A rejected version is copied before it goes; an accepted one as it is saved.
    if args.get("keep") and action in ("save", "restore"):
        try:
            keep_version(args, action)
        except OSError as e:  # a full disk must not stop the round
            print("no copy of this version:", e)
    if action in ("open", "close"):
        set_open(action == "open")
        value = {"ok": bool(manifest())}
    elif action == "bundle":
        value = bundle()
    else:
        value = {"save": save, "compare": compare, "restore": restore, "settle": settle}[action](args)
    common.result(value)


if __name__ == "__main__":
    main()

# SPDX-License-Identifier: Apache-2.0
"""Shared by the scripts that the harness runs in the task container.

Every script gets one argument, a JSON object in base64, and prints one line of
JSON as its last line. Only the standard library is required here. None of the
scripts knows a task: they read the project files, the files the model wrote
and what the harness passes in.
"""
import base64
import filecmp
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import zipfile

NOTES = "/tmp/ple_notes"
TEXT = NOTES + "/text"
HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, "work")  # unpacked members and cached text

OUTPUT_FOLDERS = {"output", "outputs", "deliverable", "deliverables", "submission", "submissions"}
SKIP_FOLDERS = {"node_modules", "__pycache__", "venv", "site-packages"}
SYSTEM_FOLDERS = {"/proc", "/sys", "/dev", "/usr", "/lib", "/etc", "/var", NOTES, HERE}
MAX_FILE = 50_000_000  # larger files are not opened by any check
MAX_DELIVERABLES = 40
MAX_MEMBERS = 200
TEXT_SECONDS = 60  # to convert one file
CHECK_SECONDS = 150  # for one whole script; the harness waits a little longer
STARTED = time.monotonic()

TEXTLESS = (".py", ".pyc", ".png", ".jpg", ".jpeg")
SOURCE_EXT = (".py", ".js", ".ts", ".sh", ".log", ".pyc", ".tmp", ".bak")

# Numbers. The lookbehind keeps "05" of "SI-05" out.
PLAIN = r"(?<![\w.])(?<![A-Za-z]-)(?:(?<!\d)[-+])?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?"
GROUPED = r"(?<![\w.])(?<![A-Za-z]-)(?:(?<!\d)[-+])?\d{1,3}(?:,\d{3})+(?!\d)(?:\.\d+)?"  # 1,250.5


def arguments():
    """The JSON object the harness passed in."""
    return json.loads(base64.b64decode(sys.argv[1])) if len(sys.argv) > 1 else {}


def result(value):
    """Prints the answer for the harness: always the last line of the output."""
    print("\n" + json.dumps(value))


def out_of_time():
    return time.monotonic() - STARTED > CHECK_SECONDS


def under(path, folder):
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def walk(top, depth):
    """`os.walk` without hidden and system folders, at most `depth` levels down."""
    top = os.path.normpath(top)
    for root, dirs, files in os.walk(top):
        level = 0 if root == top else os.path.relpath(root, top).count("/") + 1
        dirs[:] = [] if level >= depth else sorted(
            d for d in dirs
            if not d.startswith(".") and d not in SKIP_FOLDERS and os.path.join(root, d) not in SYSTEM_FOLDERS)
        yield root, sorted(files)


def in_output_folder(folder):
    return not OUTPUT_FOLDERS.isdisjoint(folder.lower().split("/"))


def read_json(path, default):
    try:
        with open(path, errors="ignore") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def checklist_targets(workdir):
    """Files that the model's own checklist says it writes."""
    data = read_json(NOTES + "/checklist.json", [])
    items = data.get("items") if isinstance(data, dict) else data
    out = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or item.get("kind") != "write":
            continue
        target = str(item.get("target") or "").split("::")[0].strip()
        if target and not target.startswith(NOTES):
            out.append(os.path.normpath(os.path.join(workdir, target)))
    return out


def store(path, data):
    """Writes a file in one step: scripts that run at the same time share it."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    part = f"{path}.{os.getpid()}"
    with open(part, "wb") as f:
        f.write(data)
    os.replace(part, path)


def unpack(path):
    """The members of a zip as [(name, path)], extracted next to this script."""
    stat = os.stat(path)
    key = hashlib.sha256(f"{path}|{stat.st_mtime_ns}|{stat.st_size}".encode()).hexdigest()[:16]
    folder = os.path.join(WORK, "zip_" + key)
    out, total = [], 0
    try:
        with zipfile.ZipFile(path) as z:
            for i, info in enumerate(z.infolist()[:MAX_MEMBERS]):
                total += info.file_size
                if info.is_dir() or info.file_size > MAX_FILE or total > 2 * MAX_FILE:
                    continue
                # A number instead of the member's folder: its name cannot lead outside.
                name = os.path.basename(info.filename.replace("\\", "/")) or "member"
                to = os.path.join(folder, str(i), name)
                if not os.path.exists(to):
                    store(to, z.read(info))
                out.append((info.filename, to))
    except Exception:  # a damaged archive is reported by check_written.py
        pass
    return out


def deliverable_files(args):
    """Paths of the files the model made, zips closed and copies included.

    They are the files that the task or the model's checklist names, everything
    new in an output folder, and, if that gives nothing, new documents anywhere
    in the working folder.

    Args:
      args: `workdir`; `since`, when the run started; `required`, `paths` and
        `bare`, from the harness's reading of the task.
    """
    workdir, since = args["workdir"], float(args.get("since") or 0)
    wanted = {os.path.normpath(p) for p in (args.get("required") or []) + (args.get("paths") or [])}
    wanted |= set(checklist_targets(workdir))
    folders = {os.path.dirname(p) for p in args.get("required") or []}
    bare = set(args.get("bare") or [])
    named, new = [], []
    tops = [workdir] + [d for d in sorted(folders) if not under(d, workdir)]
    seen = set()
    for top in tops:
        for root, files in walk(top, 7):
            for f in files:
                p = os.path.join(root, f)
                try:
                    stat = os.stat(p)
                except OSError:
                    continue
                if p in seen or not stat.st_size or stat.st_size > MAX_FILE:
                    continue
                seen.add(p)
                fresh = stat.st_mtime >= since
                if p in wanted or (fresh and (f in bare or in_output_folder(root))):
                    named.append(p)
                elif fresh and not f.lower().endswith(SOURCE_EXT) and re.search(r"\.(docx|pdf|pptx|xlsx|md|html)$", f, re.I):
                    new.append(p)
    named += [p for p in sorted(wanted) if p not in seen and os.path.isfile(p) and 0 < os.path.getsize(p) <= MAX_FILE]
    return named or new


def deliverables(args):
    """`deliverable_files` as [(name to show, path)], zip members included, each content once."""
    workdir = args["workdir"]
    out, content = [], set()
    for p in deliverable_files(args):
        rel = os.path.relpath(p, workdir) if under(p, workdir) else p
        parts = [(rel, p)]
        if p.lower().endswith(".zip"):
            parts += [(f"{rel}::{name}", member) for name, member in unpack(p)]
        for name, path in parts:
            # A zip usually repeats the loose files beside it.
            with open(path, "rb") as f:
                digest = hashlib.sha256(f.read()).digest()
            if digest not in content:
                content.add(digest)
                out.append((name, path))
    return out[:MAX_DELIVERABLES]


def outdated(files):
    """[(archive, member, file)]: a loose file that is newer than the archive holding its old text.

    `files` is [(name, path)]. Members whose name is not unique in the archive are left out.
    """
    out = []
    loose = {}
    for name, path in files:
        loose.setdefault(os.path.basename(name), []).append((name, path))
    for shown, archive in files:
        if not archive.lower().endswith(".zip"):
            continue
        members = {}
        for member, copy in unpack(archive):
            members.setdefault(os.path.basename(copy), []).append((member, copy))
        for base, found in members.items():
            beside = loose.get(base, [])
            if len(found) != 1 or len(beside) != 1 or os.path.getmtime(beside[0][1]) <= os.path.getmtime(archive):
                continue
            if not filecmp.cmp(found[0][1], beside[0][1], shallow=False):
                out.append((shown, found[0][0], beside[0][0]))
    return out


def text_of(path):
    """Plain text of any file, by the harness's converter. "" if it has none."""
    try:
        stat = os.stat(path)
        key = hashlib.sha256(f"{path}|{stat.st_mtime_ns}|{stat.st_size}".encode()).hexdigest()[:24]
        cached = os.path.join(WORK, "text_" + key)
        if os.path.exists(cached):
            with open(cached, errors="ignore") as f:
                return f.read()
        if out_of_time():
            return ""
        text = subprocess.run(
            [sys.executable, "-W", "ignore", os.path.join(HERE, "convert.py"), "text", path],
            capture_output=True, timeout=TEXT_SECONDS, check=False).stdout.decode("utf8", "ignore")
        if text.startswith('{"path": '):
            text = ""  # the converter's own note about a file without text
        store(cached, text.encode("utf8", "replace"))
        return text
    except (OSError, subprocess.SubprocessError):
        return ""


def content_of(path):
    """`text_of`, and for a zip also the text of the files in it."""
    texts = [text_of(path)]
    if path.lower().endswith(".zip"):
        texts += [text_of(member) for name, member in unpack(path)[:MAX_DELIVERABLES] if not name.lower().endswith(TEXTLESS)]
    return "\n".join(texts)


def stated(text):
    """The numbers of a sentence."""
    return [float(m.replace(",", "")) for m in re.findall(f"{GROUPED}|{PLAIN}", text)]


def present(text):
    """All readings of the numbers in a file: "5,120" in a table can be one or two."""
    return stated(text) + [float(m) for m in re.findall(PLAIN, text)]

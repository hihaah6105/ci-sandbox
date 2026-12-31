# SPDX-License-Identifier: Apache-2.0
"""Runs the model's own checks on the files from before and after a round.

In a round about the sources the model writes a script, CHECK, that works the
requirements out again from the project files and prints for each one
  ID | PASS or FAIL | what was compared
It is run on a copy of the best version and on a copy of the files as they are now,
so code sees what a round repaired and what it broke. Once a round is kept its
script is frozen, out of the model's reach, and runs again in every later round.

The first argument is an object with `action`:
  run     the outcomes; with `current`, CHECK is run beside the frozen scripts
  freeze  CHECK joins the frozen scripts

A script can hold the same mistake as the files. That is why the model can overrule
a frozen check, but only with a quote from a source (see versions.py).
"""
import concurrent.futures
import os
import re
import shutil
import subprocess
import sys

import common
import versions

CHECK = common.NOTES + "/check.py"
FROZEN = os.path.join(versions.STATE, "checks")
SECONDS = 30  # for one run of one script
MAX_FROZEN = 3  # the newest; every script runs twice in at most three pairs
LINE = re.compile(r"^[^\w\n]*([^|\n]{1,100}?)[^\S\n]*\|[^\w\n]*(PASS|FAIL)(?:ED)?\b[^\w\n]*(.*)$", re.M | re.I)


def lay_out(name, files):
    """A folder with copies of the files, under their names in the working folder."""
    top = os.path.join(common.WORK, "check_" + name)
    shutil.rmtree(top, ignore_errors=True)
    os.makedirs(top)
    for shown, path in files:
        to = os.path.join(top, shown.lstrip("/"))
        os.makedirs(os.path.dirname(to), exist_ok=True)
        shutil.copy2(path, to)
    return top


def outcomes(script, folder, workdir):
    """({id: (passed, detail)}, what the script said if it gave no such line)."""
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
    try:
        run = subprocess.run(
            ["timeout", "-k", "2", str(SECONDS), sys.executable, "-W", "ignore", script, folder],
            cwd=workdir, env=env, capture_output=True, timeout=SECONDS + 10, check=False)
    except (OSError, subprocess.SubprocessError) as e:
        return {}, type(e).__name__
    rows = {}
    for name, verdict, detail in LINE.findall(run.stdout.decode("utf8", "replace")):
        passed = verdict.upper() == "PASS"
        if name not in rows or not passed:  # one failure among several lines counts
            rows[name] = (passed, detail.strip()[:200])
    if rows:
        return rows, ""
    if run.returncode == 124:
        return {}, f"it did not end within {SECONDS} seconds"
    said = run.stderr.decode("utf8", "replace").strip().splitlines()
    return {}, said[-1][:200] if said else "it printed no line of the form ID | PASS | detail"


def frozen_scripts():
    try:
        return [os.path.join(FROZEN, f) for f in sorted(os.listdir(FROZEN))][-MAX_FROZEN:]
    except OSError:
        return []


def run(args):
    workdir = args["workdir"]
    before = lay_out("before", [(versions.shown(p, args), copy) for p, copy in versions.best_files()])
    after = lay_out("after", [(versions.shown(p, args), p) for p in common.deliverable_files(args)])
    empty = lay_out("empty", [])
    current = CHECK if args.get("current") and os.path.isfile(CHECK) else None
    scripts = frozen_scripts() + ([current] if current else [])
    # Two at a time: the task container has two processors.
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        start = lambda script, folder: pool.submit(outcomes, script, folder, workdir)
        jobs = [(start(s, before), start(s, after)) for s in scripts]
        nothing = start(current, empty) if current else None
    fixed, broke = {}, {}
    for old, new in ((a.result()[0], b.result()[0]) for a, b in jobs):
        for name, (passed, detail) in new.items():
            was = old.get(name, (None, ""))[0]
            if passed and was is False:
                fixed[name] = detail
            elif not passed and was:
                broke[name] = detail
    every = args.get("every")  # tools/inspect_saved.ts counts all items
    said, error = jobs[-1][1].result() if current else ({}, "")
    blind = bool(said) and nothing.result()[0] == said  # the same lines without any file
    failing = {name: detail for name, (passed, detail) in said.items() if not passed}
    for folder in (before, after, empty):
        shutil.rmtree(folder, ignore_errors=True)
    listed = lambda found: [[name, detail] for name, detail in found.items()][:12]
    return {
        "written": bool(current), "error": error, "checks": len(said),
        "blind": blind,
        "fixed": listed(fixed), "broke": listed(broke), "failing": listed(failing),
        # The harness reads at most 100 KB of output.
        "verdicts": [[name[:60], "PASS" if ok else "FAIL", detail[:40 if every else 120]] for name, (ok, detail) in said.items()][:800 if every else 60],
    }


def freeze():
    if not os.path.isfile(CHECK):
        return {"ok": False}
    os.makedirs(FROZEN, exist_ok=True)
    n = len(os.listdir(FROZEN)) + 1
    shutil.copy2(CHECK, os.path.join(FROZEN, f"check_{n:02d}.py"))
    # The next round about the sources starts from the sources, not from this script.
    os.replace(CHECK, f"{common.NOTES}/check_{n:02d}.py")
    return {"ok": True}


if __name__ == "__main__":
    given = common.arguments()
    common.result(freeze() if given["action"] == "freeze" else run(given))

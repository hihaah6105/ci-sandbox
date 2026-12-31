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
Without an argument it runs CHECK on the files as they are now and shows all it
prints. That is for the model: its own folder may hold an archive only.

Every script gets a folder with the delivered files, and the members of a delivered
archive unpacked beside it.

A script can hold the same mistake as the files. That is why the model can overrule
a frozen check, but only with a quote from a source (see versions.py).
"""
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys

import common
import versions

CHECK = common.NOTES + "/check.py"
FROZEN = os.path.join(versions.STATE, "checks")
ARGUMENTS = os.path.join(versions.STATE, "check_arguments.json")
SECONDS = 30  # for one run of one script
MAX_FROZEN = 3  # the newest; every script runs twice in at most three pairs
LINE = re.compile(r"^[^\w\n]*([^|\n]{1,100}?)[^\S\n]*\|[^\w\n]*(PASS|FAIL)(?:ED)?\b[^\w\n]*(.*)$", re.M | re.I)


def with_members(files):
    """The files, and the members of each zip as if it were unpacked where it is.

    A member replaces a loose file of its name: the archive is what gets graded.
    """
    out, archives = dict(files), [(shown, path, 0) for shown, path in files]
    for shown, path, depth in archives:
        if shown.lower().endswith(".zip"):
            for member, copy in common.unpack(path):
                name = os.path.normpath(os.path.join("/", member.replace("\\", "/"))).lstrip("/")
                name = os.path.join(os.path.dirname(shown), name)
                out[name] = copy
                if not depth:  # an archive in an archive is unpacked too, but no deeper
                    archives.append((name, copy, 1))
    return list(out.items())


def lay_out(name, files):
    """A folder with copies of the files, under their names in the working folder."""
    top = os.path.join(common.WORK, "check_" + name)
    shutil.rmtree(top, ignore_errors=True)
    os.makedirs(top)
    for shown, path in with_members(files):
        to = os.path.join(top, shown.lstrip("/"))
        try:
            os.makedirs(os.path.dirname(to), exist_ok=True)
            shutil.copy2(path, to)
        except OSError as e:  # an archive can use one name for a file and a folder
            print("left out:", shown, e)
    return top


def execute(script, folder, workdir):
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1"}
    return subprocess.run(
        ["timeout", "-k", "2", str(SECONDS), sys.executable, "-W", "ignore", script, folder],
        cwd=workdir, env=env, capture_output=True, timeout=SECONDS + 10, check=False)


def outcomes(script, folder, workdir):
    """({id: (passed, detail)}, why the script did not finish or gave no such line)."""
    try:
        run = execute(script, folder, workdir)
    except (OSError, subprocess.SubprocessError) as e:
        return {}, type(e).__name__
    rows = {}
    for name, verdict, detail in LINE.findall(run.stdout.decode("utf8", "replace")):
        passed = verdict.upper() == "PASS"
        if name not in rows or not passed:  # one failure among several lines counts
            rows[name] = (passed, detail.strip()[:200])
    said = run.stderr.decode("utf8", "replace").strip().splitlines()
    if run.returncode == 124:
        return rows, f"it did not end within {SECONDS} seconds"
    # Many scripts end with an exit code when a check fails. Only a crash is an error:
    # one printed five lines, crashed at the first real check and looked finished.
    if any(line.startswith("Traceback") for line in said):
        return rows, f"it stopped after {len(rows)} checks: {said[-1][:200]}"
    if rows:
        return rows, ""
    return {}, said[-1][:200] if said else "it printed no line of the form ID | PASS | detail"


def try_out():
    """What the model sees when it runs its check itself."""
    args = common.read_json(ARGUMENTS, None)
    if not args or not os.path.isfile(CHECK):
        return f"There is no {CHECK} yet."
    files = [(versions.shown(p, args), p) for p in common.deliverable_files(args)]
    folder = lay_out("own", files)
    done = execute(CHECK, folder, args["workdir"])
    shutil.rmtree(folder, ignore_errors=True)
    old = "".join(f"\n{archive} still holds an old {member}: pack it again." for archive, member, _ in common.outdated(files))
    return (done.stdout + done.stderr).decode("utf8", "replace") + f"exit code {done.returncode}{old}"


def frozen_scripts():
    try:
        return [os.path.join(FROZEN, f) for f in sorted(os.listdir(FROZEN))][-MAX_FROZEN:]
    except OSError:
        return []


def run(args):
    workdir = args["workdir"]
    common.store(ARGUMENTS, json.dumps(args).encode())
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
    rerun = sum(len(b.result()[0]) for _, b in (jobs[:-1] if current else jobs))
    every = args.get("every")  # tools/inspect_saved.ts counts all items
    said, error = jobs[-1][1].result() if current else ({}, "")
    blind = bool(said) and nothing.result()[0] == said  # the same lines without any file
    failing = {name: detail for name, (passed, detail) in said.items() if not passed}
    for folder in (before, after, empty):
        shutil.rmtree(folder, ignore_errors=True)
    listed = lambda found: [[name, detail] for name, detail in found.items()][:12]
    return {
        "written": bool(current), "error": error, "checks": len(said),
        "blind": blind, "rerun": rerun,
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
    if not given:
        print(try_out())
    else:
        common.result(freeze() if given["action"] == "freeze" else run(given))

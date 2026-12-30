# SPDX-License-Identifier: Apache-2.0
"""Faults in the files that were written since the last check.

Prints {"now": time, "problems": [[file, problem], ...]}. A file is checked if
it was changed after `since`, or if it is in `written`, the file that the
model's tool has just written.
"""
import os
import time

import common
import file_faults


def misplaced(path, workdir, required, folders):
    """Why a deliverable-like file is in the wrong place, or None."""
    if not folders or any(common.under(path, d) for d in folders) or common.under(path, common.NOTES):
        return None
    if common.under(path, "/tmp") and not common.under(workdir, "/tmp"):
        return None  # scratch space
    same = [r for r in required if os.path.basename(r) == os.path.basename(path)]
    if same:
        return "is not where the instruction asks for it: only %s is graded. Write it there (absolute path)" % same[0]
    zips = [r for r in required if r.lower().endswith(".zip")]
    return ("was saved outside %s, the folder the grader reads. If it is a deliverable, save it there%s, "
            "using the absolute path" % (" or ".join(folders), " and put it in " + zips[0] if zips else ""))


def main():
    args = common.arguments()
    workdir, since = os.path.normpath(args["workdir"]), float(args["since"])
    required = [os.path.normpath(p) for p in args["required"]]
    written = {os.path.normpath(p) for p in args["written"]}
    wanted = set(required) | {os.path.normpath(p) for p in args["paths"]} | set(common.checklist_targets(workdir))
    folders = sorted({os.path.dirname(p) for p in required})
    # Relative paths can land in the task folder above an output folder, or in
    # that folder's parent, where only the files directly in it are looked at.
    tops = [(workdir, 7)]
    for d in folders:
        tops += [(os.path.dirname(d), 7), (os.path.dirname(os.path.dirname(d)), 0)]
    out, seen = [], set()
    for top, depth in tops:
        if top == "/":
            continue
        for root, files in common.walk(top, depth):
            for f in files:
                p = os.path.join(root, f)
                ext = file_faults.extension(f)
                if p in seen or ext not in file_faults.EXTENSIONS:
                    continue
                seen.add(p)
                delivered = p in wanted or common.in_output_folder(root) or root in folders
                if ext == ".py" and not delivered:
                    continue  # a scratch script
                try:
                    stat = os.stat(p)
                    if not (p in written or since > 0 and stat.st_mtime >= since) or stat.st_size > common.MAX_FILE:
                        continue
                    with open(p, "rb") as data:
                        problem = file_faults.fault(f, data.read())
                except OSError:
                    continue
                rel = os.path.relpath(p, workdir) if common.under(p, workdir) else p
                if problem:
                    out.append([rel, problem])
                place = None if ext == ".py" else misplaced(p, workdir, required, folders)
                if place:
                    out.append([rel, place])
    common.result({"now": time.time(), "problems": out[:40]})


if __name__ == "__main__":
    main()

# SPDX-License-Identifier: Apache-2.0
"""Which of the files that the task asks for are not there yet?

Prints [[path, [places where a file of that name is]], ...]. A name that came
without a folder may be anywhere, also inside a zip that was handed in.
"""
import os
import zipfile

import common


def main():
    args = common.arguments()
    workdir = os.path.normpath(args["workdir"])
    required = [os.path.normpath(p) for p in args["required"] + args["paths"]]
    tops = [workdir]
    for p in required:
        task = os.path.dirname(os.path.dirname(p))
        tops += [task, os.path.dirname(task)]
    places, members = {}, set()
    for top in dict.fromkeys(tops):
        for root, files in common.walk(top, 4):
            for f in files:
                p = os.path.join(root, f)
                if p not in places.setdefault(f, []):
                    places[f].append(p)
                if f.lower().endswith(".zip") and os.path.getmtime(p) >= float(args.get("since") or 0):
                    try:
                        with zipfile.ZipFile(p) as z:
                            members.update(os.path.basename(n) for n in z.namelist())
                    except (OSError, zipfile.BadZipFile):
                        pass
    out = []
    for p in dict.fromkeys(required):
        if not (os.path.isfile(p) and os.path.getsize(p) > 0):
            out.append([p, [x for x in places.get(os.path.basename(p), []) if x != p][:3]])
    for name in args["bare"]:
        if name not in members and not any(os.path.getsize(p) > 0 for p in places.get(name, []) if os.path.exists(p)):
            out.append([os.path.join(workdir, name), []])
    common.result(out)


if __name__ == "__main__":
    main()

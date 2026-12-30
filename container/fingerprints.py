# SPDX-License-Identifier: Apache-2.0
"""Samples of each text copy, to tell later whether the model was shown it.

Up to 40 runs of six words, spread over the file. Runs that several files share
(letterheads, footers) prove nothing and are left out.
"""
import collections
import json
import os
import re

import common


def main():
    runs = {}
    for root, _, files in os.walk(common.TEXT):
        for f in files:
            p = os.path.join(root, f)
            with open(p, errors="ignore") as text:
                w = re.findall(r"[a-z0-9]+", text.read(3_000_000).lower())
            step = max(1, len(w) // 160)
            runs[os.path.relpath(p, common.TEXT)[:-4]] = [" ".join(w[i:i + 6]) for i in range(0, len(w) - 5, step)]
    count = collections.Counter(g for r in runs.values() for g in set(r))
    out = {}
    for name, r in runs.items():
        own = [g for g in dict.fromkeys(r) if count[g] == 1]
        out[name] = own[::max(1, -(-len(own) // 40))]
    # Too long for one command's output: the harness reads the file.
    with open(common.NOTES + "/prints.json", "w") as f:
        json.dump(out, f)
    common.result(len(out))


if __name__ == "__main__":
    main()

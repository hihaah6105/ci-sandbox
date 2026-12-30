# SPDX-License-Identifier: Apache-2.0
"""Files that project documents name but the project folder does not hold."""
import os
import re

import common

EXT = r"(?:pdf|docx?|xlsx?|csv|dwg|dxf|ifc|pptx?|zip|msg|eml|tiff?|png|jpe?g|mp4|mov|dat|out|log|inp|sim)"
NAME = re.compile(r"(?<![\w/.\\-])((?:[\w().-]{1,80}/){0,8}[\w()-][\w().-]{3,80}\.%s)(?![\w])" % EXT, re.I)


def key(name):
    return re.sub(r"[\W_]+", "", os.path.basename(name).lower())


def stem(name):
    return key(re.sub(r"\.[A-Za-z0-9]{1,5}$", "", os.path.basename(name)))


def main():
    rows = common.read_json(common.NOTES + "/inventory.json", [])
    have = {key(r["path"]) for r in rows} | {stem(r["path"]) for r in rows}
    found = {}
    for r in rows:
        if (r.get("flag") or "").startswith(("older", "superseded")):
            continue
        try:
            with open(f"{common.TEXT}/{r['path']}.txt", errors="ignore") as f:
                text = f.read(1_000_000)
        except OSError:
            continue
        for m in NAME.finditer(text):
            n = m.group(1)
            if key(n) not in have and stem(n) not in have and not re.match(r"^[\d.]+$", stem(n)):
                found.setdefault(key(n), [n, r["path"]])
        if common.out_of_time():
            break
    common.result(sorted(found.values())[:40])


if __name__ == "__main__":
    main()

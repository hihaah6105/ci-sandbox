# SPDX-License-Identifier: Apache-2.0
"""How the delivered files are laid out, without any of their values.

The inspector writes a check of the files before it may open them (see improve.ts).
It needs their names, columns, sheets and keys for that, but not their results.
"""
import csv
import json
import os
import re

import common
import recheck
import versions

MAX_EACH = 1_500  # characters for one file
MAX_BYTES = 10_000_000


def key_paths(node, path=""):
    """`lines[].size: number` for every value; a list shows its first entry only."""
    if isinstance(node, dict):
        # An object with an entry for each item has names for keys. They are kept: checks need them.
        for key, value in node.items():
            yield from key_paths(value, f"{path}.{key}" if path else str(key))
    elif isinstance(node, list):
        yield from key_paths(node[0], path + "[]") if node else [f"{path}[]: empty"]
    else:
        kind = "true or false" if isinstance(node, bool) else "number" if isinstance(node, (int, float)) else "null" if node is None else "text"
        yield f"{path}: {kind}"


def sheets(path):
    import openpyxl
    book = openpyxl.load_workbook(path, read_only=True)
    for sheet in book:
        best, head = [], ""
        for number, row in enumerate(sheet.iter_rows(max_row=12, max_col=40, values_only=True), 1):
            words = [v[:40] for v in row if isinstance(v, str) and re.search(r"[^\W\d]", v) and not v.startswith("=")]
            # The first of the fullest rows. The rows below it hold results.
            if len(words) > max(len(best), 1):
                best, head = words, f"row {number}: {', '.join(words)}"
        yield f"sheet {sheet.title}: {head or 'no header row found'}"


def layout(shown, path):
    kind = shown.lower().rsplit(".", 1)[-1]
    if kind in ("csv", "tsv"):
        with open(path, encoding="utf-8-sig", newline="", errors="replace") as f:
            return "columns: " + ", ".join(next(csv.reader(f, delimiter="\t" if kind == "tsv" else ","), []))
    if kind == "json":
        with open(path, encoding="utf-8-sig") as f:
            return "; ".join(dict.fromkeys(key_paths(json.load(f))))
    return "; ".join(sheets(path)) if kind == "xlsx" else ""


def main(args):
    out = []
    # Members of an archive are listed where the check finds them (see recheck.py).
    for shown, path in recheck.with_members([(versions.shown(p, args), p) for p in common.deliverable_files(args)]):
        try:
            text = layout(shown, path) if os.path.getsize(path) <= MAX_BYTES else ""
        except Exception:  # pylint: disable=broad-except  # any broken file: its name is enough
            text = ""
        out.append([shown, text[:MAX_EACH]])
    return out


if __name__ == "__main__":
    common.result(main(common.arguments()))

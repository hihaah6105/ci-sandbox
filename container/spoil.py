# SPDX-License-Identifier: Apache-2.0
"""Does the model's own check notice wrong files?

A check that says PASS proves nothing if it would also say PASS on wrong values, or
if it skips some items. So code puts wrong numbers into copies of the delivered CSV
and JSON files and runs CHECK (see recheck.py) on them:
  1. in a whole column at once: which columns, and which checks, ever react
  2. in one row at a time of the columns that react: which rows are skipped
The delivered files are never touched. No model is asked, so this costs time only.

It cannot show that a rule was read wrongly, and it does not spoil other file types.

Result: {runs, whole, uneven: [[column, [row]]], silent: [id], loose: [column]}
"""
import concurrent.futures
import csv
import io
import json
import os
import queue
import re
import shutil
import time

import common
import recheck

SECONDS = 100  # for all runs together
MAX_BYTES = 2_000_000
MAX_COLUMNS = 60
MAX_LISTED = 8
#: Columns that name or number an item instead of describing it.
NAMES = re.compile(r"(?:^|[_\W])(?:id|no|nr|num|number|index|idx|item|rev|revision|page|date|year|version|seq|sequence|row)$", re.I)


def number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str) and re.fullmatch(r"\s*-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?\s*", value):
        return float(value)
    return None


def is_table(node):
    """A dictionary that holds one like entry for each item."""
    if not isinstance(node, dict) or len(node) < 2:
        return False
    values = list(node.values())
    return all(isinstance(v, dict) and v.keys() == values[0].keys() for v in values)


def cells(node, column=(), row=()):
    """(column, row for the reader, holder, key) of every number."""
    if isinstance(node, list):
        table, pairs = True, enumerate(node)
    elif isinstance(node, dict):
        table, pairs = is_table(node), node.items()
    else:
        return
    for key, value in pairs:
        at, name = column + ("*" if table else str(key),), row
        if table:
            label = next((str(v) for v in value.values() if isinstance(v, str) and v.strip()), "") if isinstance(value, dict) else ""
            name = row + (label[:40] or str(key if isinstance(node, dict) else key + 1),)
        if number(value) is not None:
            if not NAMES.search(str(key)) or table:
                yield at, name, node, key
        else:
            yield from cells(value, at, name)


class File:
    """One delivered file whose numbers can be replaced in a copy."""

    def __init__(self, shown, path):
        self.shown, self.table = shown, shown.lower().endswith(".csv")
        with open(path, encoding="utf-8-sig", newline="") as f:
            self.text = f.read()
        if self.table:
            reader = csv.DictReader(io.StringIO(self.text))
            self.data, self.fields = list(reader), reader.fieldnames
            if any(None in row for row in self.data):
                raise ValueError("rows of different length")
        else:
            self.data, self.fields = json.loads(self.text), None
        self.columns = {}
        for i, (column, row, _, _) in enumerate(cells(self.data)):
            self.columns.setdefault(column, []).append((i, " / ".join(row)))

    def name(self, column):
        return f"{self.shown}: {'.'.join(c for c in column if c != '*') or 'values'}"

    def spoiled(self, wanted, large):
        """The text with these cells far too large or zero; None if nothing changes."""
        data, changed = json.loads(json.dumps(self.data)), False
        for i, (_, _, holder, key) in enumerate(list(cells(data))):
            if i in wanted:
                old = number(holder[key])
                new = abs(old) * 1000 + 1000 if large else 0
                changed |= new != old
                holder[key] = str(new) if isinstance(holder[key], str) else new
        if not changed:
            return None
        if not self.table:
            return json.dumps(data)
        out = io.StringIO()
        writer = csv.DictWriter(out, self.fields)
        writer.writeheader()
        writer.writerows(data)
        return out.getvalue()


def main(args):
    started = time.monotonic()
    late = lambda: time.monotonic() - started > SECONDS - recheck.SECONDS
    delivered = recheck.with_members([(recheck.versions.shown(p, args), p) for p in common.deliverable_files(args)])
    files = []
    for shown, path in delivered:
        if shown.lower().endswith((".csv", ".json")) and os.path.getsize(path) <= MAX_BYTES:
            try:
                files.append(File(shown, path))
            except (ValueError, OSError, csv.Error, RecursionError):
                continue
    folders = queue.Queue()
    tops = [recheck.lay_out(f"spoil_{i}", delivered) for i in range(2)]
    files = [f for f in files if os.path.isfile(os.path.join(tops[0], f.shown.lstrip("/")))]
    for top in tops:
        folders.put(top)
    passing = {k for k, (ok, _) in recheck.outcomes(recheck.CHECK, tops[0], args["workdir"])[0].items() if ok}
    runs = 0

    def noticed(file, wanted, large):
        """The checks that turn to FAIL; None if it was not tried or the script stopped."""
        nonlocal runs
        text = None if late() else file.spoiled(wanted, large)
        if text is None:
            return None
        top = folders.get()
        path = os.path.join(top, file.shown.lstrip("/"))
        try:
            with open(path, "w", encoding="utf8", newline="") as f:
                f.write(text)
            rows, _ = recheck.outcomes(recheck.CHECK, top, args["workdir"])
            runs += 1
            return {k for k in passing if k in rows and not rows[k][0]} if rows else None
        finally:
            with open(path, "w", encoding="utf8", newline="") as f:
                f.write(file.text)
            folders.put(top)

    reacted, loose, sensitive = set(), [], []
    # Two at a time: the task container has two processors.
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        columns = [(f, c, found) for f in files for c, found in f.columns.items()]
        whole = len(columns) <= MAX_COLUMNS
        jobs = [(f, c, found, [pool.submit(noticed, f, {i for i, _ in found}, large) for large in (True, False)])
                for f, c, found in columns[:MAX_COLUMNS]]
        for f, c, found, pair in jobs:
            large, zero = (job.result() for job in pair)
            whole = whole and not late()
            reacted |= (large or set()) | (zero or set())
            if large or zero:
                sensitive.append((f, c, found, bool(large)))
            elif large is not None and zero is not None:
                loose.append(f.name(c))
        # Every column gets its first rows before any column gets its last.
        turns = max([len(found) for _, _, found, _ in sensitive], default=0)
        single = [(f, c, found[n], pool.submit(noticed, f, {found[n][0]}, large))
                  for n in range(turns) for f, c, found, large in sensitive if 1 < len(found) and n < len(found)]
        skipped, seen = {}, set()
        for f, c, (_, row), job in single:
            got = job.result()
            if got:
                seen.add(f.name(c))
            elif got is not None:
                skipped.setdefault(f.name(c), []).append(row)
    for top in tops:
        shutil.rmtree(top, ignore_errors=True)
    # A column that no single row can upset is checked as a whole, such as by its sum.
    uneven = [[name, rows[:MAX_LISTED]] for name, rows in skipped.items() if name in seen]
    return {
        "runs": runs, "whole": whole, "uneven": uneven[:MAX_LISTED], "loose": loose[:MAX_LISTED],
        "silent": sorted(passing - reacted)[:MAX_LISTED] if whole and reacted else [],
    }


if __name__ == "__main__":
    common.result(main(common.arguments()))

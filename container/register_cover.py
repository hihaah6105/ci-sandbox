# SPDX-License-Identifier: Apache-2.0
"""Does a constraint register cover the project documents that set requirements?

Registers were the main loss on every early scored task: they cited a few
documents and left out the limits. So a finished register must name at least
half of the documents that state requirements, whether the model opened them or
not, and must hold at least one of the limits each cited document states.
"""
import os
import re

import common

STRONG = re.compile(
    r"\b(shall|must|not exceed|no more than|prohibited|is required|are required|not be less than|not to exceed)\b", re.I)
WEAK = re.compile(r"\b(required|requirement|minimum|maximum|limit|permit|at least)\b", re.I)
TABULAR = re.compile(r"\.(xlsx?|csv|tsv|dxf)(\.txt)?$", re.I)
OUTDATED = re.compile(
    r"(?<![a-z])(superseded|cancel+ed|obsolete|void|withdrawn|not[ _-]for[ _-]construction)(?![a-z])", re.I)
VALUE = re.compile(r"(?<![\w.])\d+(?:,\d{3})*(?:\.\d+)?(?![\w.]*\.\d)")
LONGEST = 400_000  # characters read of one document


def name_of(path):
    return os.path.basename(path).split("__")[-1]


def keys_of(path):
    """Short forms by which a register may cite the document: SI-07, 33 11 00."""
    base = name_of(path)
    for _ in range(2):
        base = re.sub(r"\.(txt|md|pdf|png|jpe?g|docx?|xlsx?|csv|json|dxf|dwg)$", "", base, flags=re.I)
    base = re.sub(r"_p(age)?\d+$", "", base)
    words = [w for w in re.split(r"[_\s]+", base) if w]

    def plain(word):
        return re.sub(r"[^a-z0-9]", "", word.lower())
    keys = set()
    if words and words[0].isdigit():
        keys.add(plain("".join(w for w in words[:3] if w.isdigit())))
    for w in words[:3]:
        if re.search(r"\d", w) and len(plain(w)) >= 3:
            keys.add(plain(w))
            break
    if len(words) >= 2:
        two = plain(words[0] + words[1])
        if re.search(r"\d", two) or len(two) >= 8:
            keys.add(two)
    return {k for k in keys if len(k) >= 3}


def is_source(path, flags):
    low = path.lower()
    if OUTDATED.search(os.path.basename(path)) or common.in_output_folder(os.path.dirname(path)):
        return False
    if low.endswith(("task.md", "notes.md", "skipped.md")) or "checklist" in low:
        return False
    if low.startswith("/tmp/") and "/ple_notes/text/" not in low and "/ple_notes/pages/" not in low:
        return False
    copy = path.split(common.TEXT + "/", 1)[1][:-4] if common.TEXT + "/" in path else None
    return not any(
        flag and not flag.startswith("several revisions")
        and (copy == p or copy is None and path.endswith("/" + p))
        for p, flag in flags.items())


def limits_in(text):
    out = set()
    for sentence in re.split(r"(?<=[.;\n])\s+", text):
        if STRONG.search(sentence):
            for m in VALUE.findall(sentence):
                v = float(m.replace(",", ""))
                if not (1900 <= v <= 2100 and "." not in m):  # a year
                    out.add(v)
    return out


def requirement_documents(reads):
    """{key: {name, keys, limits, opened}} for documents that state requirements."""
    flags = {r["path"]: r.get("flag") or "" for r in common.read_json(common.NOTES + "/inventory.json", [])}
    copies = [os.path.join(root, f) for root, _, files in os.walk(common.TEXT) for f in files]
    # A project file that was opened itself counts through its text copy.
    copy_of = {p: f"{common.TEXT}/{p}.txt" for p in flags}
    opened = [next((c for p, c in copy_of.items() if r.endswith("/" + p)), r) for r in reads]
    docs = {}
    for path, was_read in [(p, True) for p in dict.fromkeys(opened)] + [(p, False) for p in copies if p not in opened]:
        keys = keys_of(path)
        if not keys or not os.path.isfile(path) or not is_source(path, flags):
            continue
        limits = set()
        if not path.lower().endswith((".png", ".jpg", ".jpeg")):
            if path.startswith(common.TEXT + "/"):
                with open(path, errors="ignore") as f:
                    text = f.read(LONGEST)
            else:
                text = common.text_of(path)[:LONGEST]
            if not STRONG.search(text) and (TABULAR.search(name_of(path)) or not WEAK.search(text)):
                continue
            limits = limits_in(text)
        doc = docs.setdefault(min(keys), {"name": name_of(path), "keys": set(), "limits": set(), "opened": False})
        doc["keys"] |= keys
        doc["limits"] |= limits
        doc["opened"] |= was_read
    return list(docs.values())


def check(register, reads):
    """({counts for the log}, problem or None) for the text of a register."""
    docs = requirement_documents(reads)
    if len(docs) < 3:
        return None, None
    plain = re.sub(r"[^a-z0-9]", "", register.lower())
    # Not the 05 of "SI-05".
    have = common.present(register)
    cited = [d for d in docs if any(k in plain for k in d["keys"])]
    missing = sorted((d for d in docs if d not in cited), key=lambda d: (d["opened"], d["name"]))
    without = [d for d in cited if d["limits"]
               and not any(abs(h - v) <= max(1e-9, 1e-3 * abs(v)) for v in d["limits"] for h in have)]
    counts = {"sources": len(docs), "opened": sum(d["opened"] for d in docs), "cited": len(cited), "values_missing": len(without)}
    problems = []
    if len(cited) < 0.5 * len(docs):
        shown = ", ".join(d["name"] + ("" if d["opened"] else " (not opened yet)") for d in missing[:10])
        problems.append(
            "cites only %d of the %d project documents that state requirements. Not cited: %s. Open each, and add a "
            "row for every requirement, limit or instruction it sets, naming the document" % (len(cited), len(docs), shown))
    if len(without) >= 3:
        shown = ", ".join("%s (e.g. %g)" % (d["name"], min(d["limits"])) for d in without[:6])
        problems.append(
            "cites these documents but none of the limits they state appear in it: %s. "
            "Put each governing value in the register" % shown)
    return counts, "; and it ".join(problems) or None

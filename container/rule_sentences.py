# SPDX-License-Identifier: Apache-2.0
"""Collects every sentence of the project documents that uses binding words.

Writes one line per sentence to rule_lines.tsv: id, kind, document, text. A
`hard` sentence holds a number or a ban. This finds wording, not meaning: a rule
in a drawing or a table cell without such words is not found.
"""
import os
import re

import common

BINDING = re.compile(
    r"\b(shall|must|may not|not exceed|no (?:more|less|fewer|greater|later|earlier) than"
    r"|not (?:be )?(?:more|less|fewer|greater|later|earlier) than|at least|at most|minimum|maximum|prohibited"
    r"|not (?:be )?(?:permitted|allowed|used|acceptable)|(?:is|are) required|required to|only (?:if|when|where|with))\b", re.I)
HARD = re.compile(
    r"\d|\b(prohibited|not (?:be )?(?:permitted|allowed|used|acceptable)|shall not|must not|may not)\b", re.I)
OUTDATED = re.compile(r"(?<![a-z])(superseded|cancel+ed|obsolete|void|withdrawn)(?![a-z])", re.I)
LONGEST = 3_000_000  # characters read of one document


def joined(text):
    """Puts sentences back together that the page layout has broken."""
    # over a page break
    text = re.sub(r"(?<=[^.:;!?\s])[ \t]*\n+\[page \d+\]\n(?:\[[^\n]*\]\n)*\n*(?=[a-z(])", " ", text)
    text = re.sub(r"-\n(?=[a-z])", "", text)
    text = re.sub(r"\n(?=[a-z(])", " ", text)
    # before a number or a name: "shall not exceed / 15 ft"
    return re.sub(
        r"\b(exceed|than|least|most|of|the|an?|and|or|to|by|be|in|is|are|with|for|from|at|shall|must|not|per)[ \t]*\n"
        r"(?=[ \t]*\S)", r"\1 ", text)


def main():
    flags = {r["path"]: r.get("flag") or "" for r in common.read_json(common.NOTES + "/inventory.json", [])}
    rows, seen = [], set()
    for root, _, files in sorted(os.walk(common.TEXT)):
        for f in sorted(files):
            path = os.path.join(root, f)
            name = re.sub(r"\.txt$", "", os.path.relpath(path, common.TEXT))
            if OUTDATED.search(re.sub(r"[_\W]+", " ", name)) or OUTDATED.search(flags.get(name, "")):
                continue
            with open(path, errors="ignore") as copy:
                text = joined(copy.read(LONGEST))
            for part in re.split(r"\n+|(?<=[.;:!?])\s+(?=[A-Z(\d])", text):
                sentence = re.sub(r"\s+", " ", part).strip(" |-*")
                key = re.sub(r"\W+", " ", sentence.lower()).strip()
                if len(sentence) >= 20 and BINDING.search(sentence) and key not in seen:
                    seen.add(key)
                    rows.append((re.sub(r"\s", " ", name), "hard" if HARD.search(sentence) else "other", sentence[:600]))
    with open(common.NOTES + "/rule_lines.tsv", "w", errors="replace") as out:
        for i, (name, kind, sentence) in enumerate(rows, 1):
            out.write(f"L{i}\t{kind}\t{name}\t{sentence}\n")
    common.result({"lines": len(rows), "hard": sum(kind == "hard" for _, kind, _ in rows)})


if __name__ == "__main__":
    main()

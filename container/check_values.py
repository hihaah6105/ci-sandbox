# SPDX-License-Identifier: Apache-2.0
"""Where does each value in the deliverables come from?

Prints {"drafts": [...], "loose": [...], "docs": count}.
  drafts: a sentence names a project document, but its value is not in that
         document, only in draft or replaced files.
  loose: a value that is in no project file at all.
These are places to look at, not proven errors.
"""
import os
import re

import common

NUMBER = re.compile(
    r"(?<![\w.,/-])[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\w/]|\.\d|,\d)"
    r"|(?<![\w.,/-])\d+(?:\.\d+)?(?![\w/]|\.\d|,\d{3}|-\d)")
ANY_NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")
# What stands before a number that is no value: "Section 412", "ASCE 7".
LABEL = re.compile(
    r"(section|clause|figure|table|page|sheet|item|no\.?|rev\.?|chapter|appendix|part|astm|asce|aci|nfpa|iec|ieee|iso"
    r"|#|§)\s*[a-z]?-?$")
DRAFT = re.compile(r"(?<![a-z])(draft|prelim\w*|superseded|old|void|obsolete)(?![a-z])")
# Words of a file name that do not tell one document from another.
COMMON_WORDS = {
    "final", "draft", "report", "file", "document", "sheet", "page", "copy", "issued", "revised", "signed", "memo",
    "letter", "study", "data", "project", "drawing", "table", "email", "from", "with", "the", "and"}
LONGEST = 3_000_000  # characters read of one document


def value(number):
    return float(number.replace(",", ""))


def values_to_trace(text):
    """Numbers of three or more digits that are no year, clause or page."""
    out = []
    for m in NUMBER.finditer(text):
        s = m.group(0).lstrip("+-")
        if len(re.sub(r"[,.]", "", s).lstrip("0")) < 3 or LABEL.search(text[max(0, m.start() - 14):m.start()].lower()):
            continue
        if s.isdigit() and 1800 <= int(s) <= 2100:
            continue
        out.append(s)
    return out


class Document:
    """The numbers of one project document, and the ways a sentence names it."""

    def __init__(self, name, text):
        self.name = name
        self.values = {value(m) for m in ANY_NUMBER.findall(text)}
        self.base = os.path.basename(name).lower()
        stem = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", os.path.basename(name))
        self.stem = stem.lower()
        spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", stem)
        self.words = [w.lower() for w in re.findall(r"[A-Za-z]{3,}|\d+", spaced)]
        self.own_words = [w for w in self.words if w not in COMMON_WORDS and not (w.isdigit() and len(w) < 2)]
        letters = [w for w in self.words if not w.isdigit()]
        self.initials = {
            "".join(w[0] for w in letters[i:i + n]).upper() for n in range(2, 7) for i in range(len(letters) - n + 1)}

    def holds(self, number):
        """The number itself, or one that rounds to it as written."""
        v, decimals = value(number), len(number.partition(".")[2])
        if v in self.values:
            return True
        near = 0.5 * 10 ** -decimals + 1e-9
        return any(abs(x - v) <= near for x in self.values if decimals or x != int(x))


def project_documents(flags):
    docs = []
    for root, _, files in os.walk(common.TEXT):
        for f in files:
            path = os.path.join(root, f)
            name = os.path.relpath(path, common.TEXT)[:-4]
            if flags and name not in flags and name.startswith("single" + os.sep):
                continue  # a file that the model made and opened with see.py
            with open(path, errors="ignore") as text:
                docs.append(Document(name, text.read(LONGEST)))
    return docs


def named_in(sentence, docs):
    """Documents a sentence names: by file name, by its words, or by initials."""
    low = sentence.lower()
    words = set(re.findall(r"[a-z]{3,}|\d+", low))
    by_name = [d for d in docs if len(d.stem) >= 5
               and (d.base in low or re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(d.stem), low))]
    if by_name:
        return by_name
    by_words = [d for d in docs if d.own_words and len(d.words) >= 2
                and all(w in words for w in d.own_words) and sum(w in words for w in d.words) >= 2]
    if by_words:
        return by_words
    for initials in re.findall(r"(?<![\w-])[A-Z]{2,6}(?![\w-])", sentence):
        hit = [d for d in docs if initials in d.initials
               and (len(initials) > 2 or any(w in words for w in d.words if len(w) > 3))]
        if 0 < len(hit) <= 2:
            return hit
    return []


def sentences(text):
    for line in text.splitlines():
        for s in re.split(r"(?<=[.;!?])\s+(?=[A-Z(\[])", line):
            if s.strip():
                yield re.sub(r"\s+", " ", s).strip()


def main():
    flags = {r["path"]: r.get("flag") or "" for r in common.read_json(common.NOTES + "/inventory.json", [])}
    docs = project_documents(flags)
    drafts, loose, seen, held = [], [], set(), {}
    for name, path in common.deliverables(common.arguments()):
        if not re.search(r"\.(docx|pdf|md|txt|html|xlsx|csv|pptx)$", name, re.I):
            continue
        for sentence in sentences(common.text_of(path)):
            traced = dict.fromkeys(values_to_trace(sentence))
            credited = named_in(sentence, docs) if traced else []
            for n in traced:
                key = (n, tuple(d.name for d in credited))
                if key in seen:
                    continue
                seen.add(key)
                if n not in held:
                    held[n] = [d for d in docs if d.holds(n)]
                where = held[n]
                if credited and where and not any(d in where for d in credited):
                    if all(flags.get(d.name) or DRAFT.search(d.name.lower()) for d in where):
                        drafts.append({
                            "n": n, "s": sentence[:220], "says": [d.name for d in credited[:2]],
                            "in": [d.name for d in where[:3]], "places": len(where)})
                elif not where:
                    loose.append({"n": n, "s": sentence[:220]})
            if common.out_of_time():
                break
    drafts.sort(key=lambda d: d["places"])
    common.result({"drafts": drafts[:40], "loose": loose[:300], "docs": len(docs)})


if __name__ == "__main__":
    main()

# SPDX-License-Identifier: Apache-2.0
"""Is every rule in the register, and does each citation exist in its document?

A design can follow a rule and still get no credit for it, because a requirement
counts only if the register names its document, clause and value. For a register,
that is a delivered table with a document and a clause column, this finds:
  uncited  binding sentences of the project's own documents that no row covers
  wrong    rows whose clause number is nowhere in the project document they name

It compares wording and numbers, not meaning, so both are hints. On two saved
designs with full registers none of 24 uncited sentences was a real gap, most of them
from long national codes, and 4 clauses called wrong stood in headings that the text
layer of the PDF lacks. Long documents are left out since, and nothing here is worth
a round of its own.
"""
import os
import re

import check_consistency
import common
import register_cover
import rule_sentences

DOCUMENT = re.compile(r"(^|_)(document|doc|source|reference|standard|specification)(_|$)")
CLAUSE = re.compile(r"(^|_)(clause|section|paragraph|para|article|table_or_sheet)(_|$)")
REGISTER = re.compile(r"regist|requirement|constraint|compliance", re.I)
# 4.2, 3.7.9, UG-27, C4, 5(b); at the start of a line it names the clause that follows.
LABEL = r"(?:[A-Z]{1,4}[-.]?)?\d+(?:[.-]\d+)*[A-Za-z]?"
OPENING = re.compile(r"^[\s#*|>-]*(?:(?:section|clause|article|paragraph|part|note|rule|cl\.?|§)\s*)?(%s)(?:[.):]|\s|\|)" % LABEL, re.I)
DOTTED = re.compile(r"(?<!\w)(?<!\d\.)\d+(?:\.\d+)+(?!(?:\w|\.)*\d)")
CONTENTS = re.compile(r"\.{4}|(?:\. ){4}")  # the leaders of a table of contents
HEADING_UNIT = re.compile(r"^\s*(?:mm|cm|m|km|in|ft|kg|lb|kn|kpa|mpa|psi|kw|kv|v|a|hp|hz|days?|hours?|h|min|s|%)\b", re.I)
MOST = 15  # uncited rules shown
MOST_OF_ONE = 5  # from one document, while others wait
LONGEST_OWN = 80_000  # characters; what is longer is a national code or a handbook
SAME_WORDS = 0.6  # of the longer words of a rule, in one row
SHOW = 260  # characters of one rule
ENOUGH_TEXT = 1500  # characters; a scan with a few words cannot show that a clause is missing


def plain(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def numbers(text):
    """The numbers of a text without its clause numbers, years and the like."""
    return {v for v in common.stated(DOTTED.sub(lambda m: m.group(0) if m.group(0).count(".") == 1 else " ", text))
            if not (1900 <= v <= 2100 and v == int(v))}


def registers(args):
    """[(name, document column, clause column, rows)] of the delivered registers."""
    tables, _ = check_consistency.gather(common.deliverables(args))
    out = []
    for name, columns, rows in tables:
        document = next((i for i, c in enumerate(columns) if DOCUMENT.search(c)), None)
        clause = next((i for i, c in enumerate(columns) if CLAUSE.search(c) and i != document), None)
        if document is not None and clause is not None and REGISTER.search(name):
            width = max(document, clause)
            out.append((name, document, clause, [r for r in rows if len(r) > width]))
    return out


def rules_of(text):
    """[(clause or "", sentence)] of the binding sentences with a number or a ban."""
    out, clause = [], ""
    for line in rule_sentences.joined(text).split("\n"):
        for part in re.split(r"(?<=[.;:!?])\s+(?=[A-Z(\d])", line):
            opening = OPENING.match(part)
            if opening and not HEADING_UNIT.match(part[opening.end(1):]):
                clause = opening.group(1).rstrip(".")
            sentence = re.sub(r"\s+", " ", part).strip(" |-*#")
            body = sentence[len(clause):] if clause and sentence.startswith(clause) else sentence
            if len(body) >= 20 and not CONTENTS.search(body) and rule_sentences.BINDING.search(body) and rule_sentences.HARD.search(body):
                out.append((clause, sentence))
    return out


def project_documents():
    """[{name, keys, text}] of the documents in force that hold text."""
    inventory = common.read_json(common.NOTES + "/inventory.json", [])
    flags = dict((r["path"], r.get("flag") or "") for r in inventory)
    out = []
    for root, _, files in sorted(os.walk(common.TEXT)):
        for f in sorted(files):
            path = os.path.join(root, f)
            keys = register_cover.keys_of(path)
            if keys and register_cover.is_source(path, flags):
                with open(path, errors="ignore") as copy:
                    text = copy.read(rule_sentences.LONGEST)
                name = os.path.relpath(path, common.TEXT)[:-4]
                stem = plain(os.path.splitext(register_cover.name_of(name))[0])
                out.append({"name": name, "keys": keys | ({stem} if len(stem) >= 3 else set()), "text": text})
    return out


def rows_by_document(documents, found):
    """For each document the rows that name it, and for each row how many documents it fits."""
    rows = [(name, r[c].strip(), plain(r[d]), " ".join(r)) for name, d, c, table in found for r in table]
    fits = [[i for i, doc in enumerate(documents) if any(k in cited for k in doc["keys"])] for _, _, cited, _ in rows]
    return rows, fits


def words(text):
    return {w for w in re.findall(r"[a-z]{4,}", text.lower())}


def covered(clause, sentence, rows):
    """Does one of the document's rows hold the rule's number, its clause or most of its words?"""
    said = words(sentence)
    want = numbers(sentence[len(clause):] if sentence.startswith(clause) else sentence)
    token = re.compile(r"(?<!\w)(?<!\d\.)%s(?!\w|\.\d)" % re.escape(clause), re.I) if clause else None
    for _, cited, _, text in rows:
        has = numbers(text)
        same = any(abs(h - w) <= 1e-3 * abs(w) for w in want for h in has)
        if same or token and token.search(cited) and not want or said and len(said & words(text)) >= SAME_WORDS * len(said):
            return True
    return False


def uncited(documents, rows, fits):
    waiting = []
    for i, doc in enumerate(documents):
        if register_cover.TABULAR.search(doc["name"]) or len(doc["text"]) > LONGEST_OWN:
            continue
        mine = [row for row, places in zip(rows, fits) if i in places]
        found = [(c, s) for c, s in rules_of(doc["text"]) if not covered(c, s, mine)]
        # The solver has shown which documents matter by citing them.
        if found:
            waiting.append((not mine, len(doc["text"]), doc["name"], found))
    waiting.sort(key=lambda w: w[:3])
    out, seen = [], set()
    for turn in range(0, MOST, MOST_OF_ONE):
        for _, _, name, found in waiting:
            batch = found[turn:turn + MOST_OF_ONE]
            for clause, sentence in batch:
                if plain(sentence) not in seen and len(out) < MOST:
                    seen.add(plain(sentence))
                    out.append([name, clause, sentence[:SHOW]])
    total = sum(len(found) for *_, found in waiting)
    return out, total


def wrong(documents, rows, fits):
    out = []
    for (name, clause, _, _), places in zip(rows, fits):
        labels = DOTTED.findall(clause)
        # A row that fits several documents may mean any of them.
        texts = [documents[i]["text"] for i in places]
        if not labels or not texts or min(map(len, texts)) < ENOUGH_TEXT:
            continue
        if not any(label in text for label in labels for text in texts):
            out.append([os.path.basename(name), documents[places[0]]["name"], clause[:80]])
    return out


def main():
    found = registers(common.arguments())
    if not found:
        common.result({"rows": 0, "uncited": [], "total": 0, "wrong": []})
        return
    documents = project_documents()
    rows, fits = rows_by_document(documents, found)
    missing, total = uncited(documents, rows, fits)
    common.result({"rows": len(rows), "uncited": missing, "total": total, "wrong": wrong(documents, rows, fits)})


if __name__ == "__main__":
    main()

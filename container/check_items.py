# SPDX-License-Identifier: Apache-2.0
"""Checks the items that the model marked done against the files themselves.

Prints {"problems": [[item id, kind, problem], ...], "sizes": {target: bytes},
"cover": counts}. The kinds are those of stop_check.ts, which sorts by them.
A `write` item needs a finished file, an item to compute or answer needs the
numbers of its evidence in the file, and an answer in a document its sentence. A constraint register is also compared with
the project documents (register_cover.py).
"""
import os
import re

import common
import file_faults
import register_cover

PLACEHOLDER = re.compile(
    r"\b(TBD|TODO|lorem ipsum|FIXME|to be determined|INSERT .{0,20} HERE)\b|(?-i:\bPLACEHOLDER\b)"
    r"|[\[<{(]\s*placeholder|\bplaceholder (?:text|value|here)\b", re.I)
DOCUMENT = re.compile(r"\.(docx|pdf|md|txt|html?)$", re.I)
SENTENCE = 8  # words; evidence is cut at 200 characters, which the check allows for
COUNT = re.compile(
    r"(?<![\w.])\d[\d,]*\s+(?:\w+\s+){0,2}?(?:rows?|lines?|entries|records?|items?|sheets?|tabs?|pages?|files?|columns?|tables?"
    r"|figures?|sections?|drawings?|entities|elements?)\b", re.I)


def find(target, workdir):
    """The file a target names. The task folder is often one level down."""
    direct = os.path.normpath(os.path.join(workdir, target))
    if os.path.isfile(direct):
        return direct
    if not target.startswith("/"):
        tail = "/" + re.sub(r"^(\.?/)+", "", target)
        for root, files in common.walk(workdir, 6):
            for f in files:
                if os.path.join(root, f).endswith(tail):
                    return os.path.join(root, f)
    return None


def locate(target, workdir):
    """(path, name, problem) for "file" or "archive.zip::member"."""
    archive, _, member = (part.strip() for part in target.partition("::"))
    path = find(archive, workdir)
    if not path:
        return None, "", ("exists", "target file %s does not exist" % target)
    if not os.path.getsize(path):
        return None, "", ("exists", "target file %s is empty" % target)
    if not member or not path.lower().endswith(".zip"):
        return path, path, None  # "book.xlsx::Sheet 1" names a sheet
    members = common.unpack(path)
    if not members:
        return None, "", ("complete", "target file %s is not a readable zip" % archive)
    tail = re.sub(r"^(\.?/)+", "", member)
    for name, copy in members:
        if name == tail or name.endswith("/" + tail):
            return (copy, name, None) if os.path.getsize(copy) else (None, "", ("exists", "target file %s is empty" % target))
    return None, "", ("exists", "%s is not inside %s" % (member, archive))


def label_to_find(where):
    """A short sheet, section or column label; "" for a file name or a phrase."""
    where = where.strip().lower()
    vague = (re.search(r"\.[a-z0-9]{2,4}\b|/", where) or len(where.split()) > 5
             or re.search(r"\b(full|whole|entire|all|document|file|throughout|various|multiple|root|archive|zip|package|folder)\b", where))
    return "" if vague else where


def squash(text):
    return re.sub(r"[\W_]+", " ", text.lower())


def is_project_file(path, workdir):
    """True for files that were there before the run."""
    rows = common.read_json(common.NOTES + "/inventory.json", [])
    return any(os.path.join(workdir, r["path"]) == path for r in rows)


def check_write(item, target, path, name, workdir, since):
    if os.path.getmtime(path) < since and is_project_file(path, workdir):
        return "exists", "target file %s was there before the run and has not been changed" % target
    text = "" if name.lower().endswith((".pdf", ".py", ".ifc", ".dxf")) else common.text_of(path)
    m = PLACEHOLDER.search(text)
    if m:
        return "complete", "target file %s still contains placeholder text '%s'" % (target, m.group(0))
    with open(path, "rb") as f:
        thin = file_faults.fault(name, f.read()) or (text and file_faults.too_short(name, text))
    if thin:
        return "complete", "target file %s %s" % (target, thin)
    label = label_to_find(str(item.get("where") or ""))
    if label and text and squash(label) not in squash(common.content_of(path)):
        # A page or a description of a place is no heading: wrong in two of two send-backs.
        heading = re.match(r"(section|sheet|tab|table|column|appendix)\b", label) and "page" not in label
        return "values" if heading else "wording", "'%s' was not found in %s" % (item.get("where"), target)
    return None


def is_stated(sentence, text):
    """Does the text hold the sentence? Most 4-word runs are enough: a dropped word is no fault."""
    words, text = squash(sentence).split(), " %s " % squash(text)
    runs = [" %s " % " ".join(words[i:i + 4]) for i in range(len(words) - 3)]
    return sum(run in text for run in runs) >= 0.6 * len(runs)


def check_value(item, target, path):
    evidence = str(item.get("evidence") or "").strip()
    if not evidence:
        return "values", "no evidence value given"
    # An answer is a sentence of the document. Shorter evidence is a value or a place.
    if item.get("kind") == "answer" and DOCUMENT.search(path) and len(squash(evidence).split()) >= SENTENCE:
        text = common.text_of(path)
        if text and not is_stated(evidence, text):
            return "wording", ("the sentence in its evidence is not in %s. State the decision there in one plain sentence, "
                              "or copy the sentence that already decides it" % target)
    # "32 rows" counts something: the file need not say so.
    want = common.stated(COUNT.sub(" ", evidence))
    text = common.content_of(path) if want else ""
    if not text:
        return None  # words are a description, not a quote, so they are not looked for
    # The digits of "DN150" count too: here a match only means that nothing is wrong.
    have = common.present(text) + [float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)]
    # "3%" in the evidence and 0.03 in a sheet are the same value.
    want += [w / 100 for w in want] + [w * 100 for w in want]
    if any(abs(h - w) <= max(1e-9, 1e-3 * abs(w)) for h in have for w in want):
        return None
    return "values", "none of the numbers in its evidence (%s) appear in %s" % (evidence[:80], target)


def registers_in(target, path):
    """The register a target is, or the registers in the archive that it is."""
    if "register" in target.lower():
        return [path]
    members = common.unpack(path) if path.lower().endswith(".zip") else []
    return [copy for name, copy in members or [] if "register" in os.path.basename(name).lower()]


def renamed(target, workdir, since):
    """A new file of the same type that the run made under another name, for a target that does not exist."""
    ext = os.path.splitext(target.partition("::")[0])[1].lower()
    if find(target.partition("::")[0].strip(), workdir):
        return ""  # it exists and is empty
    for root, files in common.walk(workdir, 6):
        for f in files:
            path = os.path.join(root, f)
            if f.lower().endswith(ext) and os.path.getmtime(path) >= since and os.path.getsize(path) and not is_project_file(path, workdir):
                return os.path.relpath(path, workdir)
    return ""


def check(item, target, workdir, since, reads):
    """(bytes of the file, counts of the register, (kind, problem) or None)."""
    path, name, problem = locate(target, workdir)
    if problem:
        # "the memo" or "Section 3" describes a place and names no file.
        vague = problem[0] == "exists" and not re.search(r"\.\w{2,5}(::|$)", target)
        other = "" if vague or problem[0] != "exists" else renamed(target, workdir, since)
        if other:
            return None, None, ("wording", "%s. Is it %s now? Then correct the target" % (problem[1], other))
        return None, None, ("wording", problem[1]) if vague else problem
    size, cover = os.path.getsize(path), None
    if item.get("kind") != "write":
        return size, None, check_value(item, target, path)
    problem = check_write(item, target, path, name, workdir, since)
    registers = [] if problem else registers_in(target, path)
    if registers:
        cover, gap = register_cover.check("\n".join(map(common.text_of, registers)), reads)
        problem = ("sources", gap) if gap else None
    return size, cover, problem


def main():
    args = common.arguments()
    problems, sizes, cover = [], {}, None
    for item in args["items"]:
        target = (item.get("target") or "").strip()
        # An answer given in the final message has no file to check.
        if item.get("kind") == "answer" and not re.search(r"[/\\]|\.[A-Za-z0-9]{2,5}($|::)", target):
            continue
        if not target:
            problems.append([item.get("id"), "wording", "no target path given"])
            continue
        size, counts, problem = check(item, target, args["workdir"], float(args.get("since") or 0), args.get("reads") or [])
        cover = counts or cover
        if size is not None:
            sizes[target] = size
        if problem:
            problems.append([item.get("id"), *problem])
        if common.out_of_time():
            break
    common.result({"problems": problems, "sizes": sizes, "cover": cover})


if __name__ == "__main__":
    main()

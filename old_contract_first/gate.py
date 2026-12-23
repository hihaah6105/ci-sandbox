"""
gate.py - Deterministic conformance checks on the deliverables.

Runs before any model-based review, so mechanical failures never consume
reviewer tokens, and runs again at the end so the harness cannot report success
on a file it never actually produced.

Measured motivation: both data-hall MEP tasks scored 0.0 while their final
messages claimed "express-rules validation reports 0 issues and there are 0
clashes" - the agent wrote its own checks and believed them. Verification was
3.1% of all tool calls across the baseline. These checks are not negotiable by
the model: they read the bytes on disk and compare them to the contract.

Standard library only, except that openpyxl is used for column headers when it
happens to be installed. Everything degrades to a warning rather than a crash.
"""
import io, json, re, zipfile

try:
    from skeleton import PLACEHOLDER_MARK
except ImportError:                                    # pragma: no cover
    PLACEHOLDER_MARK = "PLE-HARNESS-PLACEHOLDER-NOT-YET-COMPLETED"

FAIL, WARN, OK = "FAIL", "WARN", "OK"
_MIN_REAL_BYTES = 256          # below this, a "finished" deliverable is suspect
_MIN_REAL_CHARS = 400          # readable text a finished document must contain

_TAG = re.compile(rb"<[^>]+>")


def readable_text(blob, name):
    """Characters a reader would actually see, or None if we cannot tell.

    Run 9: the model replaced the placeholder with `docx.Document()` plus one
    heading and saved it. That file is 36,612 bytes - python-docx's empty
    template is large - so a byte-size check called it a real deliverable and
    the gate passed a document containing the single word MEMORANDUM. File size
    is not a proxy for content; the text has to be looked at.
    """
    low = name.lower()
    try:
        if low.endswith((".txt", ".md", ".csv", ".json", ".py")):
            return len(blob.decode("utf8", "replace").strip())
        if low.endswith((".docx", ".xlsx", ".pptx")):
            total = 0
            with zipfile.ZipFile(io.BytesIO(blob)) as z:
                for item in z.namelist():
                    if not (item.endswith(".xml") and
                            ("document" in item or "sheet" in item or "slide" in item
                             or "sharedStrings" in item)):
                        continue
                    text = _TAG.sub(b" ", z.read(item))
                    total += len(b" ".join(text.split()))
            return total
    except Exception:
        return None
    return None


# Words that are an admission rather than an answer. A data file carrying one
# of these has not been filled in, whatever its row count. Several PLE graders
# say so explicitly - cooling-water-flush-plan: "a cell reading TBD, TBA, to be
# determined, to be advised, NaN, Inf, XXX or <fill in> scores the whole
# package zero" - but the rule needs no grader to justify it: no engineering
# schedule is delivered with TBD in it.
#
# Deliberately NOT flagged: "n/a", "none", "--" and an empty cell. Those are
# ordinary ways of saying a column does not apply to a row, and that same brief
# confirms they "are never penalised". Flagging them would push the agent to
# invent numbers for columns that should be blank.
FATAL_CELL = ("tbd", "tba", "to be determined", "to be advised", "nan", "inf",
              "xxx", "<fill in>", "fill in", "placeholder", "???", "todo")
_TABULAR = (".csv", ".tsv", ".json")


def _cells(text):
    for lineno, line in enumerate(text.splitlines(), 1):
        for cell in re.split(r"[,;\t]", line):
            yield lineno, cell.strip().strip('"').strip()


def placeholder_cells(blob, name, limit=12):
    """(member, line, value) for data cells that are placeholders, not answers.

    Only tabular members are checked. Prose is exempt on purpose: a memo may
    legitimately contain the sentence "the date is to be determined", and that
    is a finding, not an unfilled cell.
    """
    low = (name or "").lower()
    found = []

    def scan(member, text):
        for lineno, cell in _cells(text):
            c = cell.lower()
            if c and any(c == f or c.startswith(f) for f in FATAL_CELL):
                found.append((member, lineno, cell[:40]))
                if len(found) >= limit:
                    return True
        return False

    try:
        if low.endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(blob)) as z:
                for item in z.namelist():
                    if item.lower().endswith(_TABULAR):
                        if scan(item, z.read(item).decode("utf8", "replace")):
                            break
        elif low.endswith(_TABULAR):
            scan(name, blob.decode("utf8", "replace"))
    except Exception:
        return []
    return found


def readable_blob(blob, name):
    """The text itself, for matching against the brief's requirements.

    readable_text answers "how much"; this answers "what". Same extraction, so
    the two can never disagree about whether a document says something.
    """
    low = (name or "").lower()
    try:
        # A zip read as text is mojibake. 13 of the 29 dev tasks deliver a
        # submission.zip, so without this the completeness check was comparing
        # the brief's requirements against binary noise and calling every one
        # of them untouched.
        if low.endswith(".zip"):
            out = []
            with zipfile.ZipFile(io.BytesIO(blob)) as z:
                for item in z.namelist():
                    if item.lower().endswith((".csv", ".tsv", ".json", ".md",
                                              ".txt", ".yaml", ".yml")):
                        out.append(z.read(item).decode("utf8", "replace"))
                    elif item.lower().endswith((".docx", ".xlsx")):
                        out.append(readable_blob(z.read(item), item) or "")
            return "\n".join(out)
        if low.endswith((".txt", ".md", ".csv", ".json", ".py", ".html", ".xml")):
            return blob.decode("utf8", "replace")
        if low.endswith((".docx", ".xlsx", ".pptx")):
            out = []
            with zipfile.ZipFile(io.BytesIO(blob)) as z:
                for item in z.namelist():
                    if not (item.endswith(".xml") and
                            ("document" in item or "sheet" in item or "slide" in item
                             or "sharedStrings" in item)):
                        continue
                    out.append(b" ".join(_TAG.sub(b" ", z.read(item)).split())
                               .decode("utf8", "replace"))
            return "\n".join(out)
    except Exception:
        return ""
    return blob.decode("utf8", "replace")


def _has_marker(blob, depth=0):
    if PLACEHOLDER_MARK.encode() in blob:
        return True
    if depth > 3:
        return False
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
        return any(_has_marker(z.read(n), depth + 1) for n in z.namelist())
    except Exception:
        return False


def _sheet_names(xlsx_bytes):
    """Sheet names straight out of xl/workbook.xml, no openpyxl needed."""
    try:
        z = zipfile.ZipFile(io.BytesIO(xlsx_bytes))
        wb = z.read("xl/workbook.xml").decode("utf8", "replace")
        return re.findall(r'<sheet[^>]*\bname="([^"]+)"', wb)
    except Exception:
        return []


def _headers(xlsx_bytes, sheet):
    """First-row values for one sheet. Needs openpyxl; returns None without it."""
    try:
        import openpyxl
    except ImportError:
        return None
    try:
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), read_only=True, data_only=True)
        if sheet not in wb.sheetnames:
            return None
        ws = wb[sheet]
        for row in ws.iter_rows(min_row=1, max_row=1, values_only=True):
            return [str(c).strip() for c in row if c is not None]
        return []
    except Exception:
        return None


def _parses(name, blob):
    """(ok, detail) for one file, judged by its extension."""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    try:
        if ext == "zip":
            z = zipfile.ZipFile(io.BytesIO(blob))
            if z.testzip() is not None:
                return False, "corrupt archive"
            if not z.namelist():
                return False, "archive is empty"
            return True, f"{len(z.namelist())} members"
        if ext in ("xlsx", "xls", "docx", "doc", "pptx"):
            z = zipfile.ZipFile(io.BytesIO(blob))
            if "[Content_Types].xml" not in z.namelist():
                return False, "not a valid Office package"
            return True, "office package opens"
        if ext == "json":
            json.loads(blob.decode("utf8", "replace"))
            return True, "valid json"
        if ext == "py":
            compile(blob.decode("utf8", "replace"), name, "exec")
            return True, "compiles"
        if ext == "ifc":
            head = blob[:64].lstrip()
            if not head.startswith(b"ISO-10303-21;"):
                return False, "missing ISO-10303-21 header"
            if b"END-ISO-10303-21;" not in blob[-256:]:
                return False, "missing END-ISO-10303-21 footer"
            return True, "ifc header and footer present"
        if ext in ("dxf",):
            if b"EOF" not in blob[-64:]:
                return False, "missing DXF EOF"
            return True, "dxf terminated"
        if ext == "pdf":
            if not blob.startswith(b"%PDF-"):
                return False, "missing %PDF header"
            if b"%%EOF" not in blob[-2048:]:
                return False, "missing %%EOF"
            return True, "pdf header and trailer present"
        return True, f"{len(blob)} bytes"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def _same_tail(a, b):
    x, y = a.lstrip("./").lstrip("/"), b.lstrip("./").lstrip("/")
    return x == y or x.endswith("/" + y) or y.endswith("/" + x)


# Phrases an agent uses when it is telling you, in its own words, that it did
# not finish. Measured against the baseline archive: 27 of its 29 final
# messages contain none of these, and the 2 that do contain exactly one
# ("not verified", which both briefs explicitly ask the engineer to state).
# Run 11's final message contained five while 39 of 80 steps and roughly 50
# minutes of budget were still unspent.
#
# The honest risk: this rule can be satisfied by staying quiet about
# limitations, and a real engineering memo needs its limitations section. That
# is why it is wired as a push to keep working while budget remains, never as
# a penalty on the document and never as a permanent block.
_UNFINISHED = (
    "not done", "is not complete", "not completed", "was not done",
    "did not complete", "could not complete", "not performed", "were not done",
    "not independently", "not re-derived", "did not re-", "further work",
    "remains to be", "still to be", "has yet to", "have yet to",
    "to be determined", "not yet",
)


def unfinished_language(text):
    """Distinct phrases in `text` that say the work is not finished."""
    low = (text or "").lower()
    return sorted({p for p in _UNFINISHED if p in low})


def check(contract, reader, final=True, extra_paths=None, output_files=None):
    """Check the contract against what is actually on disk.

    Args:
      contract: dict from contract.build()
      reader:   callable(path) -> bytes, or None if the file is absent
      final:    True for the end-of-run gate (a placeholder is then a FAIL);
                False mid-run (a placeholder is expected and only noted)

    Returns:
      (verdict, findings) where verdict is FAIL/WARN/OK and findings is a list
      of (severity, path, message).
    """
    findings = []
    targets = list(contract.get("deliverables") or [])
    for p in (extra_paths or []):
        if not any(_same_tail(p, t) for t in targets):
            targets.append(p)

    if not targets:
        # Briefs that name no file say "save your answer under output/", and
        # output/ is what the judge reads. There is no schema to check, but
        # there is still one thing that must be true: the directory cannot be
        # empty. Without this the gate reports "nothing to verify" and the
        # agent treats that as permission to call done having written nothing.
        d = contract.get("output_dir") or "output/"
        listed = sorted(output_files) if output_files else []
        if output_files is None:
            findings.append((WARN, d,
                             "the brief names no file, so any file under this directory is the answer"))
        elif not listed:
            findings.append((FAIL, d,
                             "the brief names no file, so this directory is the answer - and it is "
                             "empty. Write the deliverable the brief asks for into it before finishing."))
        else:
            findings.append((OK, d, "answer files present: " + ", ".join(listed[:12])))

    for path in targets:
        blob = reader(path)
        if blob is None:
            findings.append((FAIL, path, "required deliverable does not exist"))
            continue
        if not blob:
            findings.append((FAIL, path, "file exists but is empty"))
            continue

        name = path.rsplit("/", 1)[-1]
        ok, detail = _parses(name, blob)
        findings.append((OK if ok else FAIL, path,
                         f"{'parses' if ok else 'does not parse'}: {detail}"))
        if not ok:
            continue

        if _has_marker(blob):
            findings.append((FAIL if final else WARN, path,
                             "still contains the placeholder marker - the work is not finished"))
        else:
            chars = readable_text(blob, name)
            # Only prose deliverables are failed for being short. A spreadsheet
            # or a CSV answer can legitimately hold a dozen numbers, and
            # blocking one of those would be the same over-reach that has
            # already deadlocked this harness three times.
            prose = name.lower().endswith((".docx", ".doc", ".md", ".txt", ".pdf"))
            if chars is not None and chars < _MIN_REAL_CHARS:
                findings.append((FAIL if (final and prose) else WARN, path,
                                 f"only {chars} characters of readable text - this is an empty "
                                 "document, not a deliverable. Write the actual content: every "
                                 "section the brief asks for, with the numbers and their sources."))
            elif chars is None and final and len(blob) < _MIN_REAL_BYTES:
                findings.append((WARN, path,
                                 f"only {len(blob)} bytes; suspiciously small for a deliverable"))

        # zip must carry every member the brief named
        if name.lower().endswith(".zip"):
            want = [m["name"] for m in (contract.get("zip_members") or [])]
            if want:
                have = set(zipfile.ZipFile(io.BytesIO(blob)).namelist())
                basenames = {h.rsplit("/", 1)[-1] for h in have}
                for w in want:
                    wb_ = w.rsplit("/", 1)[-1]
                    if w in have or wb_ in basenames:
                        continue
                    # A brief may name a member as a pattern, e.g. CT_CALC_P.xlsx
                    # where P stands for each plant (CT_CALC_CUP.xlsx and so on).
                    # Same prefix and extension means the member is probably
                    # present under a real name, so warn instead of failing.
                    stem, _, ext = wb_.rpartition(".")
                    prefix = stem.rsplit("_", 1)[0] if "_" in stem else stem
                    siblings = [h for h in basenames
                                if h.lower().endswith("." + ext.lower())
                                and h.lower().startswith(prefix.lower())]
                    if siblings:
                        findings.append((WARN, f"{path}!{w}",
                                         "named member absent; the brief name may be a pattern "
                                         f"(found: {', '.join(sorted(siblings)[:4])})"))
                    else:
                        findings.append((FAIL, f"{path}!{w}", "named archive member is missing"))

        # worksheet schema
        sheets_wanted = contract.get("sheets") or {}
        xlsx_blobs = {}
        if name.lower().endswith((".xlsx", ".xls")):
            xlsx_blobs[name] = blob
        elif name.lower().endswith(".zip"):
            z = zipfile.ZipFile(io.BytesIO(blob))
            for m in z.namelist():
                if m.lower().endswith((".xlsx", ".xls")):
                    xlsx_blobs[m] = z.read(m)
        for wbname, wbblob in xlsx_blobs.items():
            present = _sheet_names(wbblob)
            for sheet, cols in sheets_wanted.items():
                if sheet not in present:
                    findings.append((WARN, f"{path}!{wbname}",
                                     f"sheet '{sheet}' named in the brief is not in the workbook "
                                     f"(has: {', '.join(present[:8]) or 'none'})"))
                    continue
                got = _headers(wbblob, sheet)
                if got is None:
                    continue
                missing = [c for c in cols if c not in got]
                if missing:
                    findings.append((WARN, f"{path}!{wbname}:{sheet}",
                                     f"missing column headers: {', '.join(missing[:10])}"))

        # CAD layers
        if name.lower().endswith(".dxf") and contract.get("cad_layers"):
            txt = blob.decode("utf8", "replace")
            for layer in contract["cad_layers"]:
                if layer not in txt:
                    findings.append((WARN, path, f"layer '{layer}' named in the brief is absent"))

    verdict = FAIL if any(s == FAIL for s, _, _ in findings) else (
        WARN if any(s == WARN for s, _, _ in findings) else OK)
    return verdict, findings


def report(verdict, findings):
    lines = [f"conformance gate: {verdict}"]
    for sev, path, msg in findings:
        lines.append(f"  [{sev}] {path}: {msg}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Record authority and supersession.
#
# The project's hypothesis is that tracking a fact's source AND revision is
# what separates a passing answer from a plausible one. Until now the harness
# recorded sources but never ranked them, so an answer resting on a superseded
# drawing read exactly like one resting on the governing record.
#
# The order below is the ordinary construction-document hierarchy: a later,
# higher-authority instrument governs over an earlier or lower one. It is a
# heuristic about document *names*, not a legal rule, so it only ever WARNS -
# it never fails a package, because a run that cites Rev B for a reason we
# cannot see should not be blocked by a regex.
AUTHORITY = [
    ("ahj", 100), ("authority having jurisdiction", 100),
    ("addendum", 90), ("addenda", 90),
    ("rfi", 80), ("request for information", 80),
    ("field directive", 70), ("field order", 70), ("change order", 70),
    ("ifc", 60), ("issued for construction", 60),
    ("bid", 50), ("issued for bid", 50),
    ("permit", 40),
    ("preliminary", 20), ("prelim", 20), ("draft", 20), ("for review", 20),
]
_REV = re.compile(r"\b(?:rev(?:ision)?\.?\s*([A-Z0-9]{1,3}))\b", re.I)


def authority_of(name):
    """(rank, label) for a record name; higher rank governs."""
    low = (name or "").lower()
    best = (0, "")
    for word, rank in AUTHORITY:
        if word in low and rank > best[0]:
            best = (rank, word)
    return best


def supersession_warnings(sources, limit=8):
    """Where two cited records cover the same subject at different authority.

    `sources` is the list of record names the run cited. Two names that share
    a document stem but differ in revision letter, or that name the same
    subject at different authority levels, are flagged so the final message can
    say which one the numbers rest on.
    """
    out, seen = [], set()
    rows = [(s, authority_of(s), _REV.search(s or "")) for s in sources if s]
    for i, (a, (ra, la), reva) in enumerate(rows):
        for b, (rb, lb), revb in rows[i + 1:]:
            if a == b:
                continue
            stem_a = re.sub(r"[^a-z0-9]+", " ", (a or "").lower()).split()
            stem_b = re.sub(r"[^a-z0-9]+", " ", (b or "").lower()).split()
            shared = set(stem_a) & set(stem_b)
            shared -= {"rev", "revision", "the", "and", "for", "of", "a", "b", "c"}
            # Two shared words normally, but ONE is enough when both names
            # carry an explicit revision marker: "Spillway Report Rev B" and
            # "Spillway Report Rev C" share only "spillway" once the generic
            # words are dropped, and they are plainly the same document.
            both_rev = bool(reva and revb)
            if len(shared) < (1 if both_rev else 2):
                continue
            if not shared:
                continue
            key = tuple(sorted((a, b)))
            if key in seen:
                continue
            if ra != rb:
                seen.add(key)
                hi, lo = (a, b) if ra > rb else (b, a)
                out.append(f"{hi} outranks {lo} ({max(la, lb)} over "
                           f"{lb if ra > rb else la}); say which one the numbers use")
            elif reva and revb and reva.group(1).upper() != revb.group(1).upper():
                seen.add(key)
                hi, lo = ((a, b) if reva.group(1).upper() > revb.group(1).upper()
                          else (b, a))
                out.append(f"{hi} supersedes {lo} by revision; "
                           "say which one the numbers use")
            if len(out) >= limit:
                return out
    return out

"""
outline.py - A document's table of contents, built once, cheaply.

Run 11 spent roughly 24 of its 41 steps re-extracting the same few PDFs at
shifting line ranges - 500-572, then 520-560, then 520-572, then 895-962,
then 895-960 - because it had no way to ask for "the spillway detail". It was
guessing line numbers, and every guess cost a full extraction.

This module answers "what is in this file, and where", so a section can be
asked for by name. It never decides what the answer is; it only says where to
look.

Nothing here opens a PDF directly. The harness already extracts text with
pdftotext inside the task container, and pdftotext -layout separates pages
with a form feed, so page structure survives as plain text. Office files are
zip containers and are read from their bytes with the standard library.
"""
from __future__ import annotations

import html
import io
import re
import zipfile

TAG = re.compile(r"<[^>]+>")
_SLIDE = re.compile(r"ppt/slides/slide\d+\.xml$", re.I)
MAX_SECTIONS = 60            # a 600-page plan set must not flood the state
LABEL_CHARS = 90
MIN_SECTION_CHARS = 20

# A heading looks like a heading: short, not a sentence, often numbered or in
# title case. Generic to documents, not to any discipline.
_NUMBERED = re.compile(r"^\s*((\d+(\.\d+)*)|([A-Z](\.\d+)+)|([IVXLC]+\.))\s+\S")
_ALLCAPS = re.compile(r"^[A-Z0-9][A-Z0-9 ,.&/()'\-]{3,70}$")


def _clean(s):
    return re.sub(r"[ \t]+", " ", (s or "").replace("\r", "")).strip()


def _label(text, fallback):
    """The most heading-like line near the top of a block."""
    for line in text.split("\n")[:12]:
        t = _clean(line)
        if not t or len(t) > LABEL_CHARS:
            continue
        if _NUMBERED.match(t) or _ALLCAPS.match(t) or t.endswith(":"):
            return t.rstrip(":")
    for line in text.split("\n")[:6]:
        t = _clean(line)
        if t:
            return t[:LABEL_CHARS]
    return fallback


def looks_like_heading(line):
    t = _clean(line)
    if not t or len(t) > LABEL_CHARS:
        return False
    if t.endswith((".", ";", ",")) and not _NUMBERED.match(t):
        return False
    return bool(_NUMBERED.match(t) or _ALLCAPS.match(t) or t.endswith(":")
                or (len(t.split()) <= 9 and t[:1].isupper() and not t.endswith(".")))


def from_pdf_text(text):
    """Sections from pdftotext -layout output: one per page, labelled."""
    text = text or ""
    pages = text.split("\f")
    if len(pages) > 1 and not _clean(pages[-1]):
        pages = pages[:-1]
    out = []
    for i, page in enumerate(pages[:MAX_SECTIONS], 1):
        if len(_clean(page)) < MIN_SECTION_CHARS:
            continue
        out.append({"id": f"p{i}", "label": _label(page, f"page {i}"),
                    "loc": f"page {i}", "text": page})
    return out


def from_text(text, every=70):
    """Sections from plain text: markdown headings if present, else blocks."""
    text = text or ""
    lines = text.split("\n")
    heads = [i for i, l in enumerate(lines) if l.startswith("#")]
    out = []
    if heads:
        bounds = heads + [len(lines)]
        for n, (a, b) in enumerate(zip(bounds, bounds[1:]), 1):
            body = "\n".join(lines[a:b])
            if len(_clean(body)) < MIN_SECTION_CHARS:
                continue
            out.append({"id": f"s{n}", "label": _clean(lines[a]).lstrip("# ")[:LABEL_CHARS],
                        "loc": f"line {a + 1}", "text": body})
    else:
        for n, a in enumerate(range(0, len(lines), every), 1):
            body = "\n".join(lines[a:a + every])
            if len(_clean(body)) < MIN_SECTION_CHARS:
                continue
            out.append({"id": f"s{n}", "label": _label(body, f"lines {a + 1}-{a + every}"),
                        "loc": f"line {a + 1}", "text": body})
    return out[:MAX_SECTIONS]


def from_docx(blob):
    """Sections from a Word file, split at its headings."""
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
        xml = z.read("word/document.xml").decode("utf8", "replace")
    except Exception:
        return []
    paras = []
    for m in re.finditer(r"<w:p[ >].*?</w:p>|<w:p/>", xml, re.S):
        chunk = m.group(0)
        styled = bool(re.search(r'w:pStyle[^>]+w:val="(Heading|Title)', chunk))
        txt = html.unescape(TAG.sub("", chunk))
        paras.append((styled, _clean(txt)))
    out, cur, label, n = [], [], None, 0
    for styled, txt in paras:
        if (styled or looks_like_heading(txt)) and cur:
            n += 1
            out.append({"id": f"s{n}", "label": (label or f"section {n}")[:LABEL_CHARS],
                        "loc": label or f"section {n}", "text": "\n".join(cur)})
            cur, label = [], txt
        elif styled or (label is None and looks_like_heading(txt)):
            label = txt
        if txt:
            cur.append(txt)
    if cur:
        n += 1
        out.append({"id": f"s{n}", "label": (label or "section 1")[:LABEL_CHARS],
                    "loc": label or "section 1", "text": "\n".join(cur)})
    return [s for s in out if len(_clean(s["text"])) >= MIN_SECTION_CHARS][:MAX_SECTIONS]


def from_xlsx(blob):
    """One section per worksheet, labelled with its name and header row."""
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
        wb = z.read("xl/workbook.xml").decode("utf8", "replace")
        names = re.findall(r'<sheet[^>]+name="([^"]*)"', wb)
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            ss = z.read("xl/sharedStrings.xml").decode("utf8", "replace")
            shared = [html.unescape(TAG.sub("", si))
                      for si in re.findall(r"<si>(.*?)</si>", ss, re.S)]
    except Exception:
        return []
    out = []
    for i, name in enumerate(names[:MAX_SECTIONS], 1):
        part = f"xl/worksheets/sheet{i}.xml"
        body = ""
        try:
            if part in z.namelist():
                sx = z.read(part).decode("utf8", "replace")
                cells = []
                for cm in re.finditer(r'<c[^>]*?(?:\st="(\w+)")?[^>]*>(.*?)</c>', sx, re.S):
                    kind, inner = cm.group(1), cm.group(2)
                    v = TAG.sub("", inner)
                    if kind == "s" and v.isdigit() and int(v) < len(shared):
                        v = shared[int(v)]
                    if v.strip():
                        cells.append(v.strip())
                body = " | ".join(cells[:400])
        except Exception:
            body = ""
        head = " | ".join(body.split(" | ")[:8])
        out.append({"id": f"sh{i}", "label": f"{name}: {head}"[:LABEL_CHARS],
                    "loc": f"sheet {name!r}", "text": body})
    return out


def from_eml(text):
    """An e-mail: its headers are the label, its body the one section."""
    text = text or ""
    head, _, body = text.partition("\n\n")
    subj = ""
    for line in head.split("\n"):
        if line.lower().startswith("subject:"):
            subj = _clean(line[8:])
    return [{"id": "s1", "label": (subj or "message")[:LABEL_CHARS],
             "loc": "message body", "text": head + "\n\n" + body}]


def from_zip(name, blob):
    """Sections for an archive or an archive-backed document.

    For a .pptx, one section per slide. For a plain .zip, one section per
    member that carries readable text, so `outline` on a submission package or
    a drawing set says what is in it instead of returning binary.
    """
    out = []
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
    except Exception:
        return []
    names = [n for n in z.namelist() if not n.endswith("/")]
    slides = sorted(n for n in names if _SLIDE.match(n))
    if slides:
        for i, n in enumerate(slides, 1):
            try:
                raw = z.read(n).decode("utf8", "replace")
            except Exception:
                continue
            body = _clean(" ".join(re.findall(r"<a:t>(.*?)</a:t>", raw, re.S)))
            if not body:
                body = _clean(re.sub(r"<[^>]+>", " ", raw))
            out.append({"id": f"s{i}", "label": _label(body, f"slide {i}"),
                        "loc": f"slide {i}", "text": body})
        return out[:MAX_SECTIONS]
    for i, n in enumerate(sorted(names), 1):
        low = n.lower()
        if low.endswith((".csv", ".tsv", ".json", ".md", ".txt", ".yaml", ".yml",
                         ".xml", ".dxf", ".py")):
            try:
                body = _clean(z.read(n).decode("utf8", "replace"))
            except Exception:
                body = ""
        else:
            try:
                body = f"[{len(z.read(n))} bytes, not text]"
            except Exception:
                body = "[unreadable]"
        out.append({"id": f"s{i}", "label": n, "loc": f"member {n}", "text": body})
    return out[:MAX_SECTIONS]


def index(name, blob=None, text=None):
    """Sections of one document. Pass bytes for Office files, text otherwise."""
    low = (name or "").lower()
    try:
        if low.endswith((".xlsx", ".xlsm", ".xls")) and blob:
            return from_xlsx(blob)
        if low.endswith((".docx", ".doc")) and blob:
            return from_docx(blob)
        # A zip-based format fed to the text splitter becomes one section of
        # mojibake, and the model cannot tell that from a document that really
        # says that. The same failure the gate had on submission.zip.
        if low.endswith((".pptx", ".odt", ".odp", ".ods", ".zip")) and blob:
            return from_zip(name, blob)
        if low.endswith(".eml"):
            return from_eml(text if text is not None
                            else (blob or b"").decode("utf8", "replace"))
        body = text if text is not None else (blob or b"").decode("utf8", "replace")
        if low.endswith(".pdf") or "\f" in body:
            return from_pdf_text(body)
        return from_text(body)
    except Exception:
        return []


def score(section, reqs, constraint_words=()):
    """How well one section answers the brief's requirements.

    Terms carry the weights needs.py assigned: a code like G-4 is worth six
    times a common noun, because a code names the exact thing asked about.
    """
    hay = (section.get("label", "") + " " + section.get("text", "")).lower()
    label = section.get("label", "").lower()
    best, hits = 0.0, []
    for r in reqs or []:
        s = 0.0
        for term, w in (r.get("terms") or {}).items():
            if term in hay:
                s += w * (2.0 if term in label else 1.0)
        # Where the model expects this kind of value to live. A heading that
        # matches the expectation is worth more than the same words buried in
        # a body: "design criteria" as a heading is the criteria section,
        # "design criteria" in a sentence is a mention of one.
        for hint in (r.get("where") or []):
            if hint and hint in label:
                s += 4.0
            elif hint and hint in hay:
                s += 1.0
        if s > 0:
            hits.append((s, r["id"]))
        best = max(best, s)
    # Generic engineering-document prior, applied as a tie-breaker only: a
    # heading like "Design Criteria" or "General Notes" is where a limit
    # usually lives. Deliberately small - a big hand-written domain table is
    # how a retrieval scheme gets fitted to the dev set.
    prior = 1.0 + 0.15 * sum(1 for w in constraint_words if w in label)
    hits.sort(reverse=True)
    return best * prior, [h[1] for h in hits[:3]]


def rank(sections, reqs, constraint_words=(), limit=12):
    """Sections most likely to answer the brief, best first."""
    scored = []
    for sec in sections or []:
        s, which = score(sec, reqs, constraint_words)
        scored.append((s, which, sec))
    scored.sort(key=lambda t: -t[0])
    return [(s, which, sec) for s, which, sec in scored[:limit]]


def render(name, sections, reqs=(), constraint_words=(), limit=12):
    """The table of contents as text, strongest-looking section first."""
    if not sections:
        return f"{name}: no readable structure found."
    out = [f"## Inside {name} ({len(sections)} sections)"]
    for s, which, sec in rank(sections, reqs, constraint_words, limit):
        tag = f"  <- may answer {', '.join(which)}" if which else ""
        out.append(f"- [{sec['id']}] {sec['loc']}: {sec['label']}{tag}")
    if len(sections) > limit:
        out.append(f"- ... {len(sections) - limit} more sections not listed")
    return "\n".join(out)

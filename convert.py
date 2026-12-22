"""Rung 2 converter: runs once in the task container before the model starts.

Turns every project file into plain text under /tmp/ple_notes/text/, renders
pages that have no text layer (scans) to PNG under /tmp/ple_notes/pages/, and
prints one JSON list describing each file. Uses only what the task image
already has (python-docx, openpyxl, pymupdf, ezdxf, pdftotext); a missing
library or a bad file is reported, never fatal. Knows nothing about any task.

Usage: python3 convert.py <root> [<out_dir>]
"""
import csv, io, json, os, re, subprocess, sys, zipfile

ROOT = sys.argv[1]
OUT = sys.argv[2] if len(sys.argv) > 2 else "/tmp/ple_notes"
TEXT, PAGES = os.path.join(OUT, "text"), os.path.join(OUT, "pages")
SKIP_DIRS = {"output", ".git", "__pycache__"}
MAX_TEXT = 2_000_000  # chars written per file
SCAN_CHARS = 40  # a PDF page with fewer text chars than this is treated as a scan
FLAG = re.compile(r"superseded|cancel+ed|obsolete|void|withdrawn|draft|preliminary|not for construction", re.I)
REV = re.compile(r"(?:^|[_\-\s])rev\.?[_\-\s]?([A-Z0-9]{1,3})(?=$|[_\-\s.])", re.I)


def docx_text(p):
    import docx
    d = docx.Document(p)
    parts = [para.text for para in d.paragraphs]
    for ti, t in enumerate(d.tables):
        parts.append(f"\n[table {ti + 1}]")
        for row in t.rows:
            parts.append(" | ".join(c.text.strip() for c in row.cells))
    return "\n".join(parts), {}


def xlsx_text(p):
    import openpyxl
    wb = openpyxl.load_workbook(p, data_only=True, read_only=True)
    parts, sheets = [], []
    for ws in wb.worksheets:
        sheets.append(ws.title)
        parts.append(f"\n[sheet {ws.title}]")
        for row in ws.iter_rows(values_only=True):
            if any(v is not None and str(v).strip() for v in row):
                parts.append(" | ".join("" if v is None else str(v) for v in row))
    # Formulas are lost with data_only; note cells that are formulas without a cached value.
    return "\n".join(parts), {"sheets": sheets}


def pdf_text(p, rel):
    try:
        import fitz
    except ImportError:
        out = subprocess.run(["pdftotext", "-layout", p, "-"], capture_output=True, text=True, timeout=120)
        return out.stdout, {"pages": None, "scanned_pages": []}
    doc = fitz.open(p)
    parts, scanned, pngs = [], [], []
    for i, page in enumerate(doc):
        t = page.get_text()
        parts.append(f"\n[page {i + 1}]\n{t}")
        if len(t.strip()) < SCAN_CHARS:
            scanned.append(i + 1)
            if len(pngs) < 6:  # render the first few scanned pages so an image-capable model can look
                os.makedirs(PAGES, exist_ok=True)
                png = os.path.join(PAGES, rel.replace("/", "__") + f"_p{i + 1}.png")
                page.get_pixmap(dpi=110).save(png)
                pngs.append(png)
    return "\n".join(parts), {"pages": len(doc), "scanned_pages": scanned, "page_images": pngs}


def dxf_text(p):
    import ezdxf
    doc = ezdxf.readfile(p)
    texts, layers = [], set()
    for e in doc.modelspace():
        layers.add(e.dxf.layer)
        kind = e.dxftype()
        if kind in ("TEXT", "MTEXT", "ATTRIB"):
            s = e.plain_text() if kind == "MTEXT" else e.dxf.text
            ins = getattr(e.dxf, "insert", None)
            xy = f"({ins[0]:.0f},{ins[1]:.0f}) " if ins is not None else ""
            texts.append(f"{xy}{s}")
        elif kind == "INSERT":
            for a in getattr(e, "attribs", []):
                texts.append(f"[{e.dxf.name}] {a.dxf.tag}={a.dxf.text}")
    head = f"[layers] {', '.join(sorted(layers))}\n[text entities: {len(texts)}; x,y in drawing units]\n"
    return head + "\n".join(texts), {"layers": len(layers)}


def plain_text(p):
    with open(p, "rb") as f:
        raw = f.read(MAX_TEXT)
    return raw.decode("utf-8", errors="replace"), {}


def convert(p, rel):
    ext = os.path.splitext(p)[1].lower()
    if ext == ".docx":
        return docx_text(p)
    if ext in (".xlsx", ".xlsm"):
        return xlsx_text(p)
    if ext == ".pdf":
        return pdf_text(p, rel)
    if ext == ".dxf":
        return dxf_text(p)
    if ext in (".txt", ".md", ".csv", ".json", ".yaml", ".yml", ".xml", ".html", ".htm", ".tex", ".py"):
        return plain_text(p)
    if ext == ".zip":
        with zipfile.ZipFile(p) as z:
            return "\n".join(z.namelist()), {"zip_members": len(z.namelist())}
    return None, {}


def main():
    rows = []
    for dirpath, dirnames, files in os.walk(ROOT):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            p = os.path.join(dirpath, name)
            rel = os.path.relpath(p, ROOT)
            row = {"path": rel, "bytes": os.path.getsize(p)}
            m = FLAG.search(name)
            if m:
                row["flag"] = m.group(0).lower()
            r = REV.search(os.path.splitext(name)[0])
            if r:
                row["rev"] = r.group(1).upper()
            try:
                text, info = convert(p, rel)
                row.update(info)
                if text is None:
                    row["kind"] = "binary"
                else:
                    text = text[:MAX_TEXT]
                    out = os.path.join(TEXT, rel + ".txt")
                    os.makedirs(os.path.dirname(out), exist_ok=True)
                    with open(out, "w", encoding="utf-8") as f:
                        f.write(text)
                    row["text"] = out
                    row["chars"] = len(text)
                    pages = info.get("pages") or 0
                    sp = info.get("scanned_pages") or []
                    row["kind"] = "scan" if pages and len(sp) == pages else ("part-scan" if sp else "text")
            except Exception as e:  # noqa: BLE001 - report and continue
                row["kind"] = "error"
                row["error"] = f"{type(e).__name__}: {e}"[:200]
            rows.append(row)
    # Same document in several revisions: mark all but the highest as older.
    groups = {}
    for row in rows:
        stem = REV.sub("", os.path.splitext(os.path.basename(row["path"]))[0])
        stem = FLAG.sub("", stem).strip("_- ").lower()
        groups.setdefault((os.path.dirname(row["path"]), stem), []).append(row)
    for g in groups.values():
        if len(g) > 1:
            best = max(g, key=lambda r: (r.get("flag") is None, r.get("rev", "")))
            for r in g:
                r["versions"] = len(g)
                if r is not best:
                    r.setdefault("flag", "older version")
    print(json.dumps(rows))


if __name__ == "__main__":
    main()

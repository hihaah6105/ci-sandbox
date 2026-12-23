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
# Whole words only (stress test: "Collision_Avoidance" was flagged void and
# "Drafting_Standards" draft).
FLAG = re.compile(r"(?<![a-z])(superseded|cancel+ed|obsolete|void|withdrawn|draft|preliminary|not[ _-]for[ _-]construction)(?![a-z])", re.I)
IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp")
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
    # Stress test: a formula with no saved value read as a blank cell, so the
    # agent never saw it. Show the formula instead, and count such cells.
    wf = openpyxl.load_workbook(p, data_only=False, read_only=True)
    parts, sheets, unsaved = [], [], 0
    for ws, fs in zip(wb.worksheets, wf.worksheets):
        sheets.append(ws.title)
        parts.append(f"\n[sheet {ws.title}]")
        for row, frow in zip(ws.iter_rows(values_only=True), fs.iter_rows(values_only=True)):
            cells = []
            for v, f in zip(row, frow):
                if v is None and isinstance(f, str) and f.startswith("="):
                    unsaved += 1
                    cells.append(f"{f} (formula, no saved value)")
                else:
                    cells.append("" if v is None else str(v))
            if any(c.strip() for c in cells):
                parts.append(" | ".join(cells))
    info = {"sheets": sheets}
    if unsaved:
        info["unsaved_formulas"] = unsaved
    return "\n".join(parts), info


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
        # Stress test: a short typed page (a cover, one line) was called a scan.
        # A scan has little text AND an image, or no text at all.
        if len(t.strip()) < SCAN_CHARS and (not t.strip() or page.get_images()):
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


def pptx_text(p):
    with zipfile.ZipFile(p) as z:
        slides = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                        key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[1]).group(1)))
        parts = []
        for i, n in enumerate(slides):
            xml = z.read(n).decode("utf8", "ignore")
            parts.append(f"\n[slide {i + 1}]\n" + "\n".join(re.findall(r"<a:t>([^<]*)</a:t>", xml)))
    return "\n".join(parts), {"slides": len(slides)}


def eml_text(p):
    import email
    from email import policy
    with open(p, "rb") as f:
        m = email.message_from_binary_file(f, policy=policy.default)
    head = "\n".join(f"{k}: {m[k]}" for k in ("From", "To", "Date", "Subject") if m[k])
    body = m.get_body(preferencelist=("plain", "html"))
    text = body.get_content() if body else ""
    atts = [a.get_filename() for a in m.iter_attachments() if a.get_filename()]
    return head + "\n\n" + text + ("\n[attachments] " + ", ".join(atts) if atts else ""), {}


def image_info(p, rel):
    # Stress test: photos and scanned images were listed as "binary" with no
    # hint that an image-capable model can open them. TIFF is converted to PNG.
    png = p
    if p.lower().endswith((".tif", ".tiff", ".bmp", ".webp")):
        try:
            from PIL import Image
            os.makedirs(PAGES, exist_ok=True)
            png = os.path.join(PAGES, rel.replace("/", "__") + ".png")
            Image.open(p).convert("RGB").save(png)
        except Exception:
            png = p
    return None, {"page_images": [png], "image": True}


def zip_members(p, rel, rows, depth=0):
    # Stress test: a requirement inside a zipped report was invisible (only
    # member names were listed). Members are unpacked to a scratch folder and
    # converted like any other file; nested zips one level deep.
    import tempfile
    names = []
    with zipfile.ZipFile(p) as z:
        infos = [i for i in z.infolist() if not i.is_dir()][:200]
        total = sum(i.file_size for i in infos)
        names = [i.filename for i in infos]
        if total > 200_000_000 or depth > 1:
            return names
        tmp = tempfile.mkdtemp(prefix="ple_zip_")
        for i in infos:
            name = os.path.normpath(i.filename)
            if name.startswith("..") or os.path.isabs(name):
                continue
            dst = os.path.join(tmp, name)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with z.open(i) as src, open(dst, "wb") as out:
                out.write(src.read())
            rows.append(one_file(dst, f"{rel}/{name}", rows, depth + 1))
    return names


def plain_text(p):
    with open(p, "rb") as f:
        raw = f.read(MAX_TEXT)
    return raw.decode("utf-8", errors="replace"), {}


def old_office_text(p, ext):
    # Stress test: .xls/.doc/.msg (old binary Office/Outlook) were listed as
    # "binary" with no text, so an agent would skip a load list or an RFI
    # reply. Use xlrd for .xls when it is installed; otherwise pull the readable
    # strings (ASCII and UTF-16) out of the file: rough, but searchable.
    if ext == ".xls":
        try:
            import xlrd
            wb = xlrd.open_workbook(p)
            out = []
            for sh in wb.sheets():
                out.append("[sheet %s]" % sh.name)
                for r in range(min(sh.nrows, 5000)):
                    out.append(" | ".join(str(c) for c in sh.row_values(r)))
            return "\n".join(out), {"format": "xls"}
        except Exception:
            pass
    data = open(p, "rb").read()[:20_000_000]
    runs = re.findall(rb"[\x20-\x7e\t]{6,}", data)
    runs += [m.decode("utf-16-le", "ignore").encode() for m in re.findall(rb"(?:[\x20-\x7e]\x00){6,}", data)]
    seen, lines = set(), []
    for r in runs:
        t = r.decode("latin-1").strip()
        if t and t not in seen and re.search(r"[A-Za-z]{3}", t):
            seen.add(t)
            lines.append(t)
    if not lines:
        return None, {}
    return "\n".join(lines), {"rough": "strings from an old binary format: order and tables may be lost"}


def convert(p, rel):
    ext = os.path.splitext(p)[1].lower()
    if ext in (".xls", ".doc", ".msg", ".ppt"):
        return old_office_text(p, ext)
    if ext == ".docx":
        return docx_text(p)
    if ext in (".xlsx", ".xlsm"):
        return xlsx_text(p)
    if ext == ".pdf":
        return pdf_text(p, rel)
    if ext == ".dxf":
        return dxf_text(p)
    if ext in (".pptx", ".pptm"):
        return pptx_text(p)
    if ext == ".eml":
        return eml_text(p)
    if ext in IMAGES:
        return image_info(p, rel)
    if ext in (".txt", ".md", ".csv", ".tsv", ".json", ".yaml", ".yml", ".xml", ".html", ".htm", ".tex", ".py", ".log", ".ini", ".cfg"):
        return plain_text(p)
    return None, {}


def one_file(p, rel, rows, depth=0):
    name = os.path.basename(p)
    row = {"path": rel, "bytes": os.path.getsize(p)}
    m = FLAG.search(name)
    if m:
        row["flag"] = m.group(0).lower().replace("_", " ").replace("-", " ")
    r = REV.search(os.path.splitext(name)[0])
    if r:
        row["rev"] = r.group(1).upper()
    if row["bytes"] == 0:
        row["kind"] = "empty"
        return row
    try:
        if p.lower().endswith(".zip"):
            names = zip_members(p, rel, rows, depth)
            text, info = "\n".join(names), {"zip_members": len(names)}
        else:
            text, info = convert(p, rel)
        row.update(info)
        if text is None:
            row["kind"] = "image" if info.get("image") else "binary"
            row.pop("image", None)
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
    return row


def rev_key(rev):
    return (0, int(rev)) if rev.isdigit() else (1, rev)


def main():
    rows = []
    for dirpath, dirnames, files in os.walk(ROOT):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            p = os.path.join(dirpath, name)
            rows.append(one_file(p, os.path.relpath(p, ROOT), rows))
    # Same document in several revisions: mark all but the highest as older.
    groups = {}
    for row in rows:
        stem = REV.sub("", os.path.splitext(os.path.basename(row["path"]))[0])
        stem = FLAG.sub("", stem).strip("_- ").lower()
        groups.setdefault((os.path.dirname(row["path"]), stem), []).append(row)
    for g in groups.values():
        if len(g) > 1:
            revs = [r.get("rev", "") for r in g if r.get("rev")]
            # Stress test: "Rev10" sorted below "Rev9" as text. Numbers compare
            # as numbers; a mix of letters and numbers (Rev C then Rev 0) is
            # left unranked, with a note to check which governs.
            mixed = len({x.isdigit() for x in revs}) > 1
            for r in g:
                r["versions"] = len(g)
            if mixed:
                for r in g:
                    r.setdefault("flag", "several revisions: check which governs")
                continue
            best = max(g, key=lambda r: (r.get("flag") is None, rev_key(r.get("rev", "0"))))
            for r in g:
                if r is not best:
                    r.setdefault("flag", "older version")
    try:
        os.makedirs(OUT, exist_ok=True)
        with open(os.path.join(OUT, "inventory.json"), "w") as f:
            json.dump(rows, f)
    except OSError:
        pass
    print(json.dumps(rows))


if __name__ == "__main__":
    main()

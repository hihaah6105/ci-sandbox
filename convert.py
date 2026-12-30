"""Rung 2 converter: runs once in the task container before the model starts.

Turns every project file into plain text under <out>/text/, marks where the
pictures are, and writes <out>/inventory.json with one row per file. Knows
nothing about any task.

  python3 convert.py <root> [<out>]             convert a folder
  python3 convert.py see <file> [page] [l,t,r,b]  save a picture of one page of a
        file (or of an image file), whole or cropped; the crop is given as
        fractions of the page, e.g. 0.5,0,1,0.5 for the top right quarter
  python3 convert.py text <file>                convert one file, print the text

Pictures are read from the file's own structure, never guessed from how much
text a page has. Placed images are exact. Drawings made of lines (CAD plots,
charts) have no image object, so those are recognised by their curves, slanted
lines or dense linework; that part is a rule of thumb.

File types are decided by content first and name second, so a type nobody
listed is still opened as text, archive, office file or image when it is one.
Only the standard library is required. python-docx is not used; openpyxl,
pymupdf, ezdxf, pillow, poppler and LibreOffice are used when present. A
missing library or a bad file is reported, never fatal.
"""
import base64, collections, html.parser, importlib.util, io, json, os, re, shlex, shutil
import signal, sqlite3, subprocess, sys, tarfile, tempfile, time, warnings, zipfile
import xml.etree.ElementTree as ET

warnings.filterwarnings("ignore")
OUT = "/tmp/ple_notes"
TEXT, PAGES, UNPACKED = (os.path.join(OUT, d) for d in ("text", "pages", "unpacked"))
SKIP_DIRS = {".git", "__pycache__", "node_modules"}
MAX_TEXT = 2_000_000  # chars written per file; a cut is reported
MAX_MEMBERS = 500  # files taken out of one archive
MAX_UNPACK = 500_000_000  # bytes, over all archives
SCAN_CHARS = 40  # a picture page with fewer text chars than this is a scan
LONG_SIDE = 2000  # pixels; Pi shrinks anything larger before the model sees it
READ_LIMIT = 9_000_000  # the relay returns at most 10 MB of a file
BUDGET = float(os.environ.get("PLE_CONVERT_SEC") or 220)  # the caller waits 300 s
FILE_SEC = 60
START = time.monotonic()
FLAG = re.compile(r"(?<![a-z])(superseded|cancel+ed|obsolete|void|withdrawn|draft|preliminary|not[ _-]for[ _-]construction)(?![a-z])", re.I)
REV = re.compile(r"(?:^|[_\-\s])rev\.?[_\-\s]?([A-Z0-9]{1,3})(?=$|[_\-\s.])", re.I)
CAPTION = re.compile(r"^\s*((?:fig(?:ure)?|plate|photo(?:graph)?|chart|exhibit|diagram|sketch|detail|drawing|sheet)\b\.?\s*[A-Z0-9][\w.\-]*.{0,80})", re.I | re.M)
VIEWABLE = (".png", ".jpg", ".jpeg", ".gif", ".webp")  # what the read tool shows
unpacked_bytes = 0


def left():
    return BUDGET - (time.monotonic() - START)


def have(mod):
    return importlib.util.find_spec(mod) is not None


def fitz_mod():
    try:
        import pymupdf
        return pymupdf
    except ImportError:
        import fitz
        return fitz


def tag(e):
    return e.tag.rsplit("}", 1)[-1] if isinstance(e.tag, str) else ""


def attr(e, name):
    """Attribute by local name, whatever the namespace."""
    for k, v in e.attrib.items():
        if k.rsplit("}", 1)[-1] == name:
            return v
    return None


def see_cmd(p, page=None, crop=None):
    bits = ["python3", os.path.join(OUT, "see.py"), "see", shlex.quote(p)]
    if page or crop:
        bits.append(str(page or 1))
    if crop:
        bits.append(",".join(f"{c:.2f}" for c in crop))
    return " ".join(bits)


def page_file(rel, suffix):
    os.makedirs(PAGES, exist_ok=True)
    base = rel.replace("/", "__")
    if len(base) > 150:
        base = base[:70] + "~" + base[-79:]
    return os.path.join(PAGES, base + suffix)


# ---------- text ----------
def decode(raw):
    """Text of `raw`, or None when it is not text."""
    for bom, enc in ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16")):
        if raw.startswith(bom):
            return raw.decode(enc, "replace")
    if b"\x00" in raw[:100_000]:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as e:
        if e.start >= len(raw) - 4:  # cut in the middle of the last character
            return raw[:e.start].decode("utf-8")
    # Degree, squared and plus-minus signs in old Windows files turned into
    # question marks when these were read as UTF-8.
    odd = sum(1 for b in raw[:100_000] if b < 32 and b not in (9, 10, 12, 13, 27))
    return None if odd > len(raw[:100_000]) * 0.01 else raw.decode("cp1252", "replace")


def plain_text(p):
    size = os.path.getsize(p)
    with open(p, "rb") as f:
        t = decode(f.read(MAX_TEXT))
    info = {}
    if t is not None and size > MAX_TEXT:
        info["note"] = f"only the first {MAX_TEXT:,} of {size:,} bytes copied; the original is plain text, search it directly"
    return t, info


class Html(html.parser.HTMLParser):
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "section", "ul", "ol", "pre", "option", "dt", "dd"}

    def __init__(self, rel):
        super().__init__(convert_charrefs=True)
        self.rel, self.out, self.hidden, self.skipped, self.pics, self.drawn = rel, [], 0, 0, [], 0

    def handle_starttag(self, t, attrs):
        a = dict(attrs)
        if t in ("script", "style"):
            self.hidden += 1
        elif t == "tr" or t in self.BLOCK:
            self.out.append("\n")
        elif t in ("td", "th"):
            self.out.append(" | ")
        elif t in ("svg", "canvas"):
            self.drawn += 1
            self.out.append(f"\n[picture drawn by the page ({t}); not shown here]\n")
        elif t == "img":
            src = a.get("src") or ""
            m = re.match(r"data:image/(\w+)[^,]*;base64,(.*)", src, re.S)
            if m:
                src = page_file(self.rel, f"_image{len(self.pics) + 1}.{m.group(1)}")
                try:
                    with open(src, "wb") as f:
                        f.write(base64.b64decode(m.group(2)))
                except ValueError:
                    src = "embedded, could not be decoded"
            self.pics.append(src)
            self.out.append(f"\n[picture: {src}{' | ' + a['alt'] if a.get('alt') else ''}]\n")

    def handle_endtag(self, t):
        if t in ("script", "style"):
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, d):
        if self.hidden:
            self.skipped += len(d)
        else:
            self.out.append(re.sub(r"\s+", " ", d))


def html_text(p, rel, src=None):
    if src is None:
        with open(p, "rb") as f:
            src = decode(f.read(30_000_000)) or ""
    h = Html(rel)
    h.feed(src)
    h.close()
    t = re.sub(r"[ \t]*\n\s*", "\n", "".join(h.out)).strip()
    if h.skipped > 500:
        t = f"[{h.skipped:,} characters of script or style in this page are not shown; data can be inside: search the original file, which is plain text]\n" + t
    info = {}
    if h.pics or h.drawn:
        info["pictures"] = len(h.pics) + h.drawn
    return t, info


# ---------- Office files (zip + xml, read without any library) ----------
def rels_of(z, part):
    d, n = os.path.split(part)
    try:
        root = ET.fromstring(z.read(f"{d}/_rels/{n}.rels" if d else f"_rels/{n}.rels"))
    except (KeyError, ET.ParseError):
        return {}
    out = {}
    for r in root:
        t = r.get("Target", "")
        if r.get("TargetMode") != "External":
            t = t.lstrip("/") if t.startswith("/") else os.path.normpath(os.path.join(d, t))
        out[r.get("Id")] = t
    return out


def chart_text(z, part):
    """A chart's title and the numbers saved in it: better than a picture."""
    try:
        root = ET.fromstring(z.read(part))
    except (KeyError, ET.ParseError):
        return "[chart: could not be read]"
    title = "".join(t.text or "" for e in root.iter() if tag(e) == "title" for t in e.iter() if tag(t) == "t")
    out = [f"[chart{': ' + title[:200] if title else ''}]"]
    for s in (e for e in root.iter() if tag(e) == "ser"):
        cols = {}
        for part_ in s:
            k = tag(part_)
            if k in ("tx", "cat", "val", "xVal", "yVal"):
                cols[k] = [v.text or "" for pt in part_.iter() if tag(pt) in ("pt", "tx") for v in pt if tag(v) == "v"]
        xs, ys = cols.get("cat") or cols.get("xVal") or [], cols.get("val") or cols.get("yVal") or []
        pts = [f"{x}: {y}" for x, y in zip(xs, ys)] if len(xs) == len(ys) else ys
        out.append(f"series {' '.join(cols.get('tx') or [])}: " + "; ".join(pts[:400]))
    return "\n".join(out)


def save_media(z, part, rel):
    """Copies a picture out of an office file; returns a path the model can open."""
    try:
        data = z.read(part)
    except KeyError:
        return None
    dst = page_file(rel, "_" + os.path.basename(part))
    with open(dst, "wb") as f:
        f.write(data)
    return viewable(dst)


def viewable(p):
    """Turns TIFF, BMP, EMF and the like, or an oversized image, into a PNG."""
    ext = os.path.splitext(p)[1].lower()
    if ext in VIEWABLE and os.path.getsize(p) < READ_LIMIT:
        return p
    dst = page_file(os.path.relpath(p, PAGES) if p.startswith(PAGES) else p.strip("/"), ".png")
    try:
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = None
        im = Image.open(p)
        im.thumbnail((LONG_SIDE * 2, LONG_SIDE * 2))
        im.convert("RGB").save(dst)
        return dst
    except Exception:
        got = soffice(p, "png")
        return got or p


def soffice(p, to):
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe or left() < 5:
        return None
    d = tempfile.mkdtemp(prefix="ple_so_")
    try:
        subprocess.run([exe, f"-env:UserInstallation=file://{d}/profile", "--headless", "--convert-to", to, "--outdir", d, p],
                       capture_output=True, timeout=min(50, left()))
    except (subprocess.TimeoutExpired, OSError):
        return None
    got = os.path.join(d, os.path.splitext(os.path.basename(p))[0] + "." + to)
    return got if os.path.exists(got) else None


ROMAN = ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"))


def numeral(n, fmt):
    if fmt in ("lowerLetter", "upperLetter") and n > 0:
        s = chr(97 + (n - 1) % 26) * ((n - 1) // 26 + 1)
    elif fmt in ("lowerRoman", "upperRoman"):
        s, k = "", n
        for v, r in ROMAN:
            while k >= v:
                s, k = s + r, k - v
    else:
        return f"{n:02d}" if fmt == "decimalZero" else str(n)
    return s.upper() if fmt.startswith("upper") else s


class Numbering:
    """Word stores clause numbers such as 2.3.1 as settings, not as text."""

    def __init__(self, z):
        self.levels, self.nums, self.styles, self.based = {}, {}, {}, {}
        self.count = collections.defaultdict(dict)
        abstract = {}
        try:
            for e in ET.fromstring(z.read("word/numbering.xml")):
                if tag(e) == "abstractNum":
                    lv = {}
                    for l in (x for x in e if tag(x) == "lvl"):
                        v = {tag(x): attr(x, "val") for x in l}
                        lv[int(attr(l, "ilvl") or 0)] = (v.get("numFmt") or "decimal", v.get("lvlText") or "", int(v.get("start") or 1))
                    abstract[attr(e, "abstractNumId")] = lv
                elif tag(e) == "num":
                    self.nums[attr(e, "numId")] = next((attr(x, "val") for x in e if tag(x) == "abstractNumId"), None)
        except (KeyError, ET.ParseError, ValueError):
            pass
        self.levels = abstract
        try:
            for s in ET.fromstring(z.read("word/styles.xml")):
                if tag(s) == "style":
                    sid = attr(s, "styleId")
                    self.based[sid] = next((attr(x, "val") for x in s if tag(x) == "basedOn"), None)
                    for pr in (x for x in s if tag(x) == "pPr"):
                        self.styles[sid] = self.num_pr(pr)
        except (KeyError, ET.ParseError):
            pass

    @staticmethod
    def num_pr(ppr):
        for e in ppr:
            if tag(e) == "numPr":
                v = {tag(x): attr(x, "val") for x in e}
                return v.get("numId"), v.get("ilvl")
        return None, None

    def label(self, ppr):
        num, lvl = self.num_pr(ppr)
        sid = next((attr(e, "val") for e in ppr if tag(e) == "pStyle"), None)
        for _ in range(10):
            if sid is None or (num is not None and lvl is not None):
                break
            n, l = self.styles.get(sid) or (None, None)
            num, lvl, sid = num if num is not None else n, lvl if lvl is not None else l, self.based.get(sid)
        a = self.nums.get(num)
        lv = self.levels.get(a)
        if not lv or num == "0":
            return ""
        i = int(lvl or 0)
        if i not in lv:
            return ""
        c = self.count[a]
        c[i] = c[i] + 1 if i in c else lv[i][2]
        for k in [k for k in c if k > i]:
            del c[k]
        fmt, text, _ = lv[i]
        if fmt in ("bullet", "none"):
            return "- " if fmt == "bullet" else ""

        def sub(m):
            k = int(m.group(1)) - 1
            f, _, st = lv.get(k, ("decimal", "", 1))
            return numeral(c.get(k, st), f)
        return re.sub(r"%(\d)", sub, text) + " "


def docx_text(p, rel):
    pics, tables = [], [0]
    with zipfile.ZipFile(p) as z:
        numbering = Numbering(z)

        def inline(e, rels, out):
            k = tag(e)
            if k in ("Fallback", "del", "moveFrom", "pPr", "rPr", "instrText"):
                return
            if k == "t":
                out.append(e.text or "")
            elif k == "tab":
                out.append("\t")
            elif k in ("br", "cr"):
                out.append("\n")
            elif k in ("blip", "imagedata"):
                part = rels.get(attr(e, "embed") or attr(e, "id") or attr(e, "link"))
                got = save_media(z, part, rel) if part else None
                if got:
                    pics.append(got)
                    out.append(f"[picture {len(pics)}: open {got}]")
            elif k == "chart" and attr(e, "id") in rels:
                out.append("\n" + chart_text(z, rels[attr(e, "id")]) + "\n")
            elif k == "docPr" and attr(e, "descr"):
                out.append(f"[picture description: {attr(e, 'descr')}]")
            elif k == "txbxContent":
                out.append("\n[text box] " + "\n".join(blocks(e, rels)) + "\n")
            else:
                for c in e:
                    inline(c, rels, out)

        def blocks(parent, rels):
            out = []
            for e in parent:
                k = tag(e)
                if k == "p":
                    ppr = next((x for x in e if tag(x) == "pPr"), None)
                    s = []
                    inline(e, rels, s)
                    t = "".join(s)
                    lab = numbering.label(ppr) if ppr is not None and t.strip() else ""
                    out.append(lab + t)
                elif k == "tbl":
                    tables[0] += 1
                    out.append(f"\n[table {tables[0]}]")
                    for r in (x for x in e.iter() if tag(x) == "tr"):
                        cells = [" ".join(b.strip() for b in blocks(c, rels) if b.strip()) for c in cells_of(r)]
                        out.append(" | ".join(cells))
                elif k in ("sdt", "sdtContent", "ins", "moveTo", "customXml", "footnote", "endnote", "comment"):
                    out += blocks(e, rels)
            return out

        def cells_of(r):
            for c in r:
                if tag(c) == "tc":
                    yield c
                elif tag(c) in ("sdt", "sdtContent"):
                    yield from cells_of(c)

        root = ET.fromstring(z.read("word/document.xml"))
        body = next(e for e in root if tag(e) == "body")
        parts = blocks(body, rels_of(z, "word/document.xml"))
        seen = set()
        for n in sorted(z.namelist()):
            m = re.match(r"word/(header|footer|footnotes|endnotes|comments)\d*\.xml$", n)
            if not m:
                continue
            try:
                t = "\n".join(b for b in blocks(ET.fromstring(z.read(n)), rels_of(z, n)) if b.strip())
            except ET.ParseError:
                continue
            if t.strip() and t not in seen:
                seen.add(t)
                parts.append(f"\n[{m.group(1)}]\n{t}")
    return "\n".join(parts), ({"pictures": len(pics), "page_images": pics} if pics else {})


def sheet_extras(p, rel):
    """Pictures, charts, comments and hidden sheets, which cell reading misses."""
    parts, pics, hidden = [], [], []
    with zipfile.ZipFile(p) as z:
        names = {}
        try:
            wrels = rels_of(z, "xl/workbook.xml")
            for s in (e for e in ET.fromstring(z.read("xl/workbook.xml")).iter() if tag(e) == "sheet"):
                names[wrels.get(attr(s, "id"))] = s.get("name")
                if s.get("state") in ("hidden", "veryHidden"):
                    hidden.append(s.get("name"))
        except (KeyError, ET.ParseError):
            pass
        for part, name in names.items():
            for t in rels_of(z, part or "").values():
                if re.search(r"comments?[^/]*\.xml$", t) and t in z.namelist():
                    for c in (e for e in ET.fromstring(z.read(t)).iter() if tag(e) in ("comment", "threadedComment")):
                        s = "".join(x.text or "" for x in c.iter() if tag(x) in ("t", "text")).strip()
                        if s and not s.startswith("[Threaded comment]"):
                            parts.append(f"[comment on {name}!{c.get('ref')}] {s}")
                if not re.search(r"drawings/drawing\d+\.xml$", t) or t not in z.namelist():
                    continue
                drels = rels_of(z, t)
                for a in ET.fromstring(z.read(t)):
                    frm = next((e for e in a if tag(e) == "from"), None)
                    at = {tag(e): e.text for e in frm} if frm is not None else {}
                    where = f"{name}, near column {int(at.get('col') or 0) + 1}, row {int(at.get('row') or 0) + 1}"
                    words = "".join(x.text or "" for x in a.iter() if tag(x) == "t")
                    if words.strip():
                        parts.append(f"[text box on {where}] {words}")
                    for e in a.iter():
                        if tag(e) == "blip" and attr(e, "embed") in drels:
                            got = save_media(z, drels[attr(e, "embed")], rel)
                            if got:
                                pics.append(got)
                                parts.append(f"[picture on {where}: open {got}]")
                        elif tag(e) == "chart" and attr(e, "id") in drels:
                            parts.append(f"[chart on {where}]\n" + chart_text(z, drels[attr(e, "id")]))
    info = {"pictures": len(pics), "page_images": pics} if pics else {}
    if hidden:
        info["hidden_sheets"] = hidden
    return parts, info


def xlsx_plain(p):
    """Cells without openpyxl. Dates stay serial numbers."""
    out, sheets = [], []
    with zipfile.ZipFile(p) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            shared = ["".join(t.text or "" for t in si.iter() if tag(t) == "t") for si in ET.fromstring(z.read("xl/sharedStrings.xml"))]
        rels = rels_of(z, "xl/workbook.xml")
        for s in (e for e in ET.fromstring(z.read("xl/workbook.xml")).iter() if tag(e) == "sheet"):
            sheets.append(s.get("name"))
            out.append(f"\n[sheet {s.get('name')}]")
            for r in (e for e in ET.fromstring(z.read(rels[attr(s, "id")])).iter() if tag(e) == "row"):
                cells = {}
                for c in r:
                    n = 0
                    for ch in re.match(r"[A-Z]*", c.get("r", "")).group(0):
                        n = n * 26 + ord(ch) - 64
                    v = next((x.text or "" for x in c if tag(x) == "v"), None)
                    f = next((x.text or "" for x in c if tag(x) == "f"), None)
                    if c.get("t") == "s" and v:
                        v = shared[int(v)]
                    elif c.get("t") == "inlineStr":
                        v = "".join(t.text or "" for t in c.iter() if tag(t) == "t")
                    elif v is None and f is not None:
                        v = f"={f} (formula, no saved value)"
                    cells[n or len(cells) + 1] = v or ""
                if any(cells.values()):
                    out.append(" | ".join(cells.get(i, "") for i in range(1, max(cells) + 1)))
    return "\n".join(out), {"sheets": sheets, "note": "openpyxl is missing: dates are shown as day numbers"}


def xlsx_text(p, rel):
    if have("openpyxl"):
        import openpyxl
        wb = openpyxl.load_workbook(p, data_only=True, read_only=True)
        # Stress test: a formula with no saved value read as a blank cell, so the
        # agent never saw it. Show the formula instead, and count such cells.
        wf = openpyxl.load_workbook(p, data_only=False, read_only=True)
        parts, sheets, unsaved = [], [], 0
        for ws, fs in zip(wb.worksheets, wf.worksheets):
            for s in (ws, fs):  # some programs save a wrong sheet size, which hid all but one cell
                s.reset_dimensions()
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
        text, info = "\n".join(parts), {"sheets": sheets}
        if unsaved:
            info["unsaved_formulas"] = unsaved
    else:
        text, info = xlsx_plain(p)
    try:
        more, extra = sheet_extras(p, rel)
        if more:
            text += "\n\n[also in this workbook]\n" + "\n".join(more)
        info.update(extra)
    except Exception as e:  # noqa: BLE001 - the cells are still good
        info["note"] = f"pictures, charts and comments could not be read: {type(e).__name__}"
    return text, info


def pptx_text(p, rel):
    parts, pics = [], []
    with zipfile.ZipFile(p) as z:
        slides = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                        key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))

        def walk(e, rels, out):
            k = tag(e)
            if k == "Fallback":
                return
            if k == "p" and any(tag(x) in ("r", "fld", "pPr", "endParaRPr") for x in e):
                t = "".join(x.text or "" if tag(x) == "t" else "\n" if tag(x) == "br" else "" for x in e.iter())
                if t.strip():
                    out.append(t)
            elif k == "tr":
                out.append(" | ".join(" ".join("".join(x.text or "" for x in q.iter() if tag(x) == "t") for q in c.iter() if tag(q) == "p") for c in e if tag(c) == "tc"))
            elif k == "blip" and attr(e, "embed") in rels:
                got = save_media(z, rels[attr(e, "embed")], rel)
                if got:
                    pics.append(got)
                    out.append(f"[picture {len(pics)}: open {got}]")
            elif k == "chart" and attr(e, "id") in rels:
                out.append(chart_text(z, rels[attr(e, "id")]))
            elif k == "relIds" and attr(e, "dm") in rels:
                try:
                    out += [t.text for t in ET.fromstring(z.read(rels[attr(e, "dm")])).iter() if tag(t) == "t" and t.text]
                except (KeyError, ET.ParseError):
                    pass
            else:
                for c in e:
                    walk(c, rels, out)

        for i, n in enumerate(slides):
            rels, out = rels_of(z, n), []
            raw = z.read(n)
            try:
                walk(ET.fromstring(raw), rels, out)
                note = next((t for t in rels.values() if "notesSlide" in t), None)
                if note in z.namelist():
                    said = []
                    walk(ET.fromstring(z.read(note)), {}, said)
                    if said:
                        out.append("[speaker notes] " + "\n".join(said))
            except ET.ParseError:
                out = re.findall(r"<a:t>([^<]*)</a:t>", raw.decode("utf8", "ignore"))
            parts.append(f"\n[slide {i + 1}]\n" + "\n".join(out))
    info = {"slides": len(slides)}
    if pics:
        info.update(pictures=len(pics), page_images=pics)
    return "\n".join(parts), info


def other_office_text(p, rel):
    """OpenDocument, Visio and other zip+xml documents: their words and pictures."""
    out, pics = [], []
    with zipfile.ZipFile(p) as z:
        for n in z.namelist():
            if re.search(r"\.(png|jpe?g|gif|bmp|tiff?|emf|wmf)$", n, re.I) and "thumbnail" not in n.lower():
                got = save_media(z, n, rel)
                pics.append(got)
                out.append(f"[picture: open {got}]")
            elif n == "content.xml" or re.search(r"(pages?/page|document|content)\d*\.xml$", n, re.I):
                try:
                    root = ET.fromstring(z.read(n))
                except ET.ParseError:
                    continue
                out.append(f"\n[{n}]")
                for e in root.iter():
                    if tag(e) == "table-row":
                        out.append(" | ".join("".join(c.itertext()).strip() for c in e if tag(c) == "table-cell"))
                    elif tag(e) in ("p", "h", "Text"):
                        out.append("".join(e.itertext()).strip())
    return "\n".join(out), ({"pictures": len(pics), "page_images": pics} if pics else {})


# ---------- PDF ----------
def where(b):
    v = "top" if (b[1] + b[3]) / 2 < 0.36 else "bottom" if (b[1] + b[3]) / 2 > 0.64 else "middle"
    h = "left" if (b[0] + b[2]) / 2 < 0.36 else "right" if (b[0] + b[2]) / 2 > 0.64 else "centre"
    return f"{v} {h}"


def union(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def coverage(boxes):
    """Share of the page under the boxes, on a 50 x 50 grid (scans come in strips)."""
    hit = set()
    for x0, y0, x1, y1 in boxes:
        for i in range(round(x0 * 50), max(round(x1 * 50), round(x0 * 50) + 1)):
            for j in range(round(y0 * 50), max(round(y1 * 50), round(y0 * 50) + 1)):
                hit.add((min(i, 49), min(j, 49)))
    return len(hit) / 2500


def bars(rects):
    """Boxes of a bar chart: five or more on one base line, of four or more lengths."""
    out = []
    for base, size in ((3, lambda r: r[3] - r[1]), (0, lambda r: r[2] - r[0])):
        groups = collections.defaultdict(list)
        for r in rects:
            groups[round(r[base])].append(r)
        for g in groups.values():
            if len(g) >= 5 and len({round(size(r)) for r in g}) >= 4:
                out += g
    return out


def linework(page, W, H):
    """Box of a drawing made of lines on this page, or None.

    Table rules, borders and underlines are straight and level, so what counts
    is curves and slanted lines, bars of different lengths, or a large number
    of level lines.
    """
    odd, level, filled = [], 0, []
    if len(page.read_contents() or b"") > 4_000_000:
        return (0.0, 0.0, 1.0, 1.0)  # a heavy CAD plot: too slow to go through
    words = None
    for d in page.get_cdrawings():
        slanted = False
        r = d["rect"]
        for it in d["items"]:
            if it[0] == "c":
                slanted = True
            elif it[0] == "l":
                (x0, y0), (x1, y1) = it[1], it[2]
                if abs(x1 - x0) > 1.5 and abs(y1 - y0) > 1.5:
                    slanted = True
                else:
                    level += 1
            else:
                level += 1
                if d.get("fill") and it[0] == "re":
                    filled.append(it[1])
        if not slanted or max(r[2] - r[0], r[3] - r[1]) < 4.5:  # a bullet point
            continue
        if r[3] - r[1] < 20:  # a rounded box behind a word is text styling
            if words is None:
                words = [((w[0] + w[2]) / 2, (w[1] + w[3]) / 2) for w in page.get_text("words")]
            if any(r[0] < x < r[2] and r[1] < y < r[3] for x, y in words):
                continue
        odd.append(r)
    big = [r for r in odd if max(r[2] - r[0], r[3] - r[1]) > 6]
    chart = bars([r for r in filled if min(r[2] - r[0], r[3] - r[1]) > 0.5])
    if len(big) >= 3 or len(odd) >= 25 or chart:
        x0, y0, x1, y1 = union((odd if len(big) >= 3 or len(odd) >= 25 else []) + chart)
    elif level > 400:
        return (0.0, 0.0, 1.0, 1.0)
    else:
        return None
    b = (max(x0 / W, 0), max(y0 / H, 0), min(x1 / W, 1), min(y1 / H, 1))
    return b if (b[2] - b[0]) * (b[3] - b[1]) > 0.01 else None


def pdf_pages(doc):
    """Per page: text, placed images as (box, id), line drawing box, comments."""
    rows = []
    for page in doc:
        if left() < 10:
            break
        page.remove_rotation()
        W, H = page.rect.width or 1, page.rect.height or 1
        x_, y_ = page.rect.x0, page.rect.y0
        imgs = []
        for im in page.get_image_info(xrefs=True):
            x0, y0, x1, y1 = im["bbox"]
            b = (max((x0 - x_) / W, 0), max((y0 - y_) / H, 0), min((x1 - x_) / W, 1), min((y1 - y_) / H, 1))
            if b[2] > b[0] and b[3] > b[1] and im["width"] > 8 and im["height"] > 8:
                imgs.append((b, im["xref"] or (im["width"], im["height"], im["size"])))
        said = []
        for a in page.annots() or []:
            c = (a.info.get("content") or "").strip()
            if c:
                said.append(f"[{a.type[1]} comment{' by ' + a.info['title'] if a.info.get('title') else ''}] {c}")
        for w in page.widgets() or []:
            if w.field_value not in (None, "", "Off"):
                said.append(f"[form field {w.field_name}] {w.field_value}")
        rows.append((page.get_text(), imgs, linework(page, W, H), said))
    return rows


def pdf_text(p, rel, rows):
    if not (have("pymupdf") or have("fitz")):
        return pdf_poppler(p, rel)
    doc = fitz_mod().open(p, filetype="pdf")
    if doc.needs_pass and not doc.authenticate(""):
        return None, {"note": "password protected, cannot be opened"}
    pages = pdf_pages(doc)
    # A small image repeated through the file is a logo or a title-block stamp.
    uses = collections.Counter(k for _, imgs, _, _ in pages for k in {i for _, i in imgs})
    area = lambda b: (b[2] - b[0]) * (b[3] - b[1])
    parts, scanned, pic_pages, pngs = [], [], [], []
    for i, (t, imgs, lines, said) in enumerate(pages):
        n, chars = i + 1, len(t.strip())
        real = [b for b, k in imgs if area(b) >= 0.005 and not (uses[k] >= 3 and uses[k] >= len(pages) / 2 and area(b) < 0.1)]
        cover = coverage(real) if real else 0
        garbled = chars >= SCAN_CHARS and (t.count("\ufffd") + sum("\ue000" <= c <= "\uf8ff" for c in t)) > chars * 0.15
        notes = []
        if garbled:
            notes.append(f"[the letters on this page did not come out as readable text; to read it as a picture: {see_cmd(p, n)}]")
        if chars < SCAN_CHARS and (cover >= 0.3 or (lines and not chars)):
            scanned.append(n)
            notes.append(f"[this page is a picture with no text layer; to see it: {see_cmd(p, n)}]")
        elif real or lines:
            cap = [c.strip()[:90] for c in CAPTION.findall(t)][:2]
            cap = f"; caption on this page: {' / '.join(cap)}" if cap else ""
            if real:
                box = union(real)
                full = cover > 0.8
                what = "the whole page is a picture; the text below may have been machine-read from it" if full else \
                    f"{len(real)} picture{'s' if len(real) > 1 else ''} on this page, {where(box)}, {max(1, round(cover * 100))}% of the page"
                notes.append(f"[{what}{cap}; to see it: {see_cmd(p, n, None if full else pad(box))}]")
            if lines:
                notes.append(f"[drawing or chart made of lines on this page, {where(lines)}{'' if real else cap}; to see it: {see_cmd(p, n)}]")
        elif not chars and not imgs:
            notes.append("[blank page]")
        if notes and notes[0] != "[blank page]":
            pic_pages.append(n)
        parts.append(f"\n[page {n}]\n" + "".join(x + "\n" for x in notes) + t + "".join("\n" + s for s in said))
    for n in scanned[:6]:  # ready to open, as the model needs all of these
        if left() < 60:
            break
        pngs.append(render(p, n, rel=rel))
    info = {"pages": len(doc), "scanned_pages": scanned, "page_images": pngs}
    if pic_pages:
        info["picture_pages"] = pic_pages
    if len(pages) < len(doc):
        info["note"] = f"out of time after page {len(pages)} of {len(doc)}: run python3 {OUT}/see.py text on it"
    try:
        for name in doc.embfile_names():
            save_member(name, doc.embfile_get(name), rel, rows, 1)
            parts.append(f"\n[attached file: {name}, converted separately]")
    except Exception:  # noqa: BLE001 - odd attachments are rare
        pass
    return "\n".join(parts), info


def pad(b, m=0.03):
    return (max(b[0] - m, 0), max(b[1] - m, 0), min(b[2] + m, 1), min(b[3] + m, 1))


def pdf_poppler(p, rel):
    """Without PyMuPDF: poppler gives the text and the list of placed images."""
    if not shutil.which("pdftotext"):
        return None, {"note": "no PDF reader is installed here (PyMuPDF or poppler)"}
    t = subprocess.run(["pdftotext", "-layout", p, "-"], capture_output=True, timeout=FILE_SEC).stdout.decode("utf-8", "replace")
    pages = t.split("\f")
    pages = pages[:-1] if len(pages) > 1 and not pages[-1].strip() else pages
    on = collections.defaultdict(list)
    if shutil.which("pdfimages"):
        for ln in subprocess.run(["pdfimages", "-list", p], capture_output=True, text=True, timeout=FILE_SEC).stdout.splitlines()[2:]:
            c = ln.split()
            if len(c) > 11 and c[2] == "image" and int(c[3]) > 60 and int(c[4]) > 60:
                on[int(c[0])].append(c[10])
    uses = collections.Counter(k for v in on.values() for k in set(v))
    parts, scanned, pics = [], [], []
    for i, s in enumerate(pages):
        n = i + 1
        real = [k for k in on[n] if not (uses[k] >= 3 and uses[k] >= len(pages) / 2 and len(s.strip()) >= SCAN_CHARS)]
        note = ""
        if len(s.strip()) < SCAN_CHARS and (real or not s.strip()):
            scanned.append(n)
            note = f"[this page has no text layer; to see it: {see_cmd(p, n)}]\n"
        elif real:
            note = f"[{len(real)} picture(s) on this page; to see it: {see_cmd(p, n)}]\n"
        if note:
            pics.append(n)
        parts.append(f"\n[page {n}]\n{note}{s}")
    info = {"pages": len(pages), "scanned_pages": scanned, "page_images": [render(p, n, rel=rel) for n in scanned[:6]],
            "note": "PyMuPDF is missing: drawings made of lines are not marked in this PDF"}
    if pics:
        info["picture_pages"] = pics
    return "\n".join(parts), info


# ---------- drawings and models ----------
def dxf_text(p):
    if not have("ezdxf"):
        return dxf_plain(p)
    import ezdxf
    from ezdxf import recover
    try:
        doc = ezdxf.readfile(p)
    except Exception:  # noqa: BLE001 - damaged files often still open this way
        doc, _ = recover.readfile(p)

    def words(e):
        k = e.dxftype()
        try:
            if k in ("MTEXT", "TEXT", "ATTRIB", "ATTDEF"):
                return e.plain_text()
            if k == "DIMENSION":
                m = e.get_measurement()
                m = f"{m:.6g}" if isinstance(m, (int, float)) else str(m)
                t = (e.dxf.get("text") or "").strip()
                return f"[dimension] {t.replace('<>', m) if t else m}" + (f" (measured {m})" if t and "<>" not in t else "")
            if k in ("MULTILEADER", "MLEADER"):
                return f"[leader] {e.get_mtext_content()}"
        except Exception:  # noqa: BLE001
            return None
        return None

    def at(e):
        for n in ("insert", "text_midpoint", "defpoint"):
            v = getattr(e.dxf, n, None) if e.dxf.hasattr(n) else None
            if v is not None:
                return f"({v[0]:.0f},{v[1]:.0f}) "
        return ""
    layers, out, blocks, count = set(), [], collections.Counter(), 0
    for lay in doc.layouts:
        rows = []
        for e in lay:
            layers.add(e.dxf.layer)
            w = words(e)
            if w and w.strip():
                rows.append(at(e) + w)
            elif e.dxftype() == "INSERT":
                blocks[e.dxf.name] += 1
                for a in getattr(e, "attribs", []):
                    rows.append(f"{at(e)}[{e.dxf.name}] {a.dxf.tag}={a.dxf.text}")
            elif e.dxftype() == "IMAGE" and e.image_def is not None:
                rows.append(f"{at(e)}[picture placed in the drawing: {e.image_def.dxf.filename}]")
        count += len(rows)
        if rows:
            out += ([] if lay.name == "Model" else [f"\n[sheet layout {lay.name}]"]) + rows
    if blocks:
        out.append("\n[blocks used: name x count, then the text inside]")
        for name, n in blocks.most_common(300):
            b = doc.blocks.get(name)
            inside = [w for w in (words(e) for e in b) if w] if b is not None else []
            xref = f" (external file {b.block.dxf.get('xref_path')})" if b is not None and b.block.dxf.get("xref_path") else ""
            out.append(f"{name} x{n}{xref}" + (": " + "; ".join(inside[:40]) if inside else ""))
    units = {1: "inches", 2: "feet", 4: "mm", 5: "cm", 6: "m"}.get(doc.header.get("$INSUNITS", 0), "not stated")
    head = (f"[to see this drawing: {see_cmd(p)}]\n[units: {units}]\n[layers] {', '.join(sorted(layers))}\n"
            f"[text entities: {count}; x,y in drawing units]\n")
    return head + "\n".join(out), {"layers": len(layers), "drawing": True}


def dxf_plain(p):
    with open(p, "rb") as f:
        t = decode(f.read())
    if t is None:
        return None, {"note": "binary DXF and ezdxf is not installed"}
    ls, out, kind, xy, s = t.splitlines(), [], "", {}, []
    for c, v in zip(ls[::2], ls[1::2]):
        c = c.strip()
        if c == "0":
            if kind in ("TEXT", "MTEXT", "ATTRIB", "DIMENSION") and s:
                out.append(f"({xy.get('10', '?')},{xy.get('20', '?')}) {''.join(s)}")
            kind, xy, s = v.strip(), {}, []
        elif c in ("10", "20"):
            xy.setdefault(c, v.strip().split(".")[0])
        elif c in ("1", "3"):
            s.append(v)
    return "\n".join(out), {"note": "ezdxf is missing: only the text of this drawing was read"}


def ifc_text(p):
    """An IFC building model is text, but far too long to read: summarise it."""
    line = re.compile(r"#(\d+)\s*=\s*(IFC\w+)\s*\((.*)\)\s*;", re.I | re.S)
    uni = lambda s: re.sub(r"\\X2\\([0-9A-F]+)\\X0\\", lambda m: bytes.fromhex(m.group(1)).decode("utf-16-be", "replace"), s)
    kinds, named, props, storeys, schema, buf = collections.Counter(), [], collections.Counter(), [], "?", ""
    with open(p, encoding="utf-8", errors="replace") as f:
        for raw in f:
            m = re.search(r"FILE_SCHEMA\s*\(\(\s*'([^']+)'", raw)
            schema = m.group(1) if m else schema
            buf += raw
            if not raw.rstrip().endswith(";"):
                continue
            m, buf = line.search(buf), ""
            if not m:
                continue
            i, k, a = m.group(1), m.group(2).upper(), m.group(3)
            kinds[k] += 1
            strs = [uni(s) for s in re.findall(r"'((?:[^']|'')*)'", a)]
            if k == "IFCPROPERTYSINGLEVALUE" and strs:
                v = re.search(r"IFC\w+\(('?)(.*?)\1\)", a)
                props[f"{strs[0]} = {uni(v.group(2)) if v else ''}"] += 1
            elif k == "IFCBUILDINGSTOREY":
                storeys.append(f"#{i} {' '.join(strs[1:2])} elevation {a.rsplit(',', 1)[-1]}")
            elif strs and re.fullmatch(r"[0-9A-Za-z_$]{22}", strs[0]) and not k.startswith(("IFCREL", "IFCPROPERTYSET", "IFCELEMENTQUANTITY")):
                named.append(f"#{i} {k} | {' | '.join(strs[1:4])} | {strs[0]}")
    tool = "ifcopenshell is installed here" if have("ifcopenshell") else "ifcopenshell is not installed; the file is plain text, so search it with grep"
    out = [f"[IFC model, schema {schema}; this is a summary, geometry is only in the original; {tool}]", "\n[storeys]", *storeys,
           "\n[how many of each]", *(f"{k} {n}" for k, n in kinds.most_common(120)),
           f"\n[named objects: {len(named)}; id, type, name, GlobalId]", *named[:5000],
           f"\n[properties: {len(props)} different; name = value x count]", *(f"{k} x{n}" for k, n in props.most_common(3000))]
    return "\n".join(out), {"note": "building model: summary only"}


def dwg_info(p, rel):
    for exe in ("dwg2dxf",):
        if shutil.which(exe):
            dst = page_file(rel, ".dxf")
            subprocess.run([exe, "-y", "-o", dst, p], capture_output=True, timeout=FILE_SEC)
            if os.path.exists(dst) and os.path.getsize(dst):
                return dxf_text(dst)
    with open(p, "rb") as f:
        d = f.read()
    info = {"note": f"AutoCAD drawing ({d[:6].decode('latin-1')}); no DWG reader is installed: use a DXF or PDF of the same sheet"}
    # AutoCAD keeps a small preview picture in the file.
    try:
        q = int.from_bytes(d[13:17], "little") + 16 + 4
        for k in range(d[q]):
            code, a, n = d[q + 1 + 9 * k], *(int.from_bytes(d[q + 2 + 9 * k + s:q + 6 + 9 * k + s], "little") for s in (0, 4))
            if code in (2, 6) and 0 < n <= len(d) - a:
                img = d[a:a + n]
                if code == 2:
                    bits = int.from_bytes(img[14:16], "little")
                    pal = (int.from_bytes(img[32:36], "little") or (1 << bits if bits <= 8 else 0)) * 4
                    img = b"BM" + (n + 14).to_bytes(4, "little") + b"\0\0\0\0" + (54 + pal).to_bytes(4, "little") + img
                from PIL import Image
                png = page_file(rel, "_preview.png")
                Image.open(io.BytesIO(img)).convert("RGB").save(png)
                info["page_images"] = [png]
                info["note"] += "; a small preview picture is listed"
                break
    except Exception:  # noqa: BLE001 - no preview
        pass
    return None, info


# ---------- images ----------
def image_info(p, rel):
    # TIFF, BMP and very large images are turned into PNG; every page of a
    # multi-page TIFF counts.
    info = {"image": True, "page_images": [p]}
    try:
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = None
        im = Image.open(p)
        info["size_px"] = list(im.size)
        n = getattr(im, "n_frames", 1)
        if im.format == "TIFF" and n > 1:
            info["page_images"] = [render(p, k + 1, rel=rel) for k in range(min(n, 20))]
            info["pages"] = n
        else:
            info["page_images"] = [viewable(p)]
        if max(im.size) > LONG_SIDE * 1.3:
            info["note"] = "large: crop it with see.py to read small print"
    except Exception:  # noqa: BLE001 - without pillow the path is still useful
        if os.path.splitext(p)[1].lower() not in VIEWABLE:
            info["note"] = "this image type cannot be shown here"
    return None, info


def render(p, page=1, crop=None, rel=None):
    """Saves one page of a file as a PNG the model can open; returns its path."""
    rel = rel or os.path.basename(p)
    cut = "_" + "-".join(f"{round(c * 100)}" for c in crop) if crop else ""
    dst = page_file(rel, f"_p{page}{cut}.png")
    ext = os.path.splitext(p)[1].lower()
    with open(p, "rb") as f:
        head = f.read(1024)
    pdf = b"%PDF-" in head
    if ext == ".dxf" or ext == ".dwg":
        import ezdxf
        from ezdxf import recover
        from ezdxf.addons.drawing import Frontend, RenderContext, config, layout, pymupdf as backend
        try:
            doc = ezdxf.readfile(p)
        except Exception:  # noqa: BLE001
            doc, _ = recover.readfile(p)
        lays = [doc.modelspace()] + [l for l in doc.layouts if l.name != "Model" and len(l)]
        out = backend.PyMuPdfBackend()
        cfg = config.Configuration(background_policy=config.BackgroundPolicy.WHITE, color_policy=config.ColorPolicy.BLACK)
        Frontend(RenderContext(doc), out, config=cfg).draw_layout(lays[page - 1])
        data = out.get_pdf_bytes(layout.Page(0, 0, layout.Units.mm, layout.Margins.all(5), max_width=1000, max_height=1000))
        src = fitz_mod().open(stream=data, filetype="pdf")
        page = 1
    elif pdf or ext == ".svg":
        if not (have("pymupdf") or have("fitz")):
            args = ["pdftoppm", "-png", "-singlefile", "-f", str(page), "-l", str(page), "-scale-to", str(LONG_SIDE * (3 if crop else 1))]
            subprocess.run(args + [p, dst[:-4]], check=True, capture_output=True, timeout=FILE_SEC)
            return render_image(dst, 1, crop, dst) if crop else dst
        src = fitz_mod().open(p) if ext == ".svg" else fitz_mod().open(p, filetype="pdf")
    elif is_zip(p) or head[:4] == b"\xd0\xcf\x11\xe0":  # an office file: show it as printed
        got = soffice(p, "pdf")
        if not got:
            raise RuntimeError("LibreOffice is not installed, so this file cannot be shown as pages; its pictures are listed in its text copy")
        return render(got, page, crop, rel)
    else:
        return render_image(p, page, crop, dst)
    pg = src[page - 1]
    pg.remove_rotation() if crop is None else None
    pg = src[page - 1]
    r = pg.rect
    box = r if crop is None else type(r)(r.x0 + r.width * crop[0], r.y0 + r.height * crop[1], r.x0 + r.width * crop[2], r.y0 + r.height * crop[3])
    z = min(LONG_SIDE / max(box.width, box.height, 1), 8)
    pg.get_pixmap(matrix=fitz_mod().Matrix(z, z), clip=box).save(dst)
    return dst


def render_image(p, page, crop, dst):
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    im = Image.open(p)
    im.seek(page - 1)
    im = im.convert("RGB")
    if crop:
        w, h = im.size
        im = im.crop((int(crop[0] * w), int(crop[1] * h), int(crop[2] * w), int(crop[3] * h)))
    if max(im.size) < 1000:
        k = min(3, 1500 // max(im.size) or 1)
        im = im.resize((im.width * k, im.height * k))
    im.thumbnail((LONG_SIDE, LONG_SIDE))
    im.save(dst)
    return dst


# ---------- containers: archives, e-mail ----------
def save_member(name, data, rel, rows, depth):
    """Writes one file taken out of another and converts it like any other."""
    global unpacked_bytes
    name = os.path.normpath((name or "unnamed").replace("\\", "/")).lstrip("/")
    if name.startswith("..") or unpacked_bytes + len(data) > MAX_UNPACK:
        return
    unpacked_bytes += len(data)
    dst = os.path.join(UNPACKED, *(d + "_files" for d in rel.split("/")), name)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(dst, "wb") as f:
        f.write(data)
    row = one_file(dst, f"{rel}/{name}", rows, depth)
    row["original"] = dst
    rows.append(row)


def archive(p, rel, rows, depth):
    """Names in an archive; its members are converted too. None: not an archive."""
    if zipfile.is_zipfile(p):
        with zipfile.ZipFile(p) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
            names = [i.filename for i in infos]
            if depth < 3:
                for i in infos[:MAX_MEMBERS]:
                    if i.flag_bits & 1:
                        return names, {"zip_members": len(names), "note": "password protected archive"}
                    if i.file_size + unpacked_bytes <= MAX_UNPACK:
                        save_member(i.filename, z.read(i), rel, rows, depth + 1)
    elif tarfile.is_tarfile(p):
        names = []
        with tarfile.open(p) as t:
            for i in t:
                if i.isfile():
                    names.append(i.name)
                    if depth < 3 and len(names) <= MAX_MEMBERS and i.size + unpacked_bytes <= MAX_UNPACK:
                        save_member(i.name, t.extractfile(i).read(), rel, rows, depth + 1)
    else:
        return None
    info = {"zip_members": len(names)}
    if len(names) > MAX_MEMBERS or depth >= 3:
        info["note"] = "not every file in this archive was unpacked"
    return names, info


def eml_text(p, rel, rows, depth):
    import email, mailbox
    from email import policy

    def one(m, rel):
        out = [f"{k}: {m[k]}" for k in ("From", "To", "Cc", "Date", "Subject") if m[k]] + [""]
        body = m.get_body(preferencelist=("plain", "html"))
        if body is not None:
            t = body.get_content()
            out.append(html_text(None, rel, t)[0] if body.get_content_type() == "text/html" else t)
        n = 0
        for a in m.walk():
            # Attachments were only named before. Pasted pictures count as well.
            if a is m or a is body or a.is_multipart() and a.get_content_type() != "message/rfc822":
                continue
            name, kind = a.get_filename(), a.get_content_type()
            if kind.startswith("text/") and not name:
                continue
            n += 1
            if kind == "message/rfc822":
                name, data = name or f"message{n}.eml", a.get_payload(0).as_bytes()
            else:
                name, data = name or f"part{n}.{kind.split('/')[-1]}", a.get_payload(decode=True) or b""
            if depth < 3:
                save_member(name, data, rel, rows, depth + 1)
            out.append(f"[attachment, converted separately: {rel}/{name}]")
        return "\n".join(out)
    if p.lower().endswith(".mbox"):
        box = mailbox.mbox(p, factory=lambda f: email.message_from_binary_file(f, policy=policy.default))
        msgs = [f"[message {i + 1}]\n" + one(m, f"{rel}/message{i + 1}") for i, m in enumerate(box)]
        return "\n\n".join(msgs), {"messages": len(msgs)}
    with open(p, "rb") as f:
        return one(email.message_from_binary_file(f, policy=policy.default), rel), {}


def old_office_text(p, rel, ext):
    # .xls/.doc/.ppt/.msg are old binary formats. LibreOffice reads the first
    # three properly, xlrd reads .xls; otherwise pull out the readable strings.
    if ext == ".xls" and have("xlrd"):
        try:
            import xlrd
            out = []
            for sh in xlrd.open_workbook(p).sheets():
                out.append(f"\n[sheet {sh.name}]")
                out += [" | ".join(str(c) for c in sh.row_values(r)) for r in range(sh.nrows)]
            return "\n".join(out), {"format": "xls"}
        except Exception:  # noqa: BLE001
            pass
    new = {".xls": ("xlsx", xlsx_text), ".doc": ("docx", docx_text), ".ppt": ("pptx", pptx_text)}.get(ext)
    got = soffice(p, new[0]) if new and os.path.getsize(p) > 2000 else None
    if got:
        return new[1](got, rel)
    with open(p, "rb") as f:
        data = f.read(20_000_000)
    runs = re.findall(rb"[\x20-\x7e\t]{6,}", data)
    runs += [m.decode("utf-16-le", "ignore").encode() for m in re.findall(rb"(?:[\x20-\x7e]\x00){6,}", data)]
    lines = dict.fromkeys(t for t in (r.decode("latin-1").strip() for r in runs) if re.search(r"[A-Za-z]{3}", t))
    if not lines:
        return None, {}
    return "\n".join(lines), {"rough": "strings from an old binary format: order and tables may be lost"}


def sqlite_text(p):
    db = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
    out = []
    for (name,) in db.execute("select name from sqlite_master where type='table'").fetchall():
        q = '"' + name.replace('"', '""') + '"'
        cur = db.execute(f"select * from {q} limit 2000")
        out.append(f"\n[table {name}: {db.execute(f'select count(*) from {q}').fetchone()[0]} rows]")
        out.append(" | ".join(d[0] for d in cur.description))
        out += [" | ".join("" if v is None else str(v)[:500] for v in r) for r in cur]
    return "\n".join(out), {"note": "database: first 2000 rows of each table"}


# ---------- one file ----------
def is_zip(p):
    with open(p, "rb") as f:
        return f.read(4) == b"PK\x03\x04"


def convert(p, rel, rows, depth):
    ext = os.path.splitext(p)[1].lower()
    with open(p, "rb") as f:
        head = f.read(4096)
    if head[:4] == b"PK\x03\x04" or ext in (".docx", ".xlsx", ".pptx", ".zip"):
        with zipfile.ZipFile(p) as z:
            names = set(z.namelist())
        if "word/document.xml" in names:
            return docx_text(p, rel)
        if "xl/workbook.xml" in names:
            return xlsx_text(p, rel)
        if any(n.startswith("ppt/slides/") for n in names):
            return pptx_text(p, rel)
        if "xl/workbook.bin" in names:
            got = soffice(p, "xlsx")
            return xlsx_text(got, rel) if got else (None, {"note": "binary workbook (.xlsb): LibreOffice is needed to read it"})
        if "[Content_Types].xml" in names or "content.xml" in names and "mimetype" in names:
            return other_office_text(p, rel)
    elif b"%PDF-" in head[:1024]:
        return pdf_text(p, rel, rows)
    elif head[:4] == b"\xd0\xcf\x11\xe0" or ext in (".xls", ".doc", ".msg", ".ppt") and b"\x00" in head:
        return old_office_text(p, rel, ext)
    elif head[:3] == b"\xff\xd8\xff" or head[:4] in (b"\x89PNG", b"GIF8", b"II*\0", b"MM\0*") or head[:2] == b"BM" and ext in (".bmp", ".dib", "") or head[8:12] == b"WEBP" or ext in (".emf", ".wmf"):
        return image_info(p, rel)
    elif head[:4] == b"AC10" and ext == ".dwg":
        return dwg_info(p, rel)
    elif head[:15] == b"SQLite format 3":
        return sqlite_text(p)
    elif ext == ".dxf":
        return dxf_text(p)
    elif ext in (".eml", ".mbox"):
        return eml_text(p, rel, rows, depth)
    elif ext == ".ifc" or b"FILE_SCHEMA" in head and b"IFC" in head:
        return ifc_text(p)
    elif ext in (".html", ".htm", ".mhtml", ".xhtml") or re.match(rb"\s*<(!doctype )?html", head, re.I):
        return html_text(p, rel)
    elif ext == ".svg":
        t, info = html_text(p, rel)
        return f"[to see this picture: {see_cmd(p)}]\n{t}", {**info, "pictures": 1}
    elif head[:2] == b"\x1f\x8b" and not tarfile.is_tarfile(p):
        import gzip
        with gzip.open(p) as f:
            save_member(re.sub(r"\.gz$", "", os.path.basename(p)), f.read(MAX_UNPACK // 4), rel, rows, depth + 1)
        return "[compressed file; its content is listed separately]", {}
    if ext == ".rtf" and head[:5] == b"{\\rtf":
        got = soffice(p, "docx")
        if got:
            return docx_text(got, rel)
    # Not a type named above: an archive, or text in some encoding, or neither.
    got = archive(p, rel, rows, depth) if head[:4] == b"PK\x03\x04" or b"\x00" in head or ext == ".tar" or head[:2] == b"\x1f\x8b" else None
    if got:
        return "\n".join(got[0]), got[1]
    t, info = plain_text(p)
    if t is None:
        info = {"note": "unknown binary format; first bytes " + head[:8].hex(" ")}
    return t, info


class Slow(Exception):
    pass


def alarm(*_):
    raise Slow(f"took over {FILE_SEC} s")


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
    if left() < 5:
        row["kind"] = "not converted"
        row["note"] = f"out of time: run python3 {OUT}/see.py text on it"
        return row
    if depth == 0:
        signal.alarm(FILE_SEC)
    try:
        text, info = convert(p, rel, rows, depth)
        row.update(info)
        if text is None:
            row["kind"] = "image" if info.get("image") else "binary"
            row.pop("image", None)
        else:
            text = text.encode("utf-8", "replace").decode("utf-8")
            if len(text) > MAX_TEXT:
                row.setdefault("note", f"text copy cut at {MAX_TEXT:,} of {len(text):,} characters")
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
    except Slow as e:
        if depth:
            raise
        row["kind"] = "error"
        row["error"] = str(e)
    except Exception as e:  # noqa: BLE001 - report and continue
        row["kind"] = "error"
        row["error"] = f"{type(e).__name__}: {e}"[:200]
    finally:
        if depth == 0:
            signal.alarm(0)
    return row


def rev_key(rev):
    return (0, int(rev)) if rev.isdigit() else (1, rev)


def mark_versions(rows):
    # Same document in several revisions: mark all but the highest as older.
    groups = {}
    for row in rows:
        stem, ext = os.path.splitext(os.path.basename(row["path"]))
        stem = FLAG.sub("", REV.sub("", stem)).strip("_- ").lower()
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
                # Plan.dwg beside Plan.pdf is one sheet in two formats, not an
                # old version: only a lower or missing revision makes it older.
                if r is not best and (r.get("rev", "") != best.get("rev", "") or best.get("flag") != r.get("flag")):
                    r.setdefault("flag", "older version")


def convert_folder(root):
    signal.signal(signal.SIGALRM, alarm)
    for d in (TEXT, PAGES, UNPACKED):
        os.makedirs(d, exist_ok=True)
    shutil.copyfile(os.path.abspath(__file__), os.path.join(OUT, "see.py"))
    rows = []
    for dirpath, dirnames, files in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            p = os.path.join(dirpath, name)
            if os.path.isfile(p):
                rows.append(one_file(p, os.path.relpath(p, root), rows))
    mark_versions(rows)
    with open(os.path.join(OUT, "inventory.json"), "w") as f:
        json.dump(rows, f)
    # The evaluator cuts a command's output at 100 KB, which broke this JSON
    # and lost the whole inventory; a long one is read from the file instead.
    line = json.dumps(rows)
    print(line if len(line) < 80_000 else json.dumps({"inventory": os.path.join(OUT, "inventory.json")}))


def main():
    global OUT, TEXT, PAGES, UNPACKED
    args = sys.argv[1:]
    here = os.path.dirname(os.path.abspath(__file__))
    if args[0] in ("see", "text"):
        if os.path.basename(__file__) == "see.py":
            OUT = here
        elif args[0] == "text" or not os.path.isdir(OUT):
            # A copy of the model's own memo among the project's text copies
            # would make every value in it look sourced (replay of trials 5 to 7).
            OUT = tempfile.mkdtemp(prefix="ple_notes_")
    elif len(args) > 1:
        OUT = args[1]
    TEXT, PAGES, UNPACKED = (os.path.join(OUT, d) for d in ("text", "pages", "unpacked"))
    if args[0] == "see":
        crop = tuple(float(x) for x in args[3].split(",")) if len(args) > 3 else None
        try:
            print("saved; open it with the read tool:", render(os.path.abspath(args[1]), int(args[2]) if len(args) > 2 else 1, crop))
        except Exception as e:  # noqa: BLE001
            sys.exit(f"could not make a picture: {type(e).__name__}: {e}")
    elif args[0] == "text":
        signal.signal(signal.SIGALRM, alarm)
        rows = []
        row = one_file(os.path.abspath(args[1]), "single/" + os.path.basename(args[1]), rows)
        print(open(row["text"]).read() if row.get("text") else json.dumps(row))
    else:
        convert_folder(args[0])


if __name__ == "__main__":
    main()

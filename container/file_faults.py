# SPDX-License-Identifier: Apache-2.0
"""Is a file what its name says, and does it hold anything?"""
import io
import json
import re
import zipfile

MAKE_WITH = {
    ".xlsx": "openpyxl (or pandas to_excel)", ".docx": "python-docx",
    ".pptx": "python-pptx", ".zip": "zipfile or the zip command",
}
# A cell with a formula and no stored result, as a script writes it.
UNSAVED_FORMULA = re.compile(
    r"<c [^>]*>\s*<f>[^<]*</f>\s*(?:<v>\s*</v>\s*)?</c>|<c [^>]*>\s*<f>[^<]*</f>\s*<v/>")
SHORTEST_TEXT = 300  # characters of a finished write-up


def nothing_in(value):
    """True for null, "" and collections of these. Zero and false are answers."""
    if isinstance(value, dict):
        return all(nothing_in(v) for v in value.values())
    if isinstance(value, list):
        return all(nothing_in(v) for v in value)
    return value is None or value == ""


def _table(data):
    rows = [r for r in data.decode("utf8", "ignore").splitlines() if r.strip(" ,;\t")]
    return "has a header but no data rows" if len(rows) < 2 else None


def _json(data):
    try:
        value = json.loads(data.decode("utf-8-sig", "ignore"))
    except ValueError as e:
        return "is not valid JSON (%s)" % str(e)[:80]
    return "holds only empty values" if nothing_in(value) else None


def _pdf(data):
    if not data.lstrip()[:5].startswith(b"%PDF"):
        return "is not a real PDF (it does not start with %PDF): write it with a PDF library, not as plain text"
    return None


def _dxf(data):
    head = data[:4000].decode("utf8", "ignore")
    if data.startswith(b"AutoCAD Binary DXF"):
        return None
    if not re.search(r"^\s*0\s*\r?\n\s*SECTION\s*$", head, re.M):
        return "is not a real DXF drawing (no SECTION header): write it with ezdxf, not as plain text"
    try:
        import ezdxf
        ezdxf.read(io.StringIO(data.decode("utf8", "ignore")))
    except ImportError:
        pass
    except Exception as e:  # ezdxf raises many types
        return "is a DXF that ezdxf cannot read (%s)" % str(e)[:80]
    return None


def _ifc(data):
    if not data.lstrip()[:13].startswith(b"ISO-10303-21;"):
        return "is not a real IFC file (it does not start with ISO-10303-21;): write it with ifcopenshell"
    if b"END-ISO-10303-21" not in data[-2000:]:
        return "is cut off: an IFC file ends with END-ISO-10303-21;"
    return None


def _python(data):
    try:
        compile(data, "script", "exec", dont_inherit=True)
    except (SyntaxError, ValueError) as e:
        return "does not run: %s at line %s" % (getattr(e, "msg", e), getattr(e, "lineno", "?"))
    return None


def _workbook(z):
    sheets = [n for n in z.namelist() if n.startswith("xl/worksheets/") and n.endswith(".xml")]
    xml = [z.read(n).decode("utf8", "ignore") for n in sheets]
    if sheets and max(len(re.findall(r"<row[ >]", x)) for x in xml) < 2:
        return "has a header but no data rows in any sheet"
    formulas = sum(len(UNSAVED_FORMULA.findall(x)) for x in xml)
    if formulas:
        return ("has %d formula cell(s) with no saved value: a reader that loads values sees them as blank. "
                "Write the computed numbers as values" % formulas)
    return None


def _package(data, ext):
    """Office files and zips, which are all zip archives."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        damaged = z.testzip()
    except Exception:  # zipfile raises many types on damaged data
        start = data[:2000]
        if sum(32 <= b < 127 or b in (9, 10, 13) for b in start) > 0.95 * len(start):
            return ("is not a valid %s file: it is plain text with a %s name, so a reader cannot open it. "
                    "Write it with %s" % (ext[1:], ext, MAKE_WITH[ext]))
        return "is not a valid %s file (cannot be opened)" % ext[1:]
    if damaged:
        return "is a damaged archive (%s)" % damaged
    part = {".xlsx": "xl/workbook.xml", ".docx": "word/document.xml", ".pptx": "ppt/presentation.xml"}.get(ext)
    if part and part not in z.namelist():
        return "is not a valid %s file (it has no %s inside)" % (ext[1:], part)
    if ext == ".xlsx":
        return _workbook(z)
    if ext == ".zip":
        members = [i for i in z.infolist() if not i.is_dir()]
        if not members:
            return "is an empty archive"
        inner = []
        for info in members[:200]:
            if info.file_size < 50_000_000:
                problem = fault(info.filename, z.read(info))
                if problem:
                    inner.append("%s %s" % (info.filename, problem))
        if inner:
            return "contains: " + "; ".join(inner[:5])
    return None


CHECKS = {".csv": _table, ".tsv": _table, ".json": _json, ".pdf": _pdf, ".dxf": _dxf, ".ifc": _ifc, ".py": _python}
EXTENSIONS = tuple(CHECKS) + tuple(MAKE_WITH) + (".md", ".txt", ".html")


def extension(name):
    m = re.search(r"\.[A-Za-z0-9]{1,5}$", name)
    return m.group(0).lower() if m else ""


def fault(name, data):
    """What is wrong with the file, as the end of a sentence, or None."""
    if not data:
        # An empty __init__.py is how Python marks a package.
        return None if name.endswith("__init__.py") else "is empty (0 bytes)"
    ext = extension(name)
    if ext in CHECKS:
        return CHECKS[ext](data)
    return _package(data, ext) if ext in MAKE_WITH else None


def too_short(name, text):
    """For a write-up that the model calls finished. `text` is its plain text."""
    if extension(name) in (".md", ".txt", ".docx") and len(re.sub(r"\s+", " ", text).strip()) < SHORTEST_TEXT:
        return "is under 300 characters, too short to be the finished write-up"
    return None

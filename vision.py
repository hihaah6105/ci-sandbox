"""
vision.py - when to look at a page instead of reading its text, and how.

Two problems this solves, both previously silent failures.

1. Scanned PDFs. `pdftotext` on an image-only PDF returns whitespace, and the
   harness hands that to the model as though the document were blank. The model
   concludes there is nothing there and moves on. Reading nothing is survivable;
   not knowing you read nothing is not.

2. Drawings. `pdftotext -layout` on a structural sheet returns labels with the
   geometry discarded: a dimension survives, the line it dimensions does not; a
   detail callout survives, what it points at does not. For a roof deck or a
   clash-free routing task, the answer can live only in the geometry.

The rule is deliberately not "look at everything". Images cost tokens, and this
harness exists to argue that most tokens agents spend are wasted. So a page is
rendered only when text extraction has demonstrably failed, or when the brief
names a specific sheet, and never more than a fixed budget per task.

No third-party imports. Rendering shells out to pdftoppm or soffice, both of
which the step-0 capability probe already looks for.
"""
from __future__ import annotations

import base64
import os
import re

# A text layer this thin means the page is a picture of a document.
EMPTY_CHARS_PER_PAGE = 25
THIN_CHARS_PER_PAGE = 120

MAX_PAGES_PER_TASK = int(os.environ.get("PLE_VISION_PAGES", "6"))
MAX_PAGES_PER_FILE = int(os.environ.get("PLE_VISION_PAGES_PER_FILE", "3"))
RENDER_DPI = int(os.environ.get("PLE_VISION_DPI", "110"))
MAX_IMAGE_BYTES = int(os.environ.get("PLE_VISION_MAX_BYTES", "4000000"))

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp",
             # Scanned drawing sets are routinely TIFF. The API takes only
             # png/jpeg/gif/webp, so these go through soffice to PNG rather
             # than straight to the model.
             ".tif", ".tiff", ".bmp")
RENDERABLE = (".pdf", ".docx", ".xlsx", ".pptx", ".odt")
# Sheet references the brief may name: L-4, C-9, S-101, A-2.
SHEET_REF = re.compile(r"\b([A-Z]{1,2})-?(\d{1,3})\b")


def text_health(text, pages=1):
    """How well did text extraction go? -> {chars, pages, per_page, verdict}."""
    chars = len((text or "").strip())
    pages = max(int(pages or 1), 1)
    per_page = chars / pages
    if per_page < EMPTY_CHARS_PER_PAGE:
        verdict = "empty"
    elif per_page < THIN_CHARS_PER_PAGE:
        verdict = "thin"
    else:
        verdict = "ok"
    return {"chars": chars, "pages": pages, "per_page": round(per_page, 1), "verdict": verdict}


def diagnose(path, text, pages=1):
    """A sentence for the model when extraction looks like it failed, else ''.

    This is the part that must be automatic. A model shown an empty string has
    no way to tell "this page is blank" from "this PDF has no text layer".
    """
    if not str(path).lower().endswith(".pdf"):
        return ""
    h = text_health(text, pages)
    if h["verdict"] == "ok":
        return ""
    how = ("has no text layer - it is a scan or a pure drawing"
           if h["verdict"] == "empty" else
           "yielded very little text, so it is probably a drawing sheet")
    return (f"NOTE: {path} {how} ({h['chars']} characters over {h['pages']} page(s), "
            f"{h['per_page']} per page). Extracting its text again will return the "
            f"same nothing. Use look_at_page to see it.")


def sheet_refs(brief):
    """Sheet or detail identifiers named in the brief, e.g. {'L-4', 'C-9'}."""
    out = set()
    for m in SHEET_REF.finditer(str(brief or "")):
        letters, num = m.group(1), m.group(2)
        if letters.upper() in ("US", "NO", "ID", "OK", "AM", "PM"):
            continue
        out.add(f"{letters.upper()}-{int(num)}")
    return out


def should_look(path, text=None, pages=1, brief="", used=0, used_for_file=0):
    """Decide whether rendering this document is justified. -> (bool, reason)."""
    p = str(path or "")
    ext = os.path.splitext(p)[1].lower()
    if used >= MAX_PAGES_PER_TASK:
        return False, (f"vision budget spent ({used}/{MAX_PAGES_PER_TASK} pages this task). "
                       "Work from the text you already have.")
    if used_for_file >= MAX_PAGES_PER_FILE:
        return False, f"already looked at {used_for_file} pages of this file"
    if ext in IMAGE_EXT:
        return True, "it is an image"
    if ext not in RENDERABLE:
        return False, f"{ext or 'that'} is not a page-based document; read it as text"
    if text is not None and text_health(text, pages)["verdict"] in ("empty", "thin"):
        return True, "text extraction returned almost nothing, so the text layer is missing"
    refs = sheet_refs(brief)
    if refs and any(r.replace("-", "") in p.upper().replace("-", "").replace("_", "")
                    for r in refs):
        return True, f"the brief names a sheet in this document ({', '.join(sorted(refs))})"
    return False, ("its text extracted cleanly; read that instead. Looking is for scans, "
                   "drawings, and sheets the brief names.")


def render_command(path, page, out_dir):
    """Shell command rendering one 1-based page to PNG, or None if unsupported.

    Returns (command, expected_png_path).
    """
    p = str(path)
    ext = os.path.splitext(p)[1].lower()
    page = max(int(page or 1), 1)
    stem = os.path.join(out_dir, f"page{page}")
    if ext == ".pdf":
        return (f'mkdir -p {_q(out_dir)} && pdftoppm -png -r {RENDER_DPI} '
                f'-f {page} -l {page} -singlefile {_q(p)} {_q(stem)}',
                stem + ".png")
    if ext in IMAGE_EXT:
        # A photo or a scanned sheet dropped into the corpus is already a page.
        # Without this, look_at_page refused it as "not page-based" and the only
        # other route was read_file, which returns mojibake - so a nameplate
        # photo or a marked-up scan was unreadable by any tool we offer.
        # PNG and JPEG go straight through; the rest are normalised by soffice's
        # converter, which handles them as images.
        if ext in (".png", ".jpg", ".jpeg"):
            return (f'test -f {_q(p)}', p)
        return (f'mkdir -p {_q(out_dir)} && soffice --headless --convert-to png '
                f'--outdir {_q(out_dir)} {_q(p)} >/dev/null 2>&1',
                os.path.join(out_dir, os.path.splitext(os.path.basename(p))[0] + ".png"))
    if ext in RENDERABLE:
        pdf = os.path.join(out_dir, os.path.splitext(os.path.basename(p))[0] + ".pdf")
        return (f'mkdir -p {_q(out_dir)} && soffice --headless --convert-to pdf '
                f'--outdir {_q(out_dir)} {_q(p)} >/dev/null 2>&1 && '
                f'pdftoppm -png -r {RENDER_DPI} -f {page} -l {page} -singlefile '
                f'{_q(pdf)} {_q(stem)}',
                stem + ".png")
    return None, None


def _q(s):
    return "'" + str(s).replace("'", "'\\''") + "'"


def media_type(path):
    ext = os.path.splitext(str(path))[1].lower()
    return {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
            ".gif": "image/gif", ".webp": "image/webp"}.get(ext, "image/png")


def to_block(blob, path="x.png"):
    """Wire-format-neutral image part, or (None, reason) if it cannot be sent."""
    if not blob:
        return None, "the render produced no bytes"
    if len(blob) > MAX_IMAGE_BYTES:
        return None, (f"the rendered page is {len(blob) // 1000} kB, over the "
                      f"{MAX_IMAGE_BYTES // 1000} kB limit; re-render at a lower dpi")
    return ({"type": "image",
             "media_type": media_type(path),
             "b64": base64.b64encode(blob).decode("ascii")}, None)

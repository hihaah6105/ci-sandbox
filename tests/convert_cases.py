"""Hard samples of every file type, checked against known answers.

Usage: python3 tests/convert_cases.py [path/to/convert.py]
Everything here is invented test data. No model, no network. Needs pymupdf,
python-docx, openpyxl, python-pptx, ezdxf and pillow to build the samples.
"""
import io, json, os, shutil, sqlite3, subprocess, sys, tarfile, tempfile, zipfile
from email.message import EmailMessage

import docx, ezdxf, openpyxl, pptx, pymupdf
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from openpyxl.chart import BarChart, Reference
from openpyxl.comments import Comment
from openpyxl.drawing.image import Image as XImage
from PIL import Image, ImageDraw
from pptx.util import Inches

HERE = os.path.dirname(os.path.abspath(__file__))
CONVERT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "container", "convert.py"))
ROOT = tempfile.mkdtemp(prefix="ple_types_")
T, OUT = ROOT + "/task", ROOT + "/notes"
os.makedirs(T)
LONG = "The contractor shall verify all dimensions on site before ordering material. " * 3
fails = 0


def ok(name, cond, got=""):
    global fails
    fails += not cond
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"   got: {str(got)[:300]}"))


def picture(text="PUMP CURVE", size=(600, 300), fmt="PNG", color="white"):
    im = Image.new("RGB", size, color)
    ImageDraw.Draw(im).text((20, 20), text, fill="black")
    b = io.BytesIO()
    im.save(b, fmt)
    return b.getvalue()


def write(name, data):
    path = os.path.join(T, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data if isinstance(data, bytes) else data.encode())
    return path


def body(page, lines=40):
    for i in range(lines):
        page.insert_text((60, 90 + 14 * i), LONG[:95], fontsize=9)


# ---------- samples ----------
pdf = pymupdf.open()
logo, photo = picture("LOGO", (80, 40), color="gray"), picture()
kinds = ["text and picture", "short text only", "blank", "text only", "table", "line chart", "scan", "scan in strips", "scan with text layer", "comment", "small picture", "bar chart", "text with rounded boxes", "table with shaded cells"]
for k in kinds:
    pg = pdf.new_page()
    if k not in ("blank", "scan", "scan in strips", "scan with text layer"):
        pg.insert_image(pymupdf.Rect(500, 20, 560, 50), stream=logo)
    if k == "text and picture":
        body(pg)
        pg.insert_text((60, 700), "Figure 3 Pump curve at 1480 rpm", fontsize=9)
        pg.insert_image(pymupdf.Rect(330, 420, 560, 560), stream=photo)
    elif k == "short text only":
        pg.insert_text((72, 90), "Appendix B")
    elif k == "text only":
        body(pg)
    elif k == "table":
        for i in range(21):
            pg.draw_line((60, 100 + 20 * i), (540, 100 + 20 * i))
        for j in range(7):
            pg.draw_line((60 + 80 * j, 100), (60 + 80 * j, 500))
        for i in range(20):
            for j in range(6):
                pg.insert_text((64 + 80 * j, 114 + 20 * i), f"{i * j}.5 kW", fontsize=8)
    elif k == "line chart":
        body(pg, 10)
        pts = [(100 + 20 * i, 600 - 0.9 * i * i) for i in range(20)]
        for a, b in zip(pts, pts[1:]):
            pg.draw_line(a, b)
    elif k == "scan":
        pg.insert_image(pg.rect, stream=picture("scanned permit", (850, 1100)))
    elif k == "scan in strips":
        for i in range(11):
            pg.insert_image(pymupdf.Rect(0, 72 * i, 612, 72 * i + 72), stream=picture(f"strip {i}", (850, 100)))
    elif k == "scan with text layer":
        pg.insert_image(pg.rect, stream=picture("old spec", (850, 1101)))
        for i in range(20):
            pg.insert_text((60, 90 + 14 * i), LONG[:90], fontsize=9, render_mode=3)
    elif k == "comment":
        body(pg, 5)
        pg.add_text_annot((300, 300), "Reviewer: change W12x26 to W14x30")
    elif k == "small picture":
        body(pg)
        pg.insert_image(pymupdf.Rect(60, 660, 160, 720), stream=picture("DETAIL 5", (300, 180)))
    elif k == "bar chart":
        body(pg, 10)
        for i in range(9):
            pg.draw_rect(pymupdf.Rect(100 + 30 * i, 600 - 15 * i, 120 + 30 * i, 620), fill=(0, 0, 1), color=None)
    elif k == "text with rounded boxes":
        body(pg)
        for i in range(8):
            pg.draw_rect(pymupdf.Rect(60, 81 + 28 * i, 140, 93 + 28 * i), radius=0.3, color=(.8, .8, .8))
    elif k == "table with shaded cells":
        for i in range(12):
            for j, w in enumerate((60, 100, 80, 140)):
                x = 60 + sum((60, 100, 80, 140)[:j])
                pg.draw_rect(pymupdf.Rect(x, 100 + 20 * i, x + w, 118 + 20 * i), fill=(.9, .9, .9), color=None)
                pg.insert_text((x + 4, 114 + 20 * i), f"{i * j}", fontsize=8)
pdf.embfile_add("loads.csv", b"tag,kW\nP-9,77\n")
pdf.save(os.path.join(T, "mixed.pdf"))
WANT = [1, 6, 7, 8, 9, 11, 12]  # pages that hold a picture or drawing; the others hold none

locked = pymupdf.open()
locked.new_page().insert_text((72, 72), "secret")
locked.save(os.path.join(T, "locked.pdf"), encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")

d = docx.Document()
num = d.part.numbering_part.element
absn = OxmlElement("w:abstractNum")
absn.set(qn("w:abstractNumId"), "90")
for lv, text in ((0, "%1."), (1, "%1.%2")):
    l = OxmlElement("w:lvl")
    l.set(qn("w:ilvl"), str(lv))
    for t, v in (("w:start", "1"), ("w:numFmt", "decimal"), ("w:lvlText", text)):
        e = OxmlElement(t)
        e.set(qn("w:val"), v)
        l.append(e)
    absn.append(l)
num.insert(0, absn)
n = OxmlElement("w:num")
n.set(qn("w:numId"), "90")
a = OxmlElement("w:abstractNumId")
a.set(qn("w:val"), "90")
n.append(a)
num.append(n)


def clause(text, lvl):
    ppr = d.add_paragraph(text)._p.get_or_add_pPr()
    np = OxmlElement("w:numPr")
    for t, v in (("w:ilvl", lvl), ("w:numId", 90)):
        e = OxmlElement(t)
        e.set(qn("w:val"), str(v))
        np.append(e)
    ppr.append(np)


clause("General", 0)
clause("Products", 0)
clause("Pipe class shall be K9.", 1)
clause("Joints shall be restrained.", 1)
tb = d.add_table(rows=1, cols=2)
tb.cell(0, 0).text, tb.cell(0, 1).text = "DN", "300"
d.add_paragraph("After the table.")
d.add_picture(io.BytesIO(photo), width=docx.shared.Inches(3))
d.sections[0].header.paragraphs[0].text = "Document 4210-SP-01 Rev C"
d.save(os.path.join(T, "spec.docx"))
shutil.copy(os.path.join(T, "spec.docx"), os.path.join(T, "spec_without_extension"))

wb = openpyxl.Workbook()
ws = wb.active
ws.title = "Loads"
for r in (["Tag", "kW"], ["P-1", 28], ["P-2", 31]):
    ws.append(r)
ws["B3"].comment = Comment("Vendor confirmed 33 kW", "Eng")
ws.add_image(XImage(io.BytesIO(photo)), "D5")
ch = BarChart()
ch.title = "Demand"
ch.add_data(Reference(ws, min_col=2, min_row=1, max_row=3), titles_from_data=True)
ws.add_chart(ch, "D25")
h = wb.create_sheet("Old basis")
h.append(["Design flow", 40])
h.sheet_state = "hidden"
wb.save(os.path.join(T, "loads.xlsx"))
src, dst = zipfile.ZipFile(os.path.join(T, "loads.xlsx")), zipfile.ZipFile(os.path.join(T, "wrong_size.xlsx"), "w")
for i in src.infolist():
    data = src.read(i)
    dst.writestr(i, data.replace(b'<dimension ref="A1:B3"', b'<dimension ref="A1"') if i.filename.endswith("sheet1.xml") else data)
dst.close()

pr = pptx.Presentation()
s = pr.slides.add_slide(pr.slide_layouts[5])
s.shapes.title.text = "Shutdown plan"
s.shapes.add_picture(io.BytesIO(photo), Inches(1), Inches(2))
t = s.shapes.add_table(1, 2, Inches(1), Inches(5), Inches(4), Inches(1)).table
t.cell(0, 0).text, t.cell(0, 1).text = "Window", "4 hours"
s.notes_slide.notes_text_frame.text = "Utility has not agreed yet"
pr.save(os.path.join(T, "kickoff.pptx"))

m = EmailMessage()
m["From"], m["To"], m["Subject"] = "utility@example.com", "eng@example.com", "Relay settings"
m.set_content("See attached. The limit is 20 A.")
m.add_attachment(b"tag,pickup\nR-1,18.5\n", maintype="text", subtype="csv", filename="settings.csv")
m.add_attachment(photo, maintype="image", subtype="png", filename="oneline.png")
write("mail/relay.eml", m.as_bytes())
write("mail/thread.mbox", b"From a@b Mon Jan  1 00:00:00 2026\n" + m.as_bytes() + b"\n\nFrom a@b Mon Jan  1 00:00:01 2026\nSubject: Second\n\nOutage moved to 6 June.\n")

write("model.ifc", """ISO-10303-21;
HEADER;
FILE_SCHEMA(('IFC4'));
ENDSEC;
DATA;
#5=IFCBUILDINGSTOREY('0aaaaaaaaaaaaaaaaaaaaa',#2,'Level 1',$,$,#9,$,$,.ELEMENT.,4.5);
#12=IFCPUMP('1bbbbbbbbbbbbbbbbbbbbb',#2,'P-101 duty pump',$,$,#8,#7,'TAG-101',.ENDSUCTION.);
#13=IFCPROPERTYSINGLEVALUE('RatedFlow',$,IFCREAL(55.),$);
ENDSEC;
END-ISO-10303-21;
""")
write("portal/index.html", "<html><head><script>var x=" + "1+" * 400 + "1</script><title>Portal</title></head><body><h1>Cable prices</h1><table><tr><td>4 AWG</td><td>$3.20</td></tr></table><img src='map.png' alt='site map'></body></html>")
write("latin.csv", "Temp;40 °C ± 2\n".encode("cp1252"))
write("utf16.txt", "Bearing capacity 150 kPa".encode("utf-16"))
write("solver.inp", "*MATERIAL, NAME=S355\n")
write("probe.cc", "int main() { return 42; }\n")
write("readme", "Read the addendum first.\n")
write("blob.xyz", bytes(range(256)) * 20)
tiff = io.BytesIO()
ims = [Image.open(io.BytesIO(picture(f"sheet {i}"))) for i in range(3)]
ims[0].save(tiff, "TIFF", save_all=True, append_images=ims[1:])
write("scans.tif", tiff.getvalue())
write("diagram.gif", picture("one line", fmt="GIF"))
write("wrongly_named.txt", picture("a png"))
write("plan.svg", '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"><line x1="0" y1="0" x2="200" y2="100" stroke="black"/><text x="10" y="50">VALVE V-7</text></svg>')
buf = io.BytesIO()
with tarfile.open(fileobj=buf, mode="w:gz") as tf:
    ti = tarfile.TarInfo("inner/note.txt")
    ti.size = 21
    tf.addfile(ti, io.BytesIO(b"Slump limit is 100 mm"))
write("bundle.tar.gz", buf.getvalue())
db = sqlite3.connect(os.path.join(T, "assets.db"))
db.execute("create table pumps(tag, kw)")
db.execute("insert into pumps values('P-7', 45)")
db.commit()
db.close()

dx = ezdxf.new(setup=True)
dx.header["$INSUNITS"] = 4
ms = dx.modelspace()
ms.add_text("PUMP P-1", dxfattribs={"insert": (100, 200)})
ms.add_line((0, 0), (500, 300))
ms.add_linear_dim(base=(0, -20), p1=(0, 0), p2=(500, 0)).render()
dx.blocks.new("VALVE").add_text("NC")
ms.add_blockref("VALVE", (50, 50))
dx.layout("Layout1").add_text("DRAWING M-101 REV D", dxfattribs={"insert": (10, 10)})
dx.saveas(os.path.join(T, "plan.dxf"))
shutil.copy(os.path.join(T, "plan.dxf"), os.path.join(T, "plan2.dxf"))
os.makedirs(T + "/cad")
write("cad/M-5.dwg", b"AC1032" + bytes(200))
write("cad/M-5.txt", "same sheet")
write("sim/output/results.csv", "t,T\n1,500\n")


def run(env=None, root=T, out=OUT):
    r = subprocess.run([sys.executable, "-W", "ignore", CONVERT, root, out], capture_output=True, text=True, env=env)
    last = json.loads(r.stdout.strip().splitlines()[-1]) if r.stdout.strip() else []
    rows = last if isinstance(last, list) else json.load(open(last["inventory"]))
    return {x["path"]: x for x in rows}, r


rows, res = run()


def text(name, rows=rows):
    p = rows.get(name, {}).get("text")
    return open(p, encoding="utf-8").read() if p else ""


print("== PDF pictures")
mixed = text("mixed.pdf")
pages = ["[page" + x for x in mixed.split("\n[page")[1:]]
r = rows.get("mixed.pdf", {})
found = r.get("picture_pages", r.get("scanned_pages", []))
for i, k in enumerate(kinds):
    ok(f"page {i + 1} ({k}): {'picture found' if i + 1 in WANT else 'no picture claimed'}", (i + 1 in found) == (i + 1 in WANT), found)
ok("the text says where the picture is, with its caption", "middle right" in pages[0] and "Figure 3 Pump curve" in pages[0].split("The contractor")[0], pages[0][:300])
ok("a logo on many pages is not reported", "picture" not in pages[3], pages[3][:200])
ok("scans are listed as scans, blank pages are not", r.get("scanned_pages") == [7, 8], r.get("scanned_pages"))
ok("a scan with a machine-read text layer says so", "machine-read" in pages[8], pages[8][:200])
ok("reviewer's comment inside the PDF is read", "W14x30" in mixed)
ok("file attached inside the PDF is read", any("P-9,77" in text(k) for k in rows if k.startswith("mixed.pdf/")))
ok("a password-protected PDF is reported", "password" in json.dumps(rows.get("locked.pdf", {})), rows.get("locked.pdf"))

print("== Office files")
s = text("spec.docx")
ok("Word clause numbers (stored as settings) are shown", "2.2 Joints shall be restrained" in s, s)
ok("Word table stays between its paragraphs", -1 < s.find("300") < s.find("After the table"), s)
ok("Word header is read", "4210-SP-01 Rev C" in s)
ok("Word picture is marked and can be opened", "[picture 1: open " in s and os.path.exists(rows["spec.docx"].get("page_images", ["/nope"])[0]))
ok("a Word file without an extension is recognised", "K9" in text("spec_without_extension"), rows.get("spec_without_extension"))
s = text("loads.xlsx")
ok("Excel cells", "P-2 | 31" in s)
ok("Excel cell comment", "Vendor confirmed 33 kW" in s)
ok("Excel picture is marked with its place", "[picture on Loads, near column 4, row 5" in s, s)
ok("Excel chart title and series", "Demand" in s and "series" in s, s)
ok("hidden sheet is named", rows["loads.xlsx"].get("hidden_sheets") == ["Old basis"], rows["loads.xlsx"])
ok("a workbook that states a wrong size is read in full", "P-2 | 31" in text("wrong_size.xlsx"), text("wrong_size.xlsx"))
s = text("kickoff.pptx")
ok("slide table row and speaker notes", "Window | 4 hours" in s and "not agreed yet" in s, s)
ok("slide picture is marked", "[picture 1: open " in s)

print("== E-mail")
ok("attachment is converted", "R-1,18.5" in text("mail/relay.eml/settings.csv"), [k for k in rows if k.startswith("mail")])
ok("picture attached to an e-mail is listed", rows.get("mail/relay.eml/oneline.png", {}).get("kind") == "image")
ok("mailbox file with several messages", "Outage moved to 6 June" in text("mail/thread.mbox") and any("mbox/message1/settings.csv" in k for k in rows))

print("== CAD, models, web, images")
s = text("model.ifc")
ok("IFC model is summarised", "P-101 duty pump" in s and "RatedFlow = 55." in s and "elevation 4.5" in s, s)
s = text("plan.dxf")
ok("DXF dimension, sheet layout, block text and units", all(x in s for x in ("[dimension] 500", "DRAWING M-101 REV D", "VALVE x1: NC", "units: mm")), s)
ok("DWG is reported honestly", "no DWG reader" in json.dumps(rows.get("cad/M-5.dwg", {})), rows.get("cad/M-5.dwg"))
ok("DWG and its twin are not called old versions", not rows["cad/M-5.dwg"].get("flag") and not rows["cad/M-5.txt"].get("flag"), rows["cad/M-5.dwg"])
s = text("portal/index.html")
ok("web page: table row, picture and hidden script reported", "4 AWG" in s and "<td>" not in s and "map.png" in s and "script" in s, s)
ok("every page of a TIFF can be opened", len(rows["scans.tif"].get("page_images", [])) == 3, rows["scans.tif"])
ok("SVG words and picture command", "VALVE V-7" in text("plan.svg") and "see.py" in text("plan.svg"), text("plan.svg"))
ok("a picture with a wrong extension is still a picture", rows["wrongly_named.txt"].get("kind") == "image", rows["wrongly_named.txt"])

print("== Text, data, archives, unknown types")
ok("degree and plus-minus signs survive", "40 °C ± 2" in text("latin.csv"), text("latin.csv"))
ok("UTF-16 text", "Bearing capacity 150 kPa" == text("utf16.txt").strip(), text("utf16.txt"))
ok("unlisted text types open by content", "S355" in text("solver.inp") and "42" in text("probe.cc") and "addendum" in text("readme"))
ok("unknown binary is reported, not hidden", rows["blob.xyz"]["kind"] == "binary" and "unknown binary" in rows["blob.xyz"].get("note", ""), rows["blob.xyz"])
ok("tar.gz members", any("Slump limit" in text(k) for k in rows if k.startswith("bundle.tar.gz/")), [k for k in rows if "bundle" in k])
ok("database tables", "P-7 | 45" in text("assets.db"), rows.get("assets.db"))
ok("input files in a folder named output are read", "sim/output/results.csv" in rows)

print("== Looking at a page")
see = os.path.join(OUT, "see.py")


def look(*a):
    r = subprocess.run([sys.executable, "-W", "ignore", see, "see", *a], capture_output=True, text=True)
    p = r.stdout.strip().rsplit(": ", 1)[-1]
    return Image.open(p) if os.path.exists(p) else r.stdout + r.stderr


whole, crop = look(T + "/mixed.pdf", "1"), look(T + "/mixed.pdf", "1", "0.5,0.5,1,0.75")
ok("whole page and crop are saved near 2000 px", all(isinstance(x, Image.Image) and 1900 <= max(x.size) <= 2001 for x in (whole, crop)), (whole, crop))
im = look(T + "/plan.dxf")
ok("a DXF drawing can be seen", isinstance(im, Image.Image) and len(set(im.convert("L").resize((200, 200)).tobytes())) > 1, im)
ok("an SVG can be seen", isinstance(look(T + "/plan.svg"), Image.Image))
ok("a missing page gives a message, not a crash dump", "could not make a picture" in str(look(T + "/mixed.pdf", "99")))

print("== Limits")
big = ROOT + "/big"
os.makedirs(big)
for i in range(900):
    with open(f"{big}/{'long_folder_name_' * 3}{i}.txt", "w") as f:
        f.write("x")
r2, res = run(root=big, out=ROOT + "/big_notes")
ok("900 files: the printed line stays under the evaluator's 100 KB cut", len(res.stdout) < 100_000 and len(r2) == 900, (len(res.stdout), len(r2)))
stub = ROOT + "/stub"
os.makedirs(stub)
for mod in ("pymupdf", "fitz", "docx", "openpyxl", "ezdxf", "PIL", "pptx", "xlrd"):
    os.makedirs(f"{stub}/{mod}")
    with open(f"{stub}/{mod}/__init__.py", "w") as f:
        f.write("raise ImportError('blocked for this test')\n")
with open(stub + "/sitecustomize.py", "w") as f:
    f.write("import importlib.util as u\nf=u.find_spec\nB=" + repr(["pymupdf", "fitz", "docx", "openpyxl", "ezdxf", "PIL", "pptx", "xlrd"]) + "\nu.find_spec=lambda n,p=None: None if n in B else f(n,p)\n")
r3, res = run(env={**os.environ, "PYTHONPATH": stub}, out=ROOT + "/bare_notes")
bare = lambda n: text(n, r3)
ok("no Python libraries at all: Word, Excel, slides, DXF, PDF text still read",
   "2.2 Joints" in bare("spec.docx") and "P-2 | 31" in bare("loads.xlsx") and "4 hours" in bare("kickoff.pptx") and "PUMP P-1" in bare("plan.dxf") and "verify all dimensions" in bare("mixed.pdf"),
   {k: (v.get("kind"), v.get("error"), v.get("note")) for k, v in r3.items() if k in ("spec.docx", "loads.xlsx", "kickoff.pptx", "plan.dxf", "mixed.pdf")})
pp = r3.get("mixed.pdf", {}).get("picture_pages", [])
ok("no Python libraries: placed pictures still found by poppler", {1, 7, 8, 9} <= set(pp), pp)

shutil.rmtree(ROOT, ignore_errors=True)
print(f"\n{fails} failed")
sys.exit(1 if fails else 0)

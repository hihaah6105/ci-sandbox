"""Builds a deliberately messy engineering task folder for the stress tests.

Usage: python3 make_messy_task.py <root>

Everything here is invented test data (no real task content). It mimics what
PLE tasks throw at an agent: revisions, cancelled standards, scans, formulas
without saved values, drawings, slides, photos, e-mails, nested archives,
broken files, and documents with and without ID numbers in their names.
"""
import io, os, sys, zipfile

import docx
import fitz
import openpyxl
import ezdxf
from PIL import Image, ImageDraw

ROOT = sys.argv[1]
T = os.path.join(ROOT, "task")


def p(*parts):
    path = os.path.join(T, *parts)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return path


def make_docx(path, paras, table=None):
    d = docx.Document()
    for s in paras:
        d.add_paragraph(s)
    if table:
        t = d.add_table(rows=len(table), cols=len(table[0]))
        for i, row in enumerate(table):
            for j, v in enumerate(row):
                t.cell(i, j).text = str(v)
    d.save(path)


def make_pdf(path, pages):
    doc = fitz.open()
    for text in pages:
        page = doc.new_page()
        if text:
            page.insert_text((72, 72), text, fontsize=11)
    doc.save(path)


def make_scan_pdf(path, text):
    img = Image.new("RGB", (800, 400), "white")
    ImageDraw.Draw(img).text((20, 20), text, fill="black")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    doc = fitz.open()
    page = doc.new_page()
    page.insert_image(page.rect, stream=buf.getvalue())
    doc.save(path)


# Task brief (the instruction points here, as in real PLE tasks)
with open(p("task.md"), "w") as f:
    f.write(
        "# Pump station upgrade\n\n"
        "Produce output/submission.zip containing constraint_register.csv, calc.xlsx and memo.docx.\n"
        "The constraint register must list every requirement, limit or instruction from the project documents.\n"
        "Size the duty pump for the design flow and state the selected motor rating in the memo.\n"
    )

# Specifications with revisions (Rev9 vs Rev10: string order is wrong)
make_docx(p("specs", "33_11_00_Pump_Spec_Rev9.docx"), ["Old: the pump shall deliver 40 L/s."])
make_docx(p("specs", "33_11_00_Pump_Spec_Rev10.docx"), ["The pump shall deliver 55 L/s at 32 m head.", "Motor shall not exceed 30 kW."])
make_docx(p("specs", "26_05_19_Cables_RevB.docx"), ["Voltage drop must not exceed 3 percent."])
make_docx(p("specs", "26_05_19_Cables_RevA_SUPERSEDED.docx"), ["Voltage drop must not exceed 5 percent."])

# Site instructions, RFI, a letter with no ID in its name
make_docx(p("site", "SI-07_Site_Instruction_Night_Work.docx"), ["Noisy work is prohibited after 19:00.", "Generators shall stay 15 m from the boundary."])
make_docx(p("correspondence", "RFI-014_Response_Pipe_Material.docx"), ["Ductile iron is required for the rising main; minimum class K9."])
make_docx(p("correspondence", "Owner_Letter_on_Outage_Windows.docx"), ["Outages must not exceed 4 hours on weekdays."])
make_docx(p("correspondence", "Collision_Avoidance_Plan.docx"), ["Cranes must keep 6 m from overhead lines."])
make_docx(p("standards", "Drafting_Standards_Guide.docx"), ["Text height shall be at least 2.5 mm."])

# Standards: one current, one cancelled (a trap)
make_pdf(p("standards", "AS_2417_Pump_Tests_2016.pdf"), ["Acceptance tolerance shall not exceed 5 percent of rated flow."])
make_pdf(p("standards", "AS_1234_Old_Pump_Code_1990_CANCELLED.pdf"), ["Pumps shall be tested at 120 percent flow."])

# Vendor data: text PDF, a scanned PDF and a part-scan
make_pdf(p("vendor", "VD-01_Pump_Datasheet.pdf"), ["Model P-55: 55 L/s at 33 m, 28 kW.", "Max speed must not exceed 1480 rpm."])
make_scan_pdf(p("vendor", "VD-02_Motor_Datasheet_scan.pdf"), "MOTOR 30 kW 415 V IP55  (scanned)")
doc = fitz.open()
pg = doc.new_page(); pg.insert_text((72, 72), "Page 1 typed: curve attached.")
img = Image.new("RGB", (600, 300), "white"); ImageDraw.Draw(img).text((10, 10), "PUMP CURVE", fill="black")
b = io.BytesIO(); img.save(b, "PNG"); pg2 = doc.new_page(); pg2.insert_image(pg2.rect, stream=b.getvalue())
doc.save(p("vendor", "VD-03_Pump_Curve_part_scan.pdf"))

# Schedules: xlsx with formulas and no saved values (as a script writes them)
wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Loads"
ws.append(["Tag", "kW", "Factor", "Demand kW"])
ws.append(["P-1", 28, 0.9, "=B2*C2"])
ws.append(["P-2", 28, 0.9, "=B3*C3"])
wb.save(p("schedules", "E-601_Load_Schedule_RevC.xlsx"))
wb = openpyxl.Workbook(); ws = wb.active
ws.append(["Line", "DN", "Length m"]); ws.append(["RM-1", 300, 420])
wb.save(p("schedules", "M-601_Pipe_Schedule.xlsx"))

# Drawing (dxf) with text
dxf = ezdxf.new(); msp = dxf.modelspace()
msp.add_text("WET WELL TWL 12.40", dxfattribs={"insert": (100, 200)})
msp.add_text("PUMP P-1 DUTY", dxfattribs={"insert": (300, 200)})
dxf.saveas(p("drawings", "M-101_Pump_Station_GA_RevC.dxf"))

# Slides, a site photo, an e-mail, a nested archive, CSV with odd encoding
pz = zipfile.ZipFile(p("meetings", "Kickoff_Slides.pptx"), "w")
pz.writestr("[Content_Types].xml", "<Types/>")
pz.writestr("ppt/slides/slide1.xml", "<p:sld><a:t>Kickoff</a:t><a:t>Shutdown limited to 4 hours</a:t></p:sld>")
pz.close()
Image.new("RGB", (200, 100), "gray").save(p("site", "Photo_existing_pump.jpg"))
with open(p("correspondence", "Email_from_Utility.eml"), "w") as f:
    f.write("From: utility@example.com\nSubject: Discharge limit\n\nThe discharge must not exceed 20 L/s during storms.\n")
inner = io.BytesIO()
with zipfile.ZipFile(inner, "w") as z:
    z.writestr("Geotech_Summary.txt", "Allowable bearing pressure shall not exceed 150 kPa.")
with zipfile.ZipFile(p("reports", "Geotech_Package.zip"), "w") as z:
    z.writestr("Geotech_Summary.txt", "Allowable bearing pressure shall not exceed 150 kPa.")
    z.writestr("nested/inner.zip", inner.getvalue())
with open(p("schedules", "Valve_List_latin1.csv"), "wb") as f:
    f.write("Tag;Description\nV-01;Vanne d'isolement \xe9tanche\n".encode("latin-1"))

# Broken and odd files
with open(p("specs", "Broken_Spec.docx"), "wb") as f:
    f.write(b"PK\x03\x04 not really a docx")
with open(p("drawings", "Legacy_Plan.dwg"), "wb") as f:
    f.write(b"AC1015 binary dwg")
with open(p("specs", "Empty_Addendum.docx"), "wb") as f:
    pass
os.makedirs(p("output", "x").rsplit("/", 1)[0], exist_ok=True)
print(T)

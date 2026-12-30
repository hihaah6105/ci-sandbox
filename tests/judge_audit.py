"""tools/judge_audit.py on made-up grades. Usage: python3 tests/judge_audit.py"""
import json, pathlib, subprocess, sys, tempfile
ROOT = pathlib.Path(__file__).resolve().parent.parent
d = pathlib.Path(tempfile.mkdtemp(), "verifier"); (d / "renderings").mkdir(parents=True)
(d / "renderings/memo.txt").write_text('The pump delivers 40 gpm at the design point, which is below the 45 gpm the permit allows. The owner\'s letter sets a 10% margin.')
NOTES = "States that the owner requires a second pump before any flow above 40 gpm is allowed on site"
ev = [('"The pump delivers 40 gpm at the design point"', 0),                       # real
      ('The memo says "delivers 40 gpm ... the 45 gpm the permit allows".', 0),     # real, shortened
      ('"The pump delivers 40 gpm at the design point, so a second pump is needed"', 1),  # half invented
      ('"the owner requires a second pump before any flow above 40 gpm is allowed"', 1),  # the notes
      ("The memo keeps the pump at 40 gpm with a margin of 12.5%", 1),              # an invented number
      ("", 1), ("The memo gives the design point: the pump delivers 40 gpm, below the 45 gpm the permit allows.", 0),
      ('"The pump delivers 40 gpm at the design point". The memo also orders a standby generator with automatic transfer for the site.', 1),
      ("Review_Memo.docx", 1)]  # one invented sentence, then a bare file name
(d / "grade.json").write_text(json.dumps({"judge_model": "m", "score": 1.0, "grades": [
    {"index": i, "weight": 1, "credited_fraction": 1, "criterion": NOTES, "evidence": e} for i, (e, _) in enumerate(ev)]}))
out = subprocess.run([sys.executable, ROOT / "tools/judge_audit.py", d], capture_output=True, text=True).stdout
got = [int(f"suspect item ({i}," in out) for i in range(len(ev))]
good = got == [s for _, s in ev] and "second pump" not in out and "<= 0.333" in out
old = json.loads((d / "grade.json").read_text()); del old["score"]
(d / "grade.json").write_text(json.dumps(old))
out2 = subprocess.run([sys.executable, ROOT / "tools/judge_audit.py", d], capture_output=True, text=True).stdout
good = good and "score=1.000" in out2
print("PASS" if good else "FAIL", "invented quotes and copied notes are found, real ones are not, and no text is shown", "" if good else out)
sys.exit(not good)

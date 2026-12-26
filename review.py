"""Rung 7b: a separate reviewer checks the finished files, then the solver revises.

The paid trials showed that a model cannot be trusted to grade itself: it typed
in PASS lines, called calculated columns "chosen", and never changed its design.
So a second Pi run, with an empty memory, sees only the task, the project files
and the deliverables. The solver's checklist, ledger and scripts are moved out
of the container first. The reviewer lists what breaks a rule and writes its own
check script. The harness then

  1. drops each finding whose rule is not in a source, or whose value is not in
     a deliverable;
  2. hands the rest to the solver, which continues its own session;
  3. runs the reviewer's script on the files before and after the revision, and
     puts the earlier files back if more checks fail than before.

The reviewer is the same model, so it can share the solver's mistakes. It is not
the competition's grader and knows nothing that the solver could not know.
PLE_REVIEW=on turns it on (default off).
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import shlex
from typing import Any


ON = os.environ.get("PLE_REVIEW") == "on"
# Shares of the run kept back from the first pass, for review and revision.
FIRST_SHARE = 0.65
REVIEW_SHARE = 0.45  # of what is left after the first pass
MIN_LEFT_SEC = 240
DIR = "/tmp/ple_review"

NOTE = (
    "You check an engineering submission. Your tools act on the task's Linux"
    " container, which has no internet access."
)

PROMPT = """You are the independent checker of an engineering submission that someone else made. You did not make it and you do not fix it: your only job is to find where it breaks the task's rules, before the client does. Do not change any deliverable. The deliverables are in {out}.

The task they were given is between the lines:
-----
{instruction}
-----

Work like this:
1. Read the task and the project documents, and collect the rules yourself: every limit, required method, exclusion and format. Use the rule sentences file and the text copies named in your instructions, and look at drawings and images where rules or inputs may be shown.
2. Open the deliverables. Do not believe any statement in them that something passes, is compliant or was checked. Take the inputs from the project files, recompute the values, and compare them with what the deliverables say. Check every item, not a sample.
3. Write {dir}/check.py. It takes the deliverables folder as sys.argv[1], reads the values from the files there, recomputes them from the project's inputs, and prints one line for each rule and item: PASS or FAIL, a short id for the rule and item, the value found and the limit. Never print a result it did not compute. Run it as: python3 {dir}/check.py {out}
4. Write {dir}/findings.json as {{"findings": [...]}}, the most serious first: broken hard rules, then wrong or missing inputs, then files that disagree or are missing, then missing sources. At most 25; put items with the same fault in one finding. Fields: rule (the exact words of the rule, copied from its source), source (document and clause), items (list of item names), file (the deliverable), found (the exact value or words as they stand in the deliverable, or "" if something is missing), expected (what the rule needs, with your numbers), why (one or two sentences).
Report only what you have checked. An empty list is right if nothing is wrong. Then stop."""

REVISE = """An independent checker, who has not seen your notes, compared your deliverables with the project documents. The harness has confirmed that each rule quoted below is in the documents. The checker can still be wrong about what a rule means, so check each point against the source before you act.

{findings}{failed}
Now revise:
1. For each point, find the cause in your design script or inputs, correct it there, and rebuild every file that depends on it. Do not edit only the stated value, a note or your checklist.
2. A hard rule comes before cost or any preference. If a fix would break another hard rule, find a design that meets both.
3. After the changes, recheck the rules that concern the whole project (totals, counts, shared limits), because a local fix can break them.
4. If you are sure a point is wrong, leave the design as it is and keep the reason in the deliverable's own notes only if the reader needs it.
The harness runs the checker's script on the files before and after your revision and keeps the better version. When you are done, reply with the final message for the reader of the deliverables: what you delivered and where, the key results with units, the rules that govern them, and anything still open. Do not mention this check."""

_COMMON = r"""
import base64, csv, io, json, os, re, shutil, subprocess, sys, tarfile, tempfile, zipfile
NOTES, DIR = "/tmp/ple_notes", "/tmp/ple_review"
KEEP = ("text", "pages", "unpacked", "see.py", "inventory.json", "rule_lines.tsv")
def out_dir(workdir):
    found = []
    for root, dirs, files in os.walk(workdir):
        depth = 0 if root == workdir else os.path.relpath(root, workdir).count(os.sep) + 1
        dirs[:] = [] if depth > 5 else [d for d in dirs if not d.startswith(".")]
        if os.path.basename(root).lower() in ("output", "outputs", "deliverables"):
            if any(fs for _, _, fs in os.walk(root)):
                found.append((depth, root))
            dirs[:] = []
    return min(found)[1] if found else ""
def pack(folder):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        t.add(folder, arcname=".")
    return buf.getvalue()
def unpack(data, folder):
    for name in os.listdir(folder):
        p = os.path.join(folder, name)
        shutil.rmtree(p) if os.path.isdir(p) and not os.path.islink(p) else os.remove(p)
    with tarfile.open(fileobj=io.BytesIO(data)) as t:
        t.extractall(folder)
"""

# argv: workdir, snapshot path, hidden-notes path
HIDE = _COMMON + r"""
workdir, snap, hidden = sys.argv[1:4]
out = out_dir(workdir)
if out:
    open(snap, "wb").write(pack(out))
    with tarfile.open(hidden, "w:gz") as t:
        for n in sorted(os.listdir(NOTES)) if os.path.isdir(NOTES) else []:
            if n not in KEEP:
                t.add(os.path.join(NOTES, n), arcname=n)
                p = os.path.join(NOTES, n)
                shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
    shutil.rmtree(DIR, ignore_errors=True)
    os.makedirs(DIR)
print(json.dumps({"out": out}))
"""

# argv: output folder, snapshot path
RESTORE = _COMMON + r"""
unpack(open(sys.argv[2], "rb").read(), sys.argv[1])
print("{}")
"""

# argv: output folder, file with the instruction
SIFT = _COMMON + r"""
out, brief = sys.argv[1:3]
def words(t):
    return re.findall(r"[a-z0-9.]+", re.sub(r"\.(?!\d)", " ", t.lower()))
def grams(w, n=4):
    return {tuple(w[i:i + n]) for i in range(len(w) - n + 1)}
known = grams(words(open(brief, errors="ignore").read()))
for root, _, fs in os.walk(NOTES + "/text"):
    for f in fs:
        known |= grams(words(open(os.path.join(root, f), errors="ignore").read(2_000_000)))
have, unread = [], 0
def take(name, data, depth=0):
    global unread
    low = name.lower()
    try:
        if low.endswith((".zip", ".docx", ".xlsx", ".pptx")) and depth < 3:
            z = zipfile.ZipFile(io.BytesIO(data))
            for n in z.namelist():
                if not n.endswith("/") and (low.endswith(".zip") or n.endswith(".xml")):
                    take(n, z.read(n), depth + 1)
        elif low.endswith(".pdf"):
            try:
                import pymupdf as fitz
            except ImportError:
                import fitz
            have.append(" ".join(p.get_text() for p in fitz.open(stream=data, filetype="pdf")))
        elif low.endswith((".png", ".jpg", ".jpeg")):
            unread += 1
        else:
            t = data.decode("utf8", "ignore")
            have.append(re.sub(r"<[^>]+>", " ", t) if low.endswith((".xml", ".html", ".htm")) else t)
    except Exception:
        unread += 1
for root, _, fs in os.walk(out):
    for f in fs:
        take(f, open(os.path.join(root, f), "rb").read())
flat = re.sub(r"\s+", " ", " ".join(have)).lower()
try:
    raw = json.load(open(DIR + "/findings.json"))
    raw = raw.get("findings") if isinstance(raw, dict) else raw
    raw = [x for x in raw if isinstance(x, dict)]
except Exception as e:
    raw = None
good, dropped = [], []
for x in (raw or [])[:25]:
    q = grams(words(str(x.get("rule") or "")))
    found = re.sub(r"\s+", " ", str(x.get("found") or "")).strip().lower()
    if not q or sum(g in known for g in q) < 0.6 * len(q):
        dropped.append("rule not in a source")
    elif found and not unread and found not in flat and not any(
            n in flat for n in re.findall(r"\d+(?:\.\d+)?", found) if len(n) > 1):
        dropped.append("value not in a deliverable")
    else:
        good.append(x)
print(json.dumps({"written": raw is not None, "given": len(raw or []), "good": good, "dropped": dropped}))
"""

# argv: output folder; runs the reviewer's script there and on an altered copy
SCORE = _COMMON + r"""
out, script = sys.argv[1], DIR + "/check.py"
def run(folder):
    try:
        p = subprocess.run([sys.executable, script, folder], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=100, cwd=DIR)
    except Exception:
        return None
    text = p.stdout.decode("utf8", "replace")
    lines = [l.strip() for l in text.splitlines() if re.match(r"\s*(PASS|FAIL)\b", l)]
    return None if "Traceback (most recent call last)" in text or not lines else lines
def bump(m):
    return "%.4f" % (float(m.group(0)) * 7.3 + 1000)
NUM = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?!\w)")
def alter(name, data):
    low = name.lower()
    if low.endswith(".zip"):
        src, buf = zipfile.ZipFile(io.BytesIO(data)), io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for n in src.namelist():
                if not n.endswith("/"):
                    z.writestr(n, alter(n, src.read(n)))
        return buf.getvalue()
    if low.endswith((".csv", ".tsv")):
        sep = "\t" if low.endswith(".tsv") else ","
        rows, buf = list(csv.reader(io.StringIO(data.decode("utf8", "replace")), delimiter=sep)), io.StringIO()
        csv.writer(buf, delimiter=sep, lineterminator="\n").writerows(
            [r if not i else r[:1] + [NUM.sub(bump, c) for c in r[1:]] for i, r in enumerate(rows)])
        return buf.getvalue().encode()
    if low.endswith(".xlsx"):
        import openpyxl
        wb, buf = openpyxl.load_workbook(io.BytesIO(data)), io.BytesIO()
        for ws in wb.worksheets:
            for i, row in enumerate(ws.iter_rows()):
                for c in row[1:] if i else ():
                    if isinstance(c.value, (int, float)) and not isinstance(c.value, bool):
                        c.value = c.value * 7.3 + 1000
        wb.save(buf)
        return buf.getvalue()
    if low.endswith((".json", ".md", ".txt")):
        return NUM.sub(bump, data.decode("utf8", "replace")).encode()
    return data
lines = run(out) if os.path.isfile(script) else None
res = {"ran": lines is not None, "pass": 0, "fail": 0, "fails": [], "real": False}
if lines is not None:
    res["fails"] = [l[:200] for l in lines if l.startswith("FAIL")]
    res["fail"], res["pass"] = len(res["fails"]), sum(l.startswith("PASS") for l in lines)
    res["fails"] = res["fails"][:15]
    top = tempfile.mkdtemp(prefix="ple_alter_")
    try:
        for a, _, fs in os.walk(out):
            for f in fs:
                src = os.path.join(a, f)
                dst = os.path.join(top, os.path.relpath(src, out))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                data = open(src, "rb").read()
                try:
                    data = alter(f, data)
                except Exception:
                    pass
                open(dst, "wb").write(data)
        other = run(top)
        # a script of typed-in lines prints the same whatever the files hold
        # and a crash or an early exit proves nothing (trial 3)
        res["real"] = other is not None and sum(l.startswith("FAIL") for l in other) > res["fail"]
    finally:
        shutil.rmtree(top, ignore_errors=True)
print(json.dumps(res))
"""


async def _python(session: Any, code: str, *args: str) -> dict[str, Any]:
  name = "/tmp/ple_step_%s.py" % secrets.token_hex(4)
  await session.write_file(name, code)
  r = await session.exec(
      f"python3 -W ignore {name} {' '.join(map(shlex.quote, args))}; rm -f {name}",
      300,
  )
  lines = (r.get("output") or "").strip().splitlines()
  return json.loads(lines[-1]) if lines else {}


def describe(findings: list[dict[str, Any]]) -> str:
  """Formats the reviewer's confirmed findings for the solver."""
  out = []
  for i, x in enumerate(findings, 1):
    items = x.get("items") if isinstance(x.get("items"), list) else [x.get("items")]
    items = ", ".join(str(v) for v in items if v)[:300]
    out.append(
        f'{i}. Rule: "{str(x.get("rule"))[:400]}" ({str(x.get("source") or "")[:150]})'
        f"\n   Items: {items or 'the whole submission'}. File: {str(x.get('file') or '')[:120]}."
        f" Found: {str(x.get('found') or 'missing')[:200]}. Needed: {str(x.get('expected') or '')[:300]}."
        f"\n   {str(x.get('why') or '')[:400]}"
    )
  return "\n".join(out) + ("\n" if out else "")


class Review:
  """One review of the deliverables, from hiding the notes to keeping the better files."""

  def __init__(self, session: Any):
    self.session = session
    token = secrets.token_hex(8)
    self.snap, self.hidden = f"/var/tmp/.{token}.a", f"/var/tmp/.{token}.b"
    self.out, self.notes, self.message = "", b"", ""
    self.before: dict[str, Any] = {}
    self.check = b""

  async def hide(self) -> bool:
    """Snapshots the deliverables and takes the solver's notes out of the container."""
    self.message = self.session.final_message
    self.out = (await _python(self.session, HIDE, self.session.workdir, self.snap, self.hidden)).get("out") or ""
    if not self.out:
      return False
    self.notes = await self.session.read_file(self.hidden)
    await self.save("files_before_review.tgz", await self.session.read_file(self.snap))
    await self.session.exec(f"rm -f {self.hidden}")
    return True

  async def save(self, name: str, data: bytes) -> None:
    """Copies a small file into the run log, to study later what the review changed."""
    b64 = base64.b64encode(data).decode()
    if len(b64) > 1_200_000:
      return await self.session.log(f"review: {name} is too large to save")
    n = -(-len(b64) // 1600)
    for i in range(n):
      await self.session.log(f"PLE_SAVE {name} {i + 1}/{n} {b64[i * 1600:(i + 1) * 1600]}")

  def prompt(self) -> str:
    return PROMPT.format(out=self.out, instruction=self.session.instruction, dir=DIR)

  async def restore_notes(self) -> None:
    if not self.notes:
      return
    await self.session.write_file(self.hidden, self.notes)
    await self.session.exec(
        f"mkdir -p /tmp/ple_notes && tar -xzf {self.hidden} -C /tmp/ple_notes; rm -f {self.hidden}"
    )
    self.notes = b""

  async def restore_files(self) -> None:
    await _python(self.session, RESTORE, self.out, self.snap)

  async def findings(self) -> str:
    """Undoes any change by the reviewer; returns the solver's next prompt, or ""."""
    await self.restore_files()
    brief = "/var/tmp/.brief"
    await self.session.write_file(brief, self.session.instruction)
    sift = await _python(self.session, SIFT, self.out, brief)
    self.before = await _python(self.session, SCORE, self.out)
    # The solver must not see or change the script that compares its versions.
    if self.before.get("ran"):
      self.check = await self.session.read_file(f"{DIR}/check.py")
      await self.save("review_check.py", self.check)
    await self.save("findings.json", json.dumps(sift).encode())
    await self.session.exec(f"rm -rf {DIR}")
    await self.session.log("review: " + json.dumps({
        "written": sift.get("written"), "given": sift.get("given"), "kept": len(sift.get("good") or []),
        "dropped": sift.get("dropped"), "check": {k: self.before.get(k) for k in ("ran", "real", "pass", "fail")},
    }))
    fails = self.before.get("fails") if self.before.get("real") else []
    if not sift.get("good") and not fails:
      return ""
    failed = "\nThe checker's script reports these failures on your files:\n" + "\n".join(f"- {f}" for f in fails) + "\n" if fails else ""
    return REVISE.format(findings=describe(sift.get("good") or []), failed=failed)

  async def keep_better(self) -> None:
    """Puts the earlier files back if the revision fails more of the reviewer's checks."""
    if self.check:
      await self.session.exec(f"mkdir -p {DIR}")
      await self.session.write_file(f"{DIR}/check.py", self.check)
    after = await _python(self.session, SCORE, self.out)
    await self.session.exec(f"rm -rf {DIR}")
    b, a = self.before, after
    # Without a script that really reads the files there is nothing to compare.
    comparable = b.get("ran") and b.get("real")
    worse = bool(comparable and (not a.get("ran") or a["fail"] > b["fail"]))
    if worse:
      await self.restore_files()
      self.session.final_message = self.message
    await self.session.log("review: " + json.dumps({
        "before": [b.get("pass"), b.get("fail")], "after": [a.get("pass"), a.get("fail")],
        "comparable": bool(comparable), "kept": "earlier files" if worse else "revision",
    }))

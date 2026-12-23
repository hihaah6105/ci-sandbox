/**
 * Rung 5 (consistency): facts written in two deliverables must agree, and a
 * schedule must not book one crew or unit for two rows at once.
 *
 * Found by reading the grader reports of runs 48-53 (dev tasks only): a drawing
 * that showed 3 of the 32 rows of the table it draws (row agreement 0.09), a
 * schedule booking a different skid than the flush plan sizes for the same
 * stage, one skid booked 37 times over itself, one crew on six jobs at once.
 * None of these needs the documents to see: they are contradictions inside
 * the agent's own files, so a script can find them.
 *
 * Checked over every file in an output/outputs/deliverables folder, and inside
 * zips there: CSV/TSV and xlsx tables that share columns and a name-like key
 * (B-01, C1 + INITIAL_FLUSH), DXF text rows against the table they draw, and
 * any table with start and end (or duration) plus a crew/skid/unit-like column.
 * Prose columns are not compared; numbers match after rounding or within 1%.
 * Nothing here knows any task.
 *
 * Used by the stop check (checklist.ts). PLE_CONSIST=off turns it off.
 */
import type {Relay} from './checklist.ts';

export const CONSIST = String.raw`
import csv, io, json, os, re, sys, zipfile
from datetime import datetime
# Rung 5 (consistency): the same facts written in two deliverables must agree,
# and a schedule must not book one crew or unit for two jobs at once.
# Runs 52/53: a drawing whose rows disagreed with the schedule it draws (row
# agreement 0.09), a schedule booking a different skid than the flush plan
# sizes, one crew booked on six jobs at once. Nothing here knows any task.
workdir = sys.argv[1]
MAXF = 20_000_000
NUM = re.compile(r"^[-+]?\$?\d[\d,]*(\.\d+)?%?$")

def num(v):
    v = v.strip().replace(",", "").replace("$", "").rstrip("%")
    try:
        return float(v)
    except ValueError:
        return None

def same(a, b):
    a, b = a.strip(), b.strip()
    if a.lower() == b.lower():
        return True
    x, y = num(a), num(b)
    if (x is None) != (y is None):
        return False
    if x is None:
        # Only codes are compared as text (FS-600-A, CU, 350 kcmil); prose
        # ("Station climate record") is worded freely and is not a fact.
        code = lambda v: len(v.split()) == 1 or (len(v.split()) == 2 and re.search(r"\d", v))
        if not (code(a) and code(b)):
            return True
        # "5.3.2" vs "Paragraph 5.3.2": one written out more fully
        lo, hi = sorted((a.lower(), b.lower()), key=len)
        return len(lo) >= 3 and re.search(r"(^|\W)%s($|\W)" % re.escape(lo), hi) is not None
    # rounding: 1.93 matches 1.9316; also 1% relative
    for s, other in ((a, y), (b, x)):
        d = len(s.split(".")[1].rstrip("%")) if "." in s else 0
        if abs(round(other, d) - num(s)) < 10 ** -d / 2 + 1e-9:
            return True
    return abs(x - y) <= 0.01 * max(abs(x), abs(y))

def head(h):
    return re.sub(r"[^a-z0-9]+", "_", h.strip().lower()).strip("_")

def csv_tables(name, text):
    try:
        dialect = csv.Sniffer().sniff(text[:4000], delimiters=",;\t")
    except Exception:
        dialect = csv.excel
    rows = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    if len(rows) < 3:
        return []
    return [(name, [head(h) for h in rows[0]], rows[1:])]

def xlsx_tables(name, data):
    try:
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        return []
    out = []
    for ws in wb.worksheets[:12]:
        rows = []
        for r in ws.iter_rows(values_only=True):
            r = ["" if c is None else str(c) for c in r]
            if any(c.strip() for c in r):
                rows.append(r)
            if len(rows) > 2000:
                break
        # header = first row with 3+ non-empty cells
        for i, r in enumerate(rows[:10]):
            if sum(1 for c in r if c.strip()) >= 3:
                if len(rows) - i - 1 >= 2:
                    out.append(("%s[%s]" % (name, ws.title), [head(h) for h in r], rows[i + 1:]))
                break
    return out

def dxf_rows(data):
    lines = data.decode("utf8", "ignore").splitlines()
    pairs = list(zip(lines[0::2], lines[1::2]))
    texts, cur = [], None
    for code, val in pairs:
        code = code.strip()
        if code == "0":
            if cur and cur.get("t"):
                texts.append(cur)
            cur = {"t": ""} if val.strip() in ("TEXT", "MTEXT", "ATTRIB") else None
        elif cur is not None:
            if code in ("1", "3"):
                cur["t"] += val
            elif code == "10":
                cur["x"] = num(val) or 0.0
            elif code == "20":
                cur["y"] = num(val) or 0.0
    if cur and cur.get("t"):
        texts.append(cur)
    rows = []
    for t in texts:
        s = re.sub(r"\\[A-Za-z][^;]*;|[{}]", "", t["t"]).replace("\\P", " ")
        if "|" in s:
            rows.append([c.strip() for c in s.split("|")])
    if len(rows) < 3:   # cells as separate texts: group by y
        by = {}
        for t in texts:
            by.setdefault(round(t.get("y", 0), 1), []).append(t)
        rows = [[re.sub(r"\\[A-Za-z][^;]*;|[{}]", "", t["t"]).strip() for t in sorted(g, key=lambda t: t.get("x", 0))]
                for _, g in sorted(by.items(), key=lambda kv: -kv[0]) if len(g) >= 3]
    return rows

def gather():
    tables, drawings = [], []
    def take(name, data):
        low = name.lower()
        if low.endswith((".csv", ".tsv")):
            tables.extend(csv_tables(name, data.decode("utf8", "ignore")))
        elif low.endswith(".xlsx"):
            tables.extend(xlsx_tables(name, data))
        elif low.endswith(".dxf"):
            r = dxf_rows(data)
            if r:
                drawings.append((name, r))
        elif low.endswith(".zip"):
            try:
                z = zipfile.ZipFile(io.BytesIO(data))
                for n in z.namelist()[:200]:
                    if not n.endswith("/") and z.getinfo(n).file_size < MAXF:
                        take("%s::%s" % (name, n), z.read(n))
            except Exception:
                pass
    for root, dirs, files in os.walk(workdir):
        if root[len(workdir):].count("/") > 6:
            dirs[:] = []
            continue
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        parts = root.lower().split("/")
        if not ("output" in parts or "outputs" in parts or "deliverables" in parts):
            continue
        for f in files:
            p = os.path.join(root, f)
            try:
                if os.path.getsize(p) < MAXF:
                    take(os.path.relpath(p, workdir), open(p, "rb").read())
            except OSError:
                pass
    # A zip usually repeats loose files: keep one copy of identical tables.
    seen, uniq = set(), []
    for t in tables:
        sig = (tuple(t[1]), tuple(map(tuple, t[2][:50])))
        if sig not in seen:
            seen.add(sig)
            uniq.append(t)
    return uniq, drawings

DIM = re.compile(r"(^|_)(stage|phase|case|scenario|mode|condition|period|step|season|shift|option|alternative|loadcase|load_case|operation|state|event)(_|$)")
IDISH = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._/-]{0,24}$")

def letters(cols, rows, c):
    i = cols.index(c)
    v = [r[i].strip() for r in rows if i < len(r) and r[i].strip()]
    return len(v) >= 3 and sum(1 for x in v if re.search(r"[A-Za-z]", x)) >= 0.8 * len(v)

def keyed(cols, rows, key):
    idx = [cols.index(k) for k in key]
    out = {}
    for r in rows:
        k = tuple((r[i] if i < len(r) else "").strip().lower() for i in idx)
        if all(k) and all(IDISH.match(x) for x in k):
            out.setdefault(k, []).append(r)
    return out

def compare_tables(tables):
    probs = []
    for i in range(len(tables)):
        for j in range(i + 1, len(tables)):
            (n1, c1, r1), (n2, c2, r2) = tables[i], tables[j]
            shared = [c for c in dict.fromkeys(c1) if c and c in c2]
            if len(shared) < 2:
                continue
            best = None
            for size in (1, 2):
                cands = [[c] for c in shared] if size == 1 else [[a, b] for a in shared for b in shared if a < b]
                for key in cands:
                    # keys are names (B-01, C1, INITIAL_FLUSH), never measured numbers
                    if not all(letters(c1, r1, c) and letters(c2, r2, c) for c in key):
                        continue
                    k1, k2 = keyed(c1, r1, key), keyed(c2, r2, key)
                    common = set(k1) & set(k2)
                    if len(common) < 3 or len(common) < 0.5 * min(len(k1), len(k2)):
                        continue
                    u1 = all(len(v) == 1 for v in k1.values())
                    u2 = all(len(v) == 1 for v in k2.values())
                    if not (u1 or u2):
                        continue
                    best = (key, k1, k2, common)
                    break
                if best:
                    break
            if not best:
                continue
            key, k1, k2, common = best
            # A shared column that differs on almost every row is a second key
            # (the files cover different stages or cases), not an error.
            for _ in range(2):
                ratios = {}
                for col in shared:
                    if col in key:
                        continue
                    a, b = c1.index(col), c2.index(col)
                    n = d = 0
                    for k in common:
                        v1 = {(r[a] if a < len(r) else "").strip() for r in k1[k]} - {""}
                        v2 = {(r[b] if b < len(r) else "").strip() for r in k2[k]} - {""}
                        if v1 and v2:
                            n += 1
                            d += not any(same(x, y) for x in v1 for y in v2)
                    if n:
                        ratios[col] = d / n
                # only a column named like a case dimension (stage, phase, ...):
                # a skid or size that differs on every row is a real error
                ratios = {c: r for c, r in ratios.items() if DIM.search(c)}
                worst = max(ratios, key=ratios.get) if ratios else None
                if worst is None or ratios[worst] < 0.8:
                    break
                if not (letters(c1, r1, worst) and letters(c2, r2, worst)):
                    break
                key = key + [worst]
                k1, k2 = keyed(c1, r1, key), keyed(c2, r2, key)
                common = set(k1) & set(k2)
            if len(common) < 3:
                continue
            for col in shared:
                if col in key:
                    continue
                a, b = c1.index(col), c2.index(col)
                diff = []
                for k in sorted(common):
                    v1 = {(r[a] if a < len(r) else "").strip() for r in k1[k]}
                    v2 = {(r[b] if b < len(r) else "").strip() for r in k2[k]}
                    v1.discard(""); v2.discard("")
                    if v1 and v2 and not any(same(x, y) for x in v1 for y in v2):
                        diff.append((k, sorted(v1)[0], sorted(v2)[0]))
                if diff:
                    k, x, y = diff[0]
                    probs.append("%s and %s disagree on %s for %d of %d shared rows (%s: %s vs %s). "
                                 "One fact must have one value: fix whichever file is wrong" %
                                 (n1, n2, col, len(diff), len(common), "/".join(k).upper(), x, y))
    return probs

def cell(c):
    # "Circuit: B-01" -> "B-01"; "193ft" -> "193"; "23.4A" -> "23.4"
    c = re.sub(r"^[A-Za-z][A-Za-z _/().-]{0,20}:\s*", "", c.strip())
    m = re.match(r"^([-+]?\d[\d,]*(?:\.\d+)?)\s*(?:%|[A-Za-z]{1,4}|kcmil)?$", c)
    return m.group(1) if m else c

def compare_drawings(tables, drawings):
    probs = []
    for dname, drows in drawings:
        drows = [[cell(c) for c in r] for r in drows]
        for tname, cols, rows in tables:
            # key: the table column whose values start the most drawing rows
            best = None
            for ci, c in enumerate(cols):
                vals = {(r[ci] if ci < len(r) else "").strip().lower(): r for r in rows}
                vals.pop("", None)
                if len(vals) < 3 or len(vals) < 0.8 * len(rows):
                    continue
                hit = [(dr, vals[dr[0].strip().lower()]) for dr in drows if dr and dr[0].strip().lower() in vals]
                if len(hit) >= 3 and (best is None or len(hit) > len(best[1])):
                    best = (c, hit)
            if not best:
                continue
            col, hit = best
            keys = {(r[cols.index(col)] if cols.index(col) < len(r) else "").strip().lower() for r in rows} - {""}
            drawn = {dr[0].strip().lower() for dr, _ in hit}
            if len(drawn) < 0.9 * len(keys):
                probs.append("%s draws only %d of the %d rows of %s (%s missing, e.g. %s). A drawing of a table shows every row: "
                             "regenerate it from the whole table" %
                             (dname, len(drawn), len(keys), tname, len(keys - drawn), ", ".join(sorted(keys - drawn)[:3]).upper()))
            bad = []
            for dr, tr in hit:
                nums = [c for c in dr[1:] if NUM.match(c.strip())]
                tv = [cell(v) for v in tr if v.strip()] + [v for v in tr if v.strip()]
                miss = [c for c in nums if not any(same(c, v) for v in tv)]
                if nums and len(miss) > 0:
                    bad.append((dr[0], miss[:3]))
            if bad:
                k, m = bad[0]
                probs.append("%s draws %d rows of %s, but %d of them show numbers that are not in that row of the table "
                             "(%s: %s). The drawing must show the same values as the table: regenerate it from the table" %
                             (dname, len(hit), tname, len(bad), k, ", ".join(m)))
    return probs

RES = re.compile(r"(crew|skid|equipment|equip|resource|unit|rig|team|pump|asset|truck|crane|operator|vehicle)(_?id)?$")
START = re.compile(r"^(start|begin|from)(_|$)|_start(_|$)|^es(_|$)")
END = re.compile(r"^(end|finish|to|until)(_|$)|_(end|finish)(_|$)|^ef(_|$)")
DUR = re.compile(r"^(duration|dur)(_|$)")

def when(v):
    v = v.strip()
    x = num(v)
    if x is not None:
        return x
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%d/%m/%Y %H:%M", "%m/%d/%Y %H:%M"):
        try:
            return datetime.strptime(v, fmt).timestamp() / 3600.0
        except ValueError:
            pass
    return None

def overlaps(tables):
    probs = []
    for name, cols, rows in tables:
        s = next((i for i, c in enumerate(cols) if START.search(c)), None)
        e = next((i for i, c in enumerate(cols) if END.search(c) and i != s), None)
        d = next((i for i, c in enumerate(cols) if DUR.search(c)), None)
        if s is None or (e is None and d is None):
            continue
        label = next((i for i, c in enumerate(cols) if re.search(r"(activity|task|step|id)$", c)), 0)
        for ri, rc in enumerate(cols):
            if not RES.search(rc) or ri in (s, e, d):
                continue
            book = {}
            for r in rows:
                if max(ri, s, e if e is not None else d) >= len(r):
                    continue
                a = when(r[s])
                b = when(r[e]) if e is not None else (a + num(r[d]) if a is not None and num(r[d]) is not None else None)
                if a is None or b is None or b <= a:
                    continue
                for res in re.split(r"[;,/+&]| and ", r[ri]):
                    res = res.strip()
                    if not res or res.lower() in ("none", "n/a", "na", "-", "--", "tbd", "0", "self", "all"):
                        continue
                    book.setdefault(res, []).append((a, b, r[label] if label < len(r) else "?"))
            clash = []
            for res, iv in book.items():
                iv.sort()
                for x in range(len(iv)):
                    for y in range(x + 1, len(iv)):
                        if iv[y][0] >= iv[x][1] - 1e-6:
                            break
                        clash.append((res, iv[x], iv[y]))
            if clash:
                res, p, q = clash[0]
                probs.append("%s books the same %s for two rows at once %d time(s) (%s: %s [%g-%g] and %s [%g-%g]). "
                             "If the documents allow it, say so in the file; otherwise reschedule" %
                             (name, rc, len(clash), res, p[2], p[0], p[1], q[2], q[0], q[1]))
    return probs

tables, drawings = gather()
out = compare_tables(tables) + compare_drawings(tables, drawings) + overlaps(tables)
print(json.dumps({"problems": out[:6]}))
`;

export async function consistencyProblems(relay: Relay, workdir: string, env = process.env): Promise<string[]> {
	if ((env.PLE_CONSIST || 'on') !== 'on') return [];
	try {
		const b64 = Buffer.from(CONSIST).toString('base64');
		const r = await relay('exec', {command: `echo ${b64} | base64 -d > /tmp/ple_consist.py && python3 /tmp/ple_consist.py ${JSON.stringify(workdir)}`, timeout_sec: 120});
		const last = (r.output ?? '').trim().split('\n').pop() ?? '';
		const res = JSON.parse(last) as {problems: string[]};
		if (res.problems.length) console.error(`PLE_CONSIST ${JSON.stringify(res.problems)}`);
		return res.problems;
	} catch (err) {
		console.error(`PLE_CONSIST failed: ${String(err).slice(0, 200)}`);
		return [];
	}
}

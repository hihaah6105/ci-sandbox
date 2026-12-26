/**
 * Rung 6c (value trail): the harness recomputes the deliverable's numbers.
 *
 * In two ledger trials most wrong values broke a rule the ledger already held:
 * the design did not use it, or its arithmetic was wrong, and the model's own
 * check script printed PASS from typed-in numbers. So the model now only states
 * how each number arises (copied from a source column, or a formula over other
 * columns), and this file does the arithmetic on every row. It cannot tell
 * whether a formula is the right one. Nothing here knows any task.
 *
 * Part of PLE_LEDGER=on. PLE_LEDGER_COLUMNS=off leaves it out.
 */
export const columnsOn = (env: NodeJS.ProcessEnv = process.env): boolean => env.PLE_LEDGER_COLUMNS !== 'off';

export const COLUMNS_NOTE = `
6. Keep your design script at /tmp/ple_notes/design.py. In the same ledger.json, beside "rules", add "columns": one row for each numeric column of your CSV and XLSX deliverables, saying where its numbers come from. Fields: file and column (the header text), key (the column that names each row), rule (the ledger id it serves, if any), and exactly one of:
   - from: {"file": ..., "column": ..., "key": ...} when the value is copied from a project file. The harness looks up each row by its key and compares. For a PDF or text source, give only the file.
   - formula: how it is calculated from other columns of the same row, for example "1.732 * [Load A] * [Length ft] * [Ohm per kft] / 1000". [Name] is a column of that file; + - * / ** ( ), comparisons, a if b else c, min, max, abs, sqrt, ceil, floor and round work. lookup("file", "key column", key, "value column", default) reads a CSV or XLSX in the project or your deliverables; for a running total along a chain, look up the row above in the same file, with default 0 for the first one. Put every factor and base value in its own column, so that no number is hidden in the formula.
   - chosen: the reason, only for a value you picked from a short list, such as a standard size. Calculated or copied columns marked chosen are sent back.
   Add limit ({"op": "<=", "value": 3}, or "value": "[Other column]") when a rule limits the column.
   The harness recalculates every row itself when you stop and sends back each row that differs or breaks its limit. Write the formula from the rule's text, not from your numbers, and correct the design when they disagree.`;

export const COLUMNS_CHECK = String.raw`
import csv, io, json, math, os, re, sys, zipfile
workdir, ledger = sys.argv[1], sys.argv[2]
TEXT = "/tmp/ple_notes/text"
MAXF = 20_000_000
OPS = {"<=": lambda a, b: a <= b + 1e-9 * max(1, abs(b)), "<": lambda a, b: a < b, ">=": lambda a, b: a >= b - 1e-9 * max(1, abs(b)),
       ">": lambda a, b: a > b, "==": lambda a, b: abs(a - b) <= 1e-6 * max(1.0, abs(b))}

def s(v):
    return "" if v is None else str(v).strip()
def norm(v):
    return re.sub(r"[\W_]+", "", s(v).lower())
def number(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.match(r"^\s*([-+]?(?:\d[\d,]*\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*(?!x\s*\d)([A-Za-z%°Ωµ\x22\x27].{0,11})?$", str(v))
    try:
        return float(m.group(1).replace(",", "")) if m else None
    except ValueError:
        return None

class Table:
    def __init__(self, name, rows):
        self.name, self.head, self.rows = name, [], []
        rows = [list(r) for r in rows]
        # the header is the fullest line of text near the top
        best = max(range(min(len(rows), 12)), key=lambda i: (sum(bool(s(c)) and number(c) is None for c in rows[i]), -i), default=None)
        if best is not None:
            self.head = [norm(c) for c in rows[best]]
            self.title = [s(c) for c in rows[best]]
            self.rows = [r for r in rows[best + 1:] if sum(bool(s(c)) for c in r) >= 2]
    def col(self, name):
        n = norm(name)
        return self.head.index(n) if n and n in self.head else None
    def cell(self, row, i):
        return row[i] if i is not None and i < len(row) else None

def tables(name, data):
    low = name.lower()
    if low.endswith((".csv", ".tsv")):
        return [Table(name, csv.reader(io.StringIO(data.decode("utf-8-sig", "ignore")), delimiter="\t" if low.endswith(".tsv") else ","))]
    if low.endswith((".xlsx", ".xlsm")):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
        return [Table(name, ws.iter_rows(values_only=True)) for ws in wb.worksheets]
    return []

out, project = [], []   # (base name, tables)
def take(name, data, into, depth=0):
    if name.lower().endswith(".zip") and depth < 2:
        z = zipfile.ZipFile(io.BytesIO(data))
        for n in z.namelist()[:300]:
            if not n.endswith("/") and z.getinfo(n).file_size < MAXF:
                take(n, z.read(n), into, depth + 1)
        return
    try:
        t = [x for x in tables(name, data) if x.rows]
    except Exception:
        t = []
    if t:
        into.append((os.path.basename(name).lower(), t))
for root, dirs, files in os.walk(workdir):
    rel = [] if root == workdir else os.path.relpath(root, workdir).lower().split(os.sep)
    dirs[:] = [d for d in dirs if not d.startswith(".")] if len(rel) < 7 else []
    into = out if {"output", "outputs", "deliverables"} & set(rel) else project
    for f in files:
        p = os.path.join(root, f)
        if f.lower().endswith((".csv", ".tsv", ".xlsx", ".xlsm", ".zip")):
            try:
                if os.path.getsize(p) < MAXF:
                    take(f, open(p, "rb").read(), into)
            except Exception:
                pass
def find(store, file, *cols):
    base = os.path.basename(s(file).replace("\\", "/")).split("::")[-1].lower()
    hits = [t for n, ts in store if n == base for t in ts]
    return next((t for t in hits if all(t.col(c) is not None for c in cols)), None), bool(hits)

def close(have, want, raw):
    # half a unit of the last digit shown, or 1 percent
    m = re.search(r"\.(\d+)", s(raw))
    return abs(have - want) <= max(0.51 * 10 ** -(len(m.group(1)) if m else 0) if abs(want) >= 10 or m else 0, 0.01 * abs(want), 1e-9)

def lookup(file, keycol, key, valcol, default=None):
    t, _ = find(project + out, file, keycol, valcol)
    if t is None:
        raise ValueError("no table %s with columns %s and %s" % (file, keycol, valcol))
    k, v = t.col(keycol), t.col(valcol)
    for r in t.rows:
        a, b = number(t.cell(r, k)), number(key)
        if norm(t.cell(r, k)) == norm(key) or (a is not None and a == b):
            x = number(t.cell(r, v))
            return s(t.cell(r, v)) if x is None else x
    if default is not None:
        return default
    raise ValueError("%s has no row %s" % (file, s(key)))
SAFE = {"__builtins__": {}, "min": min, "max": max, "abs": abs, "sqrt": math.sqrt, "ceil": math.ceil, "floor": math.floor, "round": round, "lookup": lookup}
REF = re.compile(r"\[([^\[\]]+)\]")
def evaluate(expr, t, row):
    names = {}
    def sub(m):
        i = t.col(m.group(1))
        if i is None:
            raise KeyError(m.group(1))
        x = number(t.cell(row, i))
        names["_c%d" % i] = s(t.cell(row, i)) if x is None else x
        return "_c%d" % i
    code = REF.sub(sub, expr)
    if "__" in code or len(code) > 1000:
        raise ValueError("formula not allowed")
    return float(eval(code, dict(SAFE), names))

texts = {}
def text_of(file):
    if not texts:
        for root, _, fs in os.walk(TEXT):
            for f in fs:
                texts[f.lower()] = re.sub(r"\s+", " ", open(os.path.join(root, f), errors="ignore").read(2_000_000))
        texts[""] = ""
    base = os.path.basename(s(file).replace("\\", "/")).lower()
    return texts.get(base + ".txt") or texts.get(base)

def near(text, key, value):
    # None: the row's name is not in the text, so nothing can be said
    spots = [m.start() for m in re.finditer(r"(?<![\w-])" + re.escape(s(key)) + r"(?![\w-])", text)] if s(key) else []
    if not spots:
        return None
    for p in spots[:40]:
        for m in re.finditer(r"\d[\d,]*\.?\d*", text[max(0, p - 200):p + 400]):
            if abs(float(m.group(0).replace(",", "").rstrip(".") or 0) - value) <= 1e-6 * max(1, abs(value)):
                return True
    return False

try:
    data = json.load(open(ledger, encoding="utf8"))
    cols = [c for c in (data.get("columns") or []) if isinstance(c, dict)] if isinstance(data, dict) else []
except Exception:
    cols = None
if cols is None:
    print(json.dumps({"problems": [], "stats": {"ledger": "unreadable"}}))
    sys.exit(0)

problems, stats = [], {"columns": len(cols), "rows": 0, "wrong": 0, "over": 0, "unread": 0, "constant": 0, "dodged": 0, "chosen": sum(bool(s(c.get("chosen"))) for c in cols)}
named, dodged = set(), []
SUMS = re.compile(r"\b(calculat|comput|deriv|formula|sum of|total of|multipl|divid|interpolat|from (the )?(table|schedule|list|drawing|load|feeder|cable|input)|per (the )?(schedule|list))", re.I)
def say(where, rows, total, what):
    problems.append("Ledger values: %s: %d of %d rows %s: %s%s" % (where, len(rows), total, what, "; ".join(rows[:5]), " and %d more" % (len(rows) - 5) if len(rows) > 5 else ""))
for c in cols:
    where = "%s, column %s" % (s(c.get("file")), s(c.get("column")))
    t, exists = find(out, c.get("file"), c.get("column"))
    if t is None:
        problems.append("Ledger values: %s: %s" % (where, "no such column in that file" if exists else "no such deliverable table"))
        continue
    i, k = t.col(c.get("column")), t.col(c.get("key")) if c.get("key") else 0
    if k is None:
        problems.append("Ledger values: %s: the key column %s is not in the file" % (where, s(c.get("key"))))
        continue
    named.add((t.name, t.head[i]))
    src, formula, lim = c.get("from"), s(c.get("formula")), c.get("limit")
    if sum((bool(src), bool(formula), bool(s(c.get("chosen"))))) != 1:
        problems.append("Ledger values: %s: give exactly one of from, formula or chosen" % where)
        continue
    if formula and not REF.search(formula):
        stats["constant"] += 1
        problems.append("Ledger values: %s: the formula uses no column, so it is a typed-in number. Calculate it from the row's own inputs" % where)
        continue
    if formula and t.head[i] in [norm(x) for x in REF.findall(formula)]:
        problems.append("Ledger values: %s: the formula uses the column itself. Calculate it from the other columns" % where)
        continue
    if s(c.get("chosen")):
        # Trial 4: all 49 columns were called chosen, some with the reason "calculated"
        vals = [v for v in (number(t.cell(r, i)) for r in t.rows) if v is not None]
        if SUMS.search(s(c.get("chosen"))) or (len(vals) >= 8 and len(set(vals)) > 0.5 * len(vals)):
            dodged.append("%s: %s" % (os.path.basename(t.name), t.title[i]))
            stats["dodged"] += 1
    st = text = None
    if isinstance(src, dict):
        st, _ = find(project, src.get("file"), src.get("column"), src.get("key"))
        text = None if st else text_of(src.get("file"))
        if st is None and text is None:
            problems.append("Ledger values: %s: the source %s has no table with columns %s and %s" % (where, s(src.get("file")), s(src.get("column")), s(src.get("key"))))
            continue
    wrong, over, error, total = [], [], "", 0
    for r in t.rows:
        raw, key = t.cell(r, i), s(t.cell(r, k))
        have = number(raw)
        if have is None or not key:
            continue
        total += 1
        try:
            want = None
            if formula:
                want = evaluate(formula, t, r)
            elif st:
                a, b = st.col(src["key"]), st.col(src["column"])
                hits = [number(st.cell(x, b)) for x in st.rows if norm(st.cell(x, a)) == norm(key)]
                hits = [h for h in hits if h is not None]
                if not hits:
                    wrong.append("%s is not in the source" % key)
                elif not any(close(have, h, raw) for h in hits):
                    want = hits[0]
            elif text and near(text, key, have) is False:
                wrong.append("%s: %s is not beside its name in the source" % (key, s(raw)))
            if want is not None and not close(have, want, raw):
                wrong.append("%s: file has %s, %s gives %.4g" % (key, s(raw), "your formula" if formula else "the source", want))
        except KeyError as e:
            error = "the formula names a column that is not in the file: %s" % e
            break
        except Exception as e:
            stats["unread"] += 1
            error = "%s could not be calculated (%s)" % (key, str(e)[:120])
        if isinstance(lim, dict) and s(lim.get("op")) in OPS:
            try:
                top = lim.get("value")
                top = evaluate(top, t, r) if isinstance(top, str) and REF.search(top) else number(top)
                if top is not None and not OPS[s(lim["op"])](have, top):
                    over.append("%s: %s is not %s %g" % (key, s(raw), s(lim["op"]), top))
            except Exception:
                error = error or "the limit could not be read"
    stats["rows"] += total
    stats["wrong"] += len(wrong)
    stats["over"] += len(over)
    if wrong:
        say(where, wrong, total, "do not match where you say they come from")
    if over:
        say(where + (" (%s)" % s(c.get("rule")) if c.get("rule") else ""), over, total, "break the limit. Change the design")
    if error:
        problems.append("Ledger values: %s: %s" % (where, error))

if dodged:
    problems.insert(0, "Ledger values: %d column(s) are marked chosen, but their reason or their many different values show that they are calculated or copied: %s%s. Give each a formula or a from, so that the harness can recalculate it" % (len(dodged), "; ".join(dodged[:12]), " and %d more" % (len(dodged) - 12) if len(dodged) > 12 else ""))

# numeric columns nobody explained
rest = []
for name, ts in out:
    for t in ts:
        if len(t.rows) < 3:
            continue
        for i, h in enumerate(t.head):
            vals = [t.cell(r, i) for r in t.rows if s(t.cell(r, i))]
            if h and i and len(vals) >= 3 and sum(number(v) is not None for v in vals) >= 0.8 * len(vals) and (t.name, h) not in named:
                rest.append("%s: %s" % (os.path.basename(t.name), t.title[i]))
rest = list(dict.fromkeys(rest))
stats["unexplained"] = len(rest)
if rest:
    problems.append("Ledger values: %d numeric column(s) have no row in \"columns\", so their numbers have no stated origin: %s%s" % (len(rest), "; ".join(rest[:10]), " and %d more" % (len(rest) - 10) if len(rest) > 10 else ""))
print(json.dumps({"problems": problems, "stats": stats}))
`;

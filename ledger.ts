/**
 * Rung 6 (rule ledger): one row per binding rule, checked as "met AND cited".
 *
 * The checklist tracks deliverables and the register check (rung 3) counts
 * documents. Neither says, rule by rule, whether the design meets the rule and
 * whether the deliverable shows where the rule came from. The model keeps that
 * in /tmp/ple_notes/ledger.json; this file compares the ledger with the source
 * text and the deliverables. It cannot judge engineering: it only finds
 * missing, contradictory or uncited rows. Nothing here knows any task.
 *
 * PLE_LEDGER=on turns it on. The default is off, so a submission is unchanged
 * until a comparison shows that it helps. PLE_LEDGER_ROUNDS (default 2) is how
 * many stops it may block; later problems are only logged, so a rule that
 * truly cannot be met does not use up every send-back.
 */
import type {Relay} from './checklist.ts';
import {COLUMNS_CHECK, columnsOn} from './columns.ts';
import {fillerRows, type LedgerRow, lostRows} from './rows.ts';
import {reviewOn, rulesLeft} from './rules.ts';
import {load, save} from './state.ts';

export const LEDGER = '/tmp/ple_notes/ledger.json';
export const ledgerOn = (env: NodeJS.ProcessEnv = process.env): boolean => env.PLE_LEDGER === 'on';

export const LEDGER_NOTE = `

Rule ledger:
1. Before designing, write ${LEDGER} as {"rules": [...]}, one row for each binding rule in the project documents (limits, required methods, clearances, ratings, exclusions, deadlines). Start with the rules that apply to the whole project, because missing one of those spoils every item.
2. Fields: id ("R1", ...); source (document file name); clause (section or paragraph number, or "" if it has none); quote (the rule's exact words); applies_to ("all", or a list of item names as they appear in your deliverables); check (how you prove it); status (open, met, not_met or not_applicable); reason (needed for not_met and not_applicable). For a numeric rule also give limit ({"op": "<=", "value": 50}; op is one of <=, <, >=, >, ==) and actual (your worst-case value, in the same unit).
3. Design from the ledger. Mark a rule met only after a script has recomputed it from the final deliverables: write that script at /tmp/ple_notes/audit.py while you design, not at the end. It takes the output folder as its first argument (sys.argv[1]), opens the deliverables there (inside the zip too), recomputes each value from the project's input data, and prints one line per rule and item: PASS or FAIL, the rule id, the item, the recomputed value and the limit, such as "PASS R3 item-7 41.2 <= 50". A FAIL means the design changes. Never print a result the script did not compute. If two documents conflict, the row for the one that does not govern is not_applicable, and its reason names the one that does.
4. Cite every met rule in a deliverable: the same table row or paragraph names the document and the clause, and names the item when the rule is for particular items. A correct value without its source counts as unfinished.
5. Never delete a ledger row, and never fill rows in bulk: the check, limit and actual must belong to the rule the row quotes. Deleted rows are put back, and rows with copied values do not count. When you stop, the ledger is compared with the documents and your deliverables, and you are sent back for rules that are open, not met or not cited.`;

export const LEDGER_CHECK = String.raw`
import csv, io, json, os, re, sys, zipfile
workdir, ledger = sys.argv[1], sys.argv[2]
NOTES = "/tmp/ple_notes"
MAXF = 20_000_000
STATUSES = ("open", "met", "not_met", "not_applicable")
OPS = {"<=": lambda a, b: a <= b, "<": lambda a, b: a < b, ">=": lambda a, b: a >= b,
       ">": lambda a, b: a > b, "==": lambda a, b: abs(a - b) <= 1e-6 * max(1.0, abs(b))}

def done(problems, **stats):
    print(json.dumps({"problems": problems, "stats": stats}))
    sys.exit(0)

def s(v):
    return "" if v is None else str(v).strip()

def number(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.match(r"^\s*([-+]?(?:\d[\d,]*\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)", str(v))
    try:
        return float(m.group(1).replace(",", "")) if m else None
    except ValueError:
        return None

try:
    data = json.load(open(ledger, encoding="utf8"))
except FileNotFoundError:
    done(["Ledger: there is no rule ledger at %s. Write it as described, one row per binding rule" % ledger], rules=0)
except Exception as e:
    done(["Ledger: %s is not valid JSON (%s)" % (ledger, e)], rules=0)
rules = data.get("rules") if isinstance(data, dict) else data
if not isinstance(rules, list) or not rules or not all(isinstance(r, dict) for r in rules):
    done(["Ledger: %s must be {\"rules\": [...]} with at least one row" % ledger], rules=0)

# ---- names of documents, as a deliverable would write them
def stem(name):
    base = os.path.basename(s(name).replace("\\", "/")).split("::")[-1]
    for _ in range(2):
        base = re.sub(r"\.(txt|md|pdf|png|jpe?g|docx?|xlsx?|pptx?|csv|tsv|json|dxf|dwg|eml|msg)$", "", base, flags=re.I)
    return base

def loose(tokens):
    # "23_25_16" also matches "23 25 16"; "SI-1" does not match "SI-10"
    return re.compile(r"(?<![a-z0-9])" + r"[\W_]*".join(re.escape(t) for t in tokens) + r"(?![a-z0-9])", re.I)

def parts(name):
    # "Letter A / Standard B" names two documents; "site/Letter A.pdf" is a path
    return [x for x in re.split(r"\s+/\s+|\s*;\s*", s(name)) if x] or [""]

def doc_patterns(name):
    return [p for x in parts(name) for p in one_doc(x)]

def one_doc(name):
    toks = [t for t in re.split(r"[\W_]+", stem(name)) if t]
    if not toks:
        return []
    # the whole name; its words without revision and date; and each code in it:
    # "23 25 16", "SI-04", "EDS-26", "40 CFR 122", "29 CFR 1910.1200"
    skip = re.compile(r"^(rev|page|p|part|vol|ver|v|sheet|issue|draft|dated?|phase|ph)(?:\d+[a-z]?)?$", re.I)
    year = re.compile(r"^(19|20)\d\d$")
    out = [toks]
    title = [t for t in toks if not skip.match(t) and not t.isdigit()]
    if len(title) >= 2:
        out.append(title)
    n = 0
    while n < len(toks) and toks[n].isdigit():
        n += 1
    if n >= 2 and len("".join(toks[:n])) >= 5:
        out.append(toks[:n])
    for i in range(min(len(toks), 6)):
        a, b = toks[i], toks[i + 1:]
        if re.match(r"^[a-z]{1,5}\d{2,}[a-z]?$", a, re.I) and not skip.match(a):
            out.append([a])
        if re.match(r"^[a-z]{1,5}$", a, re.I) and not skip.match(a) and b and re.match(r"^\d{1,5}[a-z]?$", b[0], re.I) and (
                not year.match(b[0]) or (len(b) > 1 and re.match(r"^\d{3,4}$", b[1]) and not year.match(b[1]))):
            code = [a, b[0]]
            if i and toks[i - 1].isdigit():
                code.insert(0, toks[i - 1])
            if len(b) > 1 and b[1].isdigit() and len(b[1]) >= 3 and not year.match(b[1]):
                code.append(b[1])
            if len("".join(code)) >= 3:
                out.append(code)
    return [loose(t) for t in out]

def clause_pattern(clause):
    # the number in "Section 3.2.1 B", "para. 4" or "3-2.7"; words alone are not
    # matched. Citing a part of it (3.4.2 for 3.4) is more exact, so it counts
    m = re.search(r"\d+(?:[.-]\d+)*", s(clause))
    return re.compile(r"(?<![\w.-])" + re.escape(m.group(0)) + r"(?!\w)") if m else None

# ---- deliverables, as records (a table row, a paragraph, a JSON object)
def flat(x):
    if isinstance(x, dict):
        return " | ".join("%s: %s" % (k, flat(v)) for k, v in x.items())
    if isinstance(x, list):
        return ", ".join(flat(v) for v in x)
    return s(x)

def json_records(x, out):
    kids = list(x.values()) if isinstance(x, dict) else x if isinstance(x, list) else []
    nested = [k for k in kids if isinstance(k, dict) or (isinstance(k, list) and any(isinstance(i, (dict, list)) for i in k))]
    for k in nested:
        json_records(k, out)
    if isinstance(x, dict):
        out.append(" | ".join("%s: %s" % (k, flat(v)) for k, v in x.items() if not any(v is n for n in nested)))

def untag(x):
    x = re.sub(r"<[^>]+>", "", re.sub(r"</w:(?:p|tc)>|<w:(?:tab|br)[^>]*>", " ", x))
    return x.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&apos;", "'").replace("&amp;", "&")

def records(name, data):
    low = name.lower()
    if low.endswith((".csv", ".tsv")):
        text = data.decode("utf8", "ignore")
        return [" | ".join(r) for r in csv.reader(io.StringIO(text), delimiter="\t" if low.endswith(".tsv") else ",")]
    if low.endswith(".xlsx"):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        return [" | ".join(s(c) for c in r) for ws in wb.worksheets for r in ws.iter_rows(values_only=True)]
    if low.endswith(".docx"):
        xml = zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode("utf8", "ignore")
        rows = re.findall(r"<w:tr[ >].*?</w:tr>", xml, re.S)
        rest = re.sub(r"<w:tr[ >].*?</w:tr>", " ", xml, flags=re.S)
        return [untag(x) for x in rows + re.findall(r"<w:p[ >].*?</w:p>", rest, re.S)]
    if low.endswith(".json"):
        out = []
        json_records(json.loads(data.decode("utf8", "ignore")), out)
        return out
    if low.endswith(".pdf"):
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz
        return [b[4] for page in fitz.open(stream=data, filetype="pdf") for b in page.get_text("blocks")]
    if low.endswith((".md", ".txt", ".html", ".htm", ".tex")):
        text = data.decode("utf8", "ignore")
        if low.endswith((".html", ".htm")):
            text = re.sub(r"<[^>]+>", " ", re.sub(r"</(?:p|li|tr|h\d|div)>", "\n\n", text))
        # a table line, bullet or heading starts a new record
        return re.split(r"\n\s*\n|\n(?=\s*(?:\||[-*+] |\d+[.)] |#))", text)
    if low.endswith(".dxf"):
        lines = data.decode("utf8", "ignore").splitlines()
        return [v for c, v in zip(lines[0::2], lines[1::2]) if c.strip() in ("1", "3")]
    return []

recs, unread = [], []
def take(name, data, depth=0):
    if name.lower().endswith(".zip") and depth < 2:
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            for n in z.namelist()[:300]:
                if not n.endswith("/") and z.getinfo(n).file_size < MAXF:
                    take(n, z.read(n), depth + 1)
        except Exception:
            unread.append(name)
        return
    try:
        recs.extend(re.sub(r"\s+", " ", r).strip() for r in records(name, data) if r and r.strip())
    except Exception:
        unread.append(name)

for root, dirs, files in os.walk(workdir):
    rel = os.path.relpath(root, workdir).lower().split(os.sep)
    if len(rel) > 7:
        dirs[:] = []
        continue
    dirs[:] = [d for d in dirs if not d.startswith(".")]
    if not {"output", "outputs", "deliverables"} & set(rel):
        continue
    for f in files:
        p = os.path.join(root, f)
        try:
            if os.path.getsize(p) < MAXF:
                take(f, open(p, "rb").read())
        except OSError:
            pass
recs = list(dict.fromkeys(recs))

# ---- source text copies made by the inventory
sources = {}
for root, _, files in os.walk(os.path.join(NOTES, "text")):
    for f in files:
        try:
            sources[os.path.join(root, f)] = open(os.path.join(root, f), errors="ignore").read(600000)
        except OSError:
            pass
def words(t):
    return re.findall(r"[a-z0-9]+", t.lower())
grams = {}
def in_source(quote, paths):
    q = words(quote)
    if len(q) < 4:
        return True  # too short to judge
    want = [tuple(q[i:i + 4]) for i in range(len(q) - 3)]
    for p in paths:
        if p not in grams:
            w = words(sources[p])
            grams[p] = {tuple(w[i:i + 4]) for i in range(len(w) - 3)}
        if sum(g in grams[p] for g in want) >= 0.6 * len(want):
            return True
    return False
def files_of(name):
    return list(dict.fromkeys(p for x in parts(name) for p in one_file(x)))
def one_file(name):
    want = stem(name).lower()
    exact = [p for p in sources if stem(p).lower() == want]
    if exact:
        return exact
    pats = one_doc(name)
    return [p for p in sources if any(x.search(stem(p)) for x in pats)]

bad = {k: [] for k in ("shape", "contra", "not_met", "open", "uncited", "noclause", "noitem", "quote")}
covered, seen, count = set(), set(), {k: 0 for k in STATUSES}
for i, r in enumerate(rules):
    rid = s(r.get("id")) or "row %d" % (i + 1)
    if not s(r.get("id")) or rid in seen:
        bad["shape"].append("%s (id missing or used twice)" % rid)
    seen.add(rid)
    st, src = s(r.get("status")), s(r.get("source"))
    if st not in STATUSES:
        bad["shape"].append("%s (status must be one of %s)" % (rid, ", ".join(STATUSES)))
        continue
    count[st] += 1
    if not src or not s(r.get("quote")):
        bad["shape"].append("%s (needs source and quote)" % rid)
        continue
    paths = files_of(src)
    covered.update(paths)
    if paths and not in_source(s(r.get("quote")), paths):
        bad["quote"].append("%s (%s)" % (rid, src))
    if st == "open":
        bad["open"].append(rid)
        continue
    if st in ("not_met", "not_applicable") and len(s(r.get("reason"))) < 15:
        bad["shape"].append("%s (%s needs a real reason)" % (rid, st))
    if st == "not_applicable":
        continue
    if st == "not_met":
        bad["not_met"].append("%s (%s: %s)" % (rid, src, s(r.get("quote"))[:80]))
        continue
    if not s(r.get("check")):
        bad["shape"].append("%s (met needs a check)" % rid)
    lim = r.get("limit")
    if isinstance(lim, dict) and lim:
        op, want, have = s(lim.get("op")), number(lim.get("value")), number(r.get("actual"))
        if op not in OPS or want is None or have is None:
            bad["shape"].append("%s (a numeric rule needs limit op, limit value and actual)" % rid)
        elif not OPS[op](have, want):
            bad["contra"].append("%s (actual %g is not %s %g)" % (rid, have, op, want))
    pats = doc_patterns(src)
    named = [t for t in recs if any(p.search(t) for p in pats)]
    if unread:
        continue  # a deliverable could not be opened here, so "not cited" would be a guess
    if not named:
        bad["uncited"].append("%s (%s)" % (rid, src))
        continue
    cp = clause_pattern(r.get("clause"))
    if cp:
        # the clause must stand apart from the document's own number
        named = [t for t in named if any(cp.search(p.sub(" ", t)) for p in pats if p.search(t))]
        if not named:
            bad["noclause"].append("%s (%s, %s)" % (rid, src, s(r.get("clause"))))
            continue
    items = r.get("applies_to")
    items = [items] if isinstance(items, str) else items if isinstance(items, list) else []
    items = [s(x) for x in items if s(x) and s(x).lower() not in ("all", "project", "project-wide", "whole project", "every item")]
    lost = []
    for it in items:
        toks = [t for t in re.split(r"[\W_]+", it) if t]
        if toks and not any(loose(toks).search(t) for t in named):
            lost.append(it)
    if lost:
        bad["noitem"].append("%s (%s: %s)" % (rid, src, ", ".join(lost[:4])))

# ---- documents that state binding rules but have no row
STRONG = re.compile(r"\b(shall|must|not exceed|no more than|prohibited|not be less than|is required|are required)\b", re.I)
FLAG = re.compile(r"(?<![a-z])(superseded|cancel+ed|obsolete|void|withdrawn)(?![a-z])", re.I)
try:
    flags = {x["path"]: x.get("flag", "") for x in json.load(open(os.path.join(NOTES, "inventory.json")))}
except Exception:
    flags = {}
def current(p):
    rel = os.path.relpath(p, os.path.join(NOTES, "text"))
    f = flags.get(rel[:-4] if rel.endswith(".txt") else rel, "")
    return not FLAG.search(rel) and (not f or f.startswith("several revisions"))
binding = [p for p, t in sources.items() if STRONG.search(t) and current(p)
           and stem(p).lower() not in ("task", "readme", "brief")]
gap = sorted(stem(p) for p in binding if p not in covered)

SAY = [
    ("contra", "are marked met, but their own numbers break the limit. Fix the design, not the ledger"),
    ("not_met", "are not met. Change the design so that they are; if a document makes that impossible, say so in the deliverable"),
    ("open", "are still open. Prove each from the final deliverables, then mark it"),
    ("uncited", "are met but no deliverable names the document they come from. Cite document and clause beside the value"),
    ("noclause", "are cited without their clause. Put the clause in the same row or paragraph as the document"),
    ("noitem", "are cited, but not beside these items they apply to. Name the item and the source in one row or paragraph"),
    ("quote", "have a quote that is not in the document they name. Re-read the document and correct the rule or its source"),
    ("shape", "are incomplete"),
]
problems = ["Ledger: %d rule(s) %s: %s%s" % (len(bad[k]), text, "; ".join(bad[k][:8]), " and %d more" % (len(bad[k]) - 8) if len(bad[k]) > 8 else "")
            for k, text in SAY if bad[k]]
if len(binding) >= 3 and len(gap) > 0.3 * len(binding):
    problems.append("Ledger: %d of the %d current documents that state binding rules have no row: %s. Add their rules, or one not_applicable row with the reason"
                    % (len(gap), len(binding), ", ".join(gap[:10])))
done(problems, rules=len(rules), ids=sorted(seen), quote_ids=[x.split(" (")[0] for x in bad["quote"]], records=len(recs), unread=unread[:5], binding=len(binding), gap=len(gap),
     **count, **{"bad_" + k: len(v) for k, v in bad.items()})
`;

/**
 * Rung 6b (first paid trial, one run): the model marked every rule met at every
 * stop while many of its values were wrong, so "met" now needs a check that ran.
 * This runs the model's own audit.py on the deliverables, then on copies with
 * the numbers raised, the numbers lowered, the words replaced, or rows removed. A rule whose
 * line stays PASS on all of them is not computed from the files. A copy that
 * crashes the script says nothing. It cannot tell a wrong formula from a right one.
 */
const PROOF = String.raw`
import csv, io, json, os, re, shutil, subprocess, sys, tempfile, zipfile
workdir, ledger, audit = sys.argv[1:4]
MAXF = 20_000_000
LINE = re.compile(r"^\s*(PASS|FAIL)\b[\s:|-]*(.*)$")

def outputs():
    found = []
    for root, dirs, files in os.walk(workdir):
        depth = 0 if root == workdir else os.path.relpath(root, workdir).count(os.sep) + 1
        dirs[:] = [] if depth > 5 else [d for d in dirs if not d.startswith(".")]
        if os.path.basename(root).lower() in ("output", "outputs", "deliverables"):
            size = sum(os.path.getsize(os.path.join(a, f)) for a, _, fs in os.walk(root) for f in fs)
            if size:
                found.append((depth, root, size))
            dirs[:] = []
    return min(found)[1:] if found else (workdir, None)

def run(folder, seconds):
    try:
        p = subprocess.run([sys.executable, audit, folder], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=seconds, cwd=os.path.dirname(audit))
        text = p.stdout.decode("utf8", "replace")
    except subprocess.TimeoutExpired:
        return None, "Traceback: the script did not finish in %d s" % seconds
    except Exception as e:
        return None, "Traceback: %s" % e
    return (None if "Traceback (most recent call last)" in text else text), text

def verdicts(text, ids):
    # rule id -> [passes, fails]; the id must be the first word of the line
    out = {}
    for line in text.splitlines():
        m = LINE.match(line)
        word = re.match(r"[\w.-]+", m.group(2)) if m else None
        rid = word.group(0).rstrip(".-") if word else None
        if rid in ids:
            out.setdefault(rid, [0, 0])[m.group(1) == "FAIL"] += 1
    return out

NUM = re.compile(r"(?<![\w.])\d+(?:,\d{3})*(?:\.\d+)?(?![\w])")
def change(v, how):
    if isinstance(v, bool) or v is None or how == "fewer":
        return v
    if isinstance(v, (int, float)):
        return v if how == "words" else v * 7.3 + 1000 if how == "up" else v / 97.0
    v = str(v)
    if how == "words":
        return v if re.fullmatch(r"\s*[-+]?[\d.,]*\s*%?", v) else "zzz"
    return NUM.sub(lambda m: "%.4f" % change(float(m.group(0).replace(",", "")), how), v)

def alter(name, data, how):
    low = name.lower()
    if low.endswith(".zip"):
        src, buf = zipfile.ZipFile(io.BytesIO(data)), io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for n in src.namelist():
                if not n.endswith("/"):
                    z.writestr(n, alter(n, src.read(n), how))
        return buf.getvalue()
    if low.endswith((".csv", ".tsv")):
        sep = "\t" if low.endswith(".tsv") else ","
        rows = list(csv.reader(io.StringIO(data.decode("utf8", "replace")), delimiter=sep))
        rows = rows[:1 + len(rows) // 3] if how == "fewer" else rows
        buf = io.StringIO()
        # the header and the first column (row names) stay, so rows can be found
        csv.writer(buf, delimiter=sep, lineterminator="\n").writerows(
            [r if i == 0 else r[:1] + [change(c, how) for c in r[1:]] for i, r in enumerate(rows)])
        return buf.getvalue().encode()
    if low.endswith(".xlsx"):
        import openpyxl
        wb, buf = openpyxl.load_workbook(io.BytesIO(data)), io.BytesIO()
        for ws in wb.worksheets:
            if how == "fewer" and ws.max_row > 3:
                ws.delete_rows(2 + ws.max_row // 3, ws.max_row)
            for i, row in enumerate(ws.iter_rows()):
                for c in row[1:] if i else ():
                    if c.value is not None and type(c).__name__ != "MergedCell":
                        c.value = change(c.value, how)
        wb.save(buf)
        return buf.getvalue()
    if low.endswith(".json"):
        def walk(x):
            return {k: walk(v) for k, v in x.items()} if isinstance(x, dict) else [walk(v) for v in (x[:len(x) // 3] if how == "fewer" else x)] if isinstance(x, list) else change(x, how)
        return json.dumps(walk(json.loads(data))).encode()
    if low.endswith((".md", ".txt")):
        text = data.decode("utf8", "replace")
        if how == "fewer":
            return text[:len(text) // 3].encode()
        return (re.sub(r"[A-Za-z]{3,}", "zzz", text) if how == "words" else change(text, how)).encode()
    return data

try:
    data = json.load(open(ledger, encoding="utf8"))
    rules = [r for r in (data.get("rules") if isinstance(data, dict) else data) if isinstance(r, dict)]
except Exception:
    rules = []
ids = {str(r.get("id")) for r in rules if r.get("id")}
met = [str(r.get("id")) for r in rules if r.get("id") and r.get("status") == "met"]
folder, size = outputs()
text, shown = run(folder, 90) if os.path.isfile(audit) else (None, "")
res = {"exists": os.path.isfile(audit), "crashed": text is None and os.path.isfile(audit), "tail": shown[-1500:],
       "pass": 0, "fails": [], "met": len(met), "unproved": [], "fixed": [], "copies": 0}
if text is not None:
    lines = [m for m in map(LINE.match, text.splitlines()) if m]
    res["pass"] = sum(m.group(1) == "PASS" for m in lines)
    res["fails"] = [m.group(0).strip()[:300] for m in lines if m.group(1) == "FAIL"]
    base = verdicts(text, ids)
    res["unproved"] = [i for i in met if i not in base]
    same = {i for i in met if i in base and not base[i][1]}
    if same and size and size < MAXF:
        for how in ("up", "down", "words", "fewer"):
            top = tempfile.mkdtemp(prefix="ple_alter_")
            try:
                for a, _, fs in os.walk(folder):
                    for f in fs:
                        src = os.path.join(a, f)
                        dst = os.path.join(top, os.path.relpath(src, folder))
                        os.makedirs(os.path.dirname(dst), exist_ok=True)
                        raw = open(src, "rb").read()
                        try:
                            raw = alter(f, raw, how)
                        except Exception:
                            pass
                        open(dst, "wb").write(raw)
                changed, _ = run(top, 40)
            finally:
                shutil.rmtree(top, ignore_errors=True)
            if changed is None:
                continue
            res["copies"] += 1
            now = verdicts(changed, ids)
            # Trial 3: a script of typed-in numbers quit early on a damaged copy,
            # and its silence counted as proof. Only the rule's own FAIL counts.
            same = {i for i in same if not now.get(i, [0, 0])[1]}
        if res["copies"]:
            res["fixed"] = sorted(same)
print(json.dumps(res))
`;

export interface Proof {exists: boolean; crashed: boolean; tail: string; pass: number; fails: string[]; met: number; unproved: string[]; fixed: string[]; copies: number}

/** Runs the model's audit script and tests whether its PASS lines depend on the deliverables. */
export async function runProof(relay: Relay, workdir: string, audit: string): Promise<Proof | undefined> {
	try {
		const b64 = Buffer.from(PROOF).toString('base64');
		const r = await relay('exec', {command: `echo ${b64} | base64 -d > /tmp/ple_proof.py && python3 /tmp/ple_proof.py ${JSON.stringify(workdir)} ${LEDGER} ${audit}`, timeout_sec: 300});
		const p = JSON.parse((r.output ?? '').trim().split('\n').pop() ?? '') as Proof;
		console.error(`PLE_PROOF ${JSON.stringify({pass: p.pass, fail: p.fails.length, crashed: p.crashed, met: p.met, unproved: p.unproved.length, fixed: p.fixed.length, copies: p.copies})}`);
		return p;
	} catch (err) {
		console.error(`PLE_PROOF failed: ${String(err).slice(0, 200)}`);
		return undefined;
	}
}

/** What still stops "met" from being accepted, as lines for the send-back. */
export function proofProblems(p: Proof): string[] {
	const out: string[] = [];
	const some = (ids: string[]) => ids.slice(0, 12).join(', ') + (ids.length > 12 ? ` and ${ids.length - 12} more` : '');
	if (p.fixed.length) out.push(`These rules print PASS even when the values in your files are changed, so the script is not checking the files: ${some(p.fixed)}. Read the value from the deliverable, recompute it, and compare.`);
	if (p.unproved.length) out.push(`These rules are marked met, but the script prints no line that starts with PASS or FAIL and their id: ${some(p.unproved)}. Add a real check, or set the rule back to open.`);
	return out;
}

/** Copies the ledger and the audit script into the run log, so they outlive the task container. */
export function notesSaver(relay: Relay, files: string[]): () => Promise<void> {
	const last = new Map<string, string>();
	return async () => {
		for (const path of files) {
			try {
				const b64 = (await relay('read_file', {path})).content_b64 ?? '';
				if (!b64 || b64 === last.get(path) || b64.length > 400_000) continue;
				last.set(path, b64);
				const parts = b64.match(/.{1,1600}/g) ?? [];
				parts.forEach((part, i) => console.error(`PLE_SAVE ${path} ${i + 1}/${parts.length} ${part}`));
			} catch {
				// not written yet
			}
		}
	};
}

/** Numbers that do not follow from their stated source or formula, as send-back lines. */
export async function columnProblems(relay: Relay, workdir: string): Promise<string[]> {
	try {
		const b64 = Buffer.from(COLUMNS_CHECK).toString('base64');
		const r = await relay('exec', {command: `echo ${b64} | base64 -d > /tmp/ple_columns.py && python3 /tmp/ple_columns.py ${JSON.stringify(workdir)} ${LEDGER}`, timeout_sec: 120});
		const res = JSON.parse((r.output ?? '').trim().split('\n').pop() ?? '') as {problems: string[]; stats: object};
		console.error(`PLE_COLUMNS ${JSON.stringify({...res.stats, problems: res.problems.length})}`);
		return res.problems;
	} catch (err) {
		console.error(`PLE_COLUMNS failed: ${String(err).slice(0, 200)}`);
		return [];
	}
}

/**
 * A checker for one run. It remembers the rows it has seen, so a row cannot be
 * dropped to pass, and counts its rounds. Off, it does nothing at all.
 */
export function ledgerChecker(relay: Relay, workdir: string, env: NodeJS.ProcessEnv = process.env): () => Promise<string[]> {
	const seen = new Set<string>();
	const maxRounds = Number(env.PLE_LEDGER_ROUNDS ?? 2);
	let rounds = 0;
	let kept = load<LedgerRow[]>(env, 'ledger_rows.json') ?? [];

	/** Puts deleted rows back and finds rows filled with copied values. */
	const guard = async (): Promise<{problems: string[]; filler: number[]; restored: number}> => {
		const problems: string[] = [];
		let data: any;
		try {
			data = JSON.parse(Buffer.from((await relay('read_file', {path: LEDGER})).content_b64 ?? '', 'base64').toString('utf8'));
		} catch {
			return {problems, filler: [], restored: 0}; // LEDGER_CHECK reports it
		}
		let rules: LedgerRow[] = Array.isArray(data) ? data : data?.rules;
		if (!Array.isArray(rules) || !rules.every((r) => r && typeof r === 'object')) return {problems, filler: [], restored: 0};
		const lost = lostRows(kept, rules);
		let restored = 0;
		if (lost.length) {
			const all = [...rules, ...lost];
			try {
				const next = Array.isArray(data) ? all : {...data, rules: all};
				await relay('write_file', {path: LEDGER, content_b64: Buffer.from(JSON.stringify(next, null, 1)).toString('base64')});
				rules = all;
				restored = lost.length;
				problems.push(`Ledger: ${lost.length} row(s) you had deleted were put back (${lost.slice(0, 8).map((r) => r.id).join(', ')}). Add or change rows in the file as it is now; do not write a new ledger with only some of the rules`);
			} catch {
				// The ids check below still reports them.
			}
		}
		const filler = [...fillerRows(rules)];
		if (filler.length) problems.push(`Ledger: ${filler.length} row(s) carry the same copied values for different rules, so they prove nothing and do not count: ${filler.slice(0, 8).map((i) => rules[i].id).join(', ')}. For each rule that applies, give its own check, limit and actual from the deliverables. Set the others aside with a reason that fits them, at most 25 for one reason`);
		const skip = new Set(filler);
		// Copied rows never replace what is remembered.
		kept = [...rules.filter((_, i) => !skip.has(i)), ...(restored ? [] : lost)];
		save(env, 'ledger_rows.json', kept);
		return {problems, filler, restored};
	};

	return async () => {
		if (!ledgerOn(env)) return [];
		try {
			const own = await guard();
			const b64 = Buffer.from(LEDGER_CHECK).toString('base64');
			const r = await relay('exec', {command: `echo ${b64} | base64 -d > /tmp/ple_ledger.py && python3 /tmp/ple_ledger.py ${JSON.stringify(workdir)} ${LEDGER}`, timeout_sec: 120});
			const res = JSON.parse((r.output ?? '').trim().split('\n').pop() ?? '') as {problems: string[]; stats: {ids?: string[]; quote_ids?: string[]}};
			const {ids = [], quote_ids = [], ...stats} = res.stats;
			// A row told to correct its quote may change it without being put back.
			if (quote_ids.length) {
				kept = kept.filter((r) => !quote_ids.includes(String(r.id ?? '')));
				save(env, 'ledger_rows.json', kept);
			}
			const gone = [...seen].filter((id) => !ids.includes(id));
			for (const id of ids) seen.add(id);
			const problems = [...res.problems];
			if (reviewOn(env)) problems.push(...(await rulesLeft(relay, own.filler)));
			if (columnsOn(env)) problems.unshift(...(await columnProblems(relay, workdir)));
			if (gone.length) problems.unshift(`Ledger: ${gone.length} rule(s) were removed. Put them back, or mark them not_applicable with the reason: ${gone.slice(0, 8).join(', ')}`);
			problems.unshift(...own.problems);
			const blocks = problems.length > 0 && rounds < maxRounds;
			if (blocks) rounds += 1;
			console.error(`PLE_LEDGER ${JSON.stringify({...stats, removed: gone.length, restored: own.restored, filler: own.filler.length, problems: problems.length, round: rounds, blocks})}`);
			return blocks ? problems : [];
		} catch (err) {
			console.error(`PLE_LEDGER failed: ${String(err).slice(0, 200)}`);
			return [];
		}
	};
}

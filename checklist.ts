/**
 * Rung 1 of the dev ladder (not part of the official starter): a checklist the
 * model writes and keeps, plus a check when the model tries to stop.
 *
 * PLE_CHECKLIST selects the mode:
 *   off    - nothing changes (use it for a baseline run)
 *   self   - the model writes and ticks its own checklist; when it stops with
 *            items still open (or no checklist), it is sent back to work.
 *            Ticks are also verified, but only logged (the false-done rate).
 *   verify - as self, and ticks that fail verification count as open.
 *            The default since 2026-12-23: the official runner sets no
 *            PLE_ variables, so the default is what a submission runs.
 * PLE_CHECKLIST_SENDBACKS caps the send-backs (default 3).
 *
 * The checklist lives in /tmp/ple_notes in the task container, outside the
 * deliverables. Nothing here knows any task's answer: every check compares the
 * model's own claims with the instruction, the tool log, or the files it wrote.
 */
import {consistencyProblems} from './consistency.ts';
import {LEDGER, LEDGER_NOTE, ledgerChecker, ledgerOn, notesSaver, proofProblems, runProof} from './ledger.ts';
import {COLUMNS_NOTE, columnsOn} from './columns.ts';
import {readFileSync} from 'node:fs';
import {addLine, load, loadLines, save} from './state.ts';
import type {Row} from './inventory.ts';
import {type Prints, SKIPPED, Seen, handOver, notRuledOut, openedText, unopened} from './opened.ts';
import type {ExtensionAPI} from '@earendil-works/pi-coding-agent';
import {gapsOn, signProblems} from './gaps.ts';
import {OwnFailures, limitProblems, limitsOn} from './limits.ts';
import {Numbers, valueProblems} from './trace.ts';
import {type Named, namedOutputs, requiredOutputs} from './writecheck.ts';

export type Mode = 'off' | 'self' | 'verify';
export type Relay = (route: string, body: object) => Promise<{output?: string; content_b64?: string}>;

export interface Item {
	id?: string;
	kind?: string;
	quote?: string;
	target?: string;
	where?: string;
	status?: string;
	evidence?: string;
}

export const NOTES_DIR = '/tmp/ple_notes';
export const AUDIT = `${NOTES_DIR}/audit.py`;
export const CHECKLIST = `${NOTES_DIR}/checklist.json`;
const KINDS = ['read', 'compute', 'write', 'answer'];
const STATUSES = ['open', 'done', 'cannot_do'];

export function note(mode: Mode): string {
	const verify =
		mode === 'verify'
			? ' Every item marked done will be checked against the files and your tool history.'
			: '';
	return `

Working method (checklist):
1. First, write ${CHECKLIST} as {"items": [...]}: one item per deliverable file, input file or source to read, value to compute, and question to answer. Fields: id ("C1", ...); kind (read, compute, write or answer); quote (the instruction's exact words asking for it; may be empty for read); target (file to read, or deliverable path); where (optional sheet, section or column); status (open, done or cannot_do); evidence (for done, the output path and cell or the value; for cannot_do, the reason).
2. Update it as you work. Mark done only when the result is really in the deliverable. Add items as you find work; never delete or reword items. An honest cannot_do with its reason beats a false done.
3. Keep a read index in ${NOTES_DIR}/notes.md (path, pages or sheets, key facts and numbers per file) and check it before re-reading.
4. A reply with no tool call ends the run: while any item is open, every reply calls a tool. When you stop, the checklist is checked and you are sent back if items are open.
5. A constraint or requirements register gives every project document that sets a requirement, limit or instruction its own rows, naming the document and the governing value: specifications, site instructions, permits, revisions, RFI answers and vendor limits. A register citing only a few documents, or none of their values, is sent back.
6. Your files must agree with each other: a fact in two files has one value, a drawing of a table shows every row with the same values, and a schedule never books one crew, skid or unit for two jobs at once unless the documents allow it.${verify}`;
}

export function normalize(s: string): string {
	return s
		.toLowerCase()
		.replace(/[`*_>#"'“”‘’]/g, '')
		.replace(/\s+/g, ' ')
		.trim();
}

/** Parses checklist JSON text into items, or returns an error message. */
export function parseChecklist(text: string): {items?: Item[]; error?: string} {
	let data: unknown;
	try {
		data = JSON.parse(text);
	} catch (err) {
		return {error: `${CHECKLIST} is not valid JSON (${(err as Error).message}).`};
	}
	const items = Array.isArray(data) ? data : (data as {items?: unknown})?.items;
	if (!Array.isArray(items) || items.length === 0) {
		return {error: `${CHECKLIST} must be {"items": [...]} with at least one item.`};
	}
	return {items: items as Item[]};
}

/** Problems a reader can see from the checklist and the instruction alone. */
export function shapeProblems(items: Item[]): string[] {
	const out: string[] = [];
	const seen = new Set<string>();
	items.forEach((it, i) => {
		const id = it.id || `item ${i + 1}`;
		if (!it.id) out.push(`${id}: has no id.`);
		else if (seen.has(it.id)) out.push(`${id}: the id is used twice.`);
		seen.add(it.id ?? '');
		if (!KINDS.includes(it.kind ?? '')) out.push(`${id}: kind must be one of ${KINDS.join(', ')}.`);
		if (!STATUSES.includes(it.status ?? '')) out.push(`${id}: status must be one of ${STATUSES.join(', ')}.`);
	});
	return out;
}

export function openItems(items: Item[]): Item[] {
	return items.filter((it) => it.status !== 'done' && it.status !== 'cannot_do');
}

/** Share of the quote's 4-word runs found in the instruction (1 for very short quotes found whole). */
export function quoteMatch(quote: string, instruction: string): number {
	const q = normalize(quote);
	const text = normalize(instruction);
	if (text.includes(q)) return 1;
	const w = q.split(' ');
	if (w.length < 6) return 0;
	let hit = 0;
	for (let i = 0; i + 4 <= w.length; i++) if (text.includes(w.slice(i, i + 4).join(' '))) hit++;
	return hit / (w.length - 3);
}

/**
 * Write, compute and answer items must quote the instruction (60% of 4-word
 * runs, so a dropped comma or word does not fail it). Read items are the
 * model's own plan, so run 39 showed they rarely have an instruction quote:
 * they are checked against the tool log instead.
 */
export function quoteProblems(items: Item[], instruction: string): string[] {
	const out: string[] = [];
	for (const it of items) {
		if (it.kind === 'read') continue;
		const q = normalize(it.quote ?? '');
		if (q.length < 3) out.push(`${it.id}: has no quote from the instruction.`);
		else if (quoteMatch(q, instruction) < 0.6) out.push(`${it.id}: its quote is not in the instruction; copy the exact words.`);
	}
	return out;
}

/** Faults in the checklist, and checks that were mostly wrong so far. Sent only along with a real problem. */
const BOOKKEEPING = /has no quote from|quote is not in the instruction|has no id|id is used twice|kind must be one of|status must be one of|cannot_do needs a real reason|: was removed\. Put it back|^These parts of the instruction ask|target file (?!.*\.\w{2,5} does not exist).* does not exist|^Value source: |the last run of your own scripts/;

const ASK =
	/\b(must|shall|should|required?|provide|calculate|compute|determine|report|include|deliver|submit|prepare|state|list|estimate|check|verify|size|select|recommend)\b/i;

function words(s: string): string[] {
	return normalize(s)
		.split(/[^a-z0-9.]+/)
		.filter((w) => w.length > 3);
}

/** Sentences of the instruction that ask for something but no item quotes. */
export function uncovered(items: Item[], instruction: string, max = 8): string[] {
	const sentences = instruction
		.split(/(?<=[.!?])\s+|\n+/)
		.map((s) => s.trim())
		.filter((s) => s.length >= 20 && s.length <= 400 && ASK.test(s));
	const quoted = items.map((it) => new Set(words(it.quote ?? '')));
	const out: string[] = [];
	for (const s of sentences) {
		const ws = words(s);
		if (ws.length === 0) continue;
		const covered = quoted.some((q) => ws.filter((w) => q.has(w)).length / ws.length >= 0.5);
		if (!covered) out.push(s.length > 200 ? `${s.slice(0, 200)}...` : s);
		if (out.length >= max) break;
	}
	return out;
}

/** True if the tool log shows `target` was opened by a read or named in a command. */
/**
 * Names in a read item's target that must show up in the read log. A target can
 * list several files ("a.xlsx, b.xlsx"), use a glob ("drawings/*.dxf") or a
 * range ("M-PID-101..104"); each becomes the part a command would contain.
 */
export function targetKeys(target: string): string[] {
	const keys: string[] = [];
	for (const raw of (target ?? '').split(/[,;\s()]+/)) {
		const tok = raw.trim().replace(/^[./]+/, '');
		if (tok.length < 4 || !(/[./]/.test(tok) || /[A-Za-z]+-\d/.test(tok))) continue;
		let key = tok.split('/').pop() ?? tok;
		const cut = key.search(/\*|\.\./);
		if (cut >= 0) key = key.slice(0, cut);
		else key = key.replace(/\.[A-Za-z0-9]{2,5}$/, '');
		// "drawings/*.dxf": nothing before the glob, so the folder is the key.
		const dir = tok.includes('/') ? tok.slice(0, tok.lastIndexOf('/')) : '';
		if (key.length < 3 && cut >= 0 && dir) key = dir.split('/').pop() ?? dir;
		if (key.length >= 3) keys.push(key);
	}
	return keys;
}

/** Target names (from targetKeys) that no logged read or command mentions. */
export function unreadKeys(target: string, log: string[]): string[] {
	const keys = targetKeys(target);
	if (!keys.length) return (target ?? '').trim() ? [target.trim()] : ['its target'];
	const globDirs = log.flatMap((e) => [...e.matchAll(/([\w./-]+)\/\*/g)].map((m) => m[1].split('/').pop() ?? ''));
	return keys.filter((k) => !log.some((e) => e.includes(k)) && !globDirs.some((d) => d && target.includes(d + '/')));
}

/** True when most named files of a read item were opened (70%, so one stray name does not block). */
export function wasRead(target: string, log: string[]): boolean {
	const keys = targetKeys(target);
	const missing = unreadKeys(target, log);
	if (!keys.length) return missing.length === 0 || log.some((e) => e.includes((target ?? '').trim()));
	return missing.length <= Math.floor(keys.length * 0.3);
}

/**
 * Python run inside the task container: checks done write/compute/answer items
 * against the files themselves. Prints one JSON object {id: problem}.
 */
export const CHECKER = String.raw`
import base64, json, os, re, sys, zipfile, io
req = json.loads(base64.b64decode(sys.argv[1]))
since = req.get("since") or 0
workdir = req.get("workdir") or "/"
PLACE = re.compile(r"\b(TBD|TODO|lorem ipsum|FIXME|to be determined|INSERT .{0,20} HERE)\b|(?-i:\bPLACEHOLDER\b)|[\[<{(]\s*placeholder|\bplaceholder (?:text|value|here)\b", re.I)
NUM = re.compile(r"[-+]?\d[\d,]*\.?\d*(?:[eE][-+]?\d+)?")
TEXTY = (".xml", ".txt", ".csv", ".md", ".json", ".html", ".htm", ".tex", ".svg", ".py", ".yaml", ".yml", ".rels")
def text_of(data, depth=0):
    if data[:2] == b"PK" and depth < 2:
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            parts = []
            for n in z.namelist():
                b = z.read(n)
                if n.lower().endswith(TEXTY):
                    parts.append(n + "\n" + b.decode("utf8", "ignore"))
                elif b[:2] == b"PK":
                    parts.append(text_of(b, depth + 1))
            return re.sub(r"<[^>]+>", " ", "\n".join(parts))
        except Exception:
            pass
    return data.decode("utf8", "ignore")
def nums(s):
    out = []
    for m in NUM.findall(s):
        try: out.append(float(m.replace(",", "")))
        except ValueError: pass
    return out
def thin_reason(path, text, data=None):
    low = path.lower()
    src = io.BytesIO(data) if data is not None else path
    if low.endswith((".csv", ".tsv")):
        rows = [r for r in text.splitlines() if r.strip(" ,\t")]
        if len(rows) < 2:
            return "has a header but no data rows"
    elif low.endswith(".json"):
        try:
            data = json.loads(text)
        except Exception:
            return None
        # Stress test: {"exceedances": 0, "pass": false} is a real answer, so
        # zero and false count as filled; only nulls, "" and empty lists do not.
        def filled(x):
            if isinstance(x, dict): return any(filled(v) for v in x.values())
            if isinstance(x, list): return any(filled(v) for v in x)
            return x is not None and x != ""
        if not filled(data):
            return "holds only empty values"
    elif low.endswith(".xlsx"):
        try:
            z = zipfile.ZipFile(src)
            sheets = [n for n in z.namelist() if n.startswith("xl/worksheets/") and n.endswith(".xml")]
            xml = [z.read(n).decode("utf8", "ignore") for n in sheets]
            if sheets and max(len(re.findall(r"<row[ >]", x)) for x in xml) < 2:
                return "has a header but no data rows in any sheet"
            # Rung 4c: formulas written by a script have no saved value.
            nf = sum(len(re.findall(r"<c [^>]*>\s*<f>[^<]*</f>\s*(?:<v>\s*</v>\s*)?</c>|<c [^>]*>\s*<f>[^<]*</f>\s*<v/>", x)) for x in xml)
            if nf:
                return "has %d formula cell(s) with no saved value, which read as blank; write the computed numbers as values" % nf
        except Exception:
            return None
    elif low.endswith(".docx"):
        try:
            body = zipfile.ZipFile(src).read("word/document.xml").decode("utf8", "ignore")
        except Exception:
            return None
        if len(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", body)).strip()) < 300:
            return "is under 300 characters, too short to be the finished write-up"
    elif low.endswith((".md", ".txt")):
        if len(re.sub(r"\s+", " ", text).strip()) < 300:
            return "is under 300 characters, too short to be the finished write-up"
    return None
def resolve(target):
    # Relative targets: try the working directory, then any folder below it
    # whose path ends with the target (the task folder is often one level down).
    if target.startswith("/"):
        return target if os.path.isfile(target) else None
    p = os.path.join(workdir, target)
    if os.path.isfile(p):
        return p
    tail = "/" + target.lstrip("./")
    for root, dirs, files in os.walk(workdir):
        if root[len(workdir):].count("/") > 4:
            dirs[:] = []
            continue
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for f in files:
            full = os.path.join(root, f)
            if full.endswith(tail):
                return full
    return None
res = {}
for it in req["items"]:
    iid, kind = it.get("id"), it.get("kind")
    target = (it.get("target") or "").strip()
    # Stress test: an answer given in the final message has no file to check.
    if kind == "answer" and not re.search(r"[/\\]|\.[A-Za-z0-9]{2,5}($|::)", target):
        continue
    if not target:
        res[iid] = "no target path given"; continue
    path = resolve(target.split("::")[0])
    if not path:
        res[iid] = "target file %s does not exist" % target; continue
    st = os.stat(path)
    if st.st_size == 0:
        res[iid] = "target file %s is empty" % target; continue
    data = open(path, "rb").read()
    # Stress test: "output/submission.zip::constraint_register.csv" was checked
    # as the whole zip, so a header-only member passed. Check the member.
    member = target.split("::", 1)[1].strip() if "::" in target else ""
    if member:
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            hit = [n for n in z.namelist() if n == member or n.endswith("/" + member.lstrip("./"))]
        except Exception:
            hit = None
        if hit is None:
            res[iid] = "target file %s is not a readable zip" % target.split("::")[0]; continue
        if not hit:
            res[iid] = "%s is not inside %s" % (member, target.split("::")[0]); continue
        data = z.read(hit[0])
        path_kind = hit[0]
        if not data:
            res[iid] = "target file %s is empty" % target; continue
    else:
        path_kind = path
    text = "" if path_kind.lower().endswith(".pdf") else text_of(data)
    low = text.lower()
    if kind == "write":
        if st.st_mtime < since - 5:
            res[iid] = "target file %s was not changed after the checklist was made" % target; continue
        m = PLACE.search(text)
        if m:
            res[iid] = "target file %s still contains placeholder text '%s'" % (target, m.group(0)); continue
        # Rung 2.3 (run 51): header-only tables, empty JSON and one-line
        # write-ups passed as done.
        thin = thin_reason(path_kind, text, data)
        if thin:
            res[iid] = "target file %s %s" % (target, thin); continue
        where = (it.get("where") or "").strip().lower()
        # Run 52: "where" held a file name ("wire_schedule.csv") or a phrase
        # ("Full document"), and six good items were sent back. Only a short
        # sheet, section or column label is looked for.
        vague = re.search(r"\.[a-z0-9]{2,4}\b|/", where) or len(where.split()) > 5 or re.search(
            r"\b(full|whole|entire|all|document|file|throughout|various|multiple)\b", where)
        if where and text and not vague and where not in low:
            res[iid] = "'%s' was not found in %s" % (it.get("where"), target); continue
    else:
        ev = (it.get("evidence") or "").strip()
        if not ev:
            res[iid] = "no evidence value given"; continue
        if not text:
            continue
        want = nums(ev)
        if want:
            have = nums(text)
            # Stress test: "3%" in the evidence and 0.03 in a sheet are the same value.
            want = want + [w / 100 for w in want] + [w * 100 for w in want]
            if not any(any(abs(h - w) <= max(1e-9, 1e-3 * abs(w)) for h in have) for w in want):
                res[iid] = "none of the numbers in its evidence (%s) appear in %s" % (ev[:80], target)
        # Rung 2.1 (run 50): prose evidence is a description, not a quote, so it
        # is not matched against the file. Matching it made the agent shrink a
        # full submission to a skeleton.
# Rung 3 (runs 48-51): constraint registers were the main loss on every
# scored task. A done register must cite most of the project documents that
# state requirements: the ones the agent read, plus (when the inventory made
# text copies) the ones it never opened. Generic: no task names.
# Rung 3b: a cited document should also have one of its stated limits (a
# number from a "shall/must/not exceed" sentence) somewhere in the register.
STRONG = re.compile(r"\b(shall|must|not exceed|no more than|prohibited|is required|are required|not be less than|not to exceed)\b", re.I)
WEAK = re.compile(r"\b(required|requirement|minimum|maximum|limit|permit|at least)\b", re.I)
TABULAR = (".xlsx", ".xls", ".csv", ".tsv", ".xlsx.txt", ".xls.txt", ".csv.txt", ".tsv.txt", ".dxf", ".dxf.txt")
def doc_name(p):
    return os.path.basename(p).split("__")[-1]
def doc_keys(p):
    base = doc_name(p)
    for _ in range(2):
        base = re.sub(r"\.(txt|md|pdf|png|jpe?g|docx?|xlsx?|csv|json|dxf|dwg)$", "", base, flags=re.I)
    base = re.sub(r"_p(age)?\d+$", "", base)
    toks = [t for t in re.split(r"[_\s]+", base) if t]
    norm = lambda t: re.sub(r"[^a-z0-9]", "", t.lower())
    keys = set()
    if toks and toks[0].isdigit():
        keys.add(norm("".join(t for t in toks[:3] if t.isdigit())))
    for t in toks[:3]:
        if re.search(r"\d", t) and len(norm(t)) >= 3:
            keys.add(norm(t))
            break
    if len(toks) >= 2:
        two = norm(toks[0] + toks[1])
        if re.search(r"\d", two) or len(two) >= 8:
            keys.add(two)
    return {k for k in keys if len(k) >= 3}
# Stress test: a cancelled standard and an older revision were counted as
# documents the register must cite. Flags come from the inventory (the same
# whole-word rule and revision order as convert.py).
FLAGWORD = re.compile(r"(?<![a-z])(superseded|cancel+ed|obsolete|void|withdrawn|not[ _-]for[ _-]construction)(?![a-z])", re.I)
try:
    INV = {r["path"]: r.get("flag", "") for r in json.load(open("/tmp/ple_notes/inventory.json"))}
except Exception:
    INV = {}
def flagged(p):
    if FLAGWORD.search(os.path.basename(p)):
        return True
    rel = p.split("/tmp/ple_notes/text/", 1)[1][:-4] if "/tmp/ple_notes/text/" in p else None
    for path, flag in INV.items():
        if flag and flag != "several revisions: check which governs" and (rel == path or (rel is None and p.endswith("/" + path))):
            return True
    return False
def is_source(p):
    low = p.lower()
    if flagged(p):
        return False
    if "/output/" in low or low.endswith("task.md") or "checklist" in low or low.endswith("notes.md"):
        return False
    if low.startswith("/tmp/") and "/ple_notes/text/" not in low and "/ple_notes/pages/" not in low:
        return False
    return True
NUMRE = re.compile(r"(?<![\w.])\d+(?:,\d{3})*(?:\.\d+)?(?![\w.]*\.\d)")
def limits(text):
    out = set()
    for sent in re.split(r"(?<=[.;\n])\s+", text):
        if STRONG.search(sent):
            for m in NUMRE.findall(sent):
                try:
                    v = float(m.replace(",", ""))
                except ValueError:
                    continue
                if 1900 <= v <= 2100 and "." not in m:
                    continue
                out.add(v)
    return out
def read_text(p):
    try:
        return text_of(open(p, "rb").read()[:400000])
    except Exception:
        return ""
req_docs, opened = {}, set()
cands = [(p, True) for p in (req.get("reads") or [])]
txt_root = "/tmp/ple_notes/text"
if os.path.isdir(txt_root):
    for r, _, fs in os.walk(txt_root):
        for f in fs:
            cands.append((os.path.join(r, f), False))
for p, was_read in cands:
    if not is_source(p) or not os.path.isfile(p):
        continue
    keys = doc_keys(p)
    if not keys:
        continue
    name = doc_name(p)
    ident = min(keys)
    if p.lower().endswith((".png", ".jpg", ".jpeg")):
        info = req_docs.setdefault(ident, {"name": name, "keys": keys, "lim": set()})
    else:
        t = read_text(p)
        strong = STRONG.search(t)
        if not strong and (name.lower().endswith(TABULAR) or not WEAK.search(t)):
            continue
        info = req_docs.setdefault(ident, {"name": name, "keys": keys, "lim": set()})
        info["lim"] |= limits(t)
    info["keys"] |= keys
    if was_read:
        opened.add(ident)
for it in req["items"]:
    t = (it.get("target") or "").strip()
    if it.get("kind") != "write" or "register" not in t.lower() or it.get("id") in res:
        continue
    p = resolve(t.split("::")[0])
    if not p or len(req_docs) < 3:
        continue
    raw = text_of(open(p, "rb").read())
    reg = re.sub(r"[^a-z0-9]", "", raw.lower())
    have = nums(raw)
    cited = [k for k, v in req_docs.items() if any(x in reg for x in v["keys"])]
    missing = sorted((k for k in req_docs if k not in cited), key=lambda k: (k in opened, req_docs[k]["name"]))
    novalue = [k for k in cited if req_docs[k]["lim"] and not any(abs(h - w) <= max(1e-9, 1e-3 * abs(w)) for w in req_docs[k]["lim"] for h in have)]
    res["__cover"] = {"target": t, "sources": len(req_docs), "opened": len(opened), "cited": len(cited), "values_missing": len(novalue)}
    msgs = []
    if len(cited) < 0.5 * len(req_docs):
        shown = ["%s%s" % (req_docs[k]["name"], "" if k in opened else " (not opened yet)") for k in missing[:10]]
        msgs.append("cites only %d of the %d project documents that state requirements. Not cited: %s. "
            "Open each, and add a row for every requirement, limit or instruction it sets, naming the document"
            % (len(cited), len(req_docs), ", ".join(shown)))
    if len(novalue) >= 3:
        ex = ["%s (e.g. %g)" % (req_docs[k]["name"], sorted(req_docs[k]["lim"])[0]) for k in novalue[:6]]
        msgs.append("cites these documents but none of the limits they state appear in it: %s. "
            "Put each governing value in the register" % ", ".join(ex))
    if msgs:
        res[it.get("id")] = "; and it ".join(msgs)
sizes = {}
for it in req["items"]:
    t = (it.get("target") or "").strip().split("::")[0]
    p = resolve(t) if t else None
    if p and os.path.isfile(p):
        sizes[t] = os.stat(p).st_size
res["__sizes"] = sizes
print(json.dumps(res))
`;

export interface Report {
	mode: Mode;
	sendback: number;
	items: number;
	done: number;
	open: number;
	cannot_do: number;
	false_done: number;
	problems: string[];
}

export function registerChecklist(pi: ExtensionAPI, relay: Relay, workdir: string, env = process.env) {
	// Every mode: when a reply has no tool call (the run is about to stop), log
	// why the provider ended it. Runs 38/39 stopped mid-sentence on Nemotron and
	// the job log could not tell a cut-off ("length") from a parse failure.
	pi.on('turn_end', (event) => {
		const m = (event as {message?: any}).message;
		if (!m || m.role !== 'assistant') return;
		const blocks: any[] = Array.isArray(m.content) ? m.content : [];
		if (blocks.some((b) => b.type === 'toolCall')) return;
		const text = blocks.filter((b) => b.type === 'text').map((b) => b.text ?? '').join('');
		const thinking = blocks.filter((b) => b.type === 'thinking').map((b) => b.thinking ?? '').join('');
		console.error(`PLE_STOP ${JSON.stringify({
			stopReason: m.stopReason, raw: m.rawStopReason, error: m.errorMessage,
			output: m.usage?.output, text_chars: text.length, thinking_chars: thinking.length,
			text_tail: text.slice(-160), thinking_tail: thinking.slice(-300),
		})}`);
	});
	const mode = (env.PLE_CHECKLIST || 'verify') as Mode;
	if (mode !== 'self' && mode !== 'verify') return;
	const maxSendbacks = Number(env.PLE_CHECKLIST_SENDBACKS ?? 3);
	// Run 40 worked 77 steps without ever writing a valid checklist, so the stop
	// check had nothing to check. One reminder after this many replies.
	const remindAt = Number(env.PLE_CHECKLIST_REMIND_AT ?? 12);
	let turns = 0;
	let reminded = false;
	// After a review the prompt is the reviewer's findings, not the task (review.py).
	let instruction = env.PLE_INSTRUCTION_FILE ? readFileSync(env.PLE_INSTRUCTION_FILE, 'utf8') : '';
	let sendbacks = 0;
	const ledgerProblems = ledgerChecker(relay, workdir, env);
	const saveNotes = notesSaver(relay, [LEDGER, AUDIT, '/tmp/ple_notes/design.py']);
	const maxSizes = new Map<string, number>();
	let frozen: Map<string, string> | undefined;
	let named: Named | undefined;
	let since = 0;
	const log: string[] = loadLines(env as any, 'opened.jsonl');
	const opened = (what: string) => {
		log.push(what);
		addLine(env as any, 'opened.jsonl', what);
	};
	let brief: string | undefined;
	// The brief files the instruction names (task.md and similar), read once.
	const readBrief = async (): Promise<string> => {
		const named = [...new Set([...instruction.matchAll(/[\w./-]+\.(?:md|txt)\b/g)].map((m) => m[0]))].slice(0, 6);
		const py =
			`import os,sys\nw=sys.argv[1]\nnames=sys.argv[2:]\nout=[]\n` +
			`for root,dirs,files in os.walk(w):\n` +
			`    if root[len(w):].count('/')>3: dirs[:]=[]; continue\n` +
			`    dirs[:]=[d for d in dirs if not d.startswith('.') and d not in ('output','outputs')]\n` +
			`    for f in files:\n` +
			`        full=os.path.join(root,f)\n` +
			`        if f.lower() in ('task.md','brief.md','readme.md') or any(full.endswith('/'+n.lstrip('./')) or full==n for n in names):\n` +
			`            out.append(open(full,errors='ignore').read()[:100000])\n` +
			`print('\\n'.join(out)[:200000])\n`;
		const b64 = Buffer.from(py).toString('base64');
		const args = named.map((n) => JSON.stringify(n)).join(' ');
		return exec(`echo ${b64} | base64 -d | python3 - ${JSON.stringify(workdir)} ${args}`).catch(() => '');
	};

	const readChecklist = async (): Promise<string | undefined> => {
		try {
			const r = await relay('read_file', {path: CHECKLIST});
			return Buffer.from(r.content_b64 ?? '', 'base64').toString('utf8');
		} catch {
			return undefined;
		}
	};
	const exec = async (command: string): Promise<string> => {
		const r = await relay('exec', {command, timeout_sec: 120});
		return r.output ?? '';
	};

	pi.on('before_agent_start', async (event) => {
		if (!instruction) instruction = event.prompt;
		named = load<Named>(env as any, 'named.json');
		if (!named) save(env as any, 'named.json', (named = await namedOutputs(relay, instruction, workdir)));
		event.systemPromptOptions.appendSystemPrompt = (event.systemPromptOptions.appendSystemPrompt ?? '') + note(mode) + (ledgerOn(env) ? LEDGER_NOTE + (columnsOn(env) ? COLUMNS_NOTE : '') : '');
	});

	let drafted = false;
	let ownNames: Set<string> | undefined;
	const projectNames = (): Set<string> => {
		const rows = ownNames ? undefined : load<Row[]>(env as any, 'inventory.json');
		if (Array.isArray(rows)) ownNames = new Set(rows.map((r) => r.path.split('/').pop()!.toLowerCase()));
		return ownNames ?? new Set();
	};
	let sourcesChecked = false;
	const numbers = new Numbers();
	const ownFailures = new OwnFailures();
	pi.on('tool_result', async (event) => {
		const input = event.input ?? {};
		const wrote = event.toolName === 'read' ? '' : typeof input.path === 'string' ? input.path : typeof input.command === 'string' ? input.command : '';
		if (!drafted && !wrote.includes(NOTES_DIR)) drafted = [...requiredOutputs(instruction, workdir), ...(named?.paths ?? []), ...(named?.bare ?? [])].some((f) => wrote.includes(f.split('/').pop() ?? f));
		// A task may name only a folder, or no file at all: any new document counts.
		// The checklist names the future files too (trials 5, 6 and 8 in the replay): notes are no draft.
		if (!drafted && event.toolName !== 'read' && !/checklist\.json/.test(wrote) && !wrote.startsWith(NOTES_DIR)) {
			const made = `${wrote}\n${typeof input.content === 'string' ? input.content : ''}`;
			drafted = (/\.save\(|\.build\(|>\s*["']?[^\s"'|;&]+\.(md|txt|html|csv)\b/.test(made) || event.toolName === 'write') &&
				[...made.matchAll(/([\w./ -]+\.(?:docx|pdf|pptx|xlsx|md|html))\b/gi)].some((m) => !m[1].includes('/tmp/') && !projectNames().has(m[1].trim().split('/').pop()!.toLowerCase()));
		}
		numbers.input(typeof input.command === 'string' ? input.command : typeof input.content === 'string' ? input.content : JSON.stringify(input.edits ?? input.newText ?? ''));
		const shownText = (event.content ?? []).map((c: any) => (c.type === 'text' ? c.text : '')).join('\n');
		numbers.output(shownText);
		if (event.toolName === 'bash' && typeof input.command === 'string') ownFailures.add(input.command, shownText);
		if (openedOn && shownText && !event.isError) {
			seenNow()?.add(shownText);
			if (env.PLE_REVIEW === 'on') addLine(env as any, 'seen.jsonl', shownText);  // for the revision's own process
		}
		if (event.toolName === 'read' && typeof input.path === 'string') opened(input.path);
		if (event.toolName === 'bash' && typeof input.command === 'string') opened(input.command);
		// The first valid checklist is frozen: later versions may add items, not drop them.
		const touched = typeof input.path === 'string' ? input.path : typeof input.command === 'string' ? input.command : '';
		if (!frozen && touched.includes('checklist.json')) {
			const text = await readChecklist();
			const parsed = text ? parseChecklist(text) : {};
			if (parsed.items) {
				frozen = new Map(parsed.items.map((it) => [it.id ?? '', it.quote ?? '']));
				since = Number((await exec('date +%s').catch(() => '0')).trim()) || 0;
				console.error(`PLE_CHECKLIST frozen ${JSON.stringify({items: frozen.size})}`);
			}
		}
	});

	// Every project file is opened or ruled out (opened.ts).
	let seen: Seen | undefined;
	const seenNow = (): Seen | undefined => {
		const prints = seen ? undefined : load<Prints>(env as any, 'prints.json');
		if (prints) {
			seen = new Seen(prints, load<string[]>(env as any, 'shown.json') ?? []);
			for (const text of loadLines(env as any, 'seen.jsonl')) seen.add(text);
		}
		return seen;
	};
	const openedOn = (env.PLE_OPENED || 'on') === 'on';
	let openedAsks = 0;
	const given = new Set<string>(load<string[]>(env as any, 'given.json') ?? []);
	/** Up to two texts: the files themselves, then the names of those that did not fit. */
	const neverOpened = async (): Promise<{texts: string; list: string}> => {
		const rows = openedOn ? load<Row[]>(env as any, 'inventory.json') : undefined;
		if (!Array.isArray(rows)) return {texts: '', list: ''};
		let rest = unopened(rows, log, seenNow()).filter((r) => !given.has(r.path));
		if (rest.length) rest = notRuledOut(rest, await exec(`cat ${SKIPPED} 2>/dev/null`).catch(() => ''), seenNow());
		openedAsks += 1;
		console.error(`PLE_OPENED ${JSON.stringify({ask: openedAsks, files: rows.length, unopened: rest.length})}`);
		const hand = (env.PLE_HAND || 'on') === 'on' && mode === 'verify' ? await handOver(relay, rest, openedAsks > 1 ? 6_000 : 15_000) : {text: '', given: []};
		if (hand.given.length) {
			for (const r of hand.given) given.add(r.path);
			save(env as any, 'given.json', [...given]);
			seenNow()?.add(hand.text);
			console.error(`PLE_HAND ${JSON.stringify({files: hand.given.length, chars: hand.text.length})}`);
			rest = rest.filter((r) => !given.has(r.path));
		}
		return {texts: hand.text, list: rest.length ? openedText(rest) : ''};
	};
	pi.on('turn_end', async () => {
		turns += 1;
		if (drafted && openedAsks === 0) {
			const {texts, list} = await neverOpened();
			const content = [list && `You have started a deliverable, but ${list}`, texts && `You have started a deliverable. ${texts}`].filter(Boolean).join('\n\n');
			if (content) return {entries: [{type: 'custom_message', customType: 'ple-opened', display: true, content}]};
		}
		if (frozen || reminded || turns < remindAt) return;
		reminded = true;
		console.error(`PLE_CHECKLIST reminder ${JSON.stringify({turns})}`);
		return {
			entries: [{
				type: 'custom_message', customType: 'ple-reminder', display: true,
				content: `Reminder: there is still no valid checklist at ${CHECKLIST}. Write it now as {"items": [...]} (see the working method), then continue the task.`,
			}],
		};
	});

	const verifyItems = async (items: Item[]): Promise<string[]> => {
		const out: string[] = [];
		const files: Item[] = [];
		// Documents already in the prompt (opened.ts) count as read.
		for (const f of load<string[]>(env as any, 'shown.json') ?? []) {
			const copy = `${NOTES_DIR}/text/${f}.txt`;
			if (!log.includes(copy)) log.push(copy);
		}
		for (const it of items) {
			if (it.status === 'cannot_do') {
				if ((it.evidence ?? '').trim().length < 15) out.push(`${it.id}: cannot_do needs a real reason in evidence.`);
			} else if (it.status === 'done') {
				if (it.kind === 'read') {
					if (!wasRead(it.target ?? '', log)) out.push(`${it.id}: marked done, but these were never opened: ${unreadKeys(it.target ?? '', log).slice(0, 8).join(', ')}.`);
				} else files.push(it);
			}
		}
		if (files.length) {
			const cmdPaths = log.flatMap((e) => [...e.matchAll(/\/(?:[\w.-]+\/)+[\w.-]+\.(?:txt|pdf|docx?|xlsx?|csv|md|json|dxf|png|jpe?g)\b/g)].map((m) => m[0]));
			const reads = [...new Set([...log.filter((e) => e.startsWith('/') && !/\s/.test(e)), ...cmdPaths])].slice(-400);
			const req = Buffer.from(JSON.stringify({items: files, since, workdir, reads})).toString('base64');
			const script = Buffer.from(CHECKER).toString('base64');
			const raw = await exec(
				`echo ${script} | base64 -d > /tmp/ple_check.py && python3 /tmp/ple_check.py ${req}`,
			).catch((e) => `ERR ${e}`);
			try {
				const res = JSON.parse(raw.trim().split('\n').pop() ?? '{}') as Record<string, string>;
				const sizes = (res['__sizes'] ?? {}) as unknown as Record<string, number>;
				delete res['__sizes'];
				if (res['__cover']) console.error(`PLE_CHECKLIST register_cover ${JSON.stringify(res['__cover'])}`);
				delete res['__cover'];
				for (const [id, problem] of Object.entries(res)) out.push(`${id}: marked done, but ${problem}.`);
				// Rung 2.1: warn when a deliverable shrinks to under half its largest size.
				for (const [t, size] of Object.entries(sizes)) {
					const big = maxSizes.get(t) ?? 0;
					if (big > 0 && size < big / 2) {
						out.push(`${t}: shrank from ${big} to ${size} bytes. Do not cut deliverable content to pass a check; restore the fuller version.`);
						console.error(`PLE_CHECKLIST shrink ${JSON.stringify({target: t, from: big, to: size})}`);
					}
					if (size > big) maxSizes.set(t, size);
				}
			} catch {
				console.error(`PLE_CHECKLIST checker unavailable: ${raw.slice(0, 200)}`);
			}
		}
		return out;
	};

	// Run 59: the model zipped its files one folder above the output folder the
	// instruction names, and the stop check never said the graded file was missing.
	const missingOutputs = async (): Promise<string[]> => {
		const bare = new Set((named?.bare ?? []).map((f) => `${workdir.replace(/\/+$/, '')}/${f}`));
		const required = [...new Set([...requiredOutputs(instruction, workdir), ...(named?.paths ?? []), ...bare])];
		if (!required.length) return [];
		const py =
			`import json,os,sys\nreq=json.loads(sys.argv[1]);w=sys.argv[2];out=[]\n` +
			`for p in req:\n` +
			`    if os.path.isfile(p) and os.path.getsize(p)>0: continue\n` +
			`    name=os.path.basename(p);task=os.path.dirname(os.path.dirname(p));hits=[]\n` +
			`    for top in dict.fromkeys([w,task,os.path.dirname(task)]):\n` +
			`        for root,dirs,files in os.walk(top):\n` +
			`            if root[len(top):].count('/')>=3: dirs[:]=[]\n` +
			`            dirs[:]=[d for d in dirs if not d.startswith('.') and os.path.join(root,d) not in ('/proc','/sys','/dev')]\n` +
			`            if name in files and os.path.join(root,name)!=p: hits.append(os.path.join(root,name))\n` +
			`    out.append([p,sorted(set(hits))[:3]])\n` +
			`print(json.dumps(out))\n`;
		const b64 = Buffer.from(py).toString('base64');
		const raw = await exec(`echo ${b64} | base64 -d | python3 - ${JSON.stringify(JSON.stringify(required))} ${JSON.stringify(workdir)}`).catch(() => '');
		try {
			const res = JSON.parse(raw.trim().split('\n').pop() ?? '[]') as [string, string[]][];
			// A file asked for by name alone may be in any folder.
			return res.filter(([p, hits]) => !(bare.has(p) && hits.length)).map(([p, hits]) =>
				`${p} does not exist (or is empty): the instruction asks for it there, and only that path is graded.` +
				(hits.length ? ` A file with that name is at ${hits.join(', ')}: rebuild it at the required path.` : ` Write it now with what you have, then improve it.`),
			);
		} catch {
			return [];
		}
	};

	// Run 60: every file was in place and the checklist passed, so the model
	// stopped after 29 of its 90 minutes while every graded item still broke a
	// hard requirement. With time left, one more pass: the model writes a script
	// that re-reads its own deliverables and tests them against every
	// requirement it collected, printing PASS or FAIL per check. The harness runs
	// that script at each later stop and sends FAIL lines back. Nothing here
	// knows a task, a requirement or a value.
	// Off by default since trial 7: in trials 5 to 7 it cost $0.10 to $0.15 a run
	// and changed no graded item. The model writes the test it then passes.
	const auditOn = mode === 'verify' && (env.PLE_AUDIT || 'off') === 'on';
	const auditRounds = Number(env.PLE_AUDIT_ROUNDS ?? 2);
	const auditMinutes = Number(env.PLE_AGENT_TIMEOUT_MINUTES || 0);
	const auditMaxSteps = Number(env.PLE_MAX_STEPS || 160);
	const started = Date.now();
	let auditAsked = false;
	let auditFails = 0;
	let fewest = Infinity;
	/** Share of the time (or, with no time cap, step) budget still unused. */
	const left = (): number =>
		auditMinutes > 0 ? 1 - (Date.now() - started) / (auditMinutes * 60_000) : 1 - turns / auditMaxSteps;
	const auditSendBack = (content: string) => ({
		entries: [{type: 'custom_message' as const, customType: 'ple-audit', content, display: true}],
		continue: true,
	});
	const audit = async (openProblems = 0) => {
		if (!auditOn) return;
		const share = left();
		if (!auditAsked) {
			if (share < 0.3) return;
			auditAsked = true;
			console.error(`PLE_AUDIT asked ${JSON.stringify({left: Math.round(share * 100) / 100})}`);
			return auditSendBack(
				(openProblems
					? `The checklist still has ${openProblems} open problem(s), and about ${Math.round(share * 100)}% of your time is still unused. Your next reply must call a tool. `
					: `Your files are in place and the checklist is complete, and about ${Math.round(share * 100)}% of your time is still unused. `) +
				`Use it to find your own mistakes before you stop. Write ${AUDIT} : a Python script that opens your deliverable files as they are on disk ` +
				`(inside the zip too, if you submit one) and tests every row or value against every requirement, limit and rule you collected ` +
				`(your constraint register, checklist and notes): each limit a value must meet, each value that must be recomputed from the inputs ` +
				`and agree with what you wrote, and each total or cross-reference between files. Print one line per check, starting with PASS or FAIL, ` +
				`naming ${ledgerOn(env) ? 'the ledger rule id first, then the item' : 'the requirement, its source document'} and the values compared. ` +
				`${ledgerOn(env) ? 'The script takes the output folder as sys.argv[1]. The harness also runs it on altered copies of your files, where a real check must stop passing. ' : ''}Run it, fix every FAIL in the deliverables themselves ` +
				`(not by loosening the check), run it again, then stop. The harness runs it again when you stop.`,
			);
		}
		let raw = '';
		let pass = 0;
		let fails: string[] = [];
		let crashed = false;
		let unproved: string[] = [];
		const proof = ledgerOn(env) ? await runProof(relay, workdir, AUDIT) : undefined;
		if (proof) {
			({pass, fails, crashed, tail: raw} = proof);
			unproved = proofProblems(proof);
		} else {
			raw = await exec(`test -f ${AUDIT} && timeout 100 python3 ${AUDIT} 2>&1 | tail -c 20000; echo "__exit=$?"`).catch(() => '');
			const lines = raw.split('\n');
			pass = lines.filter((l) => /^\s*PASS\b/.test(l)).length;
			fails = lines.filter((l) => /^\s*FAIL\b/.test(l));
			crashed = /Traceback \(most recent call last\)/.test(raw);
		}
		console.error(`PLE_AUDIT run ${JSON.stringify({pass, fail: fails.length, crashed, unproved: unproved.length, left: Math.round(share * 100) / 100})}`);
		if ((fails.length === 0 && pass > 0 && !crashed && !unproved.length) || share < 0.1) return;
		// Past the usual rounds, go on only while the FAIL count keeps falling.
		const count = crashed || !pass ? Infinity : fails.length + (proof ? proof.fixed.length + proof.unproved.length : 0);
		const better = count < fewest;
		fewest = Math.min(fewest, count);
		if (auditFails >= auditRounds && !(better && auditFails < auditRounds + 4)) return;
		auditFails += 1;
		const why = !pass && !fails.length && !crashed
			? `${AUDIT} is missing or printed no PASS or FAIL lines. Write it as described, run it, and fix what it finds.`
			: crashed
			? `${AUDIT} crashed:\n${raw.slice(-1500)}\nFix the script so it runs, then fix every FAIL it reports.`
			: `${AUDIT} reports ${fails.length} FAIL line(s) (and ${pass} PASS). Fix each one in the deliverable files, not in the check, then run it again:\n- ${[...fails.slice(0, 12).map((l) => l.trim().slice(0, 300)), ...unproved].join('\n- ')}`;
		return auditSendBack(`You stopped, but your own requirement check does not pass (audit round ${auditFails}). Your next reply must call a tool. ${why}`);
	};

	const checkStop = async () => {
		if (ledgerOn(env)) await saveNotes();
		const missing = await missingOutputs();
		if (missing.length) console.error(`PLE_CHECKLIST missing_outputs ${JSON.stringify(missing.length)}`);
		const text = await readChecklist();
		const parsed = text ? parseChecklist(text) : {error: `There is no checklist at ${CHECKLIST}.`};
		const problems: string[] = [];
		let report: Report = {mode, sendback: sendbacks, items: 0, done: 0, open: 0, cannot_do: 0, false_done: 0, problems};
		if (!parsed.items) {
			problems.push(`${parsed.error} Write it now, covering everything the instruction asks for, then do the open items.`);
			if (mode === 'verify') problems.push(...missing);
		} else {
			const items = parsed.items;
			problems.push(...shapeProblems(items));
			for (const it of openItems(items)) problems.push(`${it.id}: still open (${(it.quote ?? '').slice(0, 80)}).`);
			// Stress test: PLE prompts say "read task.md first", so the asks are
			// in task.md. Quotes from it were called "not in the instruction".
			if (brief === undefined) brief = await readBrief();
			const checks = [...missing, ...quoteProblems(items, `${instruction}\n${brief}`), ...(await verifyItems(items)), ...(await consistencyProblems(relay, workdir, env)), ...(await ledgerProblems())];
			if (frozen) {
				const ids = new Set(items.map((it) => it.id));
				for (const id of frozen.keys()) if (!ids.has(id)) checks.push(`${id}: was removed. Put it back, or mark it cannot_do with the reason.`);
			}
			if (sendbacks === 0) {
				const miss = uncovered(items, instruction);
				if (miss.length) checks.push(`These parts of the instruction ask for something but no item quotes them. Add items for any that are real work:\n  - ${miss.join('\n  - ')}`);
			}
			report = {
				...report,
				items: items.length,
				done: items.filter((it) => it.status === 'done').length,
				open: openItems(items).length,
				cannot_do: items.filter((it) => it.status === 'cannot_do').length,
				false_done: checks.filter((c) => c.includes('marked done, but')).length,
			};
			if (mode === 'verify') problems.push(...checks);
			else report.problems = [...problems, ...checks.map((c) => `[logged only] ${c}`)];
		}
		let attached = '';
		// Once, at the first stop, with or without a valid checklist.
		if (!sourcesChecked) {
			sourcesChecked = true;
			const unseen = await neverOpened();
			attached = unseen.texts;
			const found = [unseen.list, attached && 'Project files whose text was never shown to you: read them at the end of this message and correct your work where they change something.'].filter(Boolean);
			const traceOn = (env.PLE_TRACE || 'on') === 'on';
			if (traceOn || limitsOn(env as any) || gapsOn(env as any)) {
				const made = [...requiredOutputs(instruction, workdir), ...(named?.paths ?? []), ...(named?.bare ?? []), ...(parsed.items ?? []).filter((it) => it.kind === 'write').map((it) => (it.target ?? '').split('::')[0].trim())]
					.filter((f) => /\.(docx|pdf|md|txt|html|xlsx|csv|pptx)$/i.test(f))
					.map((f) => (f.startsWith('/') ? f : `${workdir.replace(/\/+$/, '')}/${f}`));
				const files = [...new Set(made)].slice(0, 12);
				if (limitsOn(env as any)) found.push(...(await limitProblems(relay, files, ownFailures)));
				if (gapsOn(env as any)) found.push(...(await signProblems(relay, files)));
				if (traceOn) found.push(...(await valueProblems(relay, files, numbers)));
			}
			problems.push(...(mode === 'verify' ? found : found.map((c) => `[logged only] ${c}`)));
		}
		console.error(`PLE_CHECKLIST report ${JSON.stringify(report)}`);
		const blocking = mode === 'verify' ? problems : problems.filter((p) => !p.startsWith('[logged only]'));
		// The wording of the checklist itself is not worth another round: a send-back
		// cost $0.16 to $0.26 in trials 6 and 7 and changed no graded item.
		if (blocking.every((p) => BOOKKEEPING.test(p))) return audit();
		// First paid trial: all send-backs were used in under 4 minutes, so the
		// audit never ran with 96% of the time left. It now runs either way.
		if (sendbacks >= maxSendbacks) return audit(blocking.length);
		sendbacks += 1;
		// Runs 38/39: models answered long send-backs with text only. Lead with
		// one concrete next action and keep the list short.
		const firstOpen = parsed.items ? openItems(parsed.items)[0] : undefined;
		const next = missing.length
			? `writing the missing required file (${missing[0].split(' does not exist')[0]})`
			: firstOpen
			? `${firstOpen.id} (${firstOpen.kind ?? 'item'}${firstOpen.target ? `: ${firstOpen.target}` : ''})`
			: `the first problem below`;
		// Rung 4d (Harness² "ordered self-review"): always the same order, so the
		// most damaging problem comes first: missing files, broken or thin files,
		// uncovered sources, values, open items, then checklist wording.
		const STEPS: [string, RegExp][] = [
			['1 files exist', /does not exist|is empty\b|no target path|no checklist/i],
			['2 files are complete', /no data rows|under 300|not valid|placeholder|shrank|empty or zero|formula cell|not changed after/i],
			['3 files agree with each other', /disagree on|draws only|not in that row|books the same/i],
			...(ledgerOn(env) ? [['rules are met and cited', /^Ledger( values)?:/] as [string, RegExp]] : []),
			['4 sources are covered', /never opened|never shown|not opened|cites only|project documents|limits they state/i],
			['5 values are in the files', /^Value source|evidence|was not found in/i],
			['6 open items are done', /still open|was removed/i],
		];
		const step = (p: string) => {
			// A ledger line quotes documents, so its wording must not pick its step.
			if (p.startsWith('Ledger')) return STEPS.findIndex(([name]) => name === 'rules are met and cited');
			if (/^(Limit|Signature) check/.test(p)) return STEPS.findIndex(([name]) => name.startsWith('3 files agree'));
			const i = STEPS.findIndex(([, re]) => re.test(p));
			return i < 0 ? STEPS.length : i;
		};
		const listed = [...blocking].sort((a, b) => step(a) - step(b)).slice(0, 8);
		console.error(`PLE_REVIEW ${JSON.stringify({steps: listed.map(step)})}`);
		const content =
			`You stopped, but the task is not finished (check ${sendbacks} of ${maxSendbacks}). ` +
			`Do not reply with text only: your next reply must call a tool, starting with ${next}. ` +
			`Keep ${CHECKLIST} up to date and stop only when every item is done or honestly marked cannot_do. ` +
			`Never delete or shorten deliverable content to satisfy a check: fix the checklist entry instead. ` +
			`Review in this order: files exist, files are complete, files agree with each other, ${ledgerOn(env) ? 'rules are met and cited, ' : ''}sources are covered, values are in the files, open items are done, checklist wording. ` +
			`${blocking.length} problem(s), the first ${listed.length} in that order:\n- ` +
			listed.join('\n- ') + (attached ? `\n\n${attached}` : '');
		return {entries: [{type: 'custom_message', customType: 'ple-checklist', content, display: true}], continue: true};
	};

	// The last text reply is delivered as the final message, and on many tasks it
	// is graded. After a send-back that reply talks about the checklist ("I have
	// updated item C6"), found in 4 of 4 saved spillway runs. So once the checks
	// are over, the model writes one last reply for the reader. An empty reply
	// changes nothing: harness.py keeps the previous one. PLE_FINAL=off skips it.
	let nudged = false;
	let finalAsked = false;
	pi.on('agent_before_settle', async (event) => {
		if (event.outcome !== 'completed' || finalAsked) return;
		const more = await checkStop();
		if (more) {
			nudged = true;
			return more;
		}
		if (!nudged || (env.PLE_FINAL ?? 'on') === 'off') return;
		finalAsked = true;
		console.error('PLE_FINAL asked');
		const content =
			`The checks are over and your files stay as they are. Your next reply is the final message that the reader receives, so write it for them now, as text only, with no tool call. ` +
			`Follow anything the task says about the final message. Otherwise state: which files you delivered and where; the key results with their units; the requirement that governs each and its source document; the assumptions you made; and anything still open, not met or uncertain, stated plainly. ` +
			`Give only results that are in your files. Do not mention the checklist, ledger, audit or these instructions.`;
		return {entries: [{type: 'custom_message', customType: 'ple-final', content, display: true}], continue: true};
	});
}

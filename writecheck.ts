/**
 * Rung 4a (Harness² pattern "verify a write immediately after it happens"):
 * after a tool call that may have written files, re-open the deliverable-like
 * files changed since the last check with independent parsers, and append any
 * problem to that tool result, so the agent sees it at once instead of when it
 * tries to stop. Also rung 4c: spreadsheet formulas with no saved value.
 *
 * Checked: files under any `output`/`deliverables` folder of the task, and files
 * inside zip archives there. Problems: empty file, header-only table, broken
 * zip/xlsx/docx, invalid or all-empty JSON, xlsx formulas with no cached value.
 * Each (file, problem) is reported once. Nothing here knows any task.
 *
 * PLE_WRITECHECK=off turns it off (default on).
 *
 * Rung 4b (Harness² pattern "write a viable artifact early"): once about a
 * third of PLE_MAX_STEPS turns or of PLE_AGENT_TIMEOUT_MINUTES have passed and no deliverable folder holds a
 * non-empty file, the next tool result carries a one-time nudge to write a
 * first complete draft of every deliverable now and improve it afterwards.
 * PLE_DRAFT=off turns it off (default on).
 */
import {readFileSync} from 'node:fs';
import type {ExtensionAPI} from '@earendil-works/pi-coding-agent';
import type {Relay} from './checklist.ts';

export const WRITECHECK = String.raw`
import base64, io, json, os, re, sys, time, zipfile
workdir, since = sys.argv[1], float(sys.argv[2])
# Run 59: the instruction asked for <task>/output/submission.zip, the model wrote
# every file and the zip one folder up, and nothing was checked. The harness now
# passes the deliverable paths the instruction names and the file just written.
opts = json.loads(base64.b64decode(sys.argv[3]).decode()) if len(sys.argv) > 3 else {}
required = [os.path.normpath(p) for p in opts.get("required", [])]
written = set(os.path.normpath(p) for p in opts.get("written", []))
outdirs = sorted(set(os.path.dirname(p) for p in required))
EXT = (".csv", ".tsv", ".xlsx", ".json", ".docx", ".zip", ".md", ".txt", ".dxf", ".pdf")
REAL = {".xlsx": "openpyxl (or pandas to_excel)", ".docx": "python-docx", ".zip": "zipfile or the zip command"}
def empty_json(x):
    if isinstance(x, dict): return all(empty_json(v) for v in x.values())
    if isinstance(x, list): return all(empty_json(v) for v in x)
    return x is None or x == ""
def check(name, data):
    low = name.lower()
    if len(data) == 0:
        return "is empty (0 bytes)"
    if low.endswith((".csv", ".tsv")):
        rows = [r for r in data.decode("utf8", "ignore").splitlines() if r.strip(" ,\t")]
        if len(rows) < 2:
            return "has a header but no data rows"
    elif low.endswith(".json"):
        try:
            x = json.loads(data.decode("utf8", "ignore"))
        except Exception as e:
            return "is not valid JSON (%s)" % str(e)[:80]
        if empty_json(x):
            return "holds only empty values"
    elif low.endswith(".pdf"):
        if not data.lstrip()[:5].startswith(b"%PDF"):
            return "is not a real PDF (it does not start with %PDF): write it with a PDF library, not as plain text"
    elif low.endswith(".dxf"):
        head = data[:4000].decode("utf8", "ignore")
        if not data.startswith(b"AutoCAD Binary DXF") and not re.search(r"^\s*0\s*\r?\n\s*SECTION\s*$", head, re.M):
            return "is not a real DXF drawing (no SECTION header): write it with ezdxf, not as plain text"
        try:
            import ezdxf
            ezdxf.read(io.StringIO(data.decode("utf8", "ignore")))
        except ImportError:
            pass
        except Exception as e:
            return "is a DXF that ezdxf cannot read (%s)" % str(e)[:80]
    elif low.endswith((".xlsx", ".docx", ".zip")):
        ext = "." + low.rsplit(".", 1)[-1]
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            bad = z.testzip()
        except Exception:
            text = data[:2000]
            if text and sum(32 <= b < 127 or b in (9, 10, 13) for b in text) > 0.95 * len(text):
                return ("is not a valid %s file: it is plain text with a %s name, so a reader cannot open it. "
                        "Write it with %s" % (ext[1:], ext, REAL[ext]))
            return "is not a valid %s file (cannot be opened)" % ext[1:]
        if bad:
            return "is a damaged archive (%s)" % bad
        if low.endswith(".xlsx"):
            sheets = [n for n in z.namelist() if n.startswith("xl/worksheets/") and n.endswith(".xml")]
            xml = {n: z.read(n).decode("utf8", "ignore") for n in sheets}
            if sheets and max(len(re.findall(r"<row[ >]", x)) for x in xml.values()) < 2:
                return "has a header but no data rows in any sheet"
            nf = sum(len(re.findall(r"<c [^>]*>\s*<f>[^<]*</f>\s*(?:<v>\s*</v>\s*)?</c>|<c [^>]*>\s*<f>[^<]*</f>\s*<v/>", x)) for x in xml.values())
            if nf:
                return ("has %d formula cell(s) with no saved value: a reader that loads values sees them as blank. "
                        "Write the computed numbers as values" % nf)
        if low.endswith(".zip"):
            inner = []
            for n in z.namelist():
                if n.endswith("/"):
                    continue
                p = check(n, z.read(n))
                if p:
                    inner.append("%s %s" % (n, p))
            if inner:
                return "contains: " + "; ".join(inner[:5])
    return None
def checklist_targets(workdir):
    # Stress test: deliverables outside an output folder (a memo written to the
    # task root) were never checked and the draft nudge fired anyway. The write
    # targets in the agent's own checklist count as deliverables too.
    try:
        items = json.load(open("/tmp/ple_notes/checklist.json"))
        items = items.get("items", []) if isinstance(items, dict) else items
    except Exception:
        return set()
    out = set()
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict) or it.get("kind") != "write":
            continue
        t = str(it.get("target") or "").split("::")[0].strip()
        if not t or "/tmp/" in t:
            continue
        out.add(t if t.startswith("/") else os.path.join(workdir, t.lstrip("./")))
    return out
extra = checklist_targets(workdir)
NOTES = "/tmp/ple_notes"
out = []
seen_paths = set()
def under(p, d):
    return p == d or p.startswith(d.rstrip("/") + "/")
def location(p):
    # A deliverable-like file written outside every folder the instruction names.
    if not outdirs or any(under(p, d) for d in outdirs) or under(p, NOTES):
        return None
    if under(p, "/tmp") and not under(workdir, "/tmp"):
        return None  # scratch space, not a misplaced deliverable
    same = [r for r in required if os.path.basename(r) == os.path.basename(p)]
    if same:
        return ("is not where the instruction asks for it: only %s is graded. Write it there (absolute path)" % same[0])
    zips = [r for r in required if r.lower().endswith(".zip")]
    return ("was saved outside %s, the folder the grader reads. If it is a deliverable, save it there%s, "
            "using the absolute path" % (" or ".join(outdirs), (" and put it in " + zips[0]) if zips else ""))
# Roots: the working directory, plus the task folder above each output folder and
# that folder's parent (files directly in it only), where relative paths can land.
roots = [(workdir, 6)]
for d in outdirs:
    task = os.path.dirname(d)
    roots += [(task, 6), (os.path.dirname(task), 0)]
for top, depth in roots:
    if not os.path.isdir(top):
        continue
    for root, dirs, files in os.walk(top):
        lvl = root[len(top):].count("/")
        if lvl > depth:
            dirs[:] = []
            continue
        if lvl == depth:
            dirs[:] = []
        dirs[:] = [d for d in dirs if not d.startswith(".") and os.path.join(root, d) not in ("/proc", "/sys", "/dev", NOTES)]
        parts = root.lower().split("/")
        in_out = "output" in parts or "outputs" in parts or "deliverables" in parts or any(under(root, d) for d in outdirs)
        for f in files:
            p = os.path.normpath(os.path.join(root, f))
            if p in seen_paths or not f.lower().endswith(EXT):
                continue
            seen_paths.add(p)
            try:
                st = os.stat(p)
            except OSError:
                continue
            # Inputs are old: outside an output folder only files written since
            # the run started (or the file just written) are checked.
            fresh = st.st_mtime >= since and (in_out or p in extra or since > 0)
            if not (fresh or p in written):
                continue
            rel = os.path.relpath(p, workdir) if under(p, workdir) else p
            prob = check(f, open(p, "rb").read()) if st.st_size < 50_000_000 else None
            if prob:
                out.append([rel, prob])
            loc = location(p)
            if loc:
                out.append([rel, loc])
print(json.dumps({"now": time.time(), "problems": out}))

`;

export const DRAFTCHECK = String.raw`
import json, os, sys
def checklist_targets(workdir):
    # Stress test: deliverables outside an output folder (a memo written to the
    # task root) were never checked and the draft nudge fired anyway. The write
    # targets in the agent's own checklist count as deliverables too.
    try:
        items = json.load(open("/tmp/ple_notes/checklist.json"))
        items = items.get("items", []) if isinstance(items, dict) else items
    except Exception:
        return set()
    out = set()
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict) or it.get("kind") != "write":
            continue
        t = str(it.get("target") or "").split("::")[0].strip()
        if not t or "/tmp/" in t:
            continue
        out.add(t if t.startswith("/") else os.path.join(workdir, t.lstrip("./")))
    return out
n = sum(1 for p in checklist_targets(sys.argv[1]) if os.path.isfile(p) and os.path.getsize(p) > 0)
for root, dirs, files in os.walk(sys.argv[1]):
    dirs[:] = [d for d in dirs if not d.startswith(".")]
    parts = root.lower().split("/")
    if "output" in parts or "outputs" in parts or "deliverables" in parts:
        n += sum(1 for f in files if os.path.getsize(os.path.join(root, f)) > 0)
print(n)
`;

export function registerDraftNudge(pi: ExtensionAPI, relay: Relay, workdir: string, env = process.env) {
	if ((env.PLE_DRAFT || 'on') !== 'on') return;
	const max = Number(env.PLE_MAX_STEPS || 160);
	const at = Math.max(5, Math.ceil(max / 3));
	// Run 52: 54 turns took most of the hour (slow replies, cut-offs), so the
	// nudge also fires once a third of the time budget has passed.
	const minutes = Number(env.PLE_AGENT_TIMEOUT_MINUTES || 0);
	const atMs = minutes > 0 ? (minutes * 60_000) / 3 : Infinity;
	const start = Date.now();
	let turns = 0;
	let done = false;
	pi.on('turn_end', async () => {
		turns++;
	});
	pi.on('tool_result', async (event) => {
		if (done || (turns < at && Date.now() - start < atMs)) return;
		done = true;
		try {
			const script = Buffer.from(DRAFTCHECK).toString('base64');
			const r = await relay('exec', {command: `echo ${script} | base64 -d | python3 - ${JSON.stringify(workdir)}`, timeout_sec: 30});
			const n = Number((r.output ?? '').trim().split('\n').pop());
			console.error(`PLE_DRAFT ${JSON.stringify({turns, at, minutes: Math.round((Date.now() - start) / 60000), files: n})}`);
			if (n > 0) return;
			const text =
				`[harness note] a third of the step or time budget is used (${turns} of about ${max} steps) and no deliverable file has been written yet. ` +
				`Write a first complete draft of every requested deliverable now, with the values you have, ` +
				`then keep improving it. A rough complete file scores; a perfect file that is never written scores nothing.`;
			return {content: [...(event.content ?? []), {type: 'text', text}]};
		} catch (err) {
			console.error(`PLE_DRAFT failed: ${String(err).slice(0, 200)}`);
		}
	});
}

/**
 * Run 59: the deliverable paths the instruction names (any path ending in a
 * deliverable extension inside an output/outputs/deliverables folder), made
 * absolute. Relative ones resolve against the folder the instruction says the
 * agent works in ("You are working in `X`"), else the tool working directory.
 */
export function requiredOutputs(instruction: string, workdir: string): string[] {
	const base = instruction.match(/working in `([^`]+)`/i)?.[1] ?? workdir;
	const re = /(?:^|[\s`'"(])((?:\/|\.\/)?(?:[\w.-]+\/)*(?:output|outputs|deliverables)\/(?:[\w.-]+\/)*[\w.-]+\.(?:zip|xlsx|csv|tsv|json|docx|dxf|pdf|md|txt))(?=$|[\s`'".,;:)])/gi;
	const out = new Set<string>();
	for (const m of instruction.matchAll(re)) {
		const raw = m[1].replace(/^\.\//, '');
		const abs = raw.startsWith('/') ? raw : `${base.replace(/\/+$/, '')}/${raw}`;
		out.add(abs.replace(/\/+/g, '/'));
	}
	return [...out].slice(0, 12);
}

/**
 * Files the task asks for anywhere else. Trial 6: the memo belonged in the task
 * folder itself, no rule above matched, and the harness never knew that it was
 * required. A file name counts when words about writing come shortly before it,
 * in the instruction or in task.md, and no such file exists when the run starts.
 * `bare` names came without a folder, so any folder will do for them.
 */
const NAMED = String.raw`
import base64, json, os, re, sys
workdir, text = sys.argv[1], base64.b64decode(sys.argv[2]).decode("utf8", "ignore")
base = re.search(r"working in \x60([^\x60]+)\x60", text, re.I)
base = base.group(1) if base else workdir
have = set()
for root, dirs, files in os.walk(workdir):
    dirs[:] = [d for d in dirs if not d.startswith(".")]
    if root[len(workdir):].count("/") > 7:
        dirs[:] = []
    have.update(f.lower() for f in files)
    if root[len(workdir):].count("/") <= 2:
        for f in files:
            if f.lower() in ("task.md", "brief.md"):
                text += "\n" + open(os.path.join(root, f), errors="ignore").read()[:100000]
VERB = re.compile(r"\b(sav|writ|creat|produc|deliver|submi|output|place|put|prepar|export|generat|draft|name it|named|call it|return)", re.I)
FILE = re.compile(r"(?<![\w./:-])((?:\./|/)?(?:[\w.-]+/)*[\w-][\w.-]*\.(?:zip|xlsx|csv|tsv|json|docx|pptx|dxf|pdf|md|txt|html|ifc|py|svg|png))(?![\w/])", re.I)
paths, bare = [], []
for m in FILE.finditer(text):
    p = m.group(1)
    if not VERB.search(text[max(0, m.start() - 250):m.start()]) or os.path.basename(p).lower() in have or ("/tmp/" in p and not p.startswith(workdir)):
        continue
    if "/" in p.replace("./", "", 1) or p.startswith("./"):
        full = os.path.normpath(p if p.startswith("/") else os.path.join(base, p))
        if full not in paths and not os.path.exists(full):
            paths.append(full)
    elif p not in bare:
        bare.append(p)
bare = [b for b in bare if not any(os.path.basename(p) == b for p in paths)]
print(json.dumps({"paths": paths[:12], "bare": bare[:12]}))
`;

export interface Named {paths: string[]; bare: string[]}
/** Call it before the model starts: later its own files would look like inputs. */
export async function namedOutputs(relay: Relay, instruction: string, workdir: string): Promise<Named> {
	try {
		const script = Buffer.from(NAMED).toString('base64');
		const text = Buffer.from(instruction).toString('base64');
		const r = await relay('exec', {command: `echo ${script} | base64 -d > /tmp/ple_named.py && python3 /tmp/ple_named.py ${JSON.stringify(workdir)} ${text}`, timeout_sec: 60});
		const found = JSON.parse((r.output ?? '').trim().split('\n').pop() ?? '') as Named;
		console.error(`PLE_NAMED ${JSON.stringify(found)}`);
		return found;
	} catch (err) {
		console.error(`PLE_NAMED failed: ${String(err).slice(0, 200)}`);
		return {paths: [], bare: []};
	}
}

export function registerWriteCheck(pi: ExtensionAPI, relay: Relay, workdir: string, env = process.env) {
	if ((env.PLE_WRITECHECK || 'on') !== 'on') return;
	// After a review the prompt is the reviewer's findings, not the task (review.py).
	const task = (prompt?: string) => (env.PLE_INSTRUCTION_FILE ? readFileSync(env.PLE_INSTRUCTION_FILE, 'utf8') : prompt ?? '');
	const script = Buffer.from(WRITECHECK).toString('base64');
	let since = 0;
	let installed = false;
	const seen = new Set<string>();
	let required: string[] = [];
	// Run 52: matching every python command doubled the exec calls. Only bash
	// commands that name a deliverable folder, make an archive, or save a file
	// (redirect or a library save call) are checked.
	const WRITES = /\b(output|outputs|deliverables)\/|\bzip\b|\.zip\b|>\s*\S+\.(?:csv|tsv|json|md|txt|dxf|xlsx|docx|pdf)\b|\bto_excel\b|\bto_csv\b|\.save(?:as)?\(/;

	let started = false;
	pi.on('before_agent_start', async (event) => {
		if (started) return;
		started = true;
		required = requiredOutputs(task(event.prompt), workdir);
		// Files already on disk when the run starts are inputs, not writes.
		try {
			const r = await relay('exec', {command: 'date +%s', timeout_sec: 15});
			since = Number((r.output ?? '').trim().split('\n').pop()) || 0;
		} catch {}
		if (!required.length) return;
		const base = task(event.prompt).match(/working in `([^`]+)`/i)?.[1];
		const rel = base && base.replace(/\/+$/, '') !== workdir.replace(/\/+$/, '')
			? ` Tool commands start in ${workdir}, not in ${base}, so a relative path like output/x lands in the wrong folder: always use these absolute paths.`
			: '';
		console.error(`PLE_WRITECHECK required ${JSON.stringify(required)}`);
		event.systemPromptOptions.appendSystemPrompt =
			(event.systemPromptOptions.appendSystemPrompt ?? '') +
			`\n\nDeliverable paths: the grader reads only ${required.join(', ')}.${rel}`;
	});

	pi.on('tool_result', async (event) => {
		const input = (event.input ?? {}) as Record<string, unknown>;
		const name = event.toolName;
		const maybeWrote =
			name === 'write' || name === 'edit' || (name === 'bash' && typeof input.command === 'string' && WRITES.test(input.command));
		if (!maybeWrote) return;
		try {
			const install = installed ? '' : `echo ${script} | base64 -d > /tmp/ple_writecheck.py && `;
			const path = typeof input.path === 'string' ? input.path : '';
			const written = path && (name === 'write' || name === 'edit') ? [path.startsWith('/') ? path : `${workdir.replace(/\/+$/, '')}/${path}`] : [];
			const opts = Buffer.from(JSON.stringify({required, written})).toString('base64');
			const r = await relay('exec', {
				command: `${install}python3 /tmp/ple_writecheck.py ${JSON.stringify(workdir)} ${since} ${opts}`,
				timeout_sec: 60,
			});
			const last = (r.output ?? '').trim().split('\n').pop() ?? '';
			const res = JSON.parse(last) as {now: number; problems: [string, string][]};
			installed = true;
			since = res.now - 2;
			const fresh = res.problems.filter(([f, p]) => !seen.has(`${f}|${p}`));
			if (!fresh.length) return;
			for (const [f, p] of fresh) seen.add(`${f}|${p}`);
			console.error(`PLE_WRITECHECK ${JSON.stringify({tool: name, problems: fresh})}`);
			const text =
				`[harness check of files just written] ` +
				fresh.map(([f, p]) => `${f} ${p}.`).join(' ') +
				` Fix this in the file itself before moving on.`;
			return {content: [...(event.content ?? []), {type: 'text', text}]};
		} catch (err) {
			console.error(`PLE_WRITECHECK failed: ${String(err).slice(0, 200)}`);
		}
	});
}

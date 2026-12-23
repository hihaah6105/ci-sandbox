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
import type {ExtensionAPI} from '@earendil-works/pi-coding-agent';
import type {Relay} from './checklist.ts';

export const WRITECHECK = String.raw`
import io, json, os, re, sys, time, zipfile
workdir, since = sys.argv[1], float(sys.argv[2])
EXT = (".csv", ".tsv", ".xlsx", ".json", ".docx", ".zip", ".md", ".txt", ".dxf")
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
    elif low.endswith((".xlsx", ".docx", ".zip")):
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            bad = z.testzip()
        except Exception:
            return "is not a valid %s file (cannot be opened)" % low.rsplit(".", 1)[-1]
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
out = []
seen_paths = set()
for root, dirs, files in os.walk(workdir):
    if root[len(workdir):].count("/") > 6:
        dirs[:] = []
        continue
    dirs[:] = [d for d in dirs if not d.startswith(".")]
    parts = root.lower().split("/")
    in_out = "output" in parts or "outputs" in parts or "deliverables" in parts
    for f in files:
        p = os.path.join(root, f)
        if not (in_out or p in extra) or not f.lower().endswith(EXT):
            continue
        seen_paths.add(p)
        try:
            st = os.stat(p)
        except OSError:
            continue
        if st.st_mtime < since:
            continue
        prob = check(f, open(p, "rb").read()) if st.st_size < 50_000_000 else None
        if prob:
            out.append([os.path.relpath(p, workdir), prob])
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

export function registerWriteCheck(pi: ExtensionAPI, relay: Relay, workdir: string, env = process.env) {
	if ((env.PLE_WRITECHECK || 'on') !== 'on') return;
	const script = Buffer.from(WRITECHECK).toString('base64');
	let since = 0;
	let installed = false;
	const seen = new Set<string>();
	// Run 52: matching every python command doubled the exec calls. Only bash
	// commands that name a deliverable folder or make an archive are checked.
	const WRITES = /\b(output|outputs|deliverables)\/|\bzip\b|\.zip\b/;

	pi.on('tool_result', async (event) => {
		const input = (event.input ?? {}) as Record<string, unknown>;
		const name = event.toolName;
		const maybeWrote =
			name === 'write' || name === 'edit' || (name === 'bash' && typeof input.command === 'string' && WRITES.test(input.command));
		if (!maybeWrote) return;
		try {
			const install = installed ? '' : `echo ${script} | base64 -d > /tmp/ple_writecheck.py && `;
			const r = await relay('exec', {
				command: `${install}python3 /tmp/ple_writecheck.py ${JSON.stringify(workdir)} ${since}`,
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

/**
 * Does the finished design stay inside the limits it states itself?
 *
 * Trial 7's design failed in its own unfavourable case, and the memo did not say
 * so. Code cannot judge an engineering method, but it can see two things without
 * asking the model:
 *   1. rows in the finished files whose own numbers break their own limit (demand
 *      above capacity, provided below required, a ratio above 1), or whose status
 *      says so;
 *   2. lines that say FAIL (or similar) in the last output of each script the
 *      model ran, which it may have left out of the deliverable.
 * Told once, at the first stop, together with the other checks. A rejected option
 * or an existing condition may fail rightly, so these are places to look at.
 * Working rules for the least favourable case go into the prompt (CASES).
 * It cannot see a case the model never calculated, or a wrong formula.
 * PLE_LIMITS=off turns off both.
 */
import type {Relay} from './checklist.ts';

export const limitsOn = (env: Record<string, string | undefined>): boolean => (env.PLE_LIMITS || 'on') === 'on';

export const CASES = `

Limits and the least favourable case (when the task asks for a design, a check or a recommendation):
- Before you choose a design, note each condition the project files leave open or give as a range (loads, levels, flows, soil, equipment out of service, whether other work is done), and the value of each that is worst for your design. The worst value can differ from one limit to the next.
- Check the final design with one script that prints a line for every limit in every such case: the case, the result, the limit, and PASS or FAIL. Run it again after any change to the design.
- If a line fails, change the design until it passes. If no design can pass, or if a pass depends on an open condition, say so plainly in the deliverable and in the final message: which case, by how much, and what must be confirmed.`;

export const LIMITS = String.raw`
import csv, json, os, re, subprocess, sys
targets = json.loads(sys.argv[1])
NUM = re.compile(r"^[<>=≤≥~≈ ]*([-+]?\d[\d,]*(?:\.\d+)?)\s*(%|[A-Za-z][\w/²³^.\-]*)?$")
def num(c):
    m = NUM.match(c.strip())
    return (float(m.group(1).replace(",", "")), (m.group(2) or "").lower()) if m else None
SKIP = re.compile(r"\b(existing|current(ly)?|as[- ]built|alternative|alternate|option|rejected|not (selected|recommended|used|adopted)|discarded|superseded|before|baseline|do[- ]nothing|original|n/?a)\b", re.I)
BAD = re.compile(r"^\W*(fail(s|ed)?|n\.?g\.?|not ok|no good|not met|does not (meet|comply|pass)|non[- ]?complian(t|ce)|exceeded|overstressed|inadequate|violat(ed|ion|es))\b", re.I)
TOP = re.compile(r"\b(capacity|allowable|permitted|limit|maximum|max\.?|available)\b", re.I)   # result must not be above
LOW = re.compile(r"\b(required|minimum|min\.?|needed)\b", re.I)                              # result must not be below
GOT = re.compile(r"\b(demand|applied|actual|calculated|computed|result|value|provided|proposed|design|achieved|factored)\b", re.I)
DEMAND = re.compile(r"\b(demand|applied|actual|calculated|computed|factored|result|load)\b", re.I)
SUPPLY = re.compile(r"\b(provided|proposed|achieved|available|capacity|actual|calculated|computed|result)\b", re.I)
RATIO = re.compile(r"\b(utili[sz]ation|d/c|dcr|unity|demand[ /-]*(to[ -]*)?capacity( ratio)?|usage ratio)\b", re.I)
def tables(path):
    if path.lower().endswith(".csv"):
        try:
            with open(path, newline="", errors="ignore") as f:
                yield [r for r in csv.reader(f)][:3000]
        except Exception:
            pass
        return
    try:
        text = subprocess.run([sys.executable, "-W", "ignore", "/tmp/ple_convert.py", "text", path], capture_output=True, text=True, timeout=60).stdout
    except Exception:
        return
    block = []
    for line in text.splitlines() + [""]:
        if line.count("|") >= 1:
            cells = [c.strip().strip("*") for c in line.strip().strip("|").split("|")]
            if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                block.append(cells)
        elif line.count("\t") >= 1:
            block.append([c.strip() for c in line.split("\t")])
        elif block:
            yield block
            block = []
out, seen = [], set()
for t in targets:
    if not os.path.isfile(t):
        continue
    for rows in tables(t):
        if len(rows) < 2:
            continue
        head = rows[0]
        ratio = [i for i, h in enumerate(head) if RATIO.search(h)]
        low = [i for i, h in enumerate(head) if LOW.search(h) and i not in ratio]
        top = [i for i, h in enumerate(head) if TOP.search(h) and i not in ratio and i not in low]
        pairs = []
        # Only a clear pair of columns is compared; anything else is left alone.
        if len(low) == 1:
            got = [i for i, h in enumerate(head) if SUPPLY.search(h) and i not in low + ratio]
            if len(got) == 1:
                pairs.append((got[0], low[0], -1))
        elif len(top) == 1:
            got = [i for i, h in enumerate(head) if DEMAND.search(h) and i not in top + ratio]
            if len(got) == 1:
                pairs.append((got[0], top[0], 1))
        for r in rows[1:]:
            line = " | ".join(c for c in r if c.strip())
            if SKIP.search(line):
                continue
            why = ""
            if any(BAD.match(c) for c in r):
                why = "its status says so"
            for i in ratio:
                v = num(r[i]) if i < len(r) else None
                if v and v[0] > (100.5 if v[1] == "%" else 1.005) and v[0] < (1000 if v[1] == "%" else 10):
                    why = why or "%s is above %s" % (r[i].strip(), "100%" if v[1] == "%" else "1")
            for g, lim, sign in pairs:
                if max(g, lim) >= len(r):
                    continue
                a, b = num(r[g]), num(r[lim])
                # "max 3.0" in a "required" column is an upper limit
                if not a or not b or a[1] != b[1] or re.match(r"\s*[<≤]", r[lim]) and sign < 0 or re.match(r"\s*[>≥]", r[lim]) and sign > 0:
                    continue
                if sign < 0 and re.search(r"\b(max|maximum|not exceed|at most|limit|settlement|deflection|drift|velocity|drop|stress)\b", line, re.I):
                    continue
                if sign > 0 and re.search(r"\b(min|minimum|at least|factor of safety|safety factor|freeboard|cover|clearance)\b", line, re.I):
                    continue
                if sign * (a[0] - b[0]) > 0.005 * abs(b[0]):
                    why = why or "%s against %s" % (r[g].strip(), r[lim].strip())
            if why and line not in seen:
                seen.add(line)
                out.append({"file": t, "why": why, "row": line[:240]})
# A failure the deliverable already reports needs no reminder.
own, bad = json.loads(sys.argv[2]), re.compile(r"\b(fail|not met|does not|do not|exceed|inadequate|violat|overtop|unacceptable|non-?complian|not acceptable|insufficient)", re.I)
prose = []
for t in targets:
    if os.path.isfile(t) and not t.lower().endswith((".csv", ".xlsx")):
        try:
            text = subprocess.run([sys.executable, "-W", "ignore", "/tmp/ple_convert.py", "text", t], capture_output=True, text=True, timeout=60).stdout
            prose += [set(re.findall(r"[a-z]{4,}|\d+(?:\.\d+)?", s.lower())) for s in re.split(r"(?<=[.;!?])\s+|\n", text) if bad.search(s)]
        except Exception:
            pass
def told(line):
    w = set(re.findall(r"[a-z]{4,}|\d+(?:\.\d+)?", line.lower())) - {"fail", "fails", "failed", "case", "limit", "result"}
    return bool(w) and any(len(w & p) >= 0.5 * len(w) for p in prose)
print(json.dumps({"rows": out[:60], "told": [i for i, l in enumerate(own) if told(l)]}))
`;

const FAILED = /(^|[\s:|\[(>=,])(FAIL(S|ED)?|N\.?G\.?|NOT OK|NO GOOD|NOT MET|OVERTOP(S|PED|PING)?|INADEQUATE|VIOLAT(ED|ES|ION))\b/;
/** Test counters, tracebacks and headings, and lines that say nothing failed. */
const HARMLESS = /\b(0|no|none|zero)\s+(fail|violat)|fail(s|ed|ures?)?\s*[:=]\s*(0|none|\[\]|false)\b|PASS\s*(\/|or|\|)\s*FAIL|traceback|error:|failed to|command|npm|pip/i;

/** The last output of each script the model ran, reduced to the lines that report a failure. */
export class OwnFailures {
	private last = new Map<string, string[]>();
	add(command: string, output: string): void {
		const names = [...command.matchAll(/python3?\s+(?:-\w+\s+)*([\w./-]+\.py)\b/g)].map((m) => m[1].split('/').pop()!);
		// Scripts typed into a command share one place, which only a run with verdicts replaces.
		if (!names.length) {
			if (!/\bpython3?\s*(-\s|-c\b|-$|<<)/m.test(command) || !/\b(PASS(ED)?|FAIL(S|ED)?|OK|N\.?G)\b/.test(output)) return;
			names.push('(typed into the command)');
		}
		if (/ple_(convert|consist|trace|limits)|audit\.py/.test(names.join())) return;
		const lines = output.split('\n').filter((l) => FAILED.test(l) && !HARMLESS.test(l)).map((l) => l.trim().slice(0, 240));
		this.last.set(names[names.length - 1], [...new Set(lines)]);
	}
	list(): {script: string; line: string}[] {
		return [...this.last].flatMap(([script, lines]) => lines.slice(0, 8).map((line) => ({script, line})));
	}
}

export async function limitProblems(relay: Relay, targets: string[], own: OwnFailures): Promise<string[]> {
	const out: string[] = [];
	let fails = own.list();
	let rows: {file: string; why: string; row: string}[] = [];
	try {
		if (targets.length) {
			const lines = JSON.stringify(fails.map((f) => f.line)).replace(/'/g, "'\\''");
			const script = Buffer.from(LIMITS).toString('base64');
			const list = JSON.stringify(targets).replace(/'/g, "'\\''");
			const r = await relay('exec', {command: `echo ${script} | base64 -d > /tmp/ple_limits.py && python3 /tmp/ple_limits.py '${list}' '${lines}'`, timeout_sec: 200});
			const res = JSON.parse((r.output ?? '').trim().split('\n').pop() ?? '') as {rows: typeof rows; told: number[]};
			rows = res.rows;
			fails = fails.filter((_, i) => !res.told.includes(i));
		}
	} catch (err) {
		console.error(`PLE_LIMITS failed: ${String(err).slice(0, 200)}`);
	}
	const then = 'If one is about your final design, change the design and update every file that depends on it. If no design can meet it, state the failure, its size and the condition plainly in the deliverable. A rejected option or an existing condition may stay as it is, if the file says which it is:\n  - ';
	if (rows.length) out.push(`Limit check: ${rows.length} row(s) in your files break their own limit. ${then}${rows.slice(0, 8).map((r) => `${r.file.split('/').pop()}: ${r.why}: "${r.row}"`).join('\n  - ')}`);
	if (fails.length) out.push(`Limit check: the last run of your own scripts printed ${fails.length} failure line(s). ${then}${fails.slice(0, 8).map((f) => `${f.script}: "${f.line}"`).join('\n  - ')}`);
	console.error(`PLE_LIMITS ${JSON.stringify({rows: rows.length, script_lines: fails.length})}`);
	return out;
}

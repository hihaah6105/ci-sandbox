/**
 * Where does each value in the deliverable come from?
 *
 * Trial 7's memo credited a flow to the accepted study that was only in a draft
 * workbook. Trials 6 and 7 gave site values that are in no project file. The
 * model does not notice either, and a list it fills in itself (the ledger) was
 * gamed in trials 4 and 5. So here the model fills in nothing. When it first
 * stops, code reads the finished files and compares them with the project files:
 *   1. a sentence names a project document, but its value is not in that document
 *      and is in another one;
 *   2. a value the model typed itself that is in no project file and in no
 *      result a tool showed it before, in a sentence that does not call it an
 *      assumption, a choice or a calculation.
 * Only a value that is found in nothing but draft or replaced files is worth a round of
 * its own: of the other hits in trials 5 to 8 most were harmless, so they are only
 * added when the work goes back for another reason. It speaks once and lists places to look at, not proven errors. It cannot see a
 * wrong method, or a right value used for the wrong thing. PLE_TRACE=off: no check.
 */
import type {Relay} from './checklist.ts';

export const TRACE = String.raw`
import json, os, re, subprocess, sys
targets = json.loads(sys.argv[1])
NOTES = "/tmp/ple_notes"
NUM = re.compile(r"(?<![\w.,/-])[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\w/]|\.\d|,\d)|(?<![\w.,/-])\d+(?:\.\d+)?(?![\w/]|\.\d|,\d{3}|-\d)")
WORDS = {"final", "draft", "report", "file", "document", "sheet", "page", "copy", "issued", "revised", "signed", "memo", "letter", "study", "data", "project", "drawing", "table", "email", "from", "with", "the", "and"}
def val(s):
    return float(s.replace(",", ""))
def digits(s):
    return len(s.replace(",", "").replace(".", "").lstrip("0"))
def numbers(text):
    """Values worth tracing: three or more digits, no years, clause or page numbers."""
    out = []
    for m in NUM.finditer(text):
        s = m.group(0).lstrip("+-")
        before = text[max(0, m.start() - 14):m.start()].lower()
        if digits(s) < 3 or re.search(r"(section|clause|figure|table|page|sheet|item|no\.?|rev\.?|chapter|appendix|part|astm|asce|aci|nfpa|iec|ieee|iso|#|§)\s*[a-z]?-?$", before):
            continue
        if "." not in s and "," not in s and 1800 <= val(s) <= 2100:
            continue
        out.append(s)
    return out
def has(values, s):
    # the same number, or one that rounds to it as written
    d = len(s.split(".")[1]) if "." in s else 0
    v, lim = val(s), 0.5 * 10 ** -d + 1e-9
    if v in values:
        return True
    return any(abs(x - v) <= lim for x in values if x != int(x) or d)
flags = {}
try:
    flags = {r["path"]: r.get("flag", "") for r in json.load(open(NOTES + "/inventory.json"))}
except Exception:
    pass
docs = {}
for root, _, files in os.walk(NOTES + "/text"):
    for f in files:
        p = os.path.join(root, f)
        name = os.path.relpath(p, NOTES + "/text")[:-4]
        if flags and name not in flags and name.startswith("single" + os.sep):
            continue  # a file the model made and opened with see.py
        text = open(p, errors="ignore").read(3000000)
        vals = set()
        for m in re.finditer(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?", text):
            try:
                vals.add(float(m.group(0).replace(",", "")))
            except ValueError:
                pass
        stem = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", os.path.basename(name))
        toks = [t.lower() for t in re.findall(r"[A-Za-z]{3,}|\d+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", stem))]
        own = [t for t in toks if t not in WORDS and not (t.isdigit() and len(t) < 2)]
        docs[name] = {"vals": vals, "toks": toks, "own": own, "stem": stem.lower(), "base": os.path.basename(name).lower()}
        letters = [t for t in toks if not t.isdigit()]
        docs[name]["short"] = {"".join(w[0] for w in letters[i:i + n]).upper() for n in range(2, 7) for i in range(len(letters) - n + 1)}
def named(sentence):
    """Project documents a sentence names: by file name, or by the words of it."""
    low = sentence.lower()
    words = set(re.findall(r"[a-z]{3,}|\d+", low))
    exact = [n for n, d in docs.items() if len(d["stem"]) >= 5 and (d["base"] in low or re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(d["stem"]), low))]
    if exact:
        return exact
    full = [n for n, d in docs.items() if d["own"] and len(d["toks"]) >= 2 and all(t in words for t in d["own"]) and sum(t in words for t in d["toks"]) >= 2]
    if full:
        return full
    # "the DSR", "the FS report": initials that fit one or two documents only.
    for a in re.findall(r"(?<![\w-])[A-Z]{2,6}(?![\w-])", sentence):
        hit = [n for n, d in docs.items() if a in d["short"] and (len(a) > 2 or any(t in words for t in d["toks"] if len(t) > 3))]
        if 0 < len(hit) <= 2:
            return hit
    return []
def sentences(text):
    for line in text.splitlines():
        for s in re.split(r"(?<=[.;!?])\s+(?=[A-Z(\[])", line):
            if s.strip():
                yield re.sub(r"\s+", " ", s).strip()
wrong, loose, seen = [], [], set()
for t in targets:
    if not os.path.isfile(t):
        continue
    try:
        text = subprocess.run([sys.executable, "-W", "ignore", "/tmp/ple_convert.py", "text", t], capture_output=True, text=True, timeout=60).stdout
    except Exception:
        continue
    for s in sentences(text):
        nums = numbers(s)
        if not nums:
            continue
        who = named(s)
        for n in dict.fromkeys(nums):
            where = [d for d in docs if has(docs[d]["vals"], n)]
            key = (n, tuple(who))
            if key in seen:
                continue
            seen.add(key)
            if who and where and not any(w in where for w in who):
                wrong.append({"n": n, "says": who[:2], "in": sorted(where, key=lambda d: not flags.get(d))[:3], "places": len(where), "s": s[:220], "old": all(flags.get(d) or re.search(r"(?<![a-z])(draft|prelim\w*|superseded|old|void|obsolete)(?![a-z])", d.lower()) for d in where)})
            elif not where:
                loose.append({"n": n, "s": s[:220]})
wrong.sort(key=lambda w: (not w["old"], w["places"]))
print(json.dumps({"wrong": wrong[:40], "loose": loose[:300], "docs": len(docs)}))
`;

interface Hit {old?: boolean; n: string; s: string; says?: string[]; in?: string[]; places?: number}

const NUMBER = /\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?/g;
/** Words that tell the reader where a value without a source comes from. */
const EXPLAINED = /assum|adopt|propos|design(ed)?\b|select|estimat|recommend|calculat|comput|deriv|interpolat|result|total|sum\b|=|≈|equals|gives|yield|required|capacity|provid|allowance|margin|ratio|average|convert/i;

/** Which numbers came out of tools, and which the model typed before any tool showed them. */
export class Numbers {
	shown = new Set<number>();
	typed = new Set<number>();
	private all(text: string): number[] {
		return (text.match(NUMBER) ?? []).map((s) => Number(s.replace(/,/g, '')));
	}
	input(text: string): void {
		for (const v of this.all(text)) if (!this.shown.has(v)) this.typed.add(v);
	}
	output(text: string): void {
		for (const v of this.all(text)) if (!this.typed.has(v)) this.shown.add(v);
	}
}

export function traceText(wrong: Hit[], loose: Hit[], numbers: Numbers): string[] {
	const out: string[] = [];
	if (wrong.length) {
		out.push(
			`Value source${wrong.some((w) => w.old) ? ' (a draft or replaced file)' : ''}: ${wrong.length} value(s) stand next to the name of a project document that does not contain them, while another project file does. ` +
			`Open both files at that value. If the credit is wrong, correct the source, and if that file is a draft, older or rejected version, use the value from the one that governs and redo what depends on it. If the sentence is right (a calculated value, or two sources in one sentence), leave it:\n  - ` +
			wrong.slice(0, 8).map((w) => `${w.n}: credited to ${w.says!.join(' or ')}, found only in ${w.in!.join(', ')}${w.places! > 3 ? ` and ${w.places! - 3} more` : ''}: "${w.s}"`).join('\n  - '),
		);
	}
	const own = loose.filter((l) => numbers.typed.has(Number(l.n.replace(/,/g, ''))) && !EXPLAINED.test(l.s));
	if (own.length) {
		out.push(
			`Value source: ${own.length} value(s) you typed are in no project file and in no tool result. For each: name its source, or say plainly that it is an assumption or a design choice, or replace it with the project's value:\n  - ` +
			own.slice(0, 8).map((l) => `${l.n}: "${l.s}"`).join('\n  - '),
		);
	}
	return out;
}

export async function valueProblems(relay: Relay, targets: string[], numbers: Numbers): Promise<string[]> {
	if (!targets.length) return [];
	try {
		const script = Buffer.from(TRACE).toString('base64');
		const list = JSON.stringify(targets).replace(/'/g, "'\\''");
		const r = await relay('exec', {command: `echo ${script} | base64 -d > /tmp/ple_trace.py && python3 /tmp/ple_trace.py '${list}'`, timeout_sec: 200});
		const res = JSON.parse((r.output ?? '').trim().split('\n').pop() ?? '') as {wrong: Hit[]; loose: Hit[]; docs: number};
		const out = traceText(res.wrong, res.loose, numbers);
		console.error(`PLE_TRACE ${JSON.stringify({docs: res.docs, wrong: res.wrong.length, no_source: res.loose.length, told: out.length})}`);
		return out;
	} catch (err) {
		console.error(`PLE_TRACE failed: ${String(err).slice(0, 200)}`);
		return [];
	}
}

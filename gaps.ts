/**
 * What is not on file, what a comparison does not show, and who has signed.
 *
 * Trial 8's memo did not say which records were missing from the project folder,
 * called results an excellent agreement without saying what they left open, and
 * typed a reviewer's signature that nobody had given. Three small parts:
 *   1. code lists the files that project documents name but the folder lacks;
 *   2. the prompt asks for the missing records, the limits of every comparison and
 *      a remedy for every finding, before the model writes;
 *   3. at the first stop, code looks for signatures in the finished files.
 * Part 1 finds file names only, not records described in words. Whether part 2
 * changes what the model writes is not tested. PLE_GAPS=off turns all three off.
 */
import type {Relay} from './checklist.ts';

type Env = Record<string, string | undefined>;
export const gapsOn = (env: Env): boolean => (env.PLE_GAPS || 'on') === 'on';

const ABSENT = String.raw`
import json, os, re
NOTES = "/tmp/ple_notes"
rows = json.load(open(NOTES + "/inventory.json"))
EXT = r"(?:pdf|docx?|xlsx?|csv|dwg|dxf|ifc|pptx?|zip|msg|eml|tiff?|png|jpe?g|mp4|mov|dat|out|log|inp|sim)"
NAME = re.compile(r"(?<![\w/.\\-])((?:[\w().-]+/)*[\w()-][\w().-]{3,80}\.%s)(?![\w])" % EXT, re.I)
key = lambda n: re.sub(r"[\W_]+", "", os.path.basename(n).lower())
stem = lambda n: re.sub(r"[\W_]+", "", re.sub(r"\.[A-Za-z0-9]{1,5}$", "", os.path.basename(n)).lower())
have = {key(r["path"]) for r in rows} | {stem(r["path"]) for r in rows}
found = {}
for r in rows:
    if r.get("flag", "").startswith(("older", "superseded")):
        continue
    try:
        text = open(NOTES + "/text/" + r["path"] + ".txt", errors="ignore").read(1000000)
    except OSError:
        continue
    for m in NAME.finditer(text):
        n = m.group(1)
        if key(n) not in have and stem(n) not in have and not re.match(r"^[\d.]+$", stem(n)):
            found.setdefault(key(n), [n, r["path"]])
print(json.dumps(sorted(found.values())[:40]))
`;

const HABITS = `

What the reader needs to be able to trust (when the task asks for a memo, review, report or reply):
- Records that are missing: from the rules, plans and reports in the folder, note each record they call for (test sheets, calibrations, logs, approvals, attachments, later revisions). Search for each one. In the deliverable, name those that are not in the folder and say what cannot be confirmed without them.
- Comparisons: give the size of every difference and the criterion it is judged by, with its source. Say what the comparison leaves open: which locations, times, cases or quantities were not compared, and where it is worst. Do not call an agreement good or excellent without a criterion.
- Findings: say which results, tables and conclusions each finding affects, all of them. Every finding needs an action that removes its cause, and every action must answer a finding.
- Facts about how someone else's test or model was set up come from a file you can name. If no file says it, say that it is not stated.
- Never sign, initial, approve or concur for another person. Leave the name, signature and date for them to fill in, marked as open.`;

async function python(relay: Relay, script: string, args = ''): Promise<any> {
	const r = await relay('exec', {command: `echo ${Buffer.from(script).toString('base64')} | base64 -d > /tmp/ple_gaps.py && python3 /tmp/ple_gaps.py ${args}`, timeout_sec: 120});
	return JSON.parse((r.output ?? '').trim().split('\n').pop() ?? '');
}

/** For the prompt, once, after the inventory was made. */
export async function gapsText(relay: Relay, env: Env, task = ''): Promise<string> {
	if (!gapsOn(env)) return '';
	let out = HABITS;
	try {
		// The task's own output files are not missing records.
		const own = task.toLowerCase();
		const absent = ((await python(relay, ABSENT)) as [string, string][]).filter(([n, by]) => !/(^|\/)task\.md$/i.test(by) && !own.includes(n.split('/').pop()!.toLowerCase()));
		console.error(`PLE_GAPS ${JSON.stringify({named_but_absent: absent.length})}`);
		if (absent.length) {
			out += `\n- Files that project documents name but the folder does not hold (found by code; a renamed file or an example name can be among them):\n${absent.map(([n, by]) => `  - ${n} (named in ${by})`).join('\n')}`;
		}
	} catch (err) {
		console.error(`PLE_GAPS failed: ${String(err).slice(0, 200)}`);
	}
	return out;
}

const SIGNED = String.raw`
import json, os, re, subprocess, sys
SIGN = re.compile(r"(?<!\w)/s/|\b(electronically|digitally) signed\b|\breviewed and (concurred|approved|accepted)\b|\bsignature\s*[:|]\s*(?!_|\.|\[|\(|$|pending|required|date|open|to be|tbd|n/a|none|not )[A-Za-z]", re.I)
OPEN = re.compile(r"pending|to be (signed|completed|reviewed)|not (yet )?(signed|reviewed)|unsigned|awaiting|required|_{3,}|\bopen\b|before|must be|shall be|once|until", re.I)
out = []
for t in json.loads(sys.argv[1]):
    if not os.path.isfile(t) or not re.search(r"\.(docx|pdf|md|txt|html|pptx)$", t, re.I):
        continue
    try:
        text = subprocess.run([sys.executable, "-W", "ignore", "/tmp/ple_convert.py", "text", t], capture_output=True, text=True, timeout=60).stdout
    except Exception:
        continue
    for line in text.splitlines():
        if SIGN.search(line) and not OPEN.search(line) and len(line) < 400:
            out.append([os.path.basename(t), re.sub(r"\s+", " ", line).strip()[:200]])
print(json.dumps(out[:6]))
`;

export async function signProblems(relay: Relay, files: string[]): Promise<string[]> {
	if (!files.length) return [];
	try {
		const hits = (await python(relay, SIGNED, `'${JSON.stringify(files).replace(/'/g, "'\\''")}'`)) as [string, string][];
		console.error(`PLE_SIGNED ${JSON.stringify({lines: hits.length})}`);
		return hits.length
			? [`Signature check: your files hold what reads as a person's signature or approval. You cannot sign for anyone. Unless the line only reports a signature that a project file shows, leave it open for that person:\n  - ${hits.map(([f, l]) => `${f}: "${l}"`).join('\n  - ')}`]
			: [];
	} catch (err) {
		console.error(`PLE_SIGNED failed: ${String(err).slice(0, 200)}`);
		return [];
	}
}

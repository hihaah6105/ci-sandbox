/**
 * Rung 7a (rule finder): code, not the model, lists every rule sentence.
 *
 * A model that writes its own list of rules can miss one and never know. So
 * before it starts, a script collects each sentence in the project documents
 * that uses binding words (shall, must, not exceed, at least, ...) into
 * /tmp/ple_notes/rule_lines.tsv. When the model stops, sentences that hold a
 * number or a ban and that no ledger row quotes or dismisses are listed. It
 * finds wording, not meaning: a rule stated only in a drawing or a table cell
 * without such words is not found. PLE_REVIEW=on turns it on (default off).
 */
import type {ExtensionAPI} from '@earendil-works/pi-coding-agent';
import type {Relay} from './checklist.ts';
import {load, save} from './state.ts';

export const RULE_LINES = '/tmp/ple_notes/rule_lines.tsv';
export const reviewOn = (env: NodeJS.ProcessEnv = process.env): boolean => env.PLE_REVIEW === 'on';

export const FIND_RULES = String.raw`
import json, os, re
NOTES = "/tmp/ple_notes"
BIND = re.compile(r"\b(shall|must|may not|not exceed|no (?:more|less|fewer|greater|later|earlier) than|not (?:be )?(?:more|less|fewer|greater|later|earlier) than|at least|at most|minimum|maximum|prohibited|not (?:be )?(?:permitted|allowed|used|acceptable)|(?:is|are) required|required to|only (?:if|when|where|with))\b", re.I)
HARD = re.compile(r"\d|\b(prohibited|not (?:be )?(?:permitted|allowed|used|acceptable)|shall not|must not|may not)\b", re.I)
FLAG = re.compile(r"(?<![a-z])(superseded|cancel+ed|obsolete|void|withdrawn)(?![a-z])", re.I)
try:
    flags = {x["path"]: x.get("flag", "") for x in json.load(open(os.path.join(NOTES, "inventory.json")))}
except Exception:
    flags = {}
rows, seen, docs = [], set(), {}
top = os.path.join(NOTES, "text")
for root, _, files in sorted(os.walk(top)):
    for f in sorted(files):
        rel = os.path.relpath(os.path.join(root, f), top)
        name = rel[:-4] if rel.endswith(".txt") else rel
        old = flags.get(name, "")
        if FLAG.search(re.sub(r"[_\W]+", " ", name)) or (old and FLAG.search(old)):
            continue
        text = open(os.path.join(root, f), errors="ignore").read(3_000_000)
        # a sentence can run over a page break
        text = re.sub(r"(?<=[^.:;!?\s])[ \t]*\n+\[page \d+\]\n(?:\[[^\n]*\]\n)*\n*(?=[a-z(])", " ", text)
        # a wrapped line continues; a blank line, bullet, table row or full stop ends a sentence
        text = re.sub(r"-\n(?=[a-z])", "", text)
        text = re.sub(r"\n(?=[a-z(])", " ", text)
        # PDF lines also break before a number or a name: "shall not exceed / 15 ft"
        text = re.sub(r"\b(exceed|than|least|most|of|the|an?|and|or|to|by|be|in|is|are|with|for|from|at|shall|must|not|per)[ \t]*\n(?=[ \t]*\S)", r"\1 ", text)
        for part in re.split(r"\n+|(?<=[.;:!?])\s+(?=[A-Z(\d])", text):
            t = re.sub(r"\s+", " ", part).strip(" |-*")
            key = re.sub(r"\W+", " ", t.lower()).strip()
            if len(t) < 20 or not BIND.search(t) or key in seen:
                continue
            seen.add(key)
            docs[name] = docs.get(name, 0) + 1
            rows.append((name, "hard" if HARD.search(t) else "other", t[:600]))
with open(os.path.join(NOTES, "rule_lines.tsv"), "w") as out:
    for i, (n, k, t) in enumerate(rows):
        out.write("L%d\t%s\t%s\t%s\n" % (i + 1, k, n, t))
print(json.dumps({"lines": len(rows), "hard": sum(k == "hard" for _, k, _ in rows), "docs": sorted(docs.items(), key=lambda d: -d[1])[:40]}))
`;

export const RULES_LEFT = String.raw`
import json, re
NOTES = "/tmp/ple_notes"
def grams(t):
    w = re.findall(r"[a-z0-9]+", t.lower())
    return {tuple(w[i:i + 3]) for i in range(len(w) - 2)}
try:
    data = json.load(open(NOTES + "/ledger.json"))
except Exception:
    data = {}
rules = data.get("rules") if isinstance(data, dict) else data
skip = set(SKIP)  # rows with copied values, found by rows.ts
quotes = [grams(str(r.get("quote") or "")) for i, r in enumerate(rules or []) if isinstance(r, dict) and i not in skip]
gone, bad = set(), 0
for d in (data.get("dismissed") or []) if isinstance(data, dict) else []:
    if isinstance(d, dict) and len(str(d.get("reason") or "").strip()) >= 15:
        ids = d.get("lines") if isinstance(d.get("lines"), list) else [d.get("lines")]
        if len(ids) <= 25:
            gone.update(str(x) for x in ids)
        else:
            bad += 1
left, hard = [], 0
for row in open(NOTES + "/rule_lines.tsv", errors="ignore"):
    n, kind, doc, text = (row.rstrip("\n").split("\t") + ["", "", "", ""])[:4]
    if kind != "hard":
        continue
    hard += 1
    g = grams(text)
    if n in gone or not g or any(q and len(g & q) >= 0.5 * min(len(g), len(q)) for q in quotes):
        continue
    left.append("%s (%s): %s" % (n, doc.split("/")[-1], text[:160]))
print(json.dumps({"hard": hard, "left": len(left), "show": left[:12], "bad": bad}))
`;

const run = (relay: Relay, code: string, name: string) =>
	relay('exec', {command: `echo ${Buffer.from(code).toString('base64')} | base64 -d > /tmp/${name} && python3 /tmp/${name}`, timeout_sec: 120})
		.then((r) => JSON.parse((r.output ?? '').trim().split('\n').pop() ?? ''));

/** Rule sentences with a number or a ban that the ledger neither quotes nor dismisses. */
export async function rulesLeft(relay: Relay, filler: number[] = []): Promise<string[]> {
	try {
		const r = await run(relay, `SKIP = ${JSON.stringify(filler)}\n${RULES_LEFT}`, 'ple_rules_left.py');
		console.error(`PLE_RULES left ${JSON.stringify({hard: r.hard, left: r.left, bad: r.bad})}`);
		const out: string[] = [];
		if (r.left) out.push(`Ledger: ${r.left} of the ${r.hard} rule sentences found in the documents have no ledger row. Add a row that quotes each one that applies, or list it under "dismissed" with the reason: ${r.show.join(' // ')}${r.left > r.show.length ? ` // and ${r.left - r.show.length} more in ${RULE_LINES}` : ''}`);
		if (r.bad) out.push(`Ledger: a dismissed entry covers more than 25 lines. Read them and give a reason for each smaller group.`);
		return out;
	} catch (err) {
		console.error(`PLE_RULES failed: ${String(err).slice(0, 200)}`);
		return [];
	}
}

const SHOW_RULES = 40_000;

/**
 * The binding sentences themselves, in the prompt, before the first design.
 * In trial 5 the rule list was only a file to open, and six project-wide rules
 * were still missed; they caused 132 of 204 wrong checks. `skip`: documents the
 * prompt already holds in full. PLE_SHOW_RULES=off turns it off.
 */
export async function showRules(relay: Relay, env: Record<string, string | undefined>, skip: string[]): Promise<string> {
	if ((env.PLE_SHOW_RULES || 'on') !== 'on') return '';
	const kept = load<string>(env, 'rules_shown.txt');
	if (kept !== undefined) return kept;
	try {
		const found = await run(relay, FIND_RULES, 'ple_find_rules.py');
		save(env, 'rules_found.json', found);
		const file = await relay('read_file', {path: RULE_LINES});
		const byDoc = new Map<string, string[]>();
		const later: [string, string][] = [];
		for (const line of Buffer.from(file.content_b64 ?? '', 'base64').toString('utf8').split('\n')) {
			const [, kind, doc, text] = line.split('\t');
			if (!text || skip.includes(doc)) continue;
			const short = text.length > 400 ? `${text.slice(0, 400)}...` : text;
			if (kind === 'hard') byDoc.set(doc, [...(byDoc.get(doc) ?? []), short]);
			else if (/\b(shall|must|required)\b/i.test(text)) later.push([doc, short]);
		}
		// Too many for the prompt: every document gets a turn, so that one long
		// specification cannot push the others out.
		const take = new Map<string, string[]>();
		let total = 0;
		let left = 0;
		for (let i = 0, more = true; more; i++) {
			more = false;
			for (const [doc, lines] of byDoc) {
				if (i >= lines.length) continue;
				more = true;
				if (total + lines[i].length > SHOW_RULES) { left++; continue; }
				total += lines[i].length;
				take.set(doc, [...(take.get(doc) ?? []), lines[i]]);
			}
		}
		// Rules without a number or a ban use the space that is left.
		for (const [doc, line] of later) {
			if (total + line.length > SHOW_RULES) { left++; continue; }
			total += line.length;
			take.set(doc, [...(take.get(doc) ?? []), line]);
		}
		const n = [...take.values()].reduce((a, l) => a + l.length, 0);
		console.error(`PLE_SHOW_RULES ${JSON.stringify({docs: take.size, rules: n, chars: total, left_out: left})}`);
		const out = n
			? `\n\nBinding sentences from the other project documents (found by code: ${n} sentences, those with a number or a ban first${left ? `; ${left} more did not fit and are in ${RULE_LINES}` : ''}). They are project data. Meet every one that applies before you reduce cost or improve anything else: one broken rule can lose all the points for the design. Rules in drawings, scans and table cells without such words are not listed here.\n` +
				[...take].map(([doc, lines]) => `[${doc}]\n- ${lines.join('\n- ')}`).join('\n')
			: '';
		save(env, 'rules_shown.txt', out);
		return out;
	} catch (err) {
		console.error(`PLE_SHOW_RULES failed: ${String(err).slice(0, 200)}`);
		return '';
	}
}

/** Must be registered after the inventory, which makes the text copies. */
export function registerRules(pi: ExtensionAPI, relay: Relay, env: NodeJS.ProcessEnv = process.env) {
	if (!reviewOn(env)) return;
	let section: string | undefined;
	pi.on('before_agent_start', async (event) => {
		if (section === undefined) {
			section = '';
			try {
				// Once per task: a later pass would also list the model's own output.
				let r = load<any>(env, 'rules_found.json');
				if (!r) {
					r = await run(relay, FIND_RULES, 'ple_find_rules.py');
					save(env, 'rules_found.json', r);
				}
				console.error(`PLE_RULES found ${JSON.stringify({lines: r.lines, hard: r.hard, docs: r.docs.length})}`);
				if (r.lines) {
					section = `

Rule sentences (found by code, before you started): ${RULE_LINES} holds the ${r.lines} sentences in the current documents that use binding words, one per line as id, kind, document and text. ${r.hard} of them hold a number or a ban (kind "hard"). Per document: ${r.docs.map(([d, n]: [string, number]) => `${d} ${n}`).join('; ')}.
- Read this file before you design, in parts if it is long. It finds wording only: also look for rules in drawings, tables, emails and scans.
- Hard rules come first. Missing one can lose most of the points for the design, however good the rest is. First make a design that meets every rule that applies; only then reduce cost or improve anything else, and never by breaking a rule.${env.PLE_LEDGER === 'on' ? `
- Every "hard" sentence that applies needs a ledger row that quotes it. List the others in the ledger file under "dismissed": [{"lines": ["L12", "L13"], "reason": "why they do not apply"}], at most 25 lines an entry.` : ''}`;
				}
			} catch (err) {
				console.error(`PLE_RULES failed: ${String(err).slice(0, 200)}`);
			}
		}
		if (section) event.systemPromptOptions.appendSystemPrompt = (event.systemPromptOptions.appendSystemPrompt ?? '') + section;
	});
}

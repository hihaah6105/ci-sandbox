// SPDX-License-Identifier: Apache-2.0
/**
 * The checklist that the model writes and keeps, and what can be said about it
 * from the instruction and the tool log alone.
 *
 * It lives in the notes folder, apart from the deliverables. stop_check.ts reads
 * it when the model wants to stop. Nothing here knows any task's answer: every
 * check compares the model's own claims with the instruction or the tool log.
 */
import {NOTES_DIR} from './bridge.ts';

export interface Item {
	id?: string;
	kind?: string;
	quote?: string;
	target?: string;
	where?: string;
	status?: string;
	evidence?: string;
}

export const CHECKLIST = `${NOTES_DIR}/checklist.json`;
const KINDS = ['read', 'compute', 'write', 'answer'];
const STATUSES = ['open', 'done', 'cannot_do'];

/** The working method, for the system prompt. */
export const WORKING_METHOD = `

Working method (checklist):
1. First, write ${CHECKLIST} as {"items": [...]}: one item for each deliverable file, and one for each result, question or special condition the instruction names. Keep it to about 15 items: no items for reading files, and none for your own steps. A decision or position that the reader needs is an item of kind answer. Fields: id ("C1", ...); kind (compute, write or answer); quote (the instruction's exact words asking for it); target (deliverable path); where (optional sheet, section or column); status (open, done or cannot_do); evidence (for done, the value or its place in the file; for an answer in a document, the one sentence that decides it, copied word for word from the document; for cannot_do, the reason).
2. Update it when a deliverable is finished, not after every step. Mark done only when the result is really in the deliverable. You may add items; never delete or reword them. An honest cannot_do with its reason beats a false done.
3. Keep key facts and numbers with their file in ${NOTES_DIR}/notes.md, and check it before you read a file again. Change a long script or file with edit; do not write it again in full.
4. A reply with no tool call ends the run: while any item is open, every reply calls a tool. When you stop, the checklist is compared with your files and your tool history, and you are sent back if something is open or wrong.
5. A constraint or requirements register gives every project document that sets a requirement, limit or instruction its own rows: specifications, site instructions, permits, revisions, RFI answers and vendor limits. Each row holds one limit: never pack several into one row. It names the document, the clause or table by its number and its title, and the value as the document prints it. Inputs that a result rests on (coefficients, factors, capacities) get rows too, not only the result. If the task limits the number of rows, stay within it and put the binding rows first. It also covers what the documents say about the deliverables themselves (content, format, notes, units, coordination, records) and what they only recommend or prefer.
6. Your files must agree with each other: a fact in two files has one value, a drawing of a table shows every row with the same values, and a schedule never books one crew, skid or unit for two jobs at once unless the documents allow it.
7. If the task has a goal to make as low, high or good as possible (cost, weight, time), the first design that meets every rule is only the start. Let a script compare many alternatives against all rules, keep the best one that passes, and update every file from it.`;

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
		data = JSON.parse(text.replace(/^\uFEFF/, ''));
	} catch (err) {
		return {error: `${CHECKLIST} is not valid JSON (${(err as Error).message}).`};
	}
	const items = Array.isArray(data) ? data : (data as {items?: unknown})?.items;
	if (!Array.isArray(items) || items.length === 0) {
		return {error: `${CHECKLIST} must be {"items": [...]} with at least one item.`};
	}
	return {items: items.filter((it) => it && typeof it === 'object').map(asItem)};
}

/** Models also write numbers as ids and lists as targets. */
function asItem(raw: Record<string, unknown>): Item {
	const text = (value: unknown): string | undefined =>
		value === undefined || value === null ? undefined
		: Array.isArray(value) ? value.map(String).join(', ')
		: typeof value === 'object' ? JSON.stringify(value) : String(value);
	return {
		id: text(raw.id), kind: text(raw.kind), quote: text(raw.quote), target: text(raw.target),
		where: text(raw.where), status: text(raw.status), evidence: text(raw.evidence),
	};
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
 * model's own plan and are checked against the tool log instead.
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

/** Words that ask for something. */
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

/**
 * Every project file is opened or ruled out.
 *
 * Trial 6 (first Gemini 3.8 Flash run): the model saw a project letter in the
 * inventory, never opened it, and most of the points it lost were in that
 * letter. The older check only covers files that the task or the model's own
 * checklist names. This one compares the whole inventory with the tool log.
 *
 * It speaks twice at most: once when the first deliverable is written, while
 * the design can still change, and once at the first stop. The model opens each
 * file or writes one line saying why the file does not matter, so an irrelevant
 * file costs a line, not a read. Nothing here knows any task.
 * PLE_OPENED=off turns it off.
 */
import type {Row} from './inventory.ts';

export const SKIPPED = '/tmp/ple_notes/skipped.md';
const MAX_LISTED = 40;
const PROSE = /\.(pdf|docx?|md|txt|rtf|odt|eml|msg|html?|pptx?)$/i;
const ARCHIVE = /\.(zip|tar|t?gz|7z|rar)$/i;
/** Commands that show names or matching lines, not what a file says. */
const LISTING = /^(ls|find|wc|du|stat|file|tree|echo|printf|mkdir|cp|mv|rm|touch|md5sum|sha256sum|test|cd|pwd|sort|basename)\b/;
const SEARCH = /^(grep|egrep|fgrep|rg|ag|zgrep)\b/;
const READER = /\b(cat|sed|awk|head|tail|less|more|nl|cut|strings|python3?|see\.py|pdftotext|open|jq|xxd|perl|node)\b/;

const esc = (s: string) => s.replace(/[.+^${}()|[\]\\?]/g, '\\$&');
const base = (p: string) => p.split('/').pop() ?? p;

/** A note or memo that names a file has not opened it: drop text written to files. */
function withoutWritten(cmd: string): string {
	return cmd.replace(/([^\n]*)<<-?\s*(['"]?)(\w+)\2([^\n]*)\n[\s\S]*?\n\s*\3(?=\n|$)/g, (all, before, _q, _w, after) => {
		const target = `${before} ${after}`.match(/>>?\s*([^\s|;&]+)/)?.[1];
		return target && !/\.(py|js|mjs|sh)$/.test(target) ? before.replace(/>.*/, '') : all;
	});
}

/**
 * How many characters of a file a command can show at most, when it only peeks:
 * `head -5`, `head -c 300`, `sed -n 1,20p`, `text[:300]`. Otherwise no limit.
 */
function peek(cmd: string): number {
	const lines = cmd.match(/\bhead\s+(?:-n\s*|-)(\d+)\b/) ?? cmd.match(/\bsed\s+-n\s+['"]?1,(\d+)p/);
	const chars = cmd.match(/\bhead\s+-c\s*(\d+)\b/) ?? cmd.match(/\[:(\d{3,})\]/);
	return Math.min(lines ? Number(lines[1]) * 90 : Infinity, chars ? Number(chars[1]) : Infinity);
}

/** The parts of the log that could have shown a file's contents. */
function readingParts(log: string[]): Part[] {
	const out: Part[] = [];
	for (const entry of log) {
		if (/^\/?[^\s;|&]+$/.test(entry.trim())) {
			out.push({text: entry, globs: false, most: Infinity});  // the read tool logs a bare path
			continue;
		}
		const cmd = withoutWritten(entry);
		const python = /\bpython3?\b/.test(cmd);
		// A script that only prints file names has read none of them.
		if (python && /glob|os\.walk|listdir/.test(cmd) && !/open\(|read|load|Document\(|see\.py/.test(cmd)) continue;
		const reads = READER.test(cmd);
		// In a script or a loop the limit applies to every file it names.
		const whole = python || /\bfor\b/.test(cmd) ? peek(cmd) : 0;
		for (const part of cmd.split(/;|&&|\|\||\||\n/)) {
			const p = part.trim().replace(/^(do|then|else|\(|\{)\s+/, '');
			if (!p || LISTING.test(p)) continue;
			out.push({text: p, globs: reads && !SEARCH.test(p), most: whole || peek(p)});
		}
	}
	return out;
}

interface Part {text: string; globs: boolean; most: number}

/** Inventory files that nothing in the log opened, readable documents first. */
export function unopened(rows: Row[], log: string[]): Row[] {
	const parts = readingParts(log);
	const count = new Map<string, number>();
	for (const r of rows) count.set(base(r.path), (count.get(base(r.path)) ?? 0) + 1);
	const patterns = parts.filter((p) => p.globs).flatMap((p) => [...p.text.matchAll(/[\w./-]*\*[\w.*/-]*/g)]
		.map((m) => m[0].replace(/^(\.\/)+/, '')).filter((g) => /[A-Za-z]/.test(g))
		.map((g) => ({most: p.most, re: new RegExp(`(^|/)${g.split('*').map(esc).join('[^/]*')}$`)})));
	const isOpen = (r: Row): boolean => {
		const name = base(r.path);
		const stem = name.replace(/\.[A-Za-z0-9]{1,5}$/, '');
		const folder = r.path.split('/').slice(-2, -1)[0] ?? '';
		const re = new RegExp(`(^|[^\\w-])${esc(stem.length >= 5 ? stem : name)}(?![\\w-])`);
		const twin = (count.get(name) ?? 0) > 1 && folder;
		// A peek opens a file only if it shows at least half of it.
		const enough = (p: {most: number}) => p.most >= (r.chars ?? 0) / 2;
		if (parts.some((p) => enough(p) && re.test(p.text) && (!twin || p.text.includes(folder)))) return true;
		// Page pictures are named after the file: opening one opens the file.
		if (parts.some((p) => p.text.includes('/pages/') && p.text.includes(stem))) return true;
		const full = `/tmp/ple_notes/text/${r.path}.txt`;
		return patterns.some((g) => enough(g) && (g.re.test(full) || g.re.test(`/${r.path}`)));
	};
	const old = (r: Row) => !!r.flag && !/several revisions/.test(r.flag);
	const rank = (r: Row) => (PROSE.test(r.path) ? 0 : 1);
	return rows
		.filter((r) => !ARCHIVE.test(r.path) && !r.error && !old(r) && r.bytes !== 0 && !isOpen(r))
		.sort((a, b) => rank(a) - rank(b) || (a.chars ?? 0) - (b.chars ?? 0));
}

/** Drops the files the model ruled out with a reason of its own. */
export function notRuledOut(rows: Row[], skipped: string): Row[] {
	const lines = skipped.split('\n');
	return rows.filter((r) => !lines.some((l) => {
		const at = l.indexOf(r.path) >= 0 ? r.path : base(r.path);
		return l.includes(at) && l.replace(at, '').replace(/[^A-Za-z]/g, '').length >= 10;
	}));
}

export function openedText(rows: Row[]): string {
	const names = rows.slice(0, MAX_LISTED).map((r) => `${r.path}${r.chars ? ` (${r.chars} characters)` : ''}`);
	const more = rows.length > MAX_LISTED ? `\n  - and ${rows.length - MAX_LISTED} more in /tmp/ple_notes/inventory.json` : '';
	return (
		`${rows.length} project file(s) were never opened. A letter, note or permit can change a value or add a rule that no other file shows. ` +
		`Open each one that could bear on the task (text copies are in /tmp/ple_notes/text) and correct your work where it changes something. ` +
		`For each one that cannot, add a line to ${SKIPPED}: the path, then why it does not matter; judge from more than the file name when it is a letter, memo, note or permit:\n  - ${names.join('\n  - ')}${more}`
	);
}

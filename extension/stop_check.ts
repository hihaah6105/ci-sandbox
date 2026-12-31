// SPDX-License-Identifier: Apache-2.0
/**
 * What happens when the model wants to stop.
 *
 * Its checklist is compared with the files, the files with each other and with
 * the project documents. If something that can cost points is wrong, the model is
 * sent back, a few times at most, with the most damaging problem first. When the
 * checks are over, it writes one last reply for the reader.
 *
 * What is only about the wording of the checklist, or was mostly a false alarm in
 * earlier runs, never causes a round of its own: a round costs 10 to 20 percent of
 * a run. It is listed when the work goes back for another reason.
 */
import type {ExtensionAPI} from '@earendil-works/pi-coding-agent';
import {NOTES_DIR, log, logFailure, readText, runScript} from './bridge.ts';
import {CHECKLIST, type Item, WORKING_METHOD, openItems, parseChecklist, quoteProblems, shapeProblems, uncovered, unreadKeys, wasRead} from './checklist.ts';
import {citationProblems} from './citations.ts';
import {consistencyProblems} from './consistency.ts';
import {signatureProblems} from './gaps.ts';
import {Improver, improveSafely, watchForImprover} from './improve.ts';
import {OpenedFiles} from './opened.ts';
import {type Task, addToPrompt, message} from './task.ts';
import {Numbers, valueProblems} from './value_sources.ts';

/** Kinds of problems, in the order in which the model is told to look at them. */
const ORDER = ['exists', 'complete', 'agree', 'sources', 'values', 'items', 'wording'] as const;
type Kind = (typeof ORDER)[number];

export interface Problem {
	kind: Kind;
	text: string;
	/** Not worth a round of its own. */
	minor?: boolean;
}

const problem = (kind: Kind) => (text: string): Problem => ({kind, text});
const minor = (kind: Kind) => (text: string): Problem => ({kind, text, minor: true});

const MAX_LISTED = 8;
/** Below this share of the time only a missing file is worth another round. */
const LAST_SHARE = 0.05;
const MAX_READS = 200;

/** Saves that a shell command or a script makes. */
const SAVES = /\.(?:save(?:as)?|build|write|output|to_excel|to_csv)\(|>\s*["']?[^\s"'|;&]+\.(?:md|txt|html|csv|json|ifc|dxf)\b|\bzip\b/i;
const DOCUMENT = /([\w./ -]+\.(?:docx|pdf|pptx|xlsx|md|html))\b/gi;
const PACKAGE_FILE = /(?:^|[\s"'`(=/])(?:outputs?|deliverables?|submissions?)\/[\w./-]+\.(?:csv|tsv|json|ifc|dxf|zip|py)\b/i;

interface ToolInput {
	path?: unknown;
	command?: unknown;
	content?: unknown;
	edits?: unknown;
	newText?: unknown;
}

const asText = (value: unknown): string => (typeof value === 'string' ? value : '');
const baseName = (file: string): string => file.split('/').pop() ?? file;
/** "Site Plan.pdf" and "Saved plan.pdf" look alike in a command, so only the last word is compared. */
const lastWord = (file: string): string => baseName(file.trim()).split(/\s+/).pop()!.toLowerCase();

/** Does this tool call write a first deliverable? Works on names, before any check has run. */
export function isDraft(tool: string, input: ToolInput, task: Task): boolean {
	const wrote = tool === 'read' ? '' : asText(input.path) || asText(input.command);
	// The checklist and the notes name the future files too.
	if (!wrote || wrote.startsWith(NOTES_DIR) || /checklist\.json/.test(wrote)) return false;
	const {required, paths, bare} = task.outputs;
	if (!wrote.includes(NOTES_DIR) && [...required, ...paths, ...bare].some((f) => wrote.includes(baseName(f)))) return true;
	// A task may name only a folder, or no file at all.
	const made = `${wrote}\n${asText(input.content)}`;
	// Nor is a script that writes the checklist, though it names every deliverable.
	if (/checklist\.json/.test(made)) return false;
	if (tool !== 'write' && !SAVES.test(made)) return false;
	if (PACKAGE_FILE.test(made)) return true;
	// The model's own notes: /tmp/notes.md, also where a script only prints "Saved notes.md".
	const text = made.replaceAll(task.workdir, '');
	const notDrafts = new Set([...text.matchAll(/\/tmp\/[\w./-]+/g)].map(([file]) => baseName(file).toLowerCase()));
	for (const row of task.files) notDrafts.add(lastWord(row.path));
	const inTmp = /\bcd\s+["']?\/tmp\b/.test(text);
	return [...text.matchAll(DOCUMENT)].some(([, file]) => {
		const name = file.trim().split(/\s+/).pop() ?? '';
		return !notDrafts.has(lastWord(file)) && !(inTmp && !name.startsWith('/'));
	});
}

/** Writes to the run log why a reply without a tool call ended: cut off, or meant to stop. */
function logStop(event: {message?: any}): void {
	const m = event.message;
	const blocks: any[] = Array.isArray(m?.content) ? m.content : [];
	if (m?.role !== 'assistant' || blocks.some((b) => b.type === 'toolCall')) return;
	const join = (type: string) => blocks.filter((b) => b.type === type).map((b) => b[type] ?? '').join('');
	const text = join('text');
	log('PLE_STOP', {
		stopReason: m.stopReason, raw: m.rawStopReason, error: m.errorMessage, output: m.usage?.output,
		text_chars: text.length, thinking_chars: join('thinking').length, text_tail: text.slice(-160),
	});
}

class StopCheck {
	private readonly task: Task;
	private readonly opened: OpenedFiles;
	private readonly numbers = new Numbers();
	private readonly started = Date.now();
	private readonly largest = new Map<string, number>();
	/** Ids of the first valid checklist. Later versions may add items, not drop them. */
	private firstIds?: string[];
	private replies = 0;
	private reminded = false;
	private drafted = false;
	private contentsChecked = false;
	private sendBacks = 0;

	constructor(task: Task) {
		this.task = task;
		this.opened = new OpenedFiles(task);
	}

	/** Remembers what the model has done and seen. */
	async afterTool(tool: string, input: ToolInput, shown: string, failed: boolean): Promise<void> {
		this.drafted ||= isDraft(tool, input, this.task);
		const command = tool === 'bash' ? asText(input.command) : '';
		this.numbers.input(asText(input.command) || asText(input.content) || JSON.stringify(input.edits ?? input.newText ?? ''));
		this.numbers.output(shown);
		if (!failed) this.opened.sawText(shown);
		if (tool === 'read' && asText(input.path)) this.opened.log.push(asText(input.path));
		if (command) this.opened.log.push(command);
		if (!this.firstIds && (asText(input.path) + command).includes('checklist.json')) {
			this.firstIds = (await this.readChecklist()).items?.map((it) => it.id ?? '');
			if (this.firstIds) log('PLE_CHECKLIST', {first_items: this.firstIds.length});
		}
	}

	/** Messages while the model works: unseen files at the first draft, one reminder of the checklist. */
	async afterReply() {
		this.replies += 1;
		if (this.drafted && this.opened.asked === 0) {
			const {texts, list} = await this.opened.unseen();
			const content = [list && `You have started a deliverable, but ${list}`, texts && `You have started a deliverable. ${texts}`].filter(Boolean).join('\n\n');
			if (content) return {entries: [message('ple-opened', content)]};
		}
		if (this.firstIds || this.reminded || this.replies < this.task.settings.remindAt) return;
		this.reminded = true;
		log('PLE_CHECKLIST', {reminder_after: this.replies});
		return {entries: [message('ple-reminder', `Reminder: there is still no valid checklist at ${CHECKLIST}. Write it now as {"items": [...]} (see the working method), then continue the task.`)]};
	}

	/** The message that sends the model back, or nothing if it may stop. */
	async atStop() {
		const missing = await this.missingOutputs();
		const {items, error} = await this.readChecklist();
		const problems = missing.map(problem('exists'));
		if (items) problems.push(...(await this.checklistProblems(items)));
		else problems.push({kind: 'exists', text: `${error} Write it now, covering everything the instruction asks for, then do the open items.`});
		problems.push(...(await consistencyProblems(this.task)).map(problem('agree')));
		problems.push(...(await citationProblems(this.task, !this.contentsChecked)).map(problem('sources')));
		let texts = '';
		if (!this.contentsChecked) {
			this.contentsChecked = true;
			const found = await this.contentProblems();
			texts = found.texts;
			problems.push(...found.problems);
		}
		const lasting = problems.filter((p) => !p.minor);
		log('PLE_CHECKLIST', {
			send_back: this.sendBacks, items: items?.length ?? 0, open: items ? openItems(items).length : 0,
			lasting: lasting.map((p) => `${p.kind}: ${p.text.slice(0, 160)}`), minor: problems.length - lasting.length,
		});
		// A missing file is worth one more round: without it nothing is graded.
		if (!lasting.length || this.sendBacks >= this.task.settings.sendBacks + (missing.length ? 1 : 0)) return;
		if (this.timeLeft() < LAST_SHARE && !missing.length) return;
		this.sendBacks += 1;
		return {entries: [message('ple-checklist', this.sendBackText(problems, missing, items) + (texts && `\n\n${texts}`))], continue: true};
	}

	private sendBackText(problems: Problem[], missing: string[], items?: Item[]): string {
		const firstOpen = items && openItems(items)[0];
		// Models answered long messages with text only, so one concrete action leads.
		const next = missing.length
			? `writing the missing required file (${missing[0].split(' does not exist')[0]})`
			: firstOpen
			? `${firstOpen.id} (${firstOpen.kind ?? 'item'}${firstOpen.target ? `: ${firstOpen.target}` : ''})`
			: 'the first problem below';
		// Minor problems use the places that the others leave.
		const listed = [...problems.filter((p) => !p.minor), ...problems.filter((p) => p.minor)].slice(0, MAX_LISTED)
			.sort((a, b) => ORDER.indexOf(a.kind) - ORDER.indexOf(b.kind));
		return (
			`You stopped, but the task is not finished (check ${this.sendBacks}). ` +
			`Do not reply with text only: your next reply must call a tool, starting with ${next}. ` +
			`Keep ${CHECKLIST} up to date and stop only when every item is done or honestly marked cannot_do. ` +
			`Never delete or shorten deliverable content to satisfy a check: fix the checklist entry instead. ` +
			`Review in this order: files exist, files are complete, files agree with each other, sources are covered, values are in the files, open items are done, checklist wording. ` +
			`${problems.length} problem(s), the first ${listed.length} in that order:\n- ${listed.map((p) => p.text).join('\n- ')}`
		);
	}

	private timeLeft(): number {
		const {minutes} = this.task.settings;
		return minutes > 0 ? 1 - (Date.now() - this.started) / (minutes * 60_000) : 1;
	}

	private async readChecklist(): Promise<{items?: Item[]; error?: string}> {
		const text = await readText(this.task.relay, CHECKLIST).catch(() => '');
		return text ? parseChecklist(text) : {error: `There is no checklist at ${CHECKLIST}.`};
	}

	private async missingOutputs(): Promise<string[]> {
		const {required, paths, bare} = this.task.outputs;
		if (!required.length && !paths.length && !bare.length) return [];
		try {
			const missing = await runScript<[string, string[]][]>(this.task.relay, 'missing_outputs', this.task.outputArguments());
			return missing.map(([file, copies]) =>
				`${file} does not exist (or is empty): the instruction asks for it there, and only that path is graded.` +
				(copies.length ? ` A file with that name is at ${copies.join(', ')}: rebuild it at the required path.` : ` Write it now with what you have, then improve it.`));
		} catch (err) {
			logFailure('PLE_MISSING', err);
			return [];
		}
	}

	/** The checklist against the instruction, the tool log and the files. */
	private async checklistProblems(items: Item[]): Promise<Problem[]> {
		const {instruction, brief} = this.task;
		const ids = new Set(items.map((it) => it.id));
		const out = [
			...shapeProblems(items).map(minor('wording')),
			...openItems(items).map((it) => problem('items')(`${it.id}: still open (${(it.quote ?? '').slice(0, 80)}).`)),
			...quoteProblems(items, `${instruction}\n${brief}`).map(minor('wording')),
			...(this.firstIds ?? []).filter((id) => !ids.has(id)).map((id) => minor('items')(`${id}: was removed. Put it back, or mark it cannot_do with the reason.`)),
			...(await this.doneItems(items)),
		];
		const uncoveredParts = this.sendBacks === 0 ? uncovered(items, instruction) : [];
		if (uncoveredParts.length) {
			out.push(minor('wording')(`These parts of the instruction ask for something but no item quotes them. Add items for any that are real work:\n  - ${uncoveredParts.join('\n  - ')}`));
		}
		return out;
	}

	private async doneItems(items: Item[]): Promise<Problem[]> {
		const out: Problem[] = [];
		// Documents that are in the prompt count as read.
		const read = [...this.opened.log, ...this.task.shown.map((f) => `${NOTES_DIR}/text/${f}.txt`)];
		for (const it of items) {
			if (it.status === 'cannot_do' && (it.evidence ?? '').trim().length < 15) {
				out.push(minor('wording')(`${it.id}: cannot_do needs a real reason in evidence.`));
			}
			if (it.status === 'done' && it.kind === 'read' && !wasRead(it.target ?? '', read)) {
				out.push(problem('sources')(`${it.id}: marked done, but these were never opened: ${unreadKeys(it.target ?? '', read).slice(0, 8).join(', ')}.`));
			}
		}
		const made = items.filter((it) => it.status === 'done' && it.kind !== 'read');
		if (!made.length) return out;
		const files = read.flatMap((entry) => (/^\/\S+$/.test(entry) ? [entry] : [...entry.matchAll(/\/(?:[\w.-]+\/)+[\w.-]+\.(?:txt|pdf|docx?|xlsx?|csv|md|json|dxf|png|jpe?g)\b/g)].map((m) => m[0])));
		try {
			const found = await runScript<{problems: [string, Kind, string][]; sizes: Record<string, number>; cover: object | null}>(
				this.task.relay, 'check_items', {
					workdir: this.task.workdir, since: this.task.since, reads: [...new Set(files)].slice(-MAX_READS),
					items: made.slice(0, 100).map(({id, kind, target, where, evidence}) => ({id, kind, target, where: where?.slice(0, 200), evidence: evidence?.slice(0, 200)})),
				});
			if (found.cover) log('PLE_CHECKLIST', {register: found.cover});
			out.push(...found.problems.map(([id, kind, text]) => ({kind, text: `${id}: marked done, but ${text}.`, minor: kind === 'wording'})));
			out.push(...this.shrunk(found.sizes));
		} catch (err) {
			logFailure('PLE_CHECKLIST', err);
		}
		return out;
	}

	/** Models have cut a full deliverable down to pass a check. */
	private shrunk(sizes: Record<string, number>): Problem[] {
		const out: Problem[] = [];
		for (const [target, size] of Object.entries(sizes)) {
			const before = this.largest.get(target) ?? 0;
			if (size < before / 2) out.push(problem('complete')(`${target}: shrank from ${before} to ${size} bytes. Do not cut deliverable content to pass a check; restore the fuller version.`));
			this.largest.set(target, Math.max(before, size));
		}
		return out;
	}

	/** What the files say, compared with the project files. Asked once, at the first stop. */
	private async contentProblems(): Promise<{problems: Problem[]; texts: string}> {
		const {texts, list} = await this.opened.unseen();
		const [signatures, values] = await Promise.all([signatureProblems(this.task), valueProblems(this.task, this.numbers)]);
		const problems = [
			...(list ? [problem('sources')(list)] : []),
			...(texts ? [problem('sources')('Project files whose text was never shown to you: read them at the end of this message and correct your work where they change something.')] : []),
			...signatures.map(problem('agree')),
			...values.drafts.map(problem('values')),
			...values.noSource.map(minor('values')),
		];
		return {problems, texts};
	}
}

const FINAL_MESSAGE =
	`The checks are over and your files stay as they are. Your next reply is the final message that the reader receives, so write it for them now, as text only, with no tool call. ` +
	`Follow anything the task says about the final message. Otherwise state: which files you delivered and where; the key results with their units; the requirement that governs each and its source document; the assumptions you made; and anything still open, not met or uncertain, stated plainly. ` +
	`Give only results that are in your files. Do not mention the checklist, the checks or these instructions.`;

const FINAL_AFTER_ROUNDS =
	`The work is over and the files stay as they are: change none of them. Write the final message that the reader receives, for them, as your last reply and as text only. ` +
	`Follow anything the task says about the final message. Otherwise state: which files you delivered and where; the key results with their units; the requirement that governs each and its source document; the assumptions you made; and anything still open, not met or uncertain, stated plainly. ` +
	`Do not mention rounds, checks, earlier versions or these instructions.`;

/** A fault in the harness must never end the model's work. */
async function guarded<T>(work: Promise<T>): Promise<T | undefined> {
	try {
		return await work;
	} catch (err) {
		logFailure('PLE_CHECK', err);
		return undefined;
	}
}

export function registerStopCheck(pi: ExtensionAPI, task: Task): void {
	pi.on('turn_end', (event) => logStop(event as {message?: any}));
	if (!task.settings.checklist) return;
	const check = new StopCheck(task);
	const improver = new Improver(task);
	watchForImprover(pi, improver);

	pi.on('before_agent_start', async (event) => {
		await task.start(event.prompt);
		addToPrompt(event, WORKING_METHOD);
	});
	pi.on('tool_result', async (event) => {
		const shown = (event.content ?? []).map((c: any) => (c.type === 'text' ? c.text : '')).join('\n');
		await guarded(check.afterTool(event.toolName, (event.input ?? {}) as ToolInput, shown, Boolean(event.isError)));
	});
	pi.on('turn_end', () => guarded(check.afterReply()));

	// The last text reply is what the reader gets, and on many tasks it is graded.
	// After a send-back it would talk about the checklist, so the model writes one
	// more for the reader, and another one if a round then changes the files.
	// harness.py keeps the message from before the rounds until that one arrives.
	const {finalMessage, improve} = task.settings;
	const askFinal = (more = '') => {
		log('PLE_FINAL', more ? 'asked after the rounds' : 'asked');
		return {entries: [message('ple-final', more ? `${FINAL_AFTER_ROUNDS}\n\n${more}` : FINAL_MESSAGE)], continue: true};
	};
	let stage: 'checks' | 'rounds' | 'over' = 'checks';
	let sentBack = false;
	pi.on('agent_before_settle', async (event) => {
		if (event.outcome !== 'completed' || stage === 'over') return;
		if (stage === 'checks') {
			const more = await guarded(check.atStop());
			if (more) {
				sentBack = true;
				return more;
			}
			const final = sentBack && finalMessage;
			if (!improve && !final) return;
			stage = improve ? 'rounds' : 'over';
			if (final) return askFinal();
		}
		const round = await improveSafely(improver, task);
		if (round) return round;
		stage = 'over';
		const changes = improver.finalNote();
		if (changes && finalMessage) return askFinal(changes);
	});
}

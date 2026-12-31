// SPDX-License-Identifier: Apache-2.0
/**
 * Improves the finished files in rounds, and keeps a round only if it holds up.
 *
 * It starts when the checks at the stop are over. Each round:
 *   1. The files as they are become the best version (container/versions.py).
 *   2. The model starts from a clean page: the conversation is replaced by the
 *      task, its own notes and the files. It then reads its work as a checker who
 *      did not write it would, and a call costs a fraction of what it did.
 *      In a round about the sources it is an inspector first: until it has written the
 *      rules and its check, code keeps the results and the maker's notes closed.
 *   3. One question is asked: is it right by the sources, can the design goal be
 *      met better, or does the reader get what was asked for?
 *   4. Code compares the new files with the best version. A round is undone if it
 *      lost or broke a file, made the files contradict each other, names no source
 *      that can be found again, or fails a check that the best version passes
 *      (container/recheck.py). The model gets one chance to mend that.
 *   5. In a round about the sources the check itself is tested: code puts wrong
 *      numbers into copies of the files and sees what goes unnoticed (container/spoil.py).
 * The goal is left alone while a rule is still broken, and the sources are inspected
 * again only if no check of its own could show that the changed files pass.
 * It ends when a check by the sources finds nothing more, after two undone rounds,
 * when the rounds have cost as much as the work before them, or when time is short.
 *
 * Why it is built this way:
 *   - A checker with a fresh context gained more than asking the same conversation
 *     to look again, at a lower cost. Most of the gain came in the first two rounds
 *     (arXiv 2610.34577).
 *   - Failures of runnable tests were the most useful feedback on hard problems;
 *     comments without a run added little. Later rounds often lose what earlier
 *     ones had, so the best version is kept (arXiv 2612.02313).
 *   - A second look without new evidence also overturns right answers
 *     (arXiv 2609.35832). Here one reviewer pass fixed 18 graded values and broke 13.
 *   - A wrong test in the gate does harm (arXiv 2612.36177), so a source can overrule one.
 * What code cannot see is a wrong method that quotes a real source.
 */
import type {ExtensionAPI} from '@earendil-works/pi-coding-agent';
import {NOTES_DIR, SCRIPTS_DIR, log, logFailure, readText, runScript} from './bridge.ts';
import {CHECKLIST} from './checklist.ts';
import {consistencyProblems} from './consistency.ts';
import {CHECKING} from './gaps.ts';
import {type Task, message} from './task.ts';

const RECORD = `${NOTES_DIR}/improvements.json`;
/** Where the model writes the check of a round about the sources. */
const CHECK = `${NOTES_DIR}/check.py`;
/** Above this share of the time there is no room for another round and the final message. */
const START_BELOW = 0.65;
/** Above this share a faulty round is undone at once instead of being mended. */
const MEND_BELOW = 0.9;
const MAX_UNDONE = 2;
/** The rounds may cost this many times what the work before them did. */
const MAX_COST_RATIO = 1;
const MAX_NOTES = 20_000; // characters
const MAX_FILES_LISTED = 40;

/** Where the inspector writes down the rules before it sees the results. */
const RULES = `${NOTES_DIR}/inspector.md`;
/** After this many refused calls the inspector may open what it likes: a wrong refusal must not stop the work. */
const MAX_REFUSED = 6;

export type Focus = 'sources' | 'goal' | 'reader';

/** A task that wants something as low or as high as possible. */
const GOAL = /\b(?:minimi[sz]\w*|maximi[sz]\w*|optimi[sz]\w*|optimum|optimal|lowest|cheapest|lightest|shortest|least[- ](?:cost|weight|expensive|time)|most (?:economical|efficient|cost[- ]effective)|as (?:low|small|short|light|cheap|high|few) as)\b/i;
/** Files with values that a script can check. */
const DATA = /\.(?:csv|tsv|xlsx|json|ifc|dxf|zip|py)$/i;
const PROSE = /\.(?:docx|pdf|md|txt|html|pptx)$/i;

export const hasGoal = (text: string): boolean => GOAL.test(text);

/**
 * The first half of a round about the sources. The inspector knows the task and the
 * project files, and has never seen how the work was done or what came out.
 */
const INSPECTOR = `You are the inspector of this work. Someone else did it. `;
const BLIND = `You have not seen how, and you do not see the results yet: until you stop, the delivered files and the maker's notes and scripts stay closed. That keeps their mistakes out of your check.\n`;
const INFORMED = `The maker's notes, the scripts and the delivered files are open to you.\n`;
const INSPECT =
	`The design is judged by the task's own rules. Breaking one hard rule can cost more than half of the points, however good the rest is.\n` +
	`1. From the instruction and the project documents, write ${RULES}: one line for each requirement that decides a result, with its limit or its answer, the file and clause it comes from, and what it applies to. Look first for those that apply to every row, element or section at once: one that is missed there is wrong everywhere. ` +
	`Assume nothing: a value, method or formula without a source is marked OPEN. For a memo, review or reply, work out the answers yourself and write them there.\n` +
	`2. If results can be checked by a script, write ${CHECK} with the write tool. It works each requirement out again from the original project files, by the method the source gives. ` +
	`It gets one argument, a folder, and reads the delivered files from that folder only, under the names below. The files of a delivered archive are unpacked beside it there. For each requirement it prints one line: ID | PASS or FAIL | the source, the worst case, its value and the limit. It must end within 30 seconds.\n${CHECKING}\n` +
	`Do not run it on the delivered files. Stop with a short text reply when both are written: code then runs the check and shows you the outcome.`;

const QUESTIONS: Record<Focus, string> = {
	sources:
		`Question of this round: is every result right by the project's own sources?\n` +
		`1. For each FAIL, read the source again first: the check can be the one that is wrong. Then correct the files, or the check.\n` +
		`2. Compare your list in ${RULES} with the delivered files, texts included: each number, date, name and conclusion, and what the sources say that the files leave out or contradict.\n` +
		`3. List every assumption, method and formula that the results rest on. Where a source gives one, the files must use that one. Where none does, the files must say that it is an assumption, and why it is on the safe side.\n` +
		`4. If a register of constraints or requirements is delivered, a rule that the design follows counts only if the register names its document, clause and value. Compare ${RULES} with it, line by line. Add a row for each rule that applies, is met and has none, codes and tables that a method rests on included. Correct a row whose clause or value is not what the document says. Look every clause up; never cite from memory. For a rule that is not met, correct the design first.\n` +
		`5. The maker's notes and scripts may be opened to understand a difference. They are not a source.`,
	goal:
		`Question of this round: can the design come closer to the goal that the task sets, with every rule still met?\n` +
		`1. State the goal as one number, computed the way the task defines it, and its value in the delivered files. If the task names a target or reference that the design already meets, and nothing says that going further counts, change nothing and stop.\n` +
		`2. Let a script search the real alternatives in the project data (sizes, routes, layouts, sequences, combinations, not only one item at a time), with every rule as a hard limit.\n` +
		`3. Take a better design only if every rule passes in the worst case, with no less room to a limit that can void the result. Then update every file that depends on it, and check the finished files again. One broken rule loses more than a better number gains. If the present design is the best you can prove, leave it.`,
	reader:
		`Question of this round: does the reader get all that was asked for?\n` +
		`1. Go through the instruction sentence by sentence. For each thing it asks for, find the place in the delivered files that answers it, with the value, its unit, the reason and the source document with its clause or section.\n` +
		`2. Look for what an experienced engineer would miss: a conflict between two sources that is not named, a condition that is left open, an assumption that is not stated, a conclusion without the figure behind it, an action without an owner or a date where one was asked for.\n` +
		`3. Add what is missing where the reader looks for it. Do not add length for its own sake, and do not change results.`,
};

interface Saved {
	ok: boolean;
	names?: string[];
}
interface Change {
	file: string;
	was: string;
	now: string;
	source: string;
	/** Id of an earlier check that the source shows to be wrong. */
	check?: string;
}
/** What the model's own checks say about the files before and after the round. */
export interface Rechecked {
	written: boolean;
	error: string;
	checks: number;
	/** It says the same without any file. */
	blind: boolean;
	/** Results of the checks of earlier rounds on the present files. */
	rerun: number;
	fixed: [string, string][];
	broke: [string, string][];
	failing: [string, string][];
	/** Every line of the present check. */
	verdicts: [string, 'PASS' | 'FAIL', string][];
}
/** What went unnoticed when code put wrong numbers into copies of the files. */
export interface Spoiled {
	runs: number;
	whole: boolean;
	/** Columns whose values are checked in some rows only, with the rows that are not. */
	uneven: [string, string[]][];
	/** Checks that no wrong number could turn to FAIL. */
	silent: string[];
	/** Columns that no check looks at. Many only describe, so they are no fault. */
	loose: string[];
}
export interface Compared {
	changed: string[];
	added: string[];
	removed: string[];
	shrunk: string[];
	faults: [string, string][];
	unexplained: string[];
	entries: number;
	verified: number;
	kept: Change[];
}

const lines = (checks: [string, string][]): string => checks.map(([id, detail]) => `${id} (${detail})`).join('; ');

/** What a round about the sources still owes its own check. */
export function checkFaults(tests: Rechecked): string[] {
	if (!tests.written) return [`There is no ${CHECK}, so nothing shows that the files are right by the sources.`];
	if (tests.error) return [`${CHECK} did not finish on the delivered files: ${tests.error}.`];
	if (tests.blind) return [`${CHECK} prints the same for an empty folder: it does not read the delivered files from its argument.`];
	return tests.failing.length ? [`${CHECK} still fails: ${lines(tests.failing)}. Correct the files, or the check if the source shows that it is wrong, or say in the files that this is not met.`] : [];
}

const pattern = (text: string): string => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/** Finds a tool call that would show the inspector the results or the maker's reasoning. */
export function closedTo(names: string[], scripts: string[]): (tool: string, input: unknown) => boolean {
	const folders = [...new Set(names.map((f) => f.slice(0, f.lastIndexOf('/'))).filter(Boolean))];
	const closed = new RegExp([
		`(?<![\\w-])(?:${names.map(pattern).join('|') || '(?!)'})(?![\\w-])`,
		// The folder as a whole, or a pattern in it. Input files beside the results stay open.
		`(?<![\\w-])(?:${folders.map(pattern).join('|') || '(?!)'})/?(?:[*?\\s"';|)&]|$)`,
		// A result by its bare name, after a change of folder.
		`(?<![\\w./-])(?:${names.map((f) => pattern(f.split('/').pop()!)).join('|') || '(?!)'})(?![\\w-])`,
		`${NOTES_DIR}/(?:notes\\.md|checklist\\.json|check_\\d+\\.py)`,
		`${SCRIPTS_DIR}/`,
		// Running its own check on the delivered files is left to code.
		`python3?[ \\t]+\\S*check\\.py[ \\t]+(?!/tmp/)[\\w./"']`,
		...scripts.map(pattern),
	].join('|'));
	return (tool, input) => {
		const {path, command} = (input ?? {}) as {path?: unknown; command?: unknown};
		// Its own check names the results, of course.
		if (path === CHECK || path === RULES) return false;
		const text = typeof command === 'string' ? command : typeof path === 'string' ? path : JSON.stringify(input ?? '');
		if (tool === 'write' || tool === 'edit') return names.some((f) => typeof path === 'string' && (path === f || path.endsWith(`/${f}`)));
		// What a command writes into a script shows nothing.
		return closed.test(text.replace(/<<-?\s*(['"]?)(\w+)\1[\s\S]*?\n\2(?=\s|$)/g, ''));
	};
}

/** Where the check says PASS whatever the files say. */
export function spoiledFaults(found: Spoiled): string[] {
	const out = [
		...found.uneven.map(([column, rows]) => `In ${column}, a wrong number is noticed in some rows but not in: ${rows.join(', ')}.`),
		...(found.silent.length ? [`These checks passed whatever number was wrong: ${found.silent.join(', ')}. (Only numbers in CSV and JSON files were changed. A check of something else can be right.)`] : []),
	];
	if (!out.length) return [];
	if (found.loose.length) out.push(`No check looks at ${found.loose.join('; ')}. That is fine if no requirement applies to them.`);
	return [`Wrong numbers were put into copies of the files to test ${CHECK}. ${out.join(' ')} Make it cover what a requirement applies to, run it again on the delivered files, and correct what it then finds.`];
}

/** What is wrong with a round. `serious` faults undo it; the others are only worth asking about. */
export function roundFaults(found: Compared, contradictions: string[], before: number, tests?: Rechecked): {serious: string[]; others: string[]} {
	const overruled = new Set(found.kept.map((entry) => entry.check).filter(Boolean));
	const broke = (tests?.broke ?? []).filter(([id]) => !overruled.has(id));
	const serious = [
		...found.removed.map((f) => `${f} is gone.`),
		...found.shrunk.map((f) => `${f} lost more than half of its size.`),
		...found.faults.map(([f, fault]) => `${f} ${fault}.`),
		...(contradictions.length > before ? contradictions : []),
		...(broke.length ? [`These checks passed before your changes and fail now: ${lines(broke)}. If a source shows that such a check is wrong, name it in an entry of the record: "check": its ID.`] : []),
	];
	if (!found.verified) {
		serious.push(found.entries
			? `None of the ${found.entries} entries in ${RECORD} holds up: the quote is not in the named project file, or the new value is not in the changed file.`
			: `${RECORD} does not say what you changed and why.`);
	}
	const others = found.unexplained.length ? [`Changed, but named in no entry of ${RECORD}: ${found.unexplained.join(', ')}.`] : [];
	return {serious, others};
}

export class Improver {
	private readonly task: Task;
	private readonly waiting: Focus[] = ['sources'];
	private readonly accepted: Change[] = [];
	private readonly scripts = new Set<string>();
	private started = false;
	private open?: Focus;
	private rounds = 0;
	private undone = 0;
	private mended = false;
	/** Set while the inspector must not see the results. */
	private closed?: ReturnType<typeof closedTo>;
	private inspecting = false;
	private refused = 0;
	/** Dollars spent when the round began. */
	private roundStart = 0;
	/** Whether this round's check was tested with wrong numbers. */
	private tested = false;
	/** Files changed since they were last checked by the sources. */
	private unchecked = false;
	/** Requirements that the last round about the sources left unmet by its own check. */
	private failing = 0;
	private contradictions = 0;
	private names: string[] = [];
	/** Dollars spent before the first round. */
	private workCost = 0;
	private lastText = '';
	/** The final message as it was before the first round. */
	private firstMessage = '';

	constructor(task: Task) {
		this.task = task;
	}

	/** Remembers the scripts the model wrote: the next round starts without its conversation. */
	sawTool(tool: string, input: {path?: unknown}): void {
		if ((tool === 'write' || tool === 'edit') && typeof input.path === 'string' && /\.(?:py|sh|js)$/.test(input.path)) this.scripts.add(input.path);
	}

	/** Keeps the results closed to the inspector until its rules and its check are written. */
	beforeTool(tool: string, input: unknown): {block: true; reason: string} | undefined {
		if (!this.closed?.(tool, input)) return undefined;
		this.refused += 1;
		log('PLE_INSPECT', {refused: this.refused, tool});
		if (this.refused > MAX_REFUSED) {
			this.closed = undefined;
			return undefined;
		}
		return {block: true, reason: `Closed until your rules and your check are written: the delivered files and the maker's notes and scripts. The project files are open, with text copies in ${NOTES_DIR}/text. Write ${CHECK} with the write tool, then stop with a short reply.`};
	}

	/** Remembers the last reply that was meant to end the work. */
	sawReply(text: string, calledTool: boolean): void {
		if (text.trim() && !calledTool) this.lastText = text.trim();
	}

	/** Called at each stop after the checks: the next message, or nothing when the work is over. */
	async next() {
		if (!this.started) {
			this.started = true;
			this.firstMessage = this.lastText;
			this.workCost = this.task.spent.usd;
			if (!(await this.keepBest('first'))) return;
			if (hasGoal(`${this.task.instruction}\n${this.task.brief}`)) this.waiting.push('goal');
			if (this.names.some((f) => PROSE.test(f))) this.waiting.push('reader');
			this.contradictions = (await consistencyProblems(this.task)).length;
		} else if (this.open && this.inspecting) {
			return this.openFiles();
		} else if (this.open) {
			const mend = await this.judge(this.open);
			if (mend) return mend;
		}
		return this.begin();
	}

	/** The last message for the reader, if a round changed the files. */
	finalNote(): string | undefined {
		if (!this.accepted.length) return undefined;
		const changes = this.accepted.slice(-30).map((c) => `- ${c.file}: ${c.was || '(new)'} -> ${c.now} (${c.source})`).join('\n');
		return `Changes that were kept since you wrote your last message:\n${changes}\n\nThat message, now out of date where these changes touch it:\n<earlier_message>\n${this.firstMessage}\n</earlier_message>\n\nTake every value from the delivered files. You may open them first.`;
	}

	private async run<T>(action: string, more: object = {}): Promise<T> {
		const {keepVersions, usd} = {keepVersions: this.task.settings.keepVersions, usd: this.task.spent.usd};
		return runScript<T>(this.task.relay, 'versions', {...this.task.outputArguments(), action, ...(keepVersions && {keep: true, usd}), ...more});
	}

	/** Runs the frozen checks, and in a round about the sources the new one too. */
	private async recheck(focus: Focus): Promise<Rechecked | undefined> {
		try {
			return await runScript<Rechecked>(this.task.relay, 'recheck', {...this.task.outputArguments(), action: 'run', current: focus === 'sources'});
		} catch (err) {
			logFailure('PLE_IMPROVE', err);
			return undefined;
		}
	}

	/** The second half of a round about the sources: what the inspector's check says about the files. */
	private async openFiles() {
		this.inspecting = false;
		this.closed = undefined;
		const tests = await this.recheck('sources');
		const outcome: string[] = [];
		if (!tests?.written) outcome.push(`There is no ${CHECK}. If the files hold results that a script can check, write it now.`);
		else if (tests.error) outcome.push(`${CHECK} did not finish on the delivered files: ${tests.error}. Mend it first.`);
		else {
			outcome.push(tests.failing.length ? `FAIL: ${lines(tests.failing)}` : `All ${tests.checks} checks pass.`);
			outcome.push(...(tests.blind ? checkFaults(tests) : await this.spoil(tests)));
			this.tested = !tests.blind;
		}
		log('PLE_INSPECT', {round: this.rounds, checks: tests?.checks, failing: tests?.failing.length, error: tests?.error, refused: this.refused, blind: this.task.settings.blindInspector, usd: round(this.task.spent.usd - this.roundStart), used: this.used()});
		for (const verdict of tests?.verdicts ?? []) log('PLE_VERDICT', [this.rounds, ...verdict]);
		return {
			entries: [message('ple-improve-open', `The delivered files are open. Code ran ${CHECK} on them:\n- ${outcome.join('\n- ')}\nTo run it yourself on the present files: python3 ${SCRIPTS_DIR}/recheck.py\n\n${this.roundText('sources')}`)],
			continue: true,
		};
	}

	/** Tests the new check itself. Only worth its time while the model can still be asked. */
	private async spoil(tests: Rechecked): Promise<string[]> {
		if (!tests.checks || tests.blind) return [];
		try {
			const found = await runScript<Spoiled>(this.task.relay, 'spoil', this.task.outputArguments());
			log('PLE_SPOIL', {round: this.rounds, ...found});
			return spoiledFaults(found);
		} catch (err) {
			logFailure('PLE_SPOIL', err);
			return [];
		}
	}

	/** The check of a finished round about the sources runs again in all later rounds. */
	private async freeze(focus: Focus, tests?: Rechecked): Promise<void> {
		if (focus === 'sources' && tests?.checks && !tests.blind) await runScript(this.task.relay, 'recheck', {action: 'freeze'});
	}

	private async keepBest(label: string): Promise<boolean> {
		const saved = await this.run<Saved>('save', {label, message: this.lastText.slice(0, 8_000)});
		if (!saved.ok) log('PLE_IMPROVE', {end: 'the files cannot be saved', ...saved});
		this.names = saved.names ?? this.names;
		return saved.ok;
	}

	/** Compares the round's files with the best version. Returns a message if the model should mend them. */
	private async judge(focus: Focus) {
		const found = await this.run<Compared>('compare', {instruction: this.task.instruction});
		const tests = await this.recheck(focus);
		if (focus === 'sources') this.failing = tests?.blind ? 0 : tests?.failing.length ?? 0;
		const changed = found.changed.length + found.added.length + found.removed.length;
		const report = {
			round: this.rounds, focus, changed: found.changed.length, added: found.added.length, entries: found.entries, verified: found.verified,
			checks: tests?.checks, fixed: tests?.fixed.length, broke: tests?.broke.length, failing: tests?.failing.length, used: this.used(),
		};
		// Only files with values need a script; a memo may be checked by reading.
		const owed = focus === 'sources' && tests && (tests.written || this.names.some((f) => DATA.test(f))) ? checkFaults(tests) : [];
		const mayAsk = !this.mended && this.task.spent.share() < MEND_BELOW;
		if (focus === 'sources' && tests && mayAsk && !this.tested) owed.push(...(await this.spoil(tests)));
		if (!changed) {
			if (owed.length && mayAsk) {
				this.mended = true;
				log('PLE_IMPROVE', {...report, result: 'to finish', faults: owed.map((f) => f.slice(0, 160))});
				return this.ask(`You changed nothing, but this round is not finished:\n- ${owed.join('\n- ')}`);
			}
			await this.run('close');
			await this.freeze(focus, tests);
			this.open = undefined;
			log('PLE_IMPROVE', {...report, result: 'nothing to change'});
			return;
		}
		const contradictions = await consistencyProblems(this.task);
		const {serious, others} = roundFaults(found, contradictions, this.contradictions, tests);
		others.push(...owed);
		if (serious.length + others.length && mayAsk) {
			this.mended = true;
			log('PLE_IMPROVE', {...report, result: 'to mend', faults: [...serious, ...others].map((f) => f.slice(0, 160))});
			return this.ask(
				`Your changes in this round are not accepted yet:\n- ${[...serious, ...others].slice(0, 8).join('\n- ')}\n` +
				`Mend this, or take back what you cannot support. If it is still wrong when you stop, all files go back to how they were before this round.`);
		}
		if (serious.length) {
			await this.run('restore', {label: `round ${this.rounds}, ${focus}, undone`});
			this.undone += 1;
			log('PLE_IMPROVE', {...report, result: 'undone', faults: serious.map((f) => f.slice(0, 160))});
		} else if (await this.keepBest(`round ${this.rounds}, ${focus}, kept`)) {
			this.accepted.push(...found.kept);
			this.contradictions = contradictions.length;
			// Its own checks ran again on the new files, for free. Another inspection costs about a dollar.
			const proven = tests && (tests.checks && !tests.blind && !tests.failing.length || tests.rerun);
			this.unchecked = !proven;
			await this.freeze(focus, tests);
			log('PLE_IMPROVE', {...report, result: 'kept'});
		} else {
			await this.run('restore');
			this.undone = MAX_UNDONE;
		}
		this.open = undefined;
	}

	private ask(text: string) {
		return {entries: [message('ple-improve-mend', `${text}\n${recordRules()} Your next reply must call a tool.`)], continue: true};
	}

	private async begin() {
		if (this.waiting[0] === 'goal' && this.failing) {
			// A design that breaks a rule gets nothing for its goal.
			this.waiting.shift();
			log('PLE_IMPROVE', {skipped: 'goal', failing: this.failing});
		}
		const focus = this.waiting.shift() ?? (this.unchecked ? 'sources' : undefined);
		const end = !focus ? 'nothing left to improve'
			: this.undone >= MAX_UNDONE ? 'two rounds undone'
			: this.rounds >= this.task.settings.maxRounds ? 'all rounds used'
			: this.task.spent.share() > START_BELOW ? 'little time or money left'
			: this.workCost > 0 && this.task.spent.usd - this.workCost >= MAX_COST_RATIO * this.workCost ? 'the rounds cost as much as the work before them'
			: '';
		if (!focus || end) {
			log('PLE_IMPROVE', {end, rounds: this.rounds, kept: this.accepted.length, undone: this.undone, used: this.used(), work_usd: round(this.workCost), rounds_usd: round(this.task.spent.usd - this.workCost)});
			return;
		}
		if (focus === 'sources') this.unchecked = false;
		await this.task.relay('exec', {command: `rm -f ${RECORD} ${CHECK} ${RULES}`, timeout_sec: 30});
		await this.run('open');
		this.open = focus;
		this.mended = this.tested = false;
		this.inspecting = focus === 'sources';
		this.refused = 0;
		this.roundStart = this.task.spent.usd;
		this.closed = this.inspecting && this.task.settings.blindInspector ? closedTo(this.names, [...this.scripts]) : undefined;
		this.rounds += 1;
		log('PLE_IMPROVE', {round: this.rounds, focus, result: 'started', used: this.used()});
		return {
			entries: [
				{type: 'compaction' as const, summary: await this.cleanPage(focus), firstKeptEntryId: null},
				message('ple-improve', this.inspecting ? await this.inspectText() : this.roundText(focus)),
			],
			continue: true,
		};
	}

	private used(): number {
		return round(this.task.spent.share());
	}

	/**
	 * All that a round starts from. The project documents are still in the system
	 * prompt. A round about the sources does not get the maker's reasoning, because
	 * a check that starts from it repeats its mistakes.
	 */
	private async cleanPage(focus: Focus): Promise<string> {
		const notes = (await readText(this.task.relay, `${NOTES_DIR}/notes.md`).catch(() => '')).trim();
		const files = this.names.slice(0, MAX_FILES_LISTED).map((f) => `- ${f}`).join('\n');
		const scripts = [...this.scripts].slice(-20).map((f) => `- ${f}`).join('\n');
		const blind = focus === 'sources' && this.task.settings.blindInspector;
		return [
			`The task, in full:\n<task>\n${this.task.instruction}\n</task>`,
			`The task has been worked on and these files are delivered, complete as far as is known:\n${files}`,
			blind && `The maker's notes and checklist are in ${NOTES_DIR}. They are not a source. They stay closed until your own check is written.`,
			!blind && scripts && `Scripts that were written on the way (they may hold the mistakes you are looking for):\n${scripts}`,
			!blind && notes && `Notes from the work, ${NOTES_DIR}/notes.md${notes.length > MAX_NOTES ? ' (the end of it)' : ''}. They are not a source:\n<notes>\n${notes.slice(-MAX_NOTES)}\n</notes>`,
			!blind && `The checklist of the work is ${CHECKLIST}.`,
		].filter(Boolean).join('\n\n');
	}

	private async inspectText(): Promise<string> {
		const layout = await runScript<[string, string][]>(this.task.relay, 'layout', this.task.outputArguments());
		return `Improvement round ${this.rounds}. ${INSPECTOR}${this.task.settings.blindInspector ? BLIND : INFORMED}${INSPECT}\n\nThe delivered files and their layout (their values are left out):\n${layout.map(([file, text]) => `- ${file}${text && `: ${text}`}`).join('\n')}\n\nYour next reply must call a tool.`;
	}

	private roundText(focus: Focus): string {
		return (
			`Improvement round ${this.rounds}. Someone else made the delivered files. You check them, and you are answerable for what is wrong in them.\n\n${QUESTIONS[focus]}\n\n` +
			`Then correct only what this has shown to be wrong or missing, at its cause, and write every file that depends on it again, archives included. Leave the rest as it is. Your next reply must call a tool.\n` +
			`${recordRules()}\n` +
			`The files are compared with the version from before this round. If a file is lost or broken, if files contradict each other, if a check that passed fails, or if no entry holds up, everything goes back. ` +
			`If nothing is wrong, change nothing and stop: that is a good result. Do not send or change anything in the task's live apps. Stop with a short text reply.`
		);
	}
}

const round = (n: number): number => Number(n.toFixed(2));

function recordRules(): string {
	return (
		`Before you stop, write ${RECORD} as {"changes": [...]}, one entry for each kind of change: file (every delivered file it touches), was, now (the values, or the words for text), source (the project file and clause), quote (the exact words of that file or of the task, at least five words, that make the change necessary). ` +
		`For a better design give instead: file, was and now (the goal's value before and after, as they stand in the files), better ("lower" or "higher"), and source (the rule that sets the goal).`
	);
}

/** A fault here must leave the best files in place and end the rounds, not the run. */
export async function improveSafely(improver: Improver, task: Task) {
	try {
		return await improver.next();
	} catch (err) {
		logFailure('PLE_IMPROVE', err);
		await runScript(task.relay, 'versions', {...task.outputArguments(), action: 'settle'}).catch((e) => logFailure('PLE_IMPROVE', e));
		return undefined;
	}
}

export function watchForImprover(pi: ExtensionAPI, improver: Improver): void {
	pi.on('tool_call', (event) => improver.beforeTool(event.toolName, event.input));
	pi.on('tool_result', (event) => improver.sawTool(event.toolName, (event.input ?? {}) as {path?: unknown}));
	pi.on('turn_end', (event) => {
		const content: any[] = (event as {message?: any}).message?.content ?? [];
		if (!Array.isArray(content)) return;
		const text = content.filter((b) => b.type === 'text').map((b) => b.text ?? '').join('\n');
		improver.sawReply(text, content.some((b) => b.type === 'toolCall'));
	});
}

// SPDX-License-Identifier: Apache-2.0
/**
 * Where does each value in the deliverables come from?
 *
 * One memo credited a flow to the accepted study that only a draft workbook held;
 * others gave site values that are in no project file. The model does not notice
 * either, and a list that it fills in itself was filled in to please the check. So
 * the model fills in nothing: code compares the finished files with the project
 * files (container/check_values.py) and lists places to look at. It cannot see a
 * wrong method, or a right value used for the wrong thing.
 */
import {log, logFailure, runScript} from './bridge.ts';
import type {Task} from './task.ts';

interface Hit {
	n: string;
	/** The sentence it stands in. */
	s: string;
	says: string[];
	in: string[];
	places: number;
}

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

const MAX_SHOWN = 8;

function wrongCredit(hits: Hit[]): string[] {
	if (!hits.length) return [];
	return [
		`Value source: ${hits.length} value(s) stand next to the name of a project document that does not contain them. Only a draft or replaced file does. ` +
		`Open both files at that value. If the credit is wrong, correct the source and use the value from the document that governs, then redo what depends on it. If the sentence is right (a calculated value, or two sources in one sentence), leave it:\n  - ` +
		hits.slice(0, MAX_SHOWN).map((h) => `${h.n}: credited to ${h.says.join(' or ')}, found only in ${h.in.join(', ')}${h.places > 3 ? ` and ${h.places - 3} more` : ''}: "${h.s}"`).join('\n  - '),
	];
}

function noSource(hits: Pick<Hit, 'n' | 's'>[], numbers: Numbers): string[] {
	const own = hits.filter((h) => numbers.typed.has(Number(h.n.replace(/,/g, ''))) && !EXPLAINED.test(h.s));
	if (!own.length) return [];
	return [
		`Value source: ${own.length} value(s) you typed are in no project file and in no tool result. For each: name its source, or say plainly that it is an assumption or a design choice, or replace it with the project's value:\n  - ` +
		own.slice(0, MAX_SHOWN).map((h) => `${h.n}: "${h.s}"`).join('\n  - '),
	];
}

/**
 * `drafts` are values that only a draft or replaced file holds, which are worth a
 * round of work. `noSource` only comes along when the work goes back for another
 * reason. A value that another accepted file holds is not reported: in the runs
 * looked at, every such report was a false alarm.
 */
export async function valueProblems(task: Task, numbers: Numbers): Promise<{drafts: string[]; noSource: string[]}> {
	if (!task.settings.valueSources) return {drafts: [], noSource: []};
	try {
		const found = await runScript<{drafts: Hit[]; loose: Hit[]; docs: number}>(task.relay, 'check_values', task.outputArguments());
		log('PLE_TRACE', {docs: found.docs, drafts: found.drafts.length, no_source: found.loose.length});
		return {drafts: wrongCredit(found.drafts), noSource: noSource(found.loose, numbers)};
	} catch (err) {
		logFailure('PLE_TRACE', err);
		return {drafts: [], noSource: []};
	}
}

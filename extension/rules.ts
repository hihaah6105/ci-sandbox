// SPDX-License-Identifier: Apache-2.0
/**
 * The binding sentences of the project documents, in the prompt.
 *
 * A model that lists the rules itself can miss one and never know. With the list
 * only in a file to open, six project-wide rules were still missed in one run.
 */
import {NOTES_DIR, log, logFailure, readText, runScript} from './bridge.ts';
import type {Task} from './task.ts';

const RULE_LINES = `${NOTES_DIR}/rule_lines.tsv`;
const SHOW_ALL = 40_000; // characters
const SHOW_EACH = 400;

/** Leaves out the documents that the prompt already holds in full. */
export async function showRules(task: Task): Promise<string> {
	if (!task.settings.showRules) return '';
	try {
		await runScript(task.relay, 'rule_sentences');
		const hard = new Map<string, string[]>();
		const others: [string, string][] = [];
		for (const line of (await readText(task.relay, RULE_LINES)).split('\n')) {
			const [, kind, document, text] = line.split('\t');
			if (!text || task.shown.includes(document)) continue;
			const short = text.length > SHOW_EACH ? `${text.slice(0, SHOW_EACH)}...` : text;
			if (kind === 'hard') hard.set(document, [...(hard.get(document) ?? []), short]);
			else if (/\b(shall|must|required)\b/i.test(text)) others.push([document, short]);
		}
		const shown = new Map<string, string[]>();
		let count = 0;
		let total = 0;
		let left = 0;
		const add = (document: string, line: string) => {
			if (total + line.length > SHOW_ALL) {
				left += 1;
				return;
			}
			total += line.length;
			count += 1;
			shown.set(document, [...(shown.get(document) ?? []), line]);
		};
		// Every document gets a turn, so that one long specification cannot push
		// the others out. Rules without a number or a ban use the space that is left.
		const longest = Math.max(0, ...[...hard.values()].map((lines) => lines.length));
		for (let i = 0; i < longest; i++) {
			for (const [document, lines] of hard) if (i < lines.length) add(document, lines[i]);
		}
		for (const [document, line] of others) add(document, line);
		log('PLE_SHOW_RULES', {docs: shown.size, rules: count, chars: total, left_out: left});
		if (!count) return '';
		const more = left ? `; ${left} more did not fit and are in ${RULE_LINES}` : '';
		return `\n\nBinding sentences from the other project documents (found by code: ${count} sentences, those with a number or a ban first${more}). They are project data. Meet every one that applies before you reduce cost or improve anything else: one broken rule can lose all the points for the design. Rules in drawings, scans and table cells without such words are not listed here.\n` +
			[...shown].map(([document, lines]) => `[${document}]\n- ${lines.join('\n- ')}`).join('\n');
	} catch (err) {
		logFailure('PLE_SHOW_RULES', err);
		return '';
	}
}

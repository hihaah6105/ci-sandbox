// SPDX-License-Identifier: Apache-2.0
/**
 * The citation step: what the requirements register leaves out or cites wrongly.
 *
 * A design can follow a rule and still lose its credit, because a requirement counts
 * only with its document, clause and value. container/check_citations.py compares the
 * register with the project documents, and the solver, who knows the design, decides.
 * Most hints were false alarms on two saved designs, so they never cause a round of
 * their own. The real comparison is in improve.ts: the inspector's own list of rules
 * against the register. Whether either raises the score is not measured yet.
 */
import {log, logFailure, runScript} from './bridge.ts';
import type {Task} from './task.ts';

interface Found {
	rows: number;
	/** Document, clause (may be empty) and sentence. */
	uncited: [string, string, string][];
	total: number;
	/** Register, document and the clause that was not found in it. */
	wrong: [string, string, string][];
}

const MAX_WRONG = 12;

/** With `complete`, also the rules that no row covers. Asked once: many do not apply. */
export async function citationProblems(task: Task, complete: boolean): Promise<string[]> {
	if (!task.settings.citations) return [];
	try {
		const {rows, uncited, total, wrong} = await runScript<Found>(task.relay, 'check_citations', task.outputArguments());
		if (rows) log('PLE_CITE', {rows, uncited: total, shown: uncited.length, wrong: wrong.map((row) => row.join(' | ')).slice(0, MAX_WRONG)});
		const out: string[] = [];
		if (wrong.length) {
			out.push(
				`These register rows cite a clause number that is not in the text copy of the document. It can stand in a heading or a picture that the copy lacks, so look at the page. Correct the row only if the clause is really wrong:\n` +
				wrong.slice(0, MAX_WRONG).map(([, document, clause]) => `  - ${document}: ${clause}`).join('\n'));
		}
		if (complete && uncited.length) {
			out.push(
				`A requirement that your design follows counts only if the register names its document, its clause and its value. ` +
				`Code matched no register row to these sentences (${uncited.length} of ${total}). Many may not apply or stand there in other words, so go through them in one pass:\n` +
				`  - It applies and the design meets it: add a row with the document, the clause as the document numbers it, the value and what it binds. Look the clause up; never cite from memory.\n` +
				`  - It applies and the design does not meet it: correct the design first, then add the row.\n` +
				`  - It does not apply, or another document governs: leave it out.\n` +
				`  Keep the rows that are there, and pack the archive again if the register is in one. The sentences:\n` +
				uncited.map(([document, clause, text]) => `  - [${document}${clause && `, near ${clause}`}] ${text}`).join('\n'));
		}
		return out;
	} catch (err) {
		logFailure('PLE_CITE', err);
		return [];
	}
}

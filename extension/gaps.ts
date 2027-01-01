// SPDX-License-Identifier: Apache-2.0
/**
 * What is not on file, what a comparison leaves open, and who has signed.
 *
 * A memo that lost points did not say which records were missing from the project
 * folder, called results an excellent agreement without a criterion, and held a
 * reviewer's signature that nobody had given. In six later memos most lost points
 * were facts the model knew and did not state, or conclusions it hedged. This finds file names, not records
 * described in words.
 */
import {log, logFailure, runScript} from './bridge.ts';
import type {Task} from './task.ts';

const HABITS = `

What the reader needs to be able to trust (when the task asks for a memo, review, report or reply):
- Records that are missing: from the rules, plans and reports in the folder, note each record they call for (test sheets, calibrations, logs, approvals, attachments, later revisions). Search for each one. In the deliverable, name those that are not in the folder and say what cannot be confirmed without them.
- Comparisons: give the size of every difference and the criterion it is judged by, with its source. Say what the comparison leaves open: which locations, times, cases or quantities were not compared, and where it is worst. Do not call an agreement good or excellent without a criterion.
- Decisions: the request needs an answer to each question it asks or implies (accept or not, pay or not, who acts, by when, on what condition). Decide each one in one plain sentence near the top, with its value and its source. Something the reader must do is a requirement, not an option or a suggestion. Do not call a point a risk or a possibility when the sources settle it; if they do not, say what is missing and what holds until it arrives.
- One basis: if two references, editions or readings could govern, choose the one that the documents support best, say why, and give the limits, results and remedy on that basis. Mention the other once. Do not leave the choice, the limits or the remedy to the reader, and do not call them provisional when the sources settle them.
- One verdict: every later sentence, table and attachment uses the verdict of the decision. Nothing that the decision rejects appears elsewhere as a pass or a provisional pass.
- Outside rules: where a project document names a code, standard or procedure that is not in the folder, say what it requires for this case as far as you know it, marked as your own knowledge to be confirmed, and check the work against it.
- Facts that carry a decision stand in a full sentence in the deliverable, not only in your notes, a table label or an attachment. This includes a figure or document that you decided not to rely on: say so, and why.
- Records that disagree (dates, revisions, values): name both, and say which one governs and why.
- Changes: for every number or text of someone else's document that you change, know which instruction allows it. Leave what you were told to leave, and list what you did not change.
- Findings: say which results, tables and conclusions each finding affects, all of them. Every finding needs an action that removes its cause, and every action must answer a finding.
- Facts about how someone else's test or model was set up come from a file you can name. If no file says it, say that it is not stated.
- Never sign, initial, approve or concur for another person. Leave the name, signature and date for them to fill in, marked as open.`;

/** How a check finds what its author missed. Advice only: its effect on the score is not measured yet. */
export const CHECKING =
	`- Cover every item: apply each limit to every element, row and case it covers, and print how many were checked out of how many there are. Never skip an item because it was designed by another method: a limit that a source states holds for it too, unless a source exempts it.\n` +
	`- Test a rule that can void the whole result a second time by a different method, such as another formula or library, reading the delivered file and not your own model of it. If the two disagree, find out why before you rely on either.\n` +
	`- Leave room: others will calculate with their own tools and rounding. Do not design into a stated tolerance, or to within about 2% of a limit, when a slightly larger size or gap removes the doubt. Where a source fixes the value, or the goal truly needs that room, keep it and say so.\n` +
	`- If a rule, limit or tolerance can be read in two ways, meet the stricter reading unless that breaks another rule, and say which one you used.`;

/**
 * One design failed in its own least favourable case. Code cannot see a case that
 * was never calculated, so this is advice only.
 */
export const CASES = `

Limits and the least favourable case (when the task asks for a design, a check or a recommendation):
- Before you choose a design, note each condition the project files leave open or give as a range (loads, levels, flows, soil, equipment out of service, whether other work is done), and the value of each that is worst for your design. The worst value can differ from one limit to the next.
- Check the final design with one script that prints a line for every limit in every such case: the case, the result, the limit, and PASS or FAIL. Run it again after any change to the design.
${CHECKING}
- If a line fails, change the design until it passes. If no design can pass, or if a pass depends on an open condition, say so plainly in the deliverable and in the final message: which case, by how much, and what must be confirmed.`;

/** Advice for the prompt, with the files that documents name but the folder lacks. */
export async function gapsText(task: Task): Promise<string> {
	if (!task.settings.gaps) return '';
	try {
		const found = await runScript<[string, string][]>(task.relay, 'absent_files');
		// The task's own output files are not missing records.
		const instruction = task.instruction.toLowerCase();
		const absent = found.filter(([name, by]) => !/(^|\/)task\.md$/i.test(by) && !instruction.includes(name.split('/').pop()!.toLowerCase()));
		log('PLE_GAPS', {named_but_absent: absent.length});
		if (!absent.length) return HABITS;
		return `${HABITS}\n- Files that project documents name but the folder does not hold (found by code; a renamed file or an example name can be among them):\n${absent.map(([name, by]) => `  - ${name} (named in ${by})`).join('\n')}`;
	} catch (err) {
		logFailure('PLE_GAPS', err);
		return HABITS;
	}
}

/** Signatures in the deliverables that the model cannot have been given. */
export async function signatureProblems(task: Task): Promise<string[]> {
	if (!task.settings.gaps) return [];
	try {
		const hits = await runScript<[string, string][]>(task.relay, 'check_signatures', task.outputArguments());
		log('PLE_SIGNED', {lines: hits.length});
		return hits.length
			? [`Signature check: your files hold what reads as a person's signature or approval. You cannot sign for anyone. Unless the line only reports a signature that a project file shows, leave it open for that person:\n  - ${hits.map(([file, line]) => `${file}: "${line}"`).join('\n  - ')}`]
			: [];
	} catch (err) {
		logFailure('PLE_SIGNED', err);
		return [];
	}
}

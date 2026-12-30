// SPDX-License-Identifier: Apache-2.0
/**
 * Checks each file right after the model writes it, and reminds it once to write
 * a first draft early.
 *
 * A fault is cheapest to mend while the model still has the file in mind: plain
 * text saved as .xlsx, a table with only a heading, formulas without values, a zip
 * built in the wrong folder. Each fault is reported once, on the result of the
 * tool call that made it (container/check_written.py).
 */
import type {ExtensionAPI} from '@earendil-works/pi-coding-agent';
import {log, logFailure, runScript} from './bridge.ts';
import {type Task, addToPrompt} from './task.ts';

/** Shell commands that may write a deliverable. Checking after every command doubled the calls. */
const WRITES = /\b(outputs?|deliverables?|submissions?)\/|\bzip\b|\.zip\b|>\s*["']?[^\s"'|;&]+\.(?:csv|tsv|json|md|txt|html|dxf|ifc|xlsx|docx|pptx|pdf)\b|\bto_excel\b|\bto_csv\b|\.(?:save(?:as)?|write|build|output)\(/;

export function registerWriteCheck(pi: ExtensionAPI, task: Task): void {
	if (!task.settings.writeCheck) return;
	const reported = new Set<string>();
	let since = 0;

	pi.on('before_agent_start', async (event) => {
		await task.start(event.prompt);
		// Files that were there before the run are inputs.
		since ||= task.since;
		const {required} = task.outputs;
		if (!required.length) return;
		const base = task.instruction.match(/working in `([^`]+)`/i)?.[1]?.replace(/\/+$/, '');
		const warning = base && base !== task.workdir
			? ` Tool commands start in ${task.workdir}, not in ${base}, so a relative path like output/x lands in the wrong folder: always use these absolute paths.`
			: '';
		addToPrompt(event, `\n\nDeliverable paths: the grader reads only ${required.join(', ')}.${warning}`);
	});

	pi.on('tool_result', async (event) => {
		const input = (event.input ?? {}) as {path?: unknown; command?: unknown};
		const file = event.toolName === 'write' || event.toolName === 'edit' ? input.path : undefined;
		const mayWrite = typeof file === 'string' || (event.toolName === 'bash' && typeof input.command === 'string' && WRITES.test(input.command));
		if (!mayWrite) return;
		try {
			const written = typeof file === 'string' ? [file.startsWith('/') ? file : `${task.workdir}/${file}`] : [];
			const found = await runScript<{now: number; problems: [string, string][]}>(
				task.relay, 'check_written', {...task.outputArguments(), since, written}, 60);
			since = Math.max(task.since, found.now - 2);
			const fresh = found.problems.filter(([name, problem]) => !reported.has(`${name}|${problem}`)).slice(0, 10);
			if (!fresh.length) return;
			for (const [name, problem] of fresh) reported.add(`${name}|${problem}`);
			log('PLE_WRITECHECK', {tool: event.toolName, problems: fresh});
			const text = `[harness check of files just written] ${fresh.map(([name, problem]) => `${name} ${problem}.`).join(' ')} Fix this in the file itself before moving on.`;
			return {content: [...(event.content ?? []), {type: 'text' as const, text}]};
		} catch (err) {
			logFailure('PLE_WRITECHECK', err);
		}
	});
}

/** The part of the time (or of the expected steps) after which a draft should exist. */
const DRAFT_SHARE = 1 / 3;

export function registerDraftReminder(pi: ExtensionAPI, task: Task): void {
	if (!task.settings.draftReminder) return;
	const {minutes, expectedSteps} = task.settings;
	const started = Date.now();
	const stepLimit = Math.max(5, Math.ceil(expectedSteps * DRAFT_SHARE));
	const timeLimit = minutes > 0 ? minutes * 60_000 * DRAFT_SHARE : Infinity;
	let steps = 0;
	let checked = false;
	pi.on('turn_end', async () => {
		steps += 1;
	});
	pi.on('tool_result', async (event) => {
		if (checked || (steps < stepLimit && Date.now() - started < timeLimit)) return;
		checked = true;
		try {
			const files = await runScript<number>(task.relay, 'draft_status', task.outputArguments(), 60);
			log('PLE_DRAFT', {steps, minutes: Math.round((Date.now() - started) / 60_000), files});
			if (files > 0) return;
			const text =
				`[harness note] a third of the step or time budget is used (${steps} of about ${expectedSteps} steps) and no deliverable file has been written yet. ` +
				`Write a first complete draft of every requested deliverable now, with the values you have, ` +
				`then keep improving it. A rough complete file scores; a perfect file that is never written scores nothing.`;
			return {content: [...(event.content ?? []), {type: 'text' as const, text}]};
		} catch (err) {
			logFailure('PLE_DRAFT', err);
		}
	});
}

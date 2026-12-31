// SPDX-License-Identifier: Apache-2.0
/**
 * Development: runs only the inspection of extension/improve.ts, on a saved design.
 *
 * tools/inspect_saved.py puts this in the place of the checks at the stop, in a test
 * copy of the entry. The solver does not run. The saved files are laid into the task
 * container after the list of project files is made, so they never appear as sources.
 * Blind or informed is PLE_BLIND; everything else is the same.
 * The verdicts, the check and the rules go to the run log; inspect_saved.py takes them out.
 */
import {readFileSync, readdirSync} from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import type {ExtensionAPI} from '@earendil-works/pi-coding-agent';
import {NOTES_DIR, log, logFailure, readText, runScript} from '../extension/bridge.ts';
import {WORKING_METHOD} from '../extension/checklist.ts';
import {Improver, type Rechecked, watchForImprover} from '../extension/improve.ts';
import {quotaStop} from '../extension/resume.ts';
import {type Task, addToPrompt, message} from '../extension/task.ts';

const SAVED = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'saved');
/** How often a check that gives no result is sent back. Both arms get the same. */
const RETRIES = 2;
const EACH_ITEM =
	`\n\nFor this inspection the check prints one line for each item that a requirement applies to, not one for the worst case: REQUIREMENT:ITEM | PASS or FAIL | the source, the value and the limit. ` +
	`Use the item names of the delivered files. The files stay as they are: do not correct anything. The inspection ends when the check has given its result.`;

const listed = (folder: string): string[] =>
	readdirSync(folder, {recursive: true, withFileTypes: true}).filter((f) => f.isFile()).map((f) => path.relative(folder, path.join(f.parentPath, f.name)));

export function registerInspection(pi: ExtensionAPI, task: Task, saved = SAVED): void {
	const improver = new Improver(task);
	const blind = task.settings.blindInspector;
	watchForImprover(pi, improver);
	let text: string | undefined;
	let retries = 0;
	let over = false;

	const pieces = (text: string) => Buffer.from(text).toString('base64').match(/.{1,12000}/g) ?? [];
	const keep = (name: string, text: string) => pieces(text).forEach((piece, i, all) => log('PLE_INSPECTION_FILE', `${name} ${i + 1}/${all.length} ${piece}`));
	const place = (from: string, to: string) => task.relay('write_file', {path: to, content_b64: readFileSync(from).toString('base64')});

	pi.on('before_agent_start', async (event) => {
		await task.start(event.prompt);
		addToPrompt(event, WORKING_METHOD);
		if (text === undefined) {
			for (const f of listed(path.join(saved, 'files'))) {
				await place(path.join(saved, 'files', f), `/${f}`);
				if (/\.(?:py|sh|js)$/.test(f)) improver.sawTool('write', {path: `/${f}`});
			}
			// Blind means that the maker's reasoning is not even in the container.
			const notes = blind ? [] : listed(path.join(saved, 'notes'));
			for (const f of notes) await place(path.join(saved, 'notes', f), `${NOTES_DIR}/${f}`);
			const first = await improver.next();
			if (!first) throw new Error('the saved design could not be opened');
			const [page, question] = first.entries as unknown as [{summary: string}, {content: string}];
			text = `${page.summary}\n\n${question.content}${EACH_ITEM}`;
			log('PLE_INSPECTION', {started: true, blind});
		}
		return {message: {customType: 'ple-inspection', content: text, display: true}};
	});

	// A run once ended at the cost limit after the check was written: the check and its verdict were lost.
	pi.on('tool_result', async (event) => {
		const file = String((event.input as {path?: unknown} | undefined)?.path ?? '');
		if (event.toolName === 'read' || event.isError || !/^\/tmp\/ple_notes\/(?:check\.py|inspector\.md)$/.test(file)) return;
		keep(path.posix.basename(file), await readText(task.relay, file).catch(() => ''));
	});
	let lastError = '';
	pi.on('turn_end', (event) => {
		lastError = String((event as {message?: {errorMessage?: string}}).message?.errorMessage ?? '');
	});

	pi.on('agent_before_settle', async (event) => {
		const cut = event.outcome === 'error' && quotaStop(lastError);
		if (over || !(cut || event.outcome === 'completed')) return;
		try {
			const found = await runScript<Rechecked>(task.relay, 'recheck', {...task.outputArguments(), action: 'run', current: true, every: true});
			if (!cut && (!found.written || found.error || found.blind) && retries++ < RETRIES) {
				log('PLE_INSPECTION', {retry: retries, written: found.written, error: found.error});
				const fault = found.blind && !found.error ? `${NOTES_DIR}/check.py prints the same for an empty folder: it does not read the delivered files from its argument.` : found.written ? `${NOTES_DIR}/check.py did not finish on the delivered files: ${found.error}.` : `There is no ${NOTES_DIR}/check.py yet.`;
				return {entries: [message('ple-inspection', `${fault} Mend this, then stop with a short text reply. Your next reply must call a tool.`)], continue: true};
			}
			over = true;
			log('PLE_INSPECTION', {over: true, blind, cut, items: found.checks, failing: found.verdicts.filter(([, v]) => v === 'FAIL').length, empty_folder_same: found.blind, error: found.error, usd: Number(task.spent.usd.toFixed(3))});
			keep('verdicts.json', JSON.stringify({blind, cut, usd: task.spent.usd, checks: found}, null, 1));
			for (const name of ['check.py', 'inspector.md']) keep(name, await readText(task.relay, `${NOTES_DIR}/${name}`).catch(() => ''));
		} catch (err) {
			over = true;
			logFailure('PLE_INSPECTION', err);
		}
	});
}

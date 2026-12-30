// SPDX-License-Identifier: Apache-2.0
/**
 * How the harness reaches the task container.
 *
 * Checks that read files run there, as the Python scripts in `container/`. Each
 * gets one argument, a JSON object in base64, so that no file name or text can
 * be taken for a shell command, and prints one line of JSON at the end.
 */
import {readFileSync, readdirSync} from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

export interface RelayAnswer {
	output?: string;
	content_b64?: string;
	exit_code?: number;
	timed_out?: boolean;
}
export type Relay = (route: string, body: object) => Promise<RelayAnswer>;

/** The harness's folder in the task container that the model may read and write. */
export const NOTES_DIR = '/tmp/ple_notes';
/** Where the scripts are copied to. */
export const SCRIPTS_DIR = '/tmp/ple_harness';

const SOURCE = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'container');
/** Linux takes at most 128 KB in one argument; base64 adds a third. */
const MAX_ARGUMENT = 90_000;

/** Longest a script may take. The scripts stop themselves a little earlier. */
export const SCRIPT_SECONDS = 200;

/** One line for the run log on the harness side. The model never sees it. */
export function log(event: string, details: unknown = {}): void {
	console.error(`${event} ${typeof details === 'string' ? details : JSON.stringify(details)}`);
}

/** Notes that a part of the harness could not do its work. The run goes on without it. */
export function logFailure(event: string, err: unknown): void {
	log(`${event} failed:`, String(err).slice(0, 300));
}

/** A shell word that stands for exactly `text`. */
export function shellQuote(text: string): string {
	return `'${text.replace(/'/g, `'\\''`)}'`;
}

/** The copying in progress, so that no script starts among half of its modules. */
const installing = new WeakMap<Relay, Promise<void>>();

/** Copies the scripts into the task container. `runScript` does this by itself when needed. */
export function installScripts(relay: Relay): Promise<void> {
	let copying = installing.get(relay);
	if (!copying) {
		copying = copyScripts(relay).finally(() => installing.delete(relay));
		installing.set(relay, copying);
	}
	return copying;
}

async function copyScripts(relay: Relay): Promise<void> {
	const files = readdirSync(SOURCE).filter((f) => f.endsWith('.py'));
	await Promise.all(files.map((f) => relay('write_file', {
		path: `${SCRIPTS_DIR}/${f}`,
		content_b64: readFileSync(path.join(SOURCE, f)).toString('base64'),
	})));
}

/**
 * Runs `container/<name>.py` and returns the JSON of its last line. Copies the
 * scripts first if they are not in the container, or are gone.
 *
 * @throws If the script fails, takes too long or prints no JSON. Every caller
 *     catches this, so that a fault in a check never stops the model's work.
 */
export async function runScript<T>(relay: Relay, name: string, args: object = {}, seconds = SCRIPT_SECONDS): Promise<T> {
	const data = Buffer.from(JSON.stringify(args)).toString('base64');
	if (data.length > MAX_ARGUMENT * 1.34) throw new Error(`${name}: ${data.length} characters of arguments are too many`);
	const file = `${SCRIPTS_DIR}/${name}.py`;
	const command = `test -f ${file} || { echo; echo '"not installed"'; exit; }; PYTHONUTF8=1 python3 -W ignore ${file} ${data}`;
	const run = async () => (await relay('exec', {command, timeout_sec: seconds})).output ?? '';
	await installing.get(relay);
	let line = lastLine(await run());
	if (line === '"not installed"') {
		await installScripts(relay);
		line = lastLine(await run());
	}
	try {
		return JSON.parse(line) as T;
	} catch {
		throw new Error(`${name} printed no result: ${line.slice(0, 200) || '(nothing)'}`);
	}
}

function lastLine(output: string): string {
	return output.trim().split('\n').pop() ?? '';
}

/** A file of the task container as text. */
export async function readText(relay: Relay, file: string): Promise<string> {
	const answer = await relay('read_file', {path: file});
	return Buffer.from(answer.content_b64 ?? '', 'base64').toString('utf8');
}

/** Marks project text in a message, so that it cannot be taken for the harness's words. */
export function projectFile(file: string, text: string, shown = ''): string {
	const note = shown ? ` shown="${shown}"` : '';
	return `<project_file path=${JSON.stringify(file)}${note}>\n${text.trim().replace(/<(\/?project_file)/g, '< $1')}\n</project_file>`;
}

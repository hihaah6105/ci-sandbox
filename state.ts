/**
 * Small facts that must outlive one Pi process.
 *
 * After a review the solver continues in a new process. In trial 5 that process
 * had forgotten which documents were opened and which ledger rows existed, and
 * its file list included the model's own output. harness.py sets PLE_STATE_DIR
 * to a folder on the harness side, which the model cannot reach.
 */
import {appendFileSync, mkdirSync, readFileSync, writeFileSync} from 'node:fs';
import path from 'node:path';

type Env = Record<string, string | undefined>;
const file = (env: Env, name: string) => (env.PLE_STATE_DIR ? path.join(env.PLE_STATE_DIR, name) : undefined);

/** The saved value, or undefined if there is none. */
export function load<T>(env: Env, name: string): T | undefined {
	const f = file(env, name);
	try {
		return f ? (JSON.parse(readFileSync(f, 'utf8')) as T) : undefined;
	} catch {
		return undefined;
	}
}

export function save(env: Env, name: string, value: unknown): void {
	const f = file(env, name);
	if (!f) return;
	try {
		mkdirSync(path.dirname(f), {recursive: true});
		writeFileSync(f, JSON.stringify(value));
	} catch (err) {
		console.error(`PLE_STATE not saved: ${String(err).slice(0, 200)}`);
	}
}

/** Lines added by `addLine`, oldest first. */
export function loadLines(env: Env, name: string): string[] {
	const f = file(env, name);
	try {
		return f ? readFileSync(f, 'utf8').split('\n').filter(Boolean).map((l) => JSON.parse(l) as string) : [];
	} catch {
		return [];
	}
}

export function addLine(env: Env, name: string, line: string): void {
	const f = file(env, name);
	if (!f) return;
	try {
		mkdirSync(path.dirname(f), {recursive: true});
		appendFileSync(f, JSON.stringify(line) + '\n');
	} catch (err) {
		console.error(`PLE_STATE not saved: ${String(err).slice(0, 200)}`);
	}
}

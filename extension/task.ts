// SPDX-License-Identifier: Apache-2.0
/** What the parts of the harness know about the task that is running. */
import {type Relay, log, logFailure, runScript} from './bridge.ts';
import type {FileRow} from './inventory.ts';
import type {Fingerprints} from './opened.ts';
import {type Env, type Settings, readSettings} from './settings.ts';

/** Files that the task asks for. */
export interface Outputs {
	/** Named in an output folder: only this path is graded. */
	required: string[];
	/** Named with another folder. */
	paths: string[];
	/** Named without a folder: they may be anywhere, also inside a zip. */
	bare: string[];
}

/** What the run has used. wrap_up.ts counts the money, if harness.py knows the price. */
export class Spent {
	usd = 0;
	private readonly started = Date.now();
	private readonly settings: Settings;

	constructor(settings: Settings) {
		this.settings = settings;
	}

	/** The larger share of money and time. 0 if neither has a limit. */
	share(): number {
		const {budget, minutes} = this.settings;
		return Math.max(budget > 0 ? this.usd / budget : 0, minutes > 0 ? (Date.now() - this.started) / (minutes * 60_000) : 0);
	}
}

export class Task {
	readonly settings: Settings;
	readonly spent: Spent;
	readonly relay: Relay;
	readonly workdir: string;
	instruction = '';
	/** Text of task.md and similar files, to which many instructions only point. */
	brief = '';
	outputs: Outputs = {required: [], paths: [], bare: []};
	/** When the run started, by the container's clock. Older files are inputs. */
	since = 0;
	/** The project files, once the inventory is made. */
	files: FileRow[] = [];
	fingerprints: Fingerprints = {};
	/** Project files whose full text is in the prompt. */
	shown: string[] = [];
	private started?: Promise<void>;

	constructor(relay: Relay, workdir: string, env: Env = process.env) {
		this.relay = relay;
		this.workdir = workdir.replace(/(.)\/+$/, '$1');
		this.settings = readSettings(env);
		this.spent = new Spent(this.settings);
	}

	/** Reads the task once, before the model writes anything. */
	start(instruction: string): Promise<void> {
		this.started ??= this.read(instruction);
		return this.started;
	}

	private async read(instruction: string): Promise<void> {
		this.instruction = instruction;
		this.outputs.required = requiredOutputs(instruction, this.workdir);
		try {
			const found = await runScript<{paths: string[]; bare: string[]; brief: string; now: number}>(
				this.relay, 'named_outputs', {workdir: this.workdir, task: instruction.slice(0, 50_000)});
			this.outputs.paths = found.paths.filter((p) => !this.outputs.required.includes(p));
			this.outputs.bare = found.bare.filter((b) => !this.outputs.required.some((p) => p.endsWith(`/${b}`)));
			this.brief = found.brief;
			this.since = found.now;
		} catch (err) {
			logFailure('PLE_OUTPUTS', err);
		}
		log('PLE_OUTPUTS', this.outputs);
	}

	/** Arguments of the scripts that look at the deliverables. */
	outputArguments(): object {
		return {workdir: this.workdir, since: this.since, ...this.outputs};
	}
}

/**
 * The paths in an output folder that the instruction names, made absolute.
 *
 * Relative ones count from the folder the instruction says the agent works in
 * ("You are working in `X`"), else from the tools' working folder.
 */
export function requiredOutputs(instruction: string, workdir: string): string[] {
	const base = instruction.match(/working in `([^`]+)`/i)?.[1] ?? workdir;
	const pattern = /(?:^|[\s`'"(])((?:\/|\.\/)?(?:[\w.-]+\/)*(?:outputs?|deliverables?|submissions?)\/(?:[\w.-]+\/)*[\w.-]+\.(?:zip|xlsx|csv|tsv|json|docx|pptx|dxf|pdf|md|txt|html|ifc|py))(?=$|[\s`'",;:)]|\.(?:\s|$))/gi;
	const out = new Set<string>();
	for (const [, name] of instruction.matchAll(pattern)) {
		const relative = name.replace(/^\.\//, '');
		out.add((relative.startsWith('/') ? relative : `${base}/${relative}`).replace(/\/+/g, '/'));
	}
	return [...out].slice(0, 12);
}

/** Adds text to the system prompt that Pi is about to use. */
export function addToPrompt(event: {systemPromptOptions: {appendSystemPrompt?: string}}, text: string): void {
	event.systemPromptOptions.appendSystemPrompt = (event.systemPromptOptions.appendSystemPrompt ?? '') + text;
}

/** A message from the harness to the model. */
export function message(type: string, content: string) {
	return {type: 'custom_message' as const, customType: type, content, display: true};
}

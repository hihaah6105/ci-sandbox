// SPDX-License-Identifier: Apache-2.0
/**
 * Time and money left to finish.
 *
 * Two runs ended at their cost limit in the middle of the work: the files were
 * there, but the checks at the stop never ran and the reader got no final message.
 * So the model is told once when most of the time or money is used. It also writes
 * what each reply used to the run log, to see later where the money went.
 */
import type {ExtensionAPI} from '@earendil-works/pi-coding-agent';
import {log} from './bridge.ts';
import {type Task, message} from './task.ts';

/** The rest is for the checks at the stop and the final message. */
const WRAP_UP_AT = 0.75;

interface Usage {
	input?: number;
	cacheRead?: number;
	cacheWrite?: number;
	output?: number;
}

/** Dollars for one reply. `price` is per million fresh input, cached input and output tokens. */
export function replyCost(usage: Usage, price: number[]): number {
	const fresh = (usage.input ?? 0) + (usage.cacheWrite ?? 0);
	return (fresh * price[0] + (usage.cacheRead ?? 0) * price[1] + (usage.output ?? 0) * price[2]) / 1e6;
}

export function registerWrapUp(pi: ExtensionAPI, task: Task): void {
	const {budget, price, minutes, wrapUp} = task.settings;
	const started = Date.now();
	let cost = 0;
	let replies = 0;
	let told = false;
	pi.on('turn_end', (event) => {
		const reply = (event as {message?: {usage?: Usage; content?: {type: string}[]}}).message;
		const usage = reply?.usage;
		if (!usage) return;
		replies += 1;
		cost += replyCost(usage, price);
		log('PLE_USAGE', {n: replies, in: (usage.input ?? 0) + (usage.cacheWrite ?? 0), cached: usage.cacheRead ?? 0, out: usage.output ?? 0, usd: Number(cost.toFixed(4))});
		const used = Math.max(budget > 0 ? cost / budget : 0, minutes > 0 ? (Date.now() - started) / (minutes * 60_000) : 0);
		// A reply without a tool call means that the model is about to stop anyway.
		const working = Array.isArray(reply?.content) && reply.content.some((block) => block.type === 'toolCall');
		if (!wrapUp || told || !working || used < WRAP_UP_AT) return;
		told = true;
		log('PLE_WRAPUP', {replies, used: Number(used.toFixed(2))});
		return {entries: [message('ple-wrap-up',
			`About ${Math.round(used * 100)} percent of the budget for this task is used, and the run may be cut off at the end of it. ` +
			'Start nothing new. Write every deliverable that is still missing, correct only what you know is wrong, bring the checklist up to date in one step, and stop. ' +
			'What is not finished by then belongs in the deliverable and in the final message as open.')]};
	});
}

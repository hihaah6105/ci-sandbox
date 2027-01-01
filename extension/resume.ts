// SPDX-License-Identifier: Apache-2.0
/**
 * Carries on after a reply that was lost.
 *
 * A streamed reply can be cut off half-way. Pi does not take that error for a
 * passing one, so a run ended there, with nothing written. This says that the last
 * reply was lost and asks the model to go on, with smaller writes, because long
 * tool calls are the ones that get cut. A rate limit is waited out as long as the
 * server asks, and does not count as a lost reply. Once the server has named its limit
 * of input tokens a minute, later calls are spaced to stay under it: after a refused
 * call the prompt cache was often gone, and a long prompt was paid for in full again. A context that is too long is
 * left to Pi, which compacts it.
 */
import type {ExtensionAPI} from '@earendil-works/pi-coding-agent';
import {log} from './bridge.ts';
import {type Settings, readSettings} from './settings.ts';
import {message} from './task.ts';

const OVERFLOW = /context.{0,20}(length|window|overflow)|too many tokens|prompt is too long|maximum context/i;
const DAILY = /PerDay|per day limit|requests per day/i;

/** A used-up daily quota, or a wait of over 10 minutes, will not clear during a run. */
export function quotaStop(error: string): boolean {
	if (DAILY.test(error)) return true;
	const m = error.match(/retryDelay[\\"\s:]*(\d+)s/);
	return m ? Number(m[1]) > 600 : false;
}

const RATE = /\b429\b|RESOURCE_EXHAUSTED|rate.?limit|too many requests/i;
const BUSY = /\b(500|502|503|504|529)\b|UNAVAILABLE|overloaded|high demand/i;
const FREE_TIER = /free.?tier/i;
const MINUTE = 60_000;

/** Milliseconds to wait before resuming: what the server asks, else a growing pause. */
export function resumeWait(error: string, tries: number, baseMs: number): number {
	const m = error.match(/retryDelay[\\"\s:]*(\d+(?:\.\d+)?)s/) ?? error.match(/retry in (\d+(?:\.\d+)?)\s*s/i);
	if (m) return Math.min(Number(m[1]) + 1, 601) * 1000;
	if (RATE.test(error)) return baseMs * 12;
	if (BUSY.test(error)) return baseMs * Math.min(2 ** Math.max(tries - 1, 0), 12);
	return baseMs;
}

/** The input tokens a minute that a refusal names, 0 if it names none. */
export function tokenLimit(error: string): number {
	return Number(error.match(/input_token_count[^]{0,40}?limit:\s*(\d+)/)?.[1] ?? 0);
}

/** Milliseconds until a prompt as long as the last one fits under the limit for one minute. */
export function spacing(calls: {at: number; tokens: number}[], limit: number, now: number): number {
	const recent = calls.filter((c) => now - c.at < MINUTE);
	let room = 0.95 * limit - (calls.at(-1)?.tokens ?? 0) - recent.reduce((sum, c) => sum + c.tokens, 0);
	for (const call of recent) {
		if (room >= 0) return 0;
		room += call.tokens;
		if (room >= 0) return call.at + MINUTE - now;
	}
	return 0;  // one prompt alone is over the limit: waiting does not help
}

export function registerResume(pi: ExtensionAPI, settings: Settings = readSettings()): void {
	if (!settings.resume) return;
	const {maxResumes, maxRateWaits, resumeWaitMs, requirePaid} = settings;
	const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
	let used = 0;
	let rateWaits = 0;
	let busyInRow = 0;
	let lastError = '';
	let limit = 0;
	const calls: {at: number; tokens: number}[] = [];

	pi.on('turn_end', async (event) => {
		const m = (event as {message?: any}).message;
		if (m?.role !== 'assistant') return;
		lastError = m.stopReason === 'error' ? String(m.errorMessage ?? 'unknown error') : '';
		if (lastError) {
			limit = tokenLimit(lastError) || limit;
			return;
		}
		busyInRow = 0;
		const {input = 0, cacheRead = 0, cacheWrite = 0} = m.usage ?? {};
		calls.push({at: Date.now(), tokens: input + cacheRead + cacheWrite});
		const ms = limit ? spacing(calls, limit, Date.now()) : 0;
		if (!ms || !Array.isArray(m.content) || !m.content.some((block: any) => block.type === 'toolCall')) return;
		log('PLE_RESUME', {spaced_ms: ms, limit});
		await sleep(ms);
	});

	pi.on('agent_before_settle', async (event) => {
		if (event.outcome !== 'error' || !lastError) return;
		const error = lastError.slice(0, 200);
		const limited = RATE.test(lastError);
		if (requirePaid && limited && FREE_TIER.test(lastError)) {
			// The workflow looks for these words.
			log('PLE_RESUME', 'free_tier_stop: the key is on the free tier, so this paid run was stopped');
			return;
		}
		if (quotaStop(lastError)) {
			log('PLE_RESUME', {stopped: 'quota', used, error});
			return;
		}
		if (limited && rateWaits < maxRateWaits) {
			rateWaits += 1;
			const ms = resumeWait(lastError, rateWaits, resumeWaitMs);
			log('PLE_RESUME', {rate_wait: rateWaits, max: maxRateWaits, ms});
			await sleep(ms);
			return {entries: [message('ple-resume', 'The model service was over its rate limit, so your last reply was not made. The wait is over. Continue the task from where you were: your next reply must call a tool.')], continue: true};
		}
		if (OVERFLOW.test(lastError) || used >= maxResumes) {
			log('PLE_RESUME', {stopped: 'gave up', used, error});
			return;
		}
		used += 1;
		busyInRow += 1;
		log('PLE_RESUME', {attempt: used, max: maxResumes, error});
		await sleep(resumeWait(lastError, busyInRow, resumeWaitMs));
		const content =
			`Your last reply was cut off by a connection error and was lost (resume ${used} of ${maxResumes}). ` +
			`Nothing from it was saved. Long replies are the ones that get cut, so keep each tool call short: ` +
			`write big scripts or documents in several smaller files or appends (under about 80 lines each; build a long file with several appends), ` +
			`and save finished deliverables as soon as each one is ready. Continue the task from where you were: your next reply must call a tool.`;
		return {entries: [message('ple-resume', content)], continue: true};
	});
}

// Rung 1.2: resume after a cut-off reply.
//
// Run 42 (Gemini 3.5 Flash-Lite, official starter, 3 tasks) ended all three
// tasks on the same error, "Incomplete JSON segment at the end", raised by the
// Google SDK when a streamed reply is cut off mid-way. Pi's own auto-retry does
// not treat that text as transient, so the run simply stopped: after 1, 7 and
// 10 minutes of a 60-minute budget, with nothing written.
//
// This handler gives the agent a few more chances after a failed reply. It does
// not touch the task, the tools or the prompt. It only says the last reply was
// lost and asks the model to carry on. Context-overflow errors are left alone,
// because Pi handles those by compacting.
//
// PLE_RESUME=off turns it off. PLE_RESUME_MAX sets how many resumes (default 6).
//
// Run 44 (cooling task): 4 cut-offs in 15 minutes, each one right after the
// model said it would write one big script holding all deliverables. Likely,
// not proven: long tool-call arguments are what get cut. So the resume note
// asks for smaller writes.
import type {ExtensionAPI} from '@earendil-works/pi-coding-agent';

const OVERFLOW = /context.{0,20}(length|window|overflow)|too many tokens|prompt is too long|maximum context/i;
// Run 50 (lv, spillway): the free daily request quota ran out and resume spent
// all 6 tries on 429s that could not clear for ~19 hours. A per-day quota error,
// or any retry delay over 10 minutes, ends resuming at once.
const DAILY = /PerDay|per day limit|requests per day/i;
export function quotaStop(error: string): boolean {
	if (DAILY.test(error)) return true;
	const m = error.match(/retryDelay[\\"\s:]*(\d+)s/);
	return m ? Number(m[1]) > 600 : false;
}

// Run 61 (first paid trial): the key was still on the free tier. Google asked
// for waits of up to 52 s, but resume waited a fixed 5 s, spent all 10 tries in
// about a minute and gave up 16 s before the limit cleared. So: wait as long as
// the server asks, and do not count such waits as failed replies.
const RATE = /\b429\b|RESOURCE_EXHAUSTED|rate.?limit|too many requests/i;
const BUSY = /\b(500|502|503|504|529)\b|UNAVAILABLE|overloaded|high demand/i;
export const FREE_TIER = /free.?tier/i;
/** Milliseconds to wait before resuming: what the server asks, else a growing pause. */
export function resumeWait(error: string, tries: number, baseMs: number): number {
	const m = error.match(/retryDelay[\\"\s:]*(\d+(?:\.\d+)?)s/) ?? error.match(/retry in (\d+(?:\.\d+)?)\s*s/i);
	if (m) return Math.min(Number(m[1]) + 1, 601) * 1000;
	if (RATE.test(error)) return baseMs * 12;
	if (BUSY.test(error)) return baseMs * Math.min(2 ** Math.max(tries - 1, 0), 12);
	return baseMs;
}

export function registerResume(pi: ExtensionAPI, env: Record<string, string | undefined> = process.env) {
	if ((env.PLE_RESUME ?? 'on') === 'off') return;
	const max = Number(env.PLE_RESUME_MAX ?? 10);
	const waitMs = Number(env.PLE_RESUME_WAIT_MS ?? 5000);
	// PLE_REQUIRE_PAID=on (paid dev runs): a free-tier error means the wrong key,
	// so stop at once instead of waiting through the whole run.
	const requirePaid = env.PLE_REQUIRE_PAID === 'on';
	const maxRateWaits = Number(env.PLE_RESUME_RATE_MAX ?? 40);
	const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
	let used = 0;
	let rateWaits = 0;
	let busyInRow = 0;
	let lastError = '';

	pi.on('turn_end', (event) => {
		const m = (event as {message?: any}).message;
		if (m?.role === 'assistant') {
			lastError = m.stopReason === 'error' ? String(m.errorMessage ?? 'unknown error') : '';
			if (!lastError) busyInRow = 0;
		}
	});

	pi.on('agent_before_settle', async (event) => {
		if (event.outcome !== 'error' || !lastError) return;
		if (requirePaid && RATE.test(lastError) && FREE_TIER.test(lastError)) {
			console.error('PLE_RESUME free_tier_stop: the key is on the free tier, so this paid run was stopped');
			return;
		}
		if (quotaStop(lastError)) {
			console.error(`PLE_RESUME quota_stop ${JSON.stringify({used, max, error: lastError.slice(0, 200)})}`);
			return;
		}
		if (RATE.test(lastError) && rateWaits < maxRateWaits) {
			rateWaits += 1;
			const ms = resumeWait(lastError, rateWaits, waitMs);
			console.error(`PLE_RESUME rate_wait ${JSON.stringify({wait: rateWaits, max: maxRateWaits, ms})}`);
			await sleep(ms);
			const content = 'The model service was over its rate limit, so your last reply was not made. The wait is over. Continue the task from where you were: your next reply must call a tool.';
			return {entries: [{type: 'custom_message', customType: 'ple-resume', content, display: true}], continue: true};
		}
		if (OVERFLOW.test(lastError) || used >= max) {
			console.error(`PLE_RESUME gave_up ${JSON.stringify({used, max, error: lastError.slice(0, 200)})}`);
			return;
		}
		used += 1;
		busyInRow += 1;
		console.error(`PLE_RESUME ${JSON.stringify({attempt: used, max, error: lastError.slice(0, 200)})}`);
		await sleep(resumeWait(lastError, busyInRow, waitMs));
		const content =
			`Your last reply was cut off by a connection error and was lost (resume ${used} of ${max}). ` +
			`Nothing from it was saved. Long replies are the ones that get cut, so keep each tool call short: ` +
			`write big scripts or documents in several smaller files or appends (under about 80 lines each; build a long file with several appends), ` +
			`and save finished deliverables as soon as each one is ready. Continue the task from where you were: your next reply must call a tool.`;
		return {entries: [{type: 'custom_message', customType: 'ple-resume', content, display: true}], continue: true};
	});
}

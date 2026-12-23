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

export function registerResume(pi: ExtensionAPI, env: Record<string, string | undefined> = process.env) {
	if ((env.PLE_RESUME ?? 'on') === 'off') return;
	const max = Number(env.PLE_RESUME_MAX ?? 10);
	const waitMs = Number(env.PLE_RESUME_WAIT_MS ?? 5000);
	let used = 0;
	let lastError = '';

	pi.on('turn_end', (event) => {
		const m = (event as {message?: any}).message;
		if (m?.role === 'assistant') lastError = m.stopReason === 'error' ? String(m.errorMessage ?? 'unknown error') : '';
	});

	pi.on('agent_before_settle', async (event) => {
		if (event.outcome !== 'error' || !lastError) return;
		if (quotaStop(lastError)) {
			console.error(`PLE_RESUME quota_stop ${JSON.stringify({used, max, error: lastError.slice(0, 200)})}`);
			return;
		}
		if (OVERFLOW.test(lastError) || used >= max) {
			console.error(`PLE_RESUME gave_up ${JSON.stringify({used, max, error: lastError.slice(0, 200)})}`);
			return;
		}
		used += 1;
		console.error(`PLE_RESUME ${JSON.stringify({attempt: used, max, error: lastError.slice(0, 200)})}`);
		await new Promise((r) => setTimeout(r, waitMs));
		const content =
			`Your last reply was cut off by a connection error and was lost (resume ${used} of ${max}). ` +
			`Nothing from it was saved. Long replies are the ones that get cut, so keep each tool call short: ` +
			`write big scripts or documents in several smaller files or appends (under about 80 lines each; build a long file with several appends), ` +
			`and save finished deliverables as soon as each one is ready. Continue the task from where you were: your next reply must call a tool.`;
		return {entries: [{type: 'custom_message', customType: 'ple-resume', content, display: true}], continue: true};
	});
}

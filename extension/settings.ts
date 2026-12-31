// SPDX-License-Identifier: Apache-2.0
/**
 * All switches of the harness, in one place.
 *
 * The official runner sets no `PLE_` variable, so a submission runs with the
 * defaults below. The switches exist to measure what each part does.
 */
export type Env = Record<string, string | undefined>;

export interface Settings {
	/** Text copies of the project files and the list of them. Most other parts build on it. */
	inventory: boolean;
	/** Short documents in the prompt. */
	showDocuments: boolean;
	/** Binding sentences in the prompt. */
	showRules: boolean;
	/** Advice on missing records, comparisons, findings and signatures; signature check. */
	gaps: boolean;
	/** Advice on the least favourable case. */
	cases: boolean;
	/** The checklist and the checks when the model stops. */
	checklist: boolean;
	/** How often the model can be sent back, and once more if a file is missing. */
	sendBacks: number;
	/** Replies before the one reminder to write the checklist. */
	remindAt: number;
	/** Every project file is shown to the model or ruled out. */
	opened: boolean;
	/** Unseen files are handed over in one message, not only named. */
	handOver: boolean;
	/** Where the values in the deliverables come from. */
	valueSources: boolean;
	/** Contradictions between the deliverables. */
	consistency: boolean;
	/** Rules that the requirements register does not cite, and clauses that do not exist. */
	citations: boolean;
	/** A last reply written for the reader. */
	finalMessage: boolean;
	/** Faults reported right after a file is written. */
	writeCheck: boolean;
	/** One reminder to write a first draft early. */
	draftReminder: boolean;
	/** Rounds that improve the finished files, kept only if they hold up. Off unless asked for: see README. */
	improve: boolean;
	/** The check by the sources is written before the checker may see the work. */
	blindInspector: boolean;
	maxRounds: number;
	/** Every version goes to the run log at the end, so that each round can be graded. */
	keepVersions: boolean;
	/** One notice when most of the time or money is used. */
	wrapUp: boolean;
	/** Carry on after a lost reply or a rate limit. */
	resume: boolean;
	maxResumes: number;
	maxRateWaits: number;
	resumeWaitMs: number;
	/** Development: stop at once if the key turns out to be on the free tier. */
	requirePaid: boolean;
	/** Development: dollars a task may cost. wrap_up.ts tells the model in time. 0 is no limit. */
	budget: number;
	/** Dollars per million fresh input, cached input and output tokens. */
	price: number[];
	/** Set by harness.py from the evaluator's deadline. 0 if unknown. */
	minutes: number;
	/** Used for the draft reminder only when no deadline is known. */
	expectedSteps: number;
}

function count(value: string | undefined, fallback: number): number {
	const n = Number(value || NaN);
	return Number.isFinite(n) && n >= 0 ? n : fallback;
}

export function readSettings(env: Env = process.env): Settings {
	const on = (name: string) => (env[name] || 'on') !== 'off';
	return {
		inventory: on('PLE_INVENTORY'),
		showDocuments: on('PLE_SHOW'),
		showRules: on('PLE_SHOW_RULES'),
		gaps: on('PLE_GAPS'),
		cases: on('PLE_CASES'),
		checklist: on('PLE_CHECKLIST'),
		sendBacks: count(env.PLE_CHECKLIST_SENDBACKS, 2),
		remindAt: count(env.PLE_CHECKLIST_REMIND_AT, 12),
		opened: on('PLE_OPENED'),
		handOver: on('PLE_HAND'),
		valueSources: on('PLE_TRACE'),
		consistency: on('PLE_CONSIST'),
		citations: on('PLE_CITE'),
		finalMessage: on('PLE_FINAL'),
		writeCheck: on('PLE_WRITECHECK'),
		draftReminder: on('PLE_DRAFT'),
		improve: env.PLE_IMPROVE === 'on',
		blindInspector: on('PLE_BLIND'),
		maxRounds: count(env.PLE_IMPROVE_ROUNDS, 6),
		keepVersions: on('PLE_KEEP_VERSIONS'),
		wrapUp: on('PLE_WRAPUP'),
		resume: on('PLE_RESUME'),
		maxResumes: count(env.PLE_RESUME_MAX, 10),
		maxRateWaits: count(env.PLE_RESUME_RATE_MAX, 40),
		resumeWaitMs: count(env.PLE_RESUME_WAIT_MS, 5000),
		requirePaid: env.PLE_REQUIRE_PAID === 'on',
		budget: count(env.PLE_BUDGET_USD || env.PLE_MAX_COST_USD, 0),
		price: [0, 1, 2].map((i) => count(env.PLE_PRICE?.split(',')[i], 0)),
		minutes: count(env.PLE_AGENT_TIMEOUT_MINUTES, 0),
		expectedSteps: count(env.PLE_MAX_STEPS, 160) || 160,
	};
}

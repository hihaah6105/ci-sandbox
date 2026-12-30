// SPDX-License-Identifier: Apache-2.0
/** Contradictions between the deliverables, found by container/check_consistency.py. */
import {log, logFailure, runScript} from './bridge.ts';
import type {Task} from './task.ts';

export async function consistencyProblems(task: Task): Promise<string[]> {
	if (!task.settings.consistency) return [];
	try {
		const problems = await runScript<string[]>(task.relay, 'check_consistency', task.outputArguments());
		if (problems.length) log('PLE_CONSIST', problems);
		return problems;
	} catch (err) {
		logFailure('PLE_CONSIST', err);
		return [];
	}
}

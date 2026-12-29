/**
 * Two ways a model got past the ledger in trial 5: 344 rows with the same
 * made-up check and values, all "met"; then, asked for 5 missing rules, a new
 * ledger with only those 5. Rows are compared by the rule they quote, because
 * ids are reused.
 */
export type LedgerRow = Record<string, any>;

const text = (v: unknown): string => String(v ?? '').toLowerCase().replace(/[^a-z0-9.]+/g, ' ').trim();
const words = (v: unknown): Set<string> => new Set(text(v).split(' ').filter(Boolean));
const overlap = (a: Set<string>, b: Set<string>): number =>
	a.size && b.size ? [...a].filter((w) => b.has(w)).length / Math.min(a.size, b.size) : 0;

const SAME_LIMIT = 6; // rows with one limit and one actual, whose quotes do not hold the limit
const SAME_CHECK = 10; // met rows without a limit, with one check and one actual
const SAME_REASON = 25; // rows set aside for one reason, as for "dismissed" lines

/** Indexes of rows that carry copied values instead of the rule they quote. */
export function fillerRows(rules: LedgerRow[]): Set<number> {
	const groups = new Map<string, number[]>();
	const claims = rules.map((r) => (text(r.status) === 'met' ? [r.check, r.limit?.op, r.limit?.value, r.actual].map(text).join('|') : ''));
	rules.forEach((r, i) => {
		const status = text(r.status);
		let key: string | undefined;
		if (status === 'not_applicable' || status === 'not applicable') key = `reason|${text(r.reason)}`;
		else if (status !== 'met') return;
		else if (r.limit && r.limit.value !== undefined && r.limit.value !== null) {
			// The rule's own number stands in its quote; a copied one does not.
			const value = text(r.limit.value).replace(/^0+(?=\d)/, '');
			const numbers = text(String(r.quote ?? '').replace(/(\d),(?=\d{3})/g, '$1')).split(' ').map((w) => w.replace(/\.$/, ''));
			if (numbers.some((w) => w === value || (w !== '' && value !== '' && Number(w) === Number(value)))) return;
			key = `limit|${text(r.limit.op)}|${value}|${text(r.actual)}`;
		} else key = `check|${text(r.check)}|${text(r.actual)}`;
		groups.set(key, [...(groups.get(key) ?? []), i]);
	});
	const out = new Set<number>();
	for (const [key, rows] of groups) {
		const most = key.startsWith('limit') ? SAME_LIMIT : key.startsWith('check') ? SAME_CHECK : SAME_REASON + 1;
		if (rows.length >= most && new Set(rows.map((i) => text(rules[i].quote))).size > 1) rows.forEach((i) => out.add(i));
	}
	// Trial 5: 5 of 344 copied rows quoted a sentence that happened to hold the copied number.
	const copied = new Map<string, number>();
	for (const i of out) if (claims[i]) copied.set(claims[i], (copied.get(claims[i]) ?? 0) + 1);
	claims.forEach((c, i) => {
		if (c && (copied.get(c) ?? 0) >= SAME_LIMIT) out.add(i);
	});
	return out;
}

/** Earlier rows that the ledger no longer has, however long it is now, ready to be put back. */
export function lostRows(kept: LedgerRow[], now: LedgerRow[]): LedgerRow[] {
	const quotes = now.map((r) => text(r.quote));
	const byId = new Map(now.map((r) => [String(r.id ?? ''), words(r.quote)]));
	const lost = kept.filter((r) => {
		const old = text(r.quote);
		// the same quote, or one made longer or shorter, is still there
		if (quotes.some((q) => q === old || (Math.min(q.length, old.length) >= 12 && (q.includes(old) || old.includes(q))))) return false;
		const same = byId.get(String(r.id ?? ''));
		return !(same && overlap(same, words(r.quote)) >= 0.5); // a corrected quote is not a loss
	});
	const ids = new Set(now.map((r) => String(r.id ?? '')));
	return lost.map((r) => {
		let id = String(r.id ?? 'R');
		while (ids.has(id)) id += 'b';
		ids.add(id);
		return {...r, id};
	});
}

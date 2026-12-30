// Value sources (trace.ts) and rule sentences in the prompt (rules.ts), on made-up documents.
// Run from the repo root:  node --experimental-strip-types tests/trace_scenarios.mjs
import {execSync} from 'node:child_process';
import {copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const R = path.join(path.dirname(fileURLToPath(import.meta.url)), '..') + '/';
const {Numbers, valueProblems} = await import(R + 'trace.ts');
const {showRules} = await import(R + 'rules.ts');
const {registerChecklist} = await import(R + 'checklist.ts');
let failed = 0;
const ok = (name, cond, info = '') => { failed += !cond; console.log((cond ? 'PASS ' : 'FAIL ') + name + (cond ? '' : `\n     -> ${JSON.stringify(info).slice(0, 900)}`)); };
const relay = async (route, body) => {
  if (route === 'exec') { try { return {output: execSync(body.command, {shell: '/bin/bash', encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe']})}; } catch (e) { return {output: (e.stdout ?? '') + (e.stderr ?? '')}; } }
  return {content_b64: readFileSync(body.path).toString('base64')};
};
const base = mkdtempSync(path.join(tmpdir(), 'ple-trace-'));
const N = '/tmp/ple_notes';
rmSync(N, {recursive: true, force: true}); mkdirSync(N + '/text/h', {recursive: true}); mkdirSync(N + '/text/admin', {recursive: true});
copyFileSync(R + 'convert.py', '/tmp/ple_convert.py');
const doc = (f, t) => writeFileSync(`${N}/text/${f}.txt`, t);
doc('h/Drainage_Study_Accepted.pdf', 'The accepted peak inflow is 1,240 cfs. Crest length 118.5 ft. The spillway shall pass the peak inflow with at least 2.0 ft of freeboard.\nThe crest is grey.');
doc('h/inflow_calc_draft.xlsx', 'case | cfs\nPMF trial | 1385\n');
doc('admin/Permit_Letter.docx', 'Work must not start before 15 April.');
writeFileSync(N + '/inventory.json', JSON.stringify([{path: 'h/Drainage_Study_Accepted.pdf', bytes: 9}, {path: 'h/inflow_calc_draft.xlsx', bytes: 9}, {path: 'admin/Permit_Letter.docx', bytes: 9}]));
const memo = base + '/memo.md';
const check = async (text, n = new Numbers()) => { writeFileSync(memo, text); return (await valueProblems(relay, [memo], n)).join('\n'); };

let r = await check('The accepted Drainage Study gives a peak inflow of 1,385 cfs.');
ok('1 a value credited to the wrong document is found, with the file that holds it', /1,385: credited to h\/Drainage_Study_Accepted\.pdf, found only in h\/inflow_calc_draft\.xlsx/.test(r), r);
r = await check('The accepted Drainage Study gives a peak inflow of 1,240 cfs and a crest of 118.5 ft.\nThe crest is 119 ft in the accepted drainage study, rounded.');
ok('2 right values and a rounded one are not', r === '', r);
r = await check('The draft file inflow_calc_draft.xlsx has 1385 cfs, which is not used.');
ok('3 nor is a value credited to the file that holds it', r === '', r);
let n = new Numbers(); n.input('elev = 4217.6; flow = 1240'); n.output('capacity 987.4');
r = await check('The site is at elevation 4217.6 ft. The outlet passes 987.4 cfs. Figure 211 and Section 4.12 apply, dated 2024.', n);
ok('4 a typed value with no source is listed; a tool result, a figure number and a year are not', /1 value\(s\) you typed/.test(r) && /4217\.6/.test(r) && !/987|211:|2024:/.test(r), r);
r = await check('We assume a site elevation of 4217.6 ft.', n);
ok('5 a stated assumption is fine', r === '', r);
n = new Numbers(); n.output('head 33.25'); n.input('head = 33.25');
r = await check('The head there is 33.25 ft.', n);
ok('6 a value typed after a tool showed it has a source', r === '', r);
execSync(`python3 -c "import docx; d=docx.Document(); d.add_paragraph('The accepted Drainage Study gives 1,385 cfs.'); d.save('${base}/memo.docx')"`);
ok('7 Word files are read too', /1,385/.test((await valueProblems(relay, [base + '/memo.docx'], new Numbers())).join()));
ok('8 a missing file is no problem here', (await valueProblems(relay, [base + '/none.docx'], new Numbers())).length === 0);
doc('h/Probable_Flood_Routing_Memo.pdf', 'Routed peak 2,310 cfs.');
r = await check('The PFR memo gives an inflow of 1,385 cfs.');
ok('8a a document named by its initials is recognised', /credited to h\/Probable_Flood_Routing_Memo/.test(r), r);
r = await check('The PVC pipe has 1,385 lb of load.\nThe PFR memo gives 2,310 cfs.');
ok('8b other initials, and a right value, are not flagged', r === '', r);
n = new Numbers(); n.input('4217.6');
r = [await check('The site is at elevation 4217.6 ft.', n), await check('The site is at elevation 4217.6 ft.', n)];
execSync(`cp /tmp/ple_convert.py ${N}/see.py; python3 ${N}/see.py text ${memo}`);
r.push(await check('The site is at elevation 4217.6 ft.', n));
ok('8c reading the deliverable does not make it a source for itself', r.every((x) => /4217\.6/.test(x)), r);

const env = () => ({PLE_STATE_DIR: mkdtempSync(path.join(base, 's'))});
let p = await showRules(relay, env(), ['admin/Permit_Letter.docx']);
doc('h/Site_Plan.pdf', 'The operator shall keep a signed log at the gate house.');
ok('8d a rule without a number is shown when there is room', /signed log/.test(await showRules(relay, env(), [])));
ok('9 rule sentences are in the prompt with their document', /\[h\/Drainage_Study_Accepted\.pdf\]\n- The spillway shall pass the peak inflow with at least 2\.0 ft/.test(p) && !/grey|15 April/.test(p), p);
doc('h/Huge_Spec.pdf', Array.from({length: 900}, (_, i) => `Item ${i} shall be at least ${i + 3} mm thick when placed near the wall of the basin.`).join('\n'));
p = await showRules(relay, env(), []);
ok('10 one long specification does not push out the others, and the limit holds', p.length < 46_000 && /at least 2\.0 ft/.test(p) && /15 April/.test(p) && /more did not fit/.test(p), p.length);
ok('11 PLE_SHOW_RULES=off adds nothing', (await showRules(relay, {...env(), PLE_SHOW_RULES: 'off'}, [])) === '');

// Through the stop check.
const h = {}; registerChecklist({on: (k, f) => (h[k] ??= []).push(f)}, relay, base, env());
const fire = async (k, ev) => { let x; for (const f of h[k] ?? []) x = (await f(ev)) ?? x; return JSON.stringify(x ?? ''); };
rmSync(memo, {force: true});
await fire('before_agent_start', {prompt: `Write the memo ${memo}`, systemPromptOptions: {}});
writeFileSync(memo, 'The accepted Drainage Study gives a peak inflow of 1,385 cfs. ' + 'The basin drains to the east side of the site. '.repeat(12));
const list = (o = {}) => writeFileSync(N + '/checklist.json', JSON.stringify({items: [{id: 'C1', kind: 'write', quote: `Write the memo ${memo}`, target: memo, status: 'done', evidence: 'memo', ...o}]}));
list();
r = await fire('agent_before_settle', {outcome: 'completed'});
ok('12 the first stop sends the wrong credit back', /Value source/.test(r) && /1,385/.test(r), r);
list({quote: 'something the task never said at all here'});
r = await fire('agent_before_settle', {outcome: 'completed'});
ok('13 the second does not repeat it, and checklist wording alone is no reason to go on; no self-audit', /final message/.test(r) && !/Value source|quote is not/.test(r), r);
r = [await check('The Permit Letter gives 1,240 cfs.')].join();
ok('14 a value held by an accepted file is listed without the draft mark, so it causes no round alone', /^Value source: 1 value/.test(r), r);
rmSync(base, {recursive: true});
process.exit(failed ? 1 : 0);

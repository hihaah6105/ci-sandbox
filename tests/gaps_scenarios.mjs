// Missing files, signatures (gaps.ts) and handing over unseen files (opened.ts, checklist.ts).
// Run from the repo root:  node --experimental-strip-types tests/gaps_scenarios.mjs
import {execSync} from 'node:child_process';
import {copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const R = path.join(path.dirname(fileURLToPath(import.meta.url)), '..') + '/';
const {gapsText, signProblems} = await import(R + 'gaps.ts');
const {handOver} = await import(R + 'opened.ts');
const {registerChecklist} = await import(R + 'checklist.ts');
const {FIND_RULES} = await import(R + 'rules.ts');
const {save} = await import(R + 'state.ts');
let failed = 0;
const ok = (name, cond, info = '') => { failed += !cond; console.log((cond ? 'PASS ' : 'FAIL ') + name + (cond ? '' : `\n     -> ${JSON.stringify(info).slice(0, 900)}`)); };
const relay = async (route, body) => {
  if (route === 'exec') { try { return {output: execSync(body.command, {shell: '/bin/bash', encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe']})}; } catch (e) { return {output: (e.stdout ?? '') + (e.stderr ?? '')}; } }
  return {content_b64: readFileSync(body.path).toString('base64')};
};
const N = '/tmp/ple_notes', base = mkdtempSync(path.join(tmpdir(), 'ple-gaps-'));
rmSync(N, {recursive: true, force: true}); mkdirSync(N + '/text/d', {recursive: true});
copyFileSync(R + 'convert.py', '/tmp/ple_convert.py');
const files = {
  'd/plan.pdf': 'The operator shall sign the log every day.\nLogs are in Run_Log_07.csv and the sheet Calib-12.pdf. See d/plan.pdf, version 2.1.pdf and Letter 4.docx.\nThe crew shall keep the\n[page 2]\n[drawing on this page]\nvalve closed for at least 30 minutes after the test.',
  'd/Run-Log 07.csv': 'a,b\n' + '1,2\n'.repeat(2000), 'd/Letter 4.docx': 'Short letter about the valve. ' + 'More words here. '.repeat(30)};
const rows = Object.entries(files).map(([p, t]) => { writeFileSync(`${N}/text/${p}.txt`, t); return {path: p, bytes: 9, chars: t.length}; });
writeFileSync(N + '/inventory.json', JSON.stringify(rows));

let r = await gapsText(relay, {}, 'Write Calib-12.pdf');
ok('0 the task\'s own files are not missing', !/does not hold/.test(r), r.slice(-300));
r = await gapsText(relay, {});
ok('1 a named file that is absent is listed, a present or renamed one is not', /Calib-12\.pdf \(named in d\/plan\.pdf\)/.test(r) && !/- (Run_Log|d\/plan|2\.1|Letter)/.test(r.split('does not hold')[1]), r.split('does not hold')[1]);
ok('2 PLE_GAPS=off adds nothing', (await gapsText(relay, {PLE_GAPS: 'off'})) === '');
writeFileSync(base + '/f.py', FIND_RULES); execSync(`python3 ${base}/f.py`);
r = readFileSync(N + '/rule_lines.tsv', 'utf8');
ok('3 a rule that runs over a page break stays whole', /shall keep the valve closed for at least 30 minutes/.test(r), r);

const sign = async (t) => { writeFileSync(base + '/m.md', t); return (await signProblems(relay, [base + '/m.md'])).join(); };
ok('4 a typed signature is found', /\/s\/ J\. Doe/.test(await sign('Checked by: /s/ J. Doe, PE')) && /concurred/.test(await sign('J. Doe reviewed and concurred on 3 May.')) && /Signature check/.test(await sign('Signature: Jane Doe')));
r = await sign('Signature: ____________\nSignature: pending\n| Signature | |\nThe memo must be reviewed and approved before use.\nSignature: [open]');
ok('5 an open line is not', r === '', r);

const h = await handOver(relay, rows);
ok('6 unseen files come in one message, a table is cut and says so', h.given.length === 3 && /Short letter/.test(h.text) && /first 2500 of \d+ characters/.test(h.text) && h.text.length < 6000, h.text.length);

const start = (extra = {}) => { const k = {}; const e = {PLE_STATE_DIR: mkdtempSync(path.join(base, 's')), ...extra}; save(e, 'inventory.json', rows); registerChecklist({on: (n, f) => (k[n] ??= []).push(f)}, relay, base, e); return async (n, ev) => { let x; for (const f of k[n] ?? []) x = (await f(ev)) ?? x; return JSON.stringify(x ?? ''); }; };
let fire = start();
await fire('before_agent_start', {prompt: `Put your report in ${base}/output/.`, systemPromptOptions: {}});
await fire('tool_result', {toolName: 'bash', input: {command: "grep -n x 'd/Letter 4.docx' > /tmp/x.txt"}, content: []});
ok('7 looking at files is no draft', (await fire('turn_end', {})) === '""');
await fire('tool_result', {toolName: 'write', input: {path: N + '/checklist.json', content: '{"target": "output/report.docx"}'}, content: []});
await fire('tool_result', {toolName: 'bash', input: {command: "cat > /tmp/ple_notes/checklist.json <<'E'\n{\"target\": \"output/report.docx\"}\nE\npython3 x.py"}, content: []});
ok('7a nor is the checklist that names the future file', (await fire('turn_end', {})) === '""');
await fire('tool_result', {toolName: 'bash', input: {command: "python3 - <<'E'\nd.save('output/report.docx')\nE"}, content: []});
r = await fire('turn_end', {});
ok('8 a new document is, also when the task names only a folder', /Calib-12/.test(r), r);
r = await fire('agent_before_settle', {outcome: 'completed'});
ok('9 files that were handed over are not asked for again', !/never shown/.test(r), r);
fire = start();
await fire('before_agent_start', {prompt: `Write ${base}/output/a.md`, systemPromptOptions: {}});
r = await fire('agent_before_settle', {outcome: 'completed'});
ok('10 at the first stop they come at the end of the list of problems', /end of this message/.test(r) && r.indexOf('Short letter') > r.indexOf('does not exist'), r);
fire = start({PLE_HAND: 'off'});
await fire('before_agent_start', {prompt: `Write ${base}/output/a.md`, systemPromptOptions: {}});
r = await fire('agent_before_settle', {outcome: 'completed'});
ok('11 PLE_HAND=off lists the names instead', !/Short letter/.test(r) && /Letter 4\.docx/.test(r), r);
rmSync(base, {recursive: true});
process.exit(failed ? 1 : 0);

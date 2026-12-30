// Stated limits (limits.ts), on made-up files.
// Run from the repo root:  node --experimental-strip-types tests/limits_scenarios.mjs
import {execSync} from 'node:child_process';
import {copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const R = path.join(path.dirname(fileURLToPath(import.meta.url)), '..') + '/';
const {OwnFailures, limitProblems} = await import(R + 'limits.ts');
const {registerChecklist} = await import(R + 'checklist.ts');
let failed = 0;
const ok = (name, cond, info = '') => { failed += !cond; console.log((cond ? 'PASS ' : 'FAIL ') + name + (cond ? '' : `\n     -> ${JSON.stringify(info).slice(0, 900)}`)); };
const relay = async (route, body) => {
  if (route === 'exec') { try { return {output: execSync(body.command, {shell: '/bin/bash', encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe']})}; } catch (e) { return {output: (e.stdout ?? '') + (e.stderr ?? '')}; } }
  return {content_b64: readFileSync(body.path).toString('base64')};
};
const base = mkdtempSync(path.join(tmpdir(), 'ple-limits-'));
const N = '/tmp/ple_notes';
rmSync(N, {recursive: true, force: true}); mkdirSync(N, {recursive: true});
copyFileSync(R + 'convert.py', '/tmp/ple_convert.py');
let i = 0;
const check = async (text, ext = 'csv', own = new OwnFailures()) => { const f = `${base}/t${i++}.${ext}`; writeFileSync(f, text); return (await limitProblems(relay, [f], own)).join('\n'); };

let r = await check('Case,Demand,Capacity\nNormal,80 kip,100 kip\nHigh water,"1,120 kip","1,000 kip"\n');
ok('1 demand above capacity is found, the row that passes is not', /1 row/.test(r) && /High water/.test(r) && !/Normal/.test(r), r);
r = await check('Case,Provided,Required\nNormal,2.4 ft,2.0 ft\nBlocked gate,1.3 ft,2.0 ft\n');
ok('2 so is provided below required', /1 row/.test(r) && /Blocked gate/.test(r), r);
r = await check('Item,Provided,Required\nSettlement max,0.6 in,1.0 in\nVelocity,4 ft/s,<= 10 ft/s\nBars,1.2 in2,1.2 in2\n');
ok('3 an upper limit in a "required" column and an equal value are fine', r === '', r);
r = await check('Member,Utilization\nB1,0.93\nB2,1.04\nB3,104%\n');
ok('4 a ratio above 1 is found', /2 row/.test(r) && !/B1/.test(r), r);
r = await check('Option,Demand,Capacity,Status\nExisting wall,120,100,FAIL\nOption A (rejected),130,100,FAIL\nSelected wall,90,100,PASS\n');
ok('5 a rejected option and an existing condition may fail', r === '', r);
r = await check('# Memo\n\n| Check | Result | Status |\n|---|---|---|\n| Sliding | 1.31 | FAIL |\n| Bearing | 2.9 | OK |\n', 'md');
ok('6 a status in a Markdown table counts', /1 row/.test(r) && /Sliding/.test(r), r);
execSync(`python3 -c "import docx; d=docx.Document(); t=d.add_table(rows=2, cols=3); [setattr(t.cell(a,b),'text',v) for a,row in enumerate([['Case','Demand','Capacity'],['Flood','12.5','10.0']]) for b,v in enumerate(row)]; d.save('${base}/m.docx')"`);
r = (await limitProblems(relay, [base + '/m.docx'], new OwnFailures())).join();
ok('7 so does a Word table', /Flood/.test(r), r);
r = await check('Tag,Load,Max load,Design,Room\nA,5,4,9,2\nB,x,y,z,1\n');
ok('8 columns without one clear pair are left alone, and bad cells do not crash it', !/failed/.test(r), r);

let o = new OwnFailures();
o.add('cd /w && python3 calc.py', 'low tailwater: FS 1.62 PASS\nhigh tailwater: FS 1.21 < 1.5 FAIL\n0 failed\nPASS/FAIL summary');
ok('9 a failure in the model\'s own output is kept, a summary is not', o.list().length === 1 && /high tailwater/.test(o.list()[0].line), o.list());
o.add('python3 other.py', 'all fine');
ok('10 another script does not clear it', o.list().length === 1);
o.add('python3 calc.py', 'high tailwater: FS 1.55 PASS');
ok('11 a new run that passes does', o.list().length === 0);
o.add("python3 - <<'EOF'\nprint(1)\nEOF", 'gate blocked: 1.2 ft FAIL');
o.add("python3 -c 'print(2)'", 'x = 2');
ok('11a a script typed into the command counts, and one without verdicts does not clear it', o.list().length === 1, o.list());
o.add("cat > /tmp/a.txt <<'EOF'\nFAIL\nEOF", 'FAIL');
o.add("python3 - <<'EOF'\nprint(1)\nEOF", 'gate blocked: 2.2 ft PASS');
ok('11b one that passes does', o.list().length === 0, o.list());

o = new OwnFailures(); o.add('python3 calc.py', 'high tailwater freeboard 1.2 ft FAIL\nblocked gate freeboard 0.4 ft FAIL');
r = await check('With the high tailwater the freeboard is 1.2 ft, which does not meet the limit.', 'md', o);
ok('11c a failure that the memo reports is not raised, one it leaves out is', /blocked gate/.test(r) && !/high tailwater/.test(r), r);

const h = {}; registerChecklist({on: (k, f) => (h[k] ??= []).push(f)}, relay, base, {PLE_STATE_DIR: mkdtempSync(path.join(base, 's'))});
const fire = async (k, ev) => { let x; for (const f of h[k] ?? []) x = (await f(ev)) ?? x; return JSON.stringify(x ?? ''); };
const memo = base + '/memo.md', prompt = `Write the memo ${memo}`;
await fire('before_agent_start', {prompt, systemPromptOptions: {}});
await fire('tool_result', {toolName: 'bash', input: {command: 'python3 calc.py'}, content: [{type: 'text', text: 'high tailwater: FAIL'}]});
writeFileSync(memo, 'The new wall is safe in every case that we looked at for this site. '.repeat(12));
writeFileSync(N + '/checklist.json', JSON.stringify({items: [{id: 'C1', kind: 'write', quote: prompt, target: memo, status: 'done', evidence: 'memo'}]}));
r = await fire('agent_before_settle', {outcome: 'completed'});
ok('12 a script line alone is no reason for another round', !/Limit check/.test(r), r);
const h2 = {}; registerChecklist({on: (k, f) => (h2[k] ??= []).push(f)}, relay, base, {PLE_STATE_DIR: mkdtempSync(path.join(base, 's'))});
const fire2 = async (k, ev) => { let x; for (const f of h2[k] ?? []) x = (await f(ev)) ?? x; return JSON.stringify(x ?? ''); };
await fire2('before_agent_start', {prompt, systemPromptOptions: {}});
await fire2('tool_result', {toolName: 'bash', input: {command: 'python3 calc.py'}, content: [{type: 'text', text: 'high tailwater: FAIL'}]});
writeFileSync(memo + '.csv', 'Case,Demand,Capacity\nHigh water,120 kip,100 kip\n');
writeFileSync(N + '/checklist.json', JSON.stringify({items: [{id: 'C1', kind: 'write', quote: prompt, target: memo + '.csv', status: 'done', evidence: 'x'}]}));
r = await fire2('agent_before_settle', {outcome: 'completed'});
ok('13 a row that breaks its own limit is, and the script line comes along', /High water/.test(r) && /high tailwater/.test(r), r);
rmSync(base, {recursive: true});
process.exit(failed ? 1 : 0);

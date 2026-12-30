// Rung 6 scenarios: the rule ledger, on made-up documents and deliverables.
// Run from the repo root:  node --experimental-strip-types tests/ledger_scenarios.mjs
// Needs python3 with python-docx, openpyxl and pymupdf. No model, no network.
import {execSync} from 'node:child_process';
import {mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const R = path.join(path.dirname(fileURLToPath(import.meta.url)), '..') + '/';
const {LEDGER, ledgerChecker, notesSaver, proofProblems, runProof} = await import(R + 'ledger.ts');
const {registerChecklist} = await import(R + 'checklist.ts');

let execs = 0;
const relay = async (route, body) => {
  if (route === 'exec') { execs++; try { return {output: execSync(body.command, {shell: '/bin/bash', encoding: 'utf8', maxBuffer: 1e8, stdio: ['ignore', 'pipe', 'pipe']})}; } catch (e) { return {output: (e.stdout ?? '') + (e.stderr ?? '')}; } }
  if (route === 'read_file') return {content_b64: readFileSync(body.path).toString('base64')};
  if (route === 'write_file') { mkdirSync(path.dirname(body.path), {recursive: true}); writeFileSync(body.path, Buffer.from(body.content_b64, 'base64')); return {}; }
  throw new Error('route ' + route);
};
let failed = 0, passed = 0;
const ok = (name, cond, info = '') => { cond ? passed++ : failed++; console.log((cond ? 'PASS ' : 'FAIL ') + name + (cond ? '' : `\n     -> ${JSON.stringify(info).slice(0, 700)}`)); };
const BASE = mkdtempSync(path.join(tmpdir(), 'ple-ledger-'));
const NOTES = '/tmp/ple_notes';
const ON = {PLE_LEDGER_COLUMNS: 'off', PLE_LEDGER: 'on', PLE_LEDGER_ROUNDS: '99'};
const DOCS = {
  'specs/23_25_16_Cleaning.pdf': 'Section 3.2.1 Flushing velocity shall be at least 5 fps in every circuit.',
  'site/SI-04_Site_Instruction.docx': 'Paragraph 2. The hold time shall not exceed 336 hours before rinsing starts.',
  'site/Discharge_Permit.txt': 'Condition 7. Discharge to sewer must not exceed 50 gpm at any time.',
};
const rule = (o) => ({id: 'R1', source: '23_25_16_Cleaning.pdf', clause: '3.2.1', quote: 'Flushing velocity shall be at least 5 fps in every circuit', applies_to: ['C1', 'C2'], limit: {op: '>=', value: 5}, actual: 5.4, check: 'v = 0.4085 Q / d^2', status: 'met', ...o});
const HOLD = rule({id: 'R2', source: 'SI-04_Site_Instruction.docx', clause: 'Paragraph 2', quote: 'The hold time shall not exceed 336 hours', applies_to: 'all', limit: {op: '<=', value: 336}, actual: 300});
const FLOW = rule({id: 'R3', source: 'Discharge_Permit.txt', clause: 'Condition 7', quote: 'Discharge to sewer must not exceed 50 gpm', applies_to: 'all', limit: {op: '<=', value: 50}, actual: 45});
const GOOD = 'item,value,source\nC1,5.4 fps,23 25 16 s3.2.1\nC1,5.4 fps,23 25 16 § 3.2.1\nC2,5.6 fps,23 25 16 § 3.2.1\nall,300 h,SI-04 para 2\nall,45 gpm,Discharge Permit condition 7\n';
let n = 0;
const task = (files, rules, docs = DOCS) => {
  const wd = `${BASE}/t${++n}`;
  rmSync(NOTES, {recursive: true, force: true});
  mkdirSync(NOTES, {recursive: true});
  const put = (p, c) => { mkdirSync(path.dirname(p), {recursive: true}); writeFileSync(p, c); };
  mkdirSync(wd + '/output', {recursive: true});
  for (const [f, c] of Object.entries(files)) put(`${wd}/output/${f}`, c);
  for (const [f, c] of Object.entries(docs)) put(`${NOTES}/text/${f}.txt`, c);
  if (rules) put(LEDGER, typeof rules === 'string' ? rules : JSON.stringify({rules}));
  return wd;
};
const run = async (files, rules, docs) => (await ledgerChecker(relay, task(files, rules, docs), ON)()).join('\n');
const py = (code) => execSync('python3 -', {input: code, encoding: 'utf8'});

console.log('== A. Switch');
{
  const wd = task({'r.csv': GOOD}, undefined);
  execs = 0;
  ok('A1 off by default: no command is run and nothing is reported', (await ledgerChecker(relay, wd, {})()).length === 0 && execs === 0);
  ok('A2 on: a missing ledger is reported', /no rule ledger/.test((await ledgerChecker(relay, wd, ON)()).join()));
}
console.log('== B. Met and cited');
let p = await run({'r.csv': GOOD}, [rule(), HOLD, FLOW]);
ok('B1 every rule met and cited: nothing reported', p === '', p);
p = await run({'r.csv': 'item,value\nC1,5.4 fps\nC2,5.6 fps\n'}, [rule(), HOLD, FLOW]);
ok('B2 right values without sources: all three uncited', /3 rule\(s\) are met but no deliverable names/.test(p), p);
p = await run({'r.csv': GOOD.replaceAll(/§ 3.2.1|s3.2.1/g, '')}, [rule(), HOLD, FLOW]);
ok('B3 document without clause', /R1.*23_25_16_Cleaning.pdf, 3.2.1/.test(p) && /without their clause/.test(p), p);
p = await run({'r.csv': GOOD.replace(/C2,.*\n/, '')}, [rule(), HOLD, FLOW]);
ok('B4 item not named beside the source', /not beside these items.*C2\)/.test(p), p);
p = await run({'r.csv': GOOD}, [rule({actual: 4.1}), HOLD, FLOW]);
ok('B5 marked met, own number breaks the limit', /actual 4.1 is not >= 5/.test(p), p);
p = await run({'r.csv': GOOD}, [rule({limit: {op: '>=', value: '5 fps'}, actual: '5.4 fps'}), HOLD, FLOW]);
ok('B6 numbers written with units are read', p === '', p);
p = await run({'r.csv': GOOD}, [rule({actual: undefined}), HOLD, FLOW]);
ok('B7 numeric rule with no actual value', /needs limit op/.test(p), p);
p = await run({'r.csv': GOOD.replace('SI-04', 'SI-041')}, [rule(), HOLD, FLOW]);
ok('B8 SI-041 is not a citation of SI-04', /no deliverable names.*R2/.test(p), p);
p = await run({'r.csv': GOOD.replaceAll('3.2.1', '3.2.10')}, [rule(), HOLD, FLOW]);
ok('B9 clause 3.2.10 is not clause 3.2.1', /without their clause.*R1/.test(p), p);
p = await run({'r.csv': GOOD.replace('§ 3.2.1', '').replace('s3.2.1', '').replace('§ 3.2.1', '')}, [rule({clause: '16'}), HOLD, FLOW]);
ok('B10 the number inside the document name does not count as the clause', /without their clause.*R1/.test(p), p);
for (const [file, cite, other] of [['NSA-WR_EDS-26_design_standard_rev4.pdf', 'EDS-26 § 3.2.1', 'EDS-27 § 3.2.1'], ['40_CFR_122_Permit_Programs_2024.pdf', '40 CFR 122 § 3.2.1', '40 CFR 123 § 3.2.1'], ['29_CFR_1910.1200_Hazards.pdf', '29 CFR 1910.1200 s 3.2.1', '29 CFR 1910.95 s 3.2.1'], ['Basis_of_Design_Rev2.docx', 'Basis of Design § 3.2.1', 'Design Rev2 § 3.2.1'], ['PS-101_Rev2.pdf', 'PS-101 § 3.2.1', 'PS-102 § 3.2.1'], ['VE-12_Valves.pdf', 'VE-12 § 3.2.1', 'VE-13 § 3.2.1'], ['E-601_One_Line.pdf', 'E601 note 3.2.1', 'E-602 note 3.2.1']]) {
  const one = [rule({source: file, applies_to: 'all'})], docs = {[file]: DOCS['specs/23_25_16_Cleaning.pdf']};
  p = await run({'r.csv': `a,b\nC1,${cite}\n`}, one, docs);
  const q = await run({'r.csv': `a,b\nC1,${other}\n`}, one, docs);
  ok(`B11 "${cite}" cites ${file}, "${other}" does not`, p === '' && /no deliverable names/.test(q), [p, q]);
}
p = await run({'r.csv': GOOD.replaceAll('3.2.1', '3-2.7')}, [rule({clause: 'Para. 3-2.7'}), HOLD, FLOW]);
ok('B12 a hyphenated clause number is matched whole', p === '', p);
p = await run({'r.csv': GOOD.replaceAll('3.2.1', '3-2.9')}, [rule({clause: 'Para. 3-2.7'}), HOLD, FLOW]);
ok('B13 3-2.9 is not 3-2.7', /without their clause.*R1/.test(p), p);
p = await run({'r.csv': GOOD}, [rule({source: 'Discharge_Permit.txt / 23_25_16_Cleaning.pdf'}), HOLD, FLOW]);
ok('B14 a source that names two documents', p === '', p);
p = await run({'r.csv': GOOD}, [rule({source: 'SI-04_Site_Instruction.docx / 23_25_99_Other.pdf'}), HOLD, FLOW]);
ok('B15 and it still needs a citation beside the items', /R1/.test(p), p);
p = await run({'r.csv': GOOD}, [rule({clause: '3.2'}), HOLD, FLOW]);
ok('B16 citing 3.2.1 for clause 3.2 counts', p === '', p);
console.log('== C. Status and wording');
p = await run({'r.csv': GOOD}, [rule({status: 'open'}), rule({...HOLD, status: 'not_met', reason: 'the tank is too small for it'}), FLOW]);
ok('C1 open and not met are reported', /1 rule\(s\) are still open/.test(p) && /1 rule\(s\) are not met/.test(p), p);
p = await run({'r.csv': GOOD}, [rule(), HOLD, rule({...FLOW, status: 'not_applicable', reason: ''})]);
ok('C2 not_applicable needs a reason', /R3 \(not_applicable needs a real reason/.test(p), p);
p = await run({'r.csv': GOOD}, [rule({quote: 'All pipework shall be painted blue before testing begins'}), HOLD, FLOW]);
ok('C3 invented quote', /quote that is not in the document.*R1/.test(p), p);
p = await run({'r.csv': GOOD}, [rule(), HOLD, rule({...FLOW, id: 'R2'})]);
ok('C4 id used twice', /R2 \(id missing or used twice/.test(p), p);
p = await run({'r.csv': GOOD}, '{"rules": [');
ok('C5 broken JSON', /not valid JSON/.test(p), p);
p = await run({'r.csv': GOOD}, [rule()]);
ok('C6 documents with binding rules but no row', /2 of the 3 current documents.*SI-04/.test(p), p);
p = await run({'r.csv': GOOD}, [rule(), HOLD, FLOW], {...DOCS, 'old/SI-01_SUPERSEDED.pdf': 'Pumps shall stop.', 'old/SI-02_VOID.pdf': 'Pumps shall start.'});
ok('C7 superseded documents need no row', p === '', p);
console.log('== D. File types');
{
  const rows = GOOD.trim().split('\n').map((l) => l.split(','));
  const make = async (name, code) => {
    const wd = task({}, [rule(), HOLD, FLOW]);
    py(`rows=${JSON.stringify(rows)}\nout=${JSON.stringify(wd + '/output/' + name)}\n${code}`);
    const got = (await ledgerChecker(relay, wd, ON)()).join('\n');
    ok(`D ${name} is read`, got === '', got);
  };
  await make('a.xlsx', 'import openpyxl\nw=openpyxl.Workbook()\nfor r in rows: w.active.append(r)\nw.save(out)');
  await make('table.docx', 'import docx\nd=docx.Document();t=d.add_table(rows=0,cols=3)\nfor r in rows:\n  c=t.add_row().cells\n  for i,v in enumerate(r): c[i].text=v\nd.save(out)');
  await make('text.docx', 'import docx\nd=docx.Document()\nfor r in rows: d.add_paragraph(" ".join(r))\nd.save(out)');
  await make('a.pdf', 'import fitz\nd=fitz.open();p=d.new_page()\nfor i,r in enumerate(rows): p.insert_text((40,60+40*i)," ".join(r).replace("\\u00a7","s."))\nd.save(out)');
  await make('a.json', 'import json\njson.dump({"items":[dict(zip(rows[0],r)) for r in rows[1:]]},open(out,"w"))');
  await make('a.md', 'open(out,"w").write("# Basis\\n\\n"+"\\n".join("- "+" ".join(r) for r in rows))');
  await make('submission.zip', 'import zipfile\nz=zipfile.ZipFile(out,"w");z.writestr("reg/r.csv","\\n".join(",".join(r) for r in rows));z.close()');
  const wd = task({'broken.xlsx': 'not a workbook'}, [rule(), HOLD, FLOW]);
  const got = (await ledgerChecker(relay, wd, ON)()).join('\n');
  ok('D unreadable file: no "not cited" claim is made', !/no deliverable names/.test(got), got);
  p = await run({'a.md': 'Velocity is 5.4 fps in C1 and C2.\n\nSources: 23 25 16 clause 3.2.1.\n'}, [rule(), HOLD, FLOW]);
  ok('D a source list far from the items does not count for them', /not beside these items.*C1, C2/.test(p), p);
}
console.log('== E. Rounds, removed rows, stop check');
{
  const wd = task({'r.csv': 'item\nC1\n'}, [rule(), HOLD, FLOW]);
  const check = ledgerChecker(relay, wd, {PLE_LEDGER: 'on'});
  const a = await check();
  writeFileSync(LEDGER, JSON.stringify({rules: [HOLD, FLOW]}));
  const b = await check();
  const c = await check();
  ok('E1 a removed row is put back and reported', a.length > 0 && /put back.*R1/.test(b.join()) && JSON.parse(readFileSync(LEDGER, 'utf8')).rules.length === 3, b);
  ok('E2 after two rounds it only logs', c.length === 0, c);
}
{
  const stop = async (env) => {
    const wd = task({'r.csv': 'item,value\nC1,5.4\n'}, [rule(), HOLD, FLOW]);
    const quote = 'Write output/r.csv listing the velocity';
    writeFileSync(NOTES + '/checklist.json', JSON.stringify({items: [{id: 'C1', kind: 'write', quote, target: 'output/r.csv', status: 'done', evidence: 'output/r.csv'}]}));
    const h = {};
    registerChecklist({on: (e, f) => (h[e] ??= []).push(f)}, relay, wd, {PLE_AUDIT: 'off', ...env});
    const ev = {prompt: quote + ' of every circuit.', systemPromptOptions: {}};
    for (const f of h.before_agent_start) await f(ev);
    let r;
    for (const f of h.agent_before_settle) r = (await f({outcome: 'completed'})) ?? r;
    return {prompt: ev.systemPromptOptions.appendSystemPrompt, text: r?.entries?.[0]?.content ?? ''};
  };
  const off = await stop({}), on = await stop({PLE_LEDGER: 'on'});
  ok('E3 stop check, off: no ledger words in prompt or send-back', !/ledger/i.test(off.prompt + off.text), off.text);
  ok('E4 stop check, on: prompt note and send-back', /Rule ledger:/.test(on.prompt) && /no deliverable names/.test(on.text), on.text);
}
console.log('== F. "Met" needs a check that reads the files');
{
  const AUDIT = NOTES + '/audit.py';
  const CSV = 'item,velocity,material,source\n' + ['C1', 'C2', 'C3', 'C4', 'C5', 'C6'].map((c, i) => `${c},${5.2 + i / 10},copper,s3.2.1\n`).join('');
  const three = [rule(), HOLD, FLOW];
  const proof = async (files, script, rules = three) => {
    const wd = task(files, rules);
    if (script) writeFileSync(AUDIT, script);
    const p = await runProof(relay, wd, AUDIT);
    return {...p, say: proofProblems(p).join('\n')};
  };
  const head = 'import csv,sys\nrows=list(csv.DictReader(open(sys.argv[1]+"/r.csv")))\n';
  const real = head + 'for r in rows: print("PASS" if 5<=float(r["velocity"])<=9 else "FAIL","R1",r["item"],r["velocity"])\n' +
    'print("PASS" if len(rows)==6 else "FAIL","R2: all six rows")\nprint("PASS" if all(r["material"]=="copper" for r in rows) else "FAIL","R3 material")\n';
  let q = await proof({'r.csv': CSV}, real);
  ok('F1 real checks of a number, a row count and a word are accepted', q.pass === 8 && !q.fails.length && q.say === '' && q.copies >= 3, q);
  q = await proof({'r.csv': CSV}, head + 'for r in rows: print("PASS R1",r["item"])\nprint("PASS R2")\nprint("PASS R3")\n');
  ok('F2 PASS lines typed in, even in a loop over the rows, are refused', /R1, R2, R3/.test(q.say) && /not checking the files/.test(q.say), q);
  q = await proof({'r.csv': CSV}, real.replace('"R2: all', '"R22: all'));
  ok('F3 a met rule with no line of its own is named', /their id: R2\./.test(q.say), q);
  q = await proof({'r.csv': CSV.replace('C3,5.4', 'C3,4.4')}, real);
  ok('F4 a FAIL is reported', q.fails.length === 1 && /C3/.test(q.fails[0]), q);
  q = await proof({'r.csv': CSV}, 'raise SystemExit(1/0)\n');
  ok('F5 a crash is reported', q.crashed && /ZeroDivisionError/.test(q.tail), q);
  q = await proof({'r.csv': CSV}, 'import sys\nif len(open(sys.argv[1]+"/r.csv").read().split("\\n")) < 5: print("FAIL: file is damaged"); sys.exit()\nfor r in ("R1","R2","R3"): print("PASS "+r+" 1 == 1")\n');
  ok('F5b typed-in lines are still refused when the script quits early on a damaged copy', q.fixed.join() === 'R1,R2,R3', q);
  q = await proof({'r.csv': CSV}, undefined);
  ok('F6 no script', !q.exists && !q.crashed && q.pass === 0, q);
  {
    const wd = task({'x.txt': 'x'}, three);
    py(`import openpyxl,io,zipfile\nw=openpyxl.Workbook()\nfor l in ${JSON.stringify(CSV.trim().split('\n').map((l) => l.split(',')))}: w.active.append([float(c) if c[0].isdigit() else c for c in l])\nb=io.BytesIO();w.save(b)\nz=zipfile.ZipFile(${JSON.stringify(wd + '/output/submission.zip')},"w");z.writestr("r.xlsx",b.getvalue());z.close()`);
    writeFileSync(AUDIT, 'import sys,io,zipfile,openpyxl\nz=zipfile.ZipFile(sys.argv[1]+"/submission.zip")\nws=openpyxl.load_workbook(io.BytesIO(z.read("r.xlsx"))).active\nrows=list(ws.values)[1:]\n' +
      'print("PASS" if all(5<=r[1]<=9 for r in rows) else "FAIL","R1")\nprint("PASS R2")\nprint("PASS" if len(rows)==6 else "FAIL","R3")\n');
    const before = readFileSync(wd + '/output/submission.zip');
    const p = await runProof(relay, wd, AUDIT);
    ok('F7 a workbook inside a zip is altered too, and the real file is left alone', p.fixed.join() === 'R2' && p.copies >= 3 && before.equals(readFileSync(wd + '/output/submission.zip')), p);
  }
  {
    const wd = task({'r.csv': CSV}, three);
    writeFileSync(AUDIT, real);
    const lines = [], old = console.error;
    console.error = (x) => lines.push(x);
    const save = notesSaver(relay, [LEDGER, AUDIT]);
    await save();
    const first = lines.length;
    await save();
    console.error = old;
    const back = lines.filter((l) => l.includes('ledger.json')).map((l) => l.split(' ')[3]).join('');
    ok('F8 the ledger is saved in the log, whole, once per change', first === lines.length && Buffer.from(back, 'base64').toString() === readFileSync(LEDGER, 'utf8') && lines.every((l) => l.length < 1900), lines.length);
  }
  {
    const wd = task({'r.csv': CSV}, three);
    writeFileSync(NOTES + '/checklist.json', JSON.stringify({items: [{id: 'C1', kind: 'write', quote: 'not in the brief at all, ever', target: 'output/r.csv', status: 'open'}]}));
    const h = {};
    registerChecklist({on: (e, f) => (h[e] ??= []).push(f)}, relay, wd, {PLE_LEDGER: 'on', PLE_AUDIT: 'on', PLE_CHECKLIST_SENDBACKS: '1'});
    const ev = {prompt: 'Write output/r.csv listing the velocity.', systemPromptOptions: {}};
    for (const f of h.before_agent_start) await f(ev);
    const stop = async () => { let r; for (const f of h.agent_before_settle) r = (await f({outcome: 'completed'})) ?? r; return r?.entries?.[0]?.content ?? ''; };
    const a = await stop(), b = await stop();
    writeFileSync(AUDIT, head + 'print("PASS R1")\nprint("PASS R2")\n');
    const c = await stop();
    writeFileSync(AUDIT, real);
    const d = await stop();
    ok('F9 send-backs used up: the self-check is still asked for', /check 1 of 1/.test(a) && /open problem/.test(b) && /audit\.py/.test(b), [a, b]);
    ok('F10 then typed-in PASS lines are sent back, and real ones end the run', /not checking the files/.test(c) && /R3/.test(c) && /final message that the reader receives/.test(d), [c, d]);
    ok('F11 the last reply is asked for once, then the run ends', (await stop()) === '');
  }
}
console.log('== T5. Copied rows, a shrunk ledger, and a second pass (trial 5)');
{
  const {fillerRows, lostRows} = await import(R + 'rows.ts');
  const {rulesLeft} = await import(R + 'rules.ts');
  const many = (n, o) => Array.from({length: n}, (_, i) => rule({id: `F${i}`, quote: `Item kind ${String.fromCharCode(97 + i % 26)}${i} shall be at least ${i + 40} mm wide`, clause: String(i), ...o(i)}));
  const fake = many(344, () => ({limit: {op: '<=', value: 1}, actual: 1, check: 'verified'}));
  ok('T1 344 rows with one copied limit are all found', fillerRows(fake).size === 344);
  ok('T2 rows with their own limits are not', fillerRows(many(60, (i) => ({limit: {op: '>=', value: i + 40}, actual: i + 41}))).size === 0);
  ok('T3 many rules that share a real limit are not', fillerRows(many(30, (i) => ({quote: `The spacing of part ${i} shall not exceed 1,200 mm`, limit: {op: '<=', value: 1200}, actual: 1100}))).size === 0);
  ok('T4 copied text checks are found, a few alike are not', fillerRows(many(12, () => ({limit: undefined, actual: 'ok', check: 'checked'}))).size === 12 && fillerRows(many(9, () => ({limit: undefined, actual: 'ok', check: 'checked'}))).size === 0);
  ok('T5 one reason for 26 rows is refused, for 25 it is not', fillerRows(many(26, () => ({status: 'not_applicable', reason: 'not in scope'}))).size === 26 && fillerRows(many(25, () => ({status: 'not_applicable', reason: 'not in scope'}))).size === 0);
  const back = lostRows([rule(), HOLD, FLOW], [rule({id: 'R1', quote: 'A new rule that was missing before'})]);
  ok('T6 a new ledger that reuses an id still loses nothing', back.length === 3 && new Set(back.map((r) => r.id)).size === 3 && !back.some((r) => r.id === 'R1'), back);
  ok('T7 a corrected quote is not a deleted row', lostRows([rule(), HOLD, FLOW], [rule({quote: 'Flushing velocity shall be at least 5 fps'}), HOLD]).map((r) => r.id).join() === 'R3');

  const flood = [...fake, ...Array.from({length: 5}, (_, i) => rule({id: `G${i}`, quote: `Part ${i} needs at least 1 bolt in place`, limit: {op: '<=', value: 1}, actual: 1, check: 'verified'}))];
  ok('T7b copied rows are found even when their quote holds the copied number', fillerRows(flood).size === 349);
  {
    const wdF = task({'r.csv': GOOD}, [rule(), HOLD, FLOW]);
    const check = ledgerChecker(relay, wdF, ON);
    await check();
    writeFileSync(LEDGER, JSON.stringify({rules: flood}));
    await check();
    const mid = JSON.parse(readFileSync(LEDGER, 'utf8')).rules.length;
    writeFileSync(LEDGER, JSON.stringify({rules: flood.slice(-5).map((r) => ({...r, limit: {op: '>=', value: 1}, actual: 2, check: 'counted ' + r.id}))}));
    await check();
    const end = JSON.parse(readFileSync(LEDGER, 'utf8')).rules.map((r) => r.quote);
    ok('T7c a flood of copied rows does not make the harness forget the real ones (trial 5 order)', mid === 352 && end.length === 8 && [rule(), HOLD, FLOW].every((r) => end.includes(r.quote)), {mid, end});
    const wdQ = task({'r.csv': GOOD}, [rule({quote: 'Every valve is painted blue by the owner'}), HOLD, FLOW]);
    const c2 = ledgerChecker(relay, wdQ, ON);
    const said = (await c2()).join();
    writeFileSync(LEDGER, JSON.stringify({rules: [rule(), HOLD, FLOW]}));
    const p2 = await c2();
    ok('T7d a wrong quote that the model corrects is not put back', /quote that is not in the document/.test(said) && p2.length === 0, p2);
  }

  const docs = {'big.txt': Array.from({length: 20}, (_, i) => `Item kind ${String.fromCharCode(97 + i)}${i} shall be at least ${i + 40} mm wide.`).join('\n')};
  const wd = task({'r.csv': GOOD}, many(20, () => ({source: 'big.txt', limit: {op: '<=', value: 1}, actual: 1})), docs);
  writeFileSync(NOTES + '/rule_lines.tsv', docs['big.txt'].split('\n').map((l, i) => `L${i + 1}\thard\tbig.txt\t${l}`).join('\n') + '\n');
  const got = (await ledgerChecker(relay, wd, {...ON, PLE_REVIEW: 'on'})()).join('\n');
  ok('T8 copied rows no longer cover the rule sentences', /20 row\(s\) carry the same copied values/.test(got) && /20 of the 20 rule sentences/.test(got) && (await rulesLeft(relay)).length === 0, got);

  const state = mkdtempSync(path.join(tmpdir(), 'ple-state-'));
  const env = {...ON, PLE_STATE_DIR: state};
  const wd2 = task({'r.csv': GOOD}, [rule(), HOLD, FLOW]);
  await ledgerChecker(relay, wd2, env)();
  writeFileSync(LEDGER, JSON.stringify({rules: [FLOW]}));
  const later = (await ledgerChecker(relay, wd2, env)()).join('\n');
  ok('T9 a second pass still knows the rows of the first', /2 row\(s\) you had deleted were put back/.test(later), later);

  const make = () => { const h = {}; registerChecklist({on: (e, f) => (h[e] ??= []).push(f)}, relay, wd2, {PLE_AUDIT: 'off', PLE_STATE_DIR: state}); return h; };
  const quote = 'Read Discharge_Permit.txt and write output/r.csv';
  writeFileSync(NOTES + '/checklist.json', JSON.stringify({items: [{id: 'C1', kind: 'read', quote, target: 'Discharge_Permit.txt', status: 'done', evidence: 'read'}]}));
  const first = make();
  for (const f of first.before_agent_start) await f({prompt: quote, systemPromptOptions: {}});
  for (const f of first.tool_result) await f({toolName: 'read', input: {path: 'site/Discharge_Permit.txt'}});
  const second = make();
  for (const f of second.before_agent_start) await f({prompt: quote, systemPromptOptions: {}});
  let r;
  for (const f of second.agent_before_settle) r = (await f({outcome: 'completed'})) ?? r;
  ok('T10 a second pass remembers which documents were opened', !/never opened/.test(JSON.stringify(r ?? '')), r);

  const {registerInventory} = await import(R + 'inventory.ts');
  const wd3 = `${BASE}/inv`;
  mkdirSync(wd3 + '/output', {recursive: true});
  writeFileSync(wd3 + '/spec.txt', 'The pipe shall be at least 40 mm wide.');
  const st3 = mkdtempSync(path.join(tmpdir(), 'ple-state-'));
  const list = async () => { const h = []; registerInventory({on: (_, f) => h.push(f)}, relay, wd3, {PLE_STATE_DIR: st3}); const ev = {prompt: '', systemPromptOptions: {}}; await h[0](ev); return ev.systemPromptOptions.appendSystemPrompt; };
  const one = await list();
  writeFileSync(wd3 + '/output/my_design.txt', 'My design shall be at least 40 mm.');
  const two = await list();
  ok('T11 a second pass does not list the model\'s own output', one.includes('spec.txt') && one === two && !two.includes('my_design'), two);
  rmSync(state, {recursive: true, force: true});
  rmSync(st3, {recursive: true, force: true});
}
rmSync(BASE, {recursive: true, force: true});
rmSync(NOTES, {recursive: true, force: true});
console.log(`\n${passed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);

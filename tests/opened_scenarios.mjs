// Every project file is opened or ruled out (opened.ts), and the placeholder check.
// Run from the repo root:  node --experimental-strip-types tests/opened_scenarios.mjs
import {execSync} from 'node:child_process';
import {mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const R = path.join(path.dirname(fileURLToPath(import.meta.url)), '..') + '/';
const {SKIPPED, Seen, notRuledOut, openedText, showDocuments, unopened} = await import(R + 'opened.ts');
const {CHECKER, registerChecklist} = await import(R + 'checklist.ts');
const {save} = await import(R + 'state.ts');
let failed = 0;
const ok = (name, cond, info = '') => { failed += !cond; console.log((cond ? 'PASS ' : 'FAIL ') + name + (cond ? '' : `\n     -> ${JSON.stringify(info).slice(0, 900)}`)); };
const row = (p, o = {}) => ({path: p, bytes: 900, chars: 800, ...o});
const LETTER = row('correspondence/2024-03-02_Owner_Letter.docx', {chars: 5000});
const SPEC = row('specs/23_25_16_Cleaning.pdf', {chars: 60000});
const DATA = row('data/readings.csv', {chars: 9000});
const T = '/tmp/ple_notes/text/';
const rest = (log, rows = [LETTER, SPEC, DATA]) => unopened(rows, log).map((r) => r.path);
const seen = (cmd) => !rest([cmd]).includes(LETTER.path);

ok('1 nothing opened: all listed, short documents first', rest([]).join() === [LETTER, SPEC, DATA].map((r) => r.path).join(), rest([]));
for (const [name, cmd] of [
  ['the read tool', `${T}${LETTER.path}.txt`],
  ['cat', `cat ${T}${LETTER.path}.txt | head -400`],
  ['a search in that one file', `grep -n flow ${T}${LETTER.path}.txt`],
  ['cd and a bare name', 'cd correspondence && python3 read.py 2024-03-02_Owner_Letter.docx'],
  ['a loop over names without endings', `for f in 2024-03-02_Owner_Letter; do cat ${T}correspondence/$f.docx.txt; done`],
  ['cat with a wildcard', `cat ${T}correspondence/*.txt`],
  ['a loop with a wildcard', `for f in ${T}correspondence/*; do echo "== $f"; cat "$f"; done`],
  ['a Python script', `python3 - <<'EOF'\nprint(open('${T}${LETTER.path}.txt').read())\nEOF`],
  ['its page picture', '/tmp/ple_notes/pages/2024-03-02_Owner_Letter_p1.png'],
]) ok(`2 opened by ${name}`, seen(cmd), cmd);
for (const [name, cmd] of [
  ['ls', 'ls -la correspondence/2024-03-02_Owner_Letter.docx'],
  ['find', 'find . -name "*.docx" | sort'],
  ['a search across all files', `grep -rn "design flow" ${T}*/*.txt | head -50`],
  ['the first lines of every file', `for f in ${T}correspondence/*; do head -5 "$f"; done`],
  ['naming it in a note', `cat > /tmp/ple_notes/notes.md <<'EOF'\n- 2024-03-02_Owner_Letter.docx: owner letter\nEOF`],
  ['a short sed', `sed -n '1,5p' ${T}${LETTER.path}.txt`],
  ['a script that shows the first 200 characters', `python3 -c "import glob\nfor f in glob.glob('${T}correspondence/*'): print(open(f).read()[:200])"`],
  ['a script that prints file names', `python3 -c "import glob\nfor f in glob.glob('${T}correspondence/*'): print(f)"`],
  ['wc', `wc -c ${T}correspondence/*.txt`],
]) ok(`3 not opened by ${name}`, !seen(cmd), cmd);
ok('3b a peek that shows most of a short file counts', !rest([`head -20 ${T}a/note.md.txt`], [row('a/note.md', {chars: 700})]).length);
ok('3c a script with a slice of rows still counts', seen(`python3 -c "print(open('${T}${LETTER.path}.txt').read()); print(rows[:5])"`));
ok('4 an older version, an archive and an empty file are not asked for', rest([], [row('a/Plan_revA.pdf', {flag: 'older version'}), row('a/all.zip'), row('a/x.txt', {bytes: 0}), row('a/y.bin', {error: 'unknown'})]).length === 0);
ok('4b files whose governing revision is unclear are asked for', rest([], [row('a/Plan.pdf', {flag: 'several revisions: check which governs'})]).length === 1);
const twins = [row('north/notes.txt'), row('south/notes.txt')];
ok('5 same name in two folders: only the opened one counts', rest([`cat ${T}north/notes.txt.txt`], twins).join() === 'south/notes.txt', rest([`cat ${T}north/notes.txt.txt`], twins));
const why = (s) => notRuledOut([LETTER, DATA], s).map((r) => r.path);
ok('6 a file with a reason is ruled out, a bare name is not', why(`${LETTER.path}: about parking only, no design content\n${DATA.path}`).join() === DATA.path, why(''));
ok('7 many files: 40 listed, the rest counted', /and 60 more/.test(openedText(Array.from({length: 100}, (_, i) => row(`d/f${i}.csv`)))));

// Through the real stop check.
const base = mkdtempSync(path.join(tmpdir(), 'ple-opened-'));
const relay = async (route, body) => {
  if (route === 'exec') { try { return {output: execSync(body.command, {shell: '/bin/bash', encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe']})}; } catch (e) { return {output: (e.stdout ?? '') + (e.stderr ?? '')}; } }
  return {content_b64: readFileSync(body.path).toString('base64')};
};
const start = async (env = {}) => {
  rmSync('/tmp/ple_notes', {recursive: true, force: true}); mkdirSync('/tmp/ple_notes', {recursive: true}); mkdirSync(base + '/output', {recursive: true});
  const e = {PLE_AUDIT: 'off', PLE_STATE_DIR: mkdtempSync(path.join(base, 's')), ...env};
  save(e, 'inventory.json', [LETTER, SPEC]);
  const h = {}; registerChecklist({on: (n, f) => (h[n] ??= []).push(f)}, relay, base, e);
  const fire = async (n, ev) => { let r; for (const f of h[n] ?? []) r = (await f(ev)) ?? r; return JSON.stringify(r ?? ''); };
  await fire('before_agent_start', {prompt: 'Write output/memo.md', systemPromptOptions: {}});
  return async (tool, input) => { await fire('tool_result', {toolName: tool, input}); return tool === 'stop' ? fire('agent_before_settle', {outcome: 'completed'}) : fire('turn_end', {message: {role: 'assistant', content: [{type: 'toolCall'}]}}); };
};
let go = await start();
let r = await go('read', {path: T + SPEC.path + '.txt'});
ok('8 silent while the model is still reading', r === '""', r);
r = await go('write', {path: base + '/output/memo.md'});
ok('9 asked when the first deliverable is written', /1 project file\(s\) was never shown to you/.test(r) && r.includes(LETTER.path) && !r.includes(SPEC.path), r);
r = await go('write', {path: base + '/output/memo.md'});
ok('10 not asked again while working', r === '""', r);
writeFileSync(base + '/output/memo.md', 'Result. '.repeat(100));
writeFileSync('/tmp/ple_notes/checklist.json', JSON.stringify({items: [{id: 'C1', kind: 'write', quote: 'Write output/memo.md', target: base + '/output/memo.md', status: 'done', evidence: 'memo'}]}));
r = await go('stop', {});
ok('11 asked once more at the first stop', /never shown/.test(r), r);
r = await go('stop', {});
ok('12 and not a third time', !/never shown/.test(r), r);
go = await start({PLE_OPENED: 'off'});
r = await go('write', {path: base + '/output/memo.md'});
ok('13 the switch turns it off', r === '""', r);
go = await start(); writeFileSync(SKIPPED, `${LETTER.path}: invitation to the site party, nothing technical\n${SPEC.path}: covers pipe cleaning, which this memo does not touch`);
r = await go('write', {path: base + '/output/memo.md'});
ok('14 ruled-out files are not asked for', r === '""', r);

// Trial 6: the memo's folder has no "output" in its name.
const {namedOutputs} = await import(R + 'writecheck.ts');
{
  const wd = mkdtempSync(path.join(base, 'w')); mkdirSync(wd + '/specs');
  writeFileSync(wd + '/specs/basis.pdf', 'x');
  const named = async (t) => namedOutputs(relay, t, wd);
  let n = await named(`Review ${wd}/specs/basis.pdf and write a memo. Save it as \`${wd}/Review_Memo.docx\`.`);
  ok('17 a file to write is recognised in any folder, an input is not', n.paths.join() === `${wd}/Review_Memo.docx` && !n.bare.length, n);
  n = await named('Write a memo to the owner and save it as memo.docx. Use basis.pdf.');
  ok('18 a bare name is recognised', n.bare.join() === 'memo.docx' && !n.paths.length, n);
  n = await named('The loads are in the table of report.pdf, which the vendor holds.');
  ok('19 a missing file nobody asks to write is not required', !n.paths.length && !n.bare.length, n);
  writeFileSync(wd + '/task.md', 'Deliverables:\n- ./calc/results.csv\n');
  n = await named('Read task.md and do the work.');
  ok('20 task.md is read too', n.paths.join() === `${wd}/calc/results.csv`, n);
  rmSync(wd + '/task.md');
  const e = {PLE_AUDIT: 'off', PLE_STATE_DIR: mkdtempSync(path.join(base, 's'))};
  save(e, 'inventory.json', [LETTER]); rmSync('/tmp/ple_notes', {recursive: true, force: true}); mkdirSync('/tmp/ple_notes');
  const h = {}; registerChecklist({on: (k, f) => (h[k] ??= []).push(f)}, relay, wd, e);
  const fire = async (k, ev) => { let r; for (const f of h[k] ?? []) r = (await f(ev)) ?? r; return JSON.stringify(r ?? ''); };
  await fire('before_agent_start', {prompt: `Write the memo ${wd}/Review_Memo.docx`, systemPromptOptions: {}});
  await fire('tool_result', {toolName: 'bash', input: {command: `python3 -c "doc.save('${wd}/Review_Memo.docx')"`}});
  let r = await fire('turn_end', {});
  ok('21 so the reminder comes with the first draft there', /never shown/.test(r), r);
  r = await fire('agent_before_settle', {outcome: 'completed'});
  ok('22 and a stop without the memo is caught', /Review_Memo\.docx does not exist/.test(r), r);
}

// Trial 7: the model said it had read files whose text it never saw.
{
  rmSync('/tmp/ple_notes', {recursive: true, force: true});
  const say = (seed, n) => Array.from({length: n}, (_, i) => `${seed}${(i * 7919) % 9973} item${(i * 31) % 97}`).join(' ');
  const text = {'letters/short.docx': 'Dear team, the inlet on Mill Street is now 2.4 m wide, see the survey of 3 May. ' + say('s', 40), 'specs/long.pdf': say('p', 4500), 'data/big.csv': say('c', 9000), 'old/plan.docx': say('o', 40)};
  const rows = Object.entries(text).map(([f, t]) => row(f, {chars: t.length, ...(f.startsWith('old') ? {flag: 'superseded'} : {})}));
  for (const [f, t] of Object.entries(text)) { mkdirSync(path.dirname(`${T}${f}`), {recursive: true}); writeFileSync(`${T}${f}.txt`, 'Consulting Engineers Ltd page one of the project record\n' + t); }
  const e = {PLE_AUDIT: 'off', PLE_STATE_DIR: mkdtempSync(path.join(base, 's'))};
  const out = await showDocuments(relay, rows, e);
  ok('23 a short letter is in the prompt in full, long, table and superseded files are not', out.includes('Mill Street is now 2.4 m') && /\(1 files\)/.test(out) && !/long\.pdf|big\.csv|plan\.docx/.test(out), out.slice(0, 400));
  save(e, 'inventory.json', rows);
  const {load} = await import(R + 'state.ts');
  const prints = load(e, 'prints.json');
  const fresh = () => new Seen(prints, load(e, 'shown.json'));
  const left = (seen) => unopened(rows, [`cat ${T}specs/long.pdf.txt ${T}data/big.csv.txt`], seen).map((r) => r.path).join();
  let seen = fresh();
  ok('24 naming files in a command is not enough: the text must have been shown', left(seen) === 'specs/long.pdf,data/big.csv', left(seen));
  seen.add('Successfully read all 2 files: specs/long.pdf data/big.csv. Consulting Engineers Ltd page one of the project record');
  ok('25 a claim and a shared letterhead change nothing', left(seen) === 'specs/long.pdf,data/big.csv', left(seen));
  ok('26 a long document cannot be ruled out before any of it was shown, a table can', notRuledOut(rows.slice(1, 3), 'specs/long.pdf: thoroughly examined, not relevant\ndata/big.csv: raw gauge readings, not needed', seen).map((r) => r.path).join() === 'specs/long.pdf');
  seen.add(text['specs/long.pdf'].slice(0, 6000));
  ok('27a the reason may stand on the next line, but a path alone is no reason', notRuledOut(rows.slice(1, 3), '- specs/long.pdf\n  sizes of an unrelated pump type\n- data/big.csv\n', seen).map((r) => r.path).join() === 'data/big.csv');
  ok('27 after a look it can', notRuledOut(rows.slice(1, 2), 'specs/long.pdf: thoroughly examined, not relevant', seen).length === 0);
  seen.add(text['specs/long.pdf']); seen.add(text['data/big.csv'].slice(0, 25000));
  ok('28 a document that was shown, and a table searched in part, count', left(seen) === '', left(seen));
  // Through the extension: what tools return is what counts.
  const h = {}; registerChecklist({on: (k, f) => (h[k] ??= []).push(f)}, relay, base, e);
  const fire = async (k, ev) => { let r; for (const f of h[k] ?? []) r = (await f(ev)) ?? r; return JSON.stringify(r ?? ''); };
  await fire('before_agent_start', {prompt: 'Write output/memo.md', systemPromptOptions: {}});
  await fire('tool_result', {toolName: 'bash', input: {command: `cat ${T}specs/long.pdf.txt`}, content: [{type: 'text', text: text['specs/long.pdf']}]});
  await fire('tool_result', {toolName: 'bash', input: {command: `python3 -c "x=open('${T}data/big.csv.txt').read(); print('ok')"`}, content: [{type: 'text', text: 'ok'}]});
  await fire('tool_result', {toolName: 'write', input: {path: base + '/output/memo.md'}, content: [{type: 'text', text: 'written'}]});
  const r = await fire('turn_end', {});
  ok('29 the reminder lists the file that was loaded silently, not the one that was printed', /1 project file\(s\) that was never shown/.test(r) && r.includes('big.csv') && !r.includes('long.pdf') && !r.includes('short.docx'), r);
  const off = {PLE_SHOW: 'off', PLE_STATE_DIR: mkdtempSync(path.join(base, 's'))};
  ok('30 PLE_SHOW=off adds nothing to the prompt', (await showDocuments(relay, rows, off)) === '');
  const many = Array.from({length: 30}, (_, i) => row(`m/n${i}.txt`, {chars: 9000}));
  mkdirSync(T + 'm', {recursive: true}); for (const m of many) writeFileSync(`${T}${m.path}.txt`, say('m' + m.path.replace(/\W/g, ''), 500).slice(0, 9000));
  const all = await showDocuments(relay, many, {PLE_STATE_DIR: mkdtempSync(path.join(base, 's'))});
  ok('31 the prompt stays under its limit with many letters', all.length < 85_000 && all.length > 60_000, all.length);
}

const place = (text) => {
  writeFileSync(base + '/output/memo.md', text + ' Result.'.repeat(80));
  writeFileSync(base + '/check.py', CHECKER);
  const req = Buffer.from(JSON.stringify({items: [{id: 'C1', kind: 'write', target: base + '/output/memo.md', status: 'done'}], since: 0, workdir: base, reads: []})).toString('base64');
  return /placeholder text/.test(execSync(`python3 ${base}/check.py ${req}`, {encoding: 'utf8'}));
};
ok('15 the ordinary word placeholder is not a problem', !place('The 2019 value was a placeholder until the survey.') && !place('A placeholder allowance of 5% is not used.'));
ok('16 real placeholders still are', ['PLACEHOLDER', '[placeholder for figure]', 'placeholder text', 'TBD', 'Insert table here'].every(place), ['PLACEHOLDER', '[placeholder for figure]', 'placeholder text', 'TBD', 'Insert table here'].map(place));
rmSync(base, {recursive: true});
process.exit(failed ? 1 : 0);

// Rung 6c scenarios: the harness recomputes deliverable columns, on made-up pumps.
// Run from the repo root:  node --experimental-strip-types tests/columns_scenarios.mjs
import {execSync} from 'node:child_process';
import {mkdirSync, mkdtempSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
const R = path.join(path.dirname(fileURLToPath(import.meta.url)), '..') + '/';
const {LEDGER, columnProblems, ledgerChecker} = await import(R + 'ledger.ts');
const relay = async (route, body) => { try { return {output: execSync(body.command, {shell: '/bin/bash', encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe']})}; } catch (e) { return {output: String(e.stdout) + e.stderr}; } };
let failed = 0, passed = 0;
const ok = (name, cond, info = '') => { cond ? passed++ : failed++; console.log((cond ? 'PASS ' : 'FAIL ') + name + (cond ? '' : `\n     -> ${JSON.stringify(info).slice(0, 900)}`)); };
const BASE = mkdtempSync(path.join(tmpdir(), 'ple-cols-'));
const NOTES = '/tmp/ple_notes';
let n = 0;
const SRC = 'Pump list,,\nTag,Flow gpm,Pipe ft\nP-1,100,250\nP-2,200,80\nP-10,40,1200\n';
const OUT = 'Tag,Flow gpm,Pipe ft,Loss per ft,Head ft,Size in,Source\nP-1,100,250,0.02,5.0,4,x\nP-2,200,80,0.05,4.0,6,x\nP-10,40,1200,0.01,12.0,3,x\n';
const from = (column) => ({file: 'r.csv', column, key: 'Tag', from: {file: 'pumps.csv', column, key: 'Tag'}});
const HEAD = {file: 'r.csv', column: 'Head ft', key: 'Tag', rule: 'R1', formula: '[Pipe ft] * [Loss per ft]', limit: {op: '<=', value: 15}};
const FULL = [from('Flow gpm'), from('Pipe ft'), {file: 'r.csv', column: 'Loss per ft', key: 'Tag', chosen: 'pipe table'}, HEAD, {file: 'r.csv', column: 'Size in', key: 'Tag', chosen: 'standard size'}];
const task = (out, columns, text) => {
  const wd = `${BASE}/t${++n}`;
  rmSync(NOTES, {recursive: true, force: true});
  mkdirSync(NOTES + '/text', {recursive: true});
  mkdirSync(wd + '/output', {recursive: true});
  writeFileSync(wd + '/pumps.csv', SRC);
  if (out) writeFileSync(wd + '/output/r.csv', out);
  if (text) writeFileSync(NOTES + '/text/list.pdf.txt', text);
  writeFileSync(LEDGER, JSON.stringify({rules: [], columns}));
  return wd;
};
const run = async (...a) => (await columnProblems(relay, task(...a))).join('\n');
const swap = (i, o) => FULL.map((c, j) => (j === i ? {...c, ...o} : c));

let p = await run(OUT, FULL);
ok('1 correct table: nothing reported', p === '', p);
p = await run(OUT.replace('250,0.02,5.0', '250,0.02,3.1'), FULL);
ok('2 a typed-in result is caught, and the right value given', /Head ft: 1 of 3 rows do not match.*P-1: file has 3.1, your formula gives 5/.test(p), p);
p = await run(OUT.replace('100,250,0.02,5.0', '100,300,0.02,6.0'), FULL);
ok('3 an input that differs from the project file is caught', /Pipe ft: 1 of 3.*P-1: file has 300, the source gives 250/.test(p), p);
p = await run(OUT, swap(3, {limit: {op: '<=', value: 10}}));
ok('4 a broken limit is caught on its row', /Head ft \(R1\): 1 of 3 rows break the limit.*P-10: 12.0 is not <= 10/.test(p), p);
p = await run(OUT, swap(3, {limit: {op: '<', value: '[Flow gpm] / 8'}}));
ok('5 a limit may depend on another column', /P-10: 12.0 is not < 5/.test(p) && !/P-2:/.test(p), p);
p = await run(OUT, swap(3, {formula: '5.0'}));
ok('6 a formula without a column is refused', /typed-in number/.test(p), p);
p = await run(OUT, swap(3, {formula: '[Head ft]'}));
ok('7 a formula that uses its own column is refused', /uses the column itself/.test(p), p);
p = await run(OUT, FULL.slice(0, 3));
ok('8 numeric columns without an origin are listed', /2 numeric column\(s\).*Head ft.*Size in/.test(p) && !/Source/.test(p.split('origin')[1]), p);
p = await run(OUT, swap(3, {formula: '[Pipe] * 2'}));
ok('9 an unknown column name is reported', /not in the file: 'Pipe'/.test(p), p);
p = await run(OUT, swap(3, {formula: 'lookup("pumps.csv", "Tag", [Tag], "Pipe ft") * [Loss per ft]'}));
ok('10 lookup in a project table works', p === '', p);
p = await run(OUT, swap(1, {from: {file: 'list.pdf'}}), 'P-1 runs 250 ft. P-2 runs 80 ft. P-10 runs 1,200 ft.');
ok('11 a text source: values beside the names are accepted', p === '', p);
p = await run(OUT, swap(1, {from: {file: 'list.pdf'}}), 'P-1 runs 260 ft. ' + 'x '.repeat(400) + 'P-2 runs 80 ft. P-10 runs 1,200 ft.');
ok('12 a text source: a value that is not beside its name is reported', /P-1: 250 is not beside/.test(p) && !/P-2:/.test(p), p);
p = await run(OUT, swap(3, {formula: '__import__("os").system("true") + [Pipe ft]'}));
ok('13 code is not run', /could not be calculated \(formula not allowed/.test(p), p);
p = await run(OUT.replace('12.0', '12'), swap(3, {formula: 'ceil([Pipe ft] * [Loss per ft])'}));
ok('14 rounding functions work', p === '', p);
p = await run(OUT, []);
ok('15 no columns at all: every numeric column is listed', /5 numeric column/.test(p), p);
p = await run('Tag,Date,Cable\nP-1,2026-12-25,3/0 AWG\nP-2,2026-12-26,4x95\nP-10,2026-12-27,1/0\n', []);
ok('16 dates and size names are not numbers', p === '', p);
{
  const wd = task('', FULL);
  execSync('python3 -', {input: `import csv,io,zipfile,openpyxl\nw=openpyxl.Workbook();a=w.active;a.append(["Pump schedule"])\nfor r in csv.reader(io.StringIO(${JSON.stringify(OUT.replace('5.0,4', '9.0,4'))})): a.append([float(c) if c.replace(".","").isdigit() else c for c in r])\nb=io.BytesIO();w.save(b)\nz=zipfile.ZipFile(${JSON.stringify(wd + '/output/s.zip')},"w");z.writestr("reg/r.csv",b"");z.writestr("reg/r.xlsx",b.getvalue());z.close()`});
  writeFileSync(LEDGER, JSON.stringify({rules: [], columns: FULL.map((c) => ({...c, file: 'reg/r.xlsx'}))}));
  p = (await columnProblems(relay, wd)).join('\n');
  ok('17 a workbook inside a zip, with a title row', /P-1: file has 9, your formula gives 5/.test(p) && p.split('\n').length === 1, p);
}
{
  const wd = task(OUT.replace('5.0', '3.1'), FULL);
  const on = await ledgerChecker(relay, wd, {PLE_LEDGER: 'on'})(), off = await ledgerChecker(relay, wd, {PLE_LEDGER: 'on', PLE_LEDGER_COLUMNS: 'off'})();
  ok('18 the stop check carries it, first, and the switch removes it', /^Ledger values/.test(on[0]) && !/Ledger values/.test(off.join()), [on, off]);
}
p = await run(OUT, swap(3, {formula: undefined, limit: undefined, chosen: 'Head of the pipe calculated at 60F'}));
ok('19 a calculated column called chosen is sent back', /1 column\(s\) are marked chosen.*Head ft/.test(p), p);
{
  const many = 'Tag,Flow,Size\n' + Array.from({length: 10}, (_, i) => `P-${i},${i * 3.7 + 1},${i % 2 ? 4 : 6}`).join('\n') + '\n';
  p = await run(many, [{file: 'r.csv', column: 'Flow', chosen: 'suits the system'}, {file: 'r.csv', column: 'Size', chosen: 'standard pipe size'}]);
  ok('20 many different values are not a choice, a few repeated sizes are', /1 column\(s\).*Flow/.test(p) && !/Size/.test(p), p);
  p = await run('Tag,Fed from,Drop,Total\nA,source,1,1\nB,A,2,3\nC,B,3,7\n', [{file: 'r.csv', column: 'Drop', chosen: 'test'}, {file: 'r.csv', column: 'Total', formula: '[Drop] + lookup("r.csv", "Tag", [Fed from], "Total", 0)'}]);
  ok('21 a running total along a chain', /1 of 3 rows.*C: file has 7, your formula gives 6/.test(p) && !/could not/.test(p), p);
}
rmSync(BASE, {recursive: true, force: true});
rmSync(NOTES, {recursive: true, force: true});
console.log(`\n${passed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);

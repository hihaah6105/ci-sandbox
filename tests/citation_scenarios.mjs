// The citation step: rules the register leaves out, and clauses that do not exist.
// Everything here is invented. Run from the repo root:
//   node --experimental-strip-types tests/citation_scenarios.mjs
import {execFileSync} from 'node:child_process';
import {mkdirSync, mkdtempSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {citationProblems} from '../extension/citations.ts';
import {registerStopCheck} from '../extension/stop_check.ts';
import {NOTES, cleanContainer, finish, makeAgent, makeTask, ok, writeChecklist} from './support.mjs';

await cleanContainer();
const BASE = mkdtempSync(path.join(tmpdir(), 'ple-cite-'));
const FILLER = 'The pump house stands on the north bank and serves the lower tanks. '.repeat(30);
const documents = {
  'specs/PS-101_pump_specification.pdf': `1 General\n${FILLER}\n2 Pipes\n2.1 Velocity in suction pipes shall not exceed 1.5 m/s.\n2.2 Pipes smaller than 80 mm are not permitted.\n2.3 Pipe supports shall be spaced at\nnot more than 3 m.\n3 Pumps\n3.1 Each pump shall have at least 2 isolation valves.\n`,
  'rfi/RFI-07_answer.docx': `RFI-07 answer\n${FILLER}\nThe discharge pressure must be at least 450 kPa at the tank inlet.\n`,
  'old/PS-100_superseded.pdf': `2.1 Velocity shall not exceed 9.9 m/s.\n${FILLER}`,
  'codes/UFC-9-999_general.pdf': `8.1 Every building shall have at least 12 exits.\n${FILLER.repeat(45)}`,
  'data/flows.csv': 'the minimum shall be 77 at least\n1,2\n',
};
for (const [name, text] of Object.entries(documents)) {
  mkdirSync(path.dirname(`${NOTES}/text/${name}`), {recursive: true});
  writeFileSync(`${NOTES}/text/${name}.txt`, text);
}
writeFileSync(`${NOTES}/inventory.json`, JSON.stringify(Object.keys(documents).map((p) => ({path: p}))));

let n = 0;
const HEAD = 'id,document,clause,requirement,value\n';
const place = (files) => {
  const wd = `${BASE}/t${++n}`;
  mkdirSync(`${wd}/output`, {recursive: true});
  for (const [name, text] of Object.entries(files)) writeFileSync(`${wd}/output/${name}`, text);
  return wd;
};
const convert = (wd, code) => execFileSync('python3', ['-c', code], {cwd: `${wd}/output`});
const say = async (wd, complete = true, env = {}) => (await citationProblems(makeTask(wd, env), complete)).join('\n');
const run = (rows, complete, env) => say(place({'constraint_register.csv': HEAD + rows.join('\n') + '\n'}), complete, env);
const FULL = [
  'R1,PS-101,2.1,Suction velocity,1.5 m/s', 'R2,PS-101 Pump Specification,2.2,Smallest pipe,80 mm', 'R3,PS-101,cl. 2.3,Support spacing,3 m',
  'R4,PS-101,3.1,Isolation valves,2 per pump', 'R5,RFI-07,answer,Pressure at the inlet,450 kPa',
];

let m = await run(FULL);
ok('C1 a complete register passes without a word', m === '', m);
m = await run(FULL.slice(0, 3));
ok('C2 the rules without a row are named with document and clause', /PS-101_pump_specification\.pdf, near 3\.1\] .*at least 2 isolation valves/.test(m) && /RFI-07_answer\.docx.*450 kPa/.test(m), m);
ok('C3 the rules that have a row are not', !/1\.5 m\/s|80 mm|not more than 3 m/.test(m), m);
ok('C4 superseded documents, long codes and plain data tables ask for nothing', !/9\.9|77|12 exits/.test(m), m);
m = await run([...FULL.slice(0, 2), 'R3,PS-101,7.4.2,Support spacing,3 m', ...FULL.slice(3)]);
ok('C5 a clause that the document does not have is caught', /not in the text copy[\s\S]*PS-101_pump_specification\.pdf: 7\.4\.2/.test(m), m);
m = await run([...FULL, 'R6,ASME B31.3,304.1.2,Wall thickness,4.5 mm', 'R7,RFI-07,sheet 2,Pressure,450 kPa']);
m = await run([...FULL.slice(0, 2), 'R3,PS-101,cl.7.4,Support spacing,3 m', ...FULL.slice(3)]);
ok('C5a also when it is written "cl.7.4"', /cl\.7\.4/.test(m), m);
m = await run([...FULL.slice(0, 3), 'R4,PS-101,part 3,Isolation valves for each pump shall have been provided,yes', FULL[4]]);
ok('C5b a rule that a row holds in other words is not named', m === '', m);
ok('C6 a national code and a clause without a number are left alone', m === '', m);
m = await run(FULL.map((row) => row.replace('2.1,Suction velocity,1.5 m/s', '2.1,Suction velocity,met')));
ok('C7 a row without the value does not cover the rule', /1\.5 m\/s/.test(m), m);
m = await run(FULL.slice(0, 1), false);
ok('C8 later stops look only for wrong clauses', m === '', m);
m = await run([], true, {PLE_CITE: 'off'});
ok('C9 PLE_CITE=off turns it off', m === '', m);

const book = place({'constraint_register.csv': HEAD + FULL.slice(0, 4).join('\n') + '\n'});
convert(book, `import csv, openpyxl, os, zipfile
b = openpyxl.Workbook(); b.active.title = "Register"
b.active.append(["Constraint register"])
[b.active.append(r) for r in csv.reader(open("constraint_register.csv"))]
b.save("constraint_register.xlsx"); os.remove("constraint_register.csv")
z = zipfile.ZipFile("submission.zip", "w"); z.write("constraint_register.xlsx"); z.close(); os.remove("constraint_register.xlsx")`);
m = await say(book);
ok('C10 a register in a workbook in a zip is read, title row and all', /450 kPa/.test(m) && !/isolation valves/.test(m), m);
m = await say(place({'schedule.csv': 'a,b,c\n1,2,3\n4,5,6\n', 'memo.md': 'A memo.'}));
ok('C11 a task without a register is left alone', m === '', m);
m = await say(place({'constraint_register.csv': '\x00\x01,document\n"', 'constraint_register.xlsx': 'PK no'}));
ok('C12 a broken register does not crash it', m === '', m);

// Through the stop check: a hint for work that goes back anyway, never a round of its own.
const TASK = 'Write output/constraint_register.csv.';
const stop = async (item) => {
  const wd = place({'constraint_register.csv': HEAD + [...FULL.slice(0, 4), 'R9,UFC-9-999,8.1,Exits,12'].join('\n') + '\n'});
  const agent = makeAgent((pi) => registerStopCheck(pi, makeTask(wd, {PLE_IMPROVE: 'off'})));
  await agent.start(`Work in ${wd}. ${TASK}`);
  writeChecklist([{id: 'C1', kind: 'write', quote: TASK, target: 'output/constraint_register.csv', status: 'done', evidence: 'output/constraint_register.csv', ...item}]);
  return [await agent.stop(), await agent.stop()];
};
let [first, second] = await stop({});
ok('C13 hints alone do not send the work back', !first, first);
[first, second] = await stop({status: 'open'});
ok('C14 work that goes back for another reason gets them', /450 kPa/.test(first) && /never cite from memory/.test(first), first);
ok('C15 and only once', !/no register row/.test(second), second);

rmSync(BASE, {recursive: true, force: true});
finish();

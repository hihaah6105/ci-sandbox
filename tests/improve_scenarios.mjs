// The improvement rounds: what is kept, what is undone, and when they end.
// Run from the repo root:  node --experimental-strip-types tests/improve_scenarios.mjs
import {existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, utimesSync, writeFileSync} from 'node:fs';
import {runScript} from '../extension/bridge.ts';
import {Improver, hasGoal, improveSafely, roundFaults} from '../extension/improve.ts';
import {NOTES, cleanContainer, finish, makeTask, ok, python, relay, shell} from './support.mjs';

const RULE = 'The head loss of a pump line shall not exceed 15 ft at the design flow.';
const HEAD = 'line,size_in,head_ft\n';
let work;

/** A finished task with two deliverables, one input file and the usual notes. */
async function finished(env = {}, instruction = 'Write output/lines.csv and output/memo.md with the head loss of each line.') {
  await cleanContainer();
  if (work) rmSync(work, {recursive: true, force: true});
  work = mkdtempSync('/tmp/ple-improve-');
  mkdirSync(`${work}/output`);
  writeFileSync(`${work}/spec.txt`, RULE);
  writeFileSync(`${work}/report.docx`, 'an input');
  for (const f of ['spec.txt', 'report.docx']) utimesSync(`${work}/${f}`, 1e9, 1e9);
  writeFileSync(`${NOTES}/text/spec.txt.txt`, RULE);
  writeFileSync(`${NOTES}/inventory.json`, JSON.stringify([{path: 'spec.txt'}, {path: 'report.docx'}]));
  writeFileSync(`${work}/output/lines.csv`, `${HEAD}P-1,6,18.2\nP-2,6,12.5\n`);
  writeFileSync(`${work}/output/memo.md`, 'P-1 loses 18.2 ft and P-2 loses 12.5 ft. '.repeat(9));
  const task = makeTask(work, env);
  await task.start(instruction);
  task.since = 1.5e9;
  const improver = new Improver(task);
  improver.sawReply('Final message one.', false);
  const step = () => improveSafely(improver, task);
  /** Most tests are about what follows the inspection, so an inspector that writes nothing is passed over. */
  const next = async () => {
    const reply = await step();
    if (!/You are the inspector/.test(text(reply))) return reply;
    const opened = await step();
    return {...reply, entries: [...reply.entries.slice(0, -1), {...opened.entries[0], content: text(opened)}]};
  };
  return {task, improver, step, next};
}
const text = (r) => r?.entries?.at(-1)?.content ?? '';
const csv = () => readFileSync(`${work}/output/lines.csv`, 'utf8');
const record = (changes) => writeFileSync(`${NOTES}/improvements.json`, JSON.stringify({changes}));
const GOOD = {file: 'output/lines.csv, output/memo.md', was: '18.2', now: '9.1', source: 'spec.txt', quote: 'head loss of a pump line shall not exceed 15 ft'};
/** The check that the model writes in a round about the sources. */
const check = (lines) => writeFileSync(`${NOTES}/check.py`, `import csv, sys
rows = {r['line']: float(r['head_ft']) for r in csv.DictReader(open(sys.argv[1] + '/output/lines.csv'))}
${lines ?? "for k, v in rows.items(): print(k, '|', 'PASS' if v <= 15 else 'FAIL', '|', v)"}
`);
const mend = () => {
  writeFileSync(`${work}/output/lines.csv`, `${HEAD}P-1,8,9.1\nP-2,6,12.5\n`);
  writeFileSync(`${work}/output/memo.md`, 'P-1 loses 9.1 ft and P-2 loses 12.5 ft. '.repeat(9));
};

// 1. A supported change is kept, the sources are checked again, and then it ends.
let t = await finished();
let r = await t.next();
ok('1 the first round asks about the sources, from a clean page', /Improvement round 1/.test(text(r)) && r.entries[0].type === 'compaction' && r.entries[0].firstKeptEntryId === null && r.continue, r);
ok('2 the clean page holds the whole task and the files', r.entries[0].summary.includes('Write output/lines.csv and output/memo.md') && r.entries[0].summary.includes('- output/lines.csv'), r.entries[0].summary);
mend(); record([GOOD]); check();
r = await t.next();
ok('3 a supported change is kept and the next question asked', /round 2.*[\s\S]*does the reader get/.test(text(r)) && csv().includes('9.1'), text(r));
r = await t.next();
ok('4 it ends without another inspection, because its own checks pass', r === undefined && csv().includes('9.1'), text(r));
{
  const u = await finished();
  await u.next(); mend(); record([GOOD]);
  await u.next(); // asked for the check
  await u.next();
  r = await u.next();
  ok('5 without a check that ran, the changed files are inspected again', /round 3[\s\S]*right by the project/.test(text(r)), text(r));
  const v = await finished();
  v.task.instruction += ' Minimise the installed cost.';
  await v.next(); check(); await v.next();
  r = await v.next();
  ok('5a no work on the goal while a rule is broken', /round 2[\s\S]*does the reader get/.test(text(r)), text(r));
  const w = await finished();
  w.task.instruction += ' Minimise the installed cost.';
  await w.next(); mend(); record([GOOD]); check();
  r = await w.next();
  ok('5b with every rule met the goal comes next', /round 2[\s\S]*closer to the goal/.test(text(r)), text(r));
}
ok('6 the last message gets the changes and the earlier message', /18.2 -> 9.1/.test(t.improver.finalNote()) && t.improver.finalNote().includes('Final message one.'), t.improver.finalNote());

// 2. A change without a source is undone after one chance to mend it.
t = await finished();
await t.next();
mend(); writeFileSync(`${work}/output/extra.md`, 'more');
r = await t.next();
ok('7 no record: one chance to mend', /not accepted yet[\s\S]*does not say what you changed/.test(text(r)) && r.entries.length === 1, text(r));
record([{...GOOD, quote: 'every pump line must be painted blue on both ends'}]);
r = await t.next();
ok('8 an invented quote: the round is undone, new files go too', csv().includes('18.2') && !existsSync(`${work}/output/extra.md`), csv());
ok('9 a file from before the run is never moved', readFileSync(`${work}/report.docx`, 'utf8') === 'an input');
await t.next();
ok('10 nothing was kept, so the first message stands', t.improver.finalNote() === undefined);

// 3. Lost, broken and shrunken files.
for (const [name, spoil, sign] of [
  ['a deleted file', () => rmSync(`${work}/output/memo.md`), /memo\.md is gone/],
  ['a table without rows', () => writeFileSync(`${work}/output/lines.csv`, HEAD), /no data rows|lost more than half/],
  ['a gutted memo', () => writeFileSync(`${work}/output/memo.md`, 'P-1 loses 9.1 ft.'), /lost more than half/],
]) {
  t = await finished();
  await t.next();
  spoil(); record([GOOD]);
  r = await t.next();
  const said = text(r);
  await t.next();
  ok(`11 ${name} is reported, then undone`, sign.test(said) && csv().includes('18.2') && readFileSync(`${work}/output/memo.md`, 'utf8').includes('18.2'), said);
}

// 4. A design goal: the gain must be in the files and go the right way.
ok('12 goals are recognised', hasGoal('Minimise installed cost') && hasGoal('the lowest total weight') && !hasGoal('Write a memo on the minimum cover'));
const compare = async (entry) => {
  const x = await finished();
  await x.next();
  mend(); record([entry]);
  return runScript(relay, 'versions', {...x.task.outputArguments(), action: 'compare', instruction: ''});
};
const goal = {file: 'lines.csv memo.md', was: '18.2', now: '9.1', better: 'lower', source: 'task'};
ok('13 a real gain counts', (await compare(goal)).verified === 1);
ok('14 a gain in the wrong direction does not', (await compare({...goal, better: 'higher'})).verified === 0);
ok('15 a gain that no file shows does not', (await compare({...goal, now: '7.7'})).verified === 0);
ok('16 a new value that is not in the file does not', (await compare({...GOOD, now: '3.3'})).verified === 0);
const loose = await compare({...GOOD, file: 'output/lines.csv'});
ok('17 a changed file that no entry names is pointed out, not undone', loose.unexplained[0] === 'output/memo.md' && roundFaults(loose, [], 0).serious.length === 0, loose);

// 5. The same words written again are no change: Office files differ in their bytes.
t = await finished({}, 'Write output/book.xlsx and output/pack.zip.');
const book = (v) => python("import openpyxl,sys\nw=openpyxl.Workbook();s=w.active\nfor r in (['line','ft'],['P-1',float(sys.argv[2])],['P-2',3]): s.append(r)\nw.save(sys.argv[1])", `${work}/output/book.xlsx`, v);
const zip = () => shell(`cd ${work}/output && rm -f pack.zip && zip -q pack.zip book.xlsx`);
book('5'); zip();
await t.next();
shell('sleep 1.1'); book('5'); zip();
let c = await runScript(relay, 'versions', {...t.task.outputArguments(), action: 'compare'});
ok('18 a workbook and a zip saved again are unchanged', c.changed.length === 0, c);
book('6'); zip();
c = await runScript(relay, 'versions', {...t.task.outputArguments(), action: 'compare'});
ok('19 a changed cell is seen in both', c.changed.length === 2, c);

// 6. Limits.
t = await finished({PLE_BUDGET_USD: '4', PLE_PRICE: '1,1,1'});
t.task.spent.usd = 2.7;
ok('20 no round without room in the budget', (await t.next()) === undefined);
t = await finished({PLE_IMPROVE_ROUNDS: '1'});
await t.next(); mend(); record([GOOD]); check();
ok('21 no more rounds than allowed', (await t.next()) === undefined && csv().includes('9.1'));
t = await finished({PLE_BUDGET_USD: '4', PLE_PRICE: '1,1,1'});
await t.next(); mend(); t.task.spent.usd = 3.9;
ok('22 an unproven round near the end is undone at once', (await t.next()) === undefined && csv().includes('18.2'));

// 7. Faults of the harness and a run that is cut off.
t = await finished();
await t.next(); mend();
writeFileSync(`${NOTES}/improvements.json`, '{"changes": "x", ');
await t.next();
ok('23 a broken record counts as none', (await t.next()) !== null && csv().includes('18.2'));
t = await finished();
await t.next(); mend();
c = await runScript(relay, 'versions', {action: 'settle'});
ok('24 a run cut off inside a round gets the best files back', c.restored && csv().includes('18.2') && readFileSync(`${work}/report.docx`, 'utf8') === 'an input', c);
c = await runScript(relay, 'versions', {action: 'settle'});
ok('25 settling twice does nothing', c.restored === false);
t = await finished();
t.task.relay = undefined;
ok('26 a lost connection ends the rounds, not the run', (await improveSafely(new Improver(Object.assign(Object.create(t.task), {relay: async () => { throw new Error('gone'); }})), Object.assign(Object.create(t.task), {relay: async () => { throw new Error('gone'); }}))) === undefined);
t = await finished();
rmSync(`${work}/output`, {recursive: true});
ok('27 nothing delivered: no rounds', (await t.next()) === undefined);

// 8. The model's own checks, run on the files from before and after.
const checked = async (spoil, focus = 'sources') => {
  await runScript(relay, 'versions', {...t.task.outputArguments(), action: 'open'});
  spoil();
  return runScript(relay, 'recheck', {...t.task.outputArguments(), action: 'run', current: focus === 'sources'});
};
t = await finished();
await t.next();
let q = await checked(() => { mend(); check(); });
ok('28 a repair shows as a check that failed before', q.checks === 2 && q.fixed[0]?.[0] === 'P-1' && !q.broke.length && !q.failing.length && !q.blind, q);
q = await checked(() => writeFileSync(`${work}/output/lines.csv`, `${HEAD}P-1,8,9.1\nP-2,4,31\n`));
ok('29 damage shows as a check that passed before', q.broke[0]?.[0] === 'P-2' && q.failing.length === 1, q);
q = await checked(() => check("print('all good')"));
ok('30 a script without a result line is reported', q.checks === 0 && /printed no line/.test(q.error), q);
q = await checked(() => check('import time; print("A | FAIL | 1", flush=True)\nraise SystemExit("bad")'));
ok('31 results count although the script ends with an error', q.failing.length === 1 && q.error === '', q);
q = await checked(() => writeFileSync(`${NOTES}/check.py`, 'print("A | PASS | fine")'));
ok('32 a script that ignores the files is noticed', q.blind, q);

t = await finished();
await t.next();
r = await t.next();
ok('33 a stop without a check is asked about once', /round is not finished[\s\S]*There is no .*check\.py/.test(text(r)), text(r));
check();
r = await t.next();
ok('34 and then the next question comes', /round 2/.test(text(r)), text(r));
t = await finished();
await t.next(); check();
r = await t.next();
ok('35 nothing changed but a check fails: the model has to settle it', /still fails: P-1 \(18\.2\)/.test(text(r)), text(r));
mend(); record([GOOD]);
r = await t.next();
ok('36 the late correction is kept, and its check frozen', /round 2/.test(text(r)) && csv().includes('9.1') && existsSync('/tmp/ple_harness/versions/checks/check_01.py') && !existsSync(`${NOTES}/check.py`), text(r));
const worse = {...GOOD, file: 'output/lines.csv', was: '9.1', now: '16.5'};
const spoilLater = () => writeFileSync(`${work}/output/lines.csv`, `${HEAD}P-1,8,16.5\nP-2,6,12.5\n`);
spoilLater(); record([worse]);
r = await t.next();
ok('37 a later round that breaks a frozen check is sent back', /passed before your changes and fail now: P-1/.test(text(r)), text(r));
await t.next();
ok('38 and undone if it stays broken', csv().includes('9.1'), csv());
{
  const u = await finished();
  await u.next(); mend(); record([GOOD]); check(); await u.next();
  writeFileSync(`${work}/output/lines.csv`, `${HEAD}P-1,8,8.8\nP-2,6,12.5\n`);
  writeFileSync(`${work}/output/memo.md`, 'P-1 loses 8.8 ft and P-2 loses 12.5 ft. '.repeat(9));
  record([{...GOOD, was: '9.1', now: '8.8'}]);
  r = await u.next();
  ok('38a a later change that the frozen check passes needs no new inspection', r === undefined && csv().includes('8.8'), text(r));
}
const kept = [{...worse, check: 'P-1'}];
ok('39 a verified source can overrule a frozen check', roundFaults({changed: [], added: [], removed: [], shrunk: [], faults: [], unexplained: [], entries: 1, verified: 1, kept}, [], 0, {broke: [['P-1', '16.5']]}).serious.length === 0);

// 9. The rounds may cost as much as the work before them, whatever that was.
t = await finished();
t.task.spent.usd = 2;
await t.next(); mend(); record([GOOD]); check();
t.task.spent.usd = 3.9;
ok('40 another round while the rounds cost less than the work', /round 2/.test(text(await t.next())));
t.task.spent.usd = 4;
ok('41 none once they cost as much', (await t.next()) === undefined && csv().includes('9.1'));

// 10. Every version is kept with its message, to grade it.
t = await finished();
await t.next(); mend(); record([GOOD]); check(); await t.next();
const history = readFileSync('/tmp/ple_harness/versions/history/index.jsonl', 'utf8').trim().split('\n').map((l) => JSON.parse(l));
ok('42 both versions are kept for grading', history.length === 2 && history[0].message === 'Final message one.' && /round 1, sources, kept/.test(history[1].label), history);
rmSync(work, {recursive: true, force: true});
// The check itself is tested with wrong numbers in copies of the files.
const spoil = () => runScript(relay, 'spoil', t.task.outputArguments());
t = await finished();
r = await t.next();
ok('the checker does not get the notes or scripts of the maker', !/<notes>|Scripts that were/.test(r.entries[0].summary) && /closed until your own check is written/.test(r.entries[0].summary), r.entries[0].summary);
mend(); check();
let s = await spoil();
ok('a check of every row holds up', s.runs > 3 && !s.uneven.length && !s.silent.length && s.loose.join().includes('size_in'), s);
check("print('A |', 'PASS' if rows['P-1'] <= 15 else 'FAIL', '|')\nprint('B | PASS | fine')");
s = await spoil();
ok('a skipped row and an empty check are found', s.uneven[0][1].join() === 'P-2' && s.silent.join() === 'B', s);
ok('the delivered files are not touched', csv().includes('P-1,8,9.1'));
record([GOOD]);
r = await t.next();
ok('the model is asked to mend its check once', /noticed in some rows but not in: P-2[\s\S]*passed whatever number was wrong: B/.test(text(r)), text(r));
r = await t.next();
ok('and the round is kept all the same', /round 2/.test(text(r)) && csv().includes('9.1'), text(r));
// The inspector stays blind until its check is written.
t = await finished();
t.improver.sawTool('write', {path: `${work}/design.py`});
r = await t.step();
ok('the inspector sees the layout, not the values', /You are the inspector/.test(text(r)) && /columns: line, size_in, head_ft/.test(text(r)) && !/18\.2/.test(JSON.stringify(r)), text(r));
const refused = (tool, input) => Boolean(t.improver.beforeTool(tool, input)?.block);
for (const [tool, input, want] of [
  ['bash', {command: 'cat spec.txt'}, false],
  ['bash', {command: `grep head ${NOTES}/text/spec.txt.txt`}, false],
  ['write', {path: `${NOTES}/check.py`, content: "open(sys.argv[1] + '/output/lines.csv')"}, false],
  ['bash', {command: 'cat data/lines.csv outputs_old/x.csv'}, false],
  ['bash', {command: 'cat output/lines.csv'}, true],
  ['bash', {command: `cat > ${NOTES}/check.py <<'EOF'\nopen(sys.argv[1] + '/output/lines.csv')\nEOF\npython3 -m py_compile ${NOTES}/check.py`}, false],
  ['bash', {command: `python3 ${NOTES}/check.py .`}, true],
  ['bash', {command: 'cat output/*'}, true],
  ['bash', {command: 'cd output && cat memo.md'}, true],
  ['read', {path: `${work}/output/memo.md`}, true],
  ['bash', {command: `python3 ${work}/design.py`}, true],
]) ok(`${want ? 'closed' : 'open'}: ${JSON.stringify(input).replace(work, '')}`, refused(tool, input) === want);
ok('a wrong refusal cannot stop the work', !refused('read', {path: `${work}/output/memo.md`}));
check();
r = await t.step();
ok('then code runs the check and opens the files', /FAIL: P-1 \(18\.2\)/.test(text(r)) && /right by the project/.test(text(r)) && !refused('bash', {command: 'cat output/lines.csv'}), text(r));
mend(); record([GOOD]);
r = await t.step();
ok('the corrected files are kept without another question', /round 2/.test(text(r)) && csv().includes('9.1'), text(r));

t = await finished({PLE_BLIND: 'off'});
writeFileSync(`${NOTES}/notes.md`, 'my reading of the rule');
r = await t.step();
ok('with the switch off the inspector may see everything', /my reading of the rule/.test(r.entries[0].summary) && /are open to you/.test(text(r)) && !refused('bash', {command: 'cat output/lines.csv'}), text(r));

for (const [name, data] of [['a list', {lines: [{line: 'P-1', head: 9}, {line: 'P-2', head: 12}]}], ['a dictionary', {lines: {'P-1': {head: 9}, 'P-2': {head: 12}}}]]) {
  writeFileSync(`${work}/output/lines.json`, JSON.stringify(data));
  writeFileSync(`${NOTES}/check.py`, `import json, sys
d = json.load(open(sys.argv[1] + '/output/lines.json'))['lines']
v = (d[0] if isinstance(d, list) else d['P-1'])['head']
print('A |', 'PASS' if v <= 15 else 'FAIL', '|', v)`);
  s = await spoil();
  ok(`JSON with ${name} of items works too`, s.uneven.length === 1 && s.uneven[0][1].join() === 'P-2', s);
}

finish();

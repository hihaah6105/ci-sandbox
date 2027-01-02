// Missing files and signatures (gaps.ts), and handing over unseen files (opened.ts).
// Run from the repo root:  node --experimental-strip-types tests/gaps_scenarios.mjs
import {execFileSync} from 'node:child_process';
import {mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {runScript} from '../extension/bridge.ts';
import {gapsText, signatureProblems} from '../extension/gaps.ts';
import {handOver} from '../extension/opened.ts';
import {registerStopCheck} from '../extension/stop_check.ts';
import {NOTES, cleanContainer, finish, makeAgent, makeTask, ok, relay} from './support.mjs';

await cleanContainer();
const base = mkdtempSync(path.join(tmpdir(), 'ple-gaps-'));
mkdirSync(NOTES + '/text/d', {recursive: true});
const files = {
  'd/plan.pdf': 'The operator shall sign the log every day.\nLogs are in Run_Log_07.csv and the sheet Calib-12.pdf. See d/plan.pdf, version 2.1.pdf and Letter 4.docx.\nThe crew shall keep the\n[page 2]\n[drawing on this page]\nvalve closed for at least 30 minutes after the test.',
  'd/Run-Log 07.csv': 'a,b\n' + '1,2\n'.repeat(2000), 'd/Letter 4.docx': 'Short letter about the valve. ' + 'More words here. '.repeat(30)};
const rows = Object.entries(files).map(([p, t]) => { writeFileSync(`${NOTES}/text/${p}.txt`, t); return {path: p, bytes: 9, chars: t.length}; });
writeFileSync(NOTES + '/inventory.json', JSON.stringify(rows));

let r = await gapsText(makeTask(base, {}, {instruction: 'Write Calib-12.pdf'}));
ok('0 the task\'s own files are not missing', !/does not hold/.test(r), r.slice(-300));
r = await gapsText(makeTask(base));
ok('1 a named file that is absent is listed, a present or renamed one is not', /Calib-12\.pdf \(named in d\/plan\.pdf\)/.test(r) && !/- (Run_Log|d\/plan|2\.1|Letter)/.test(r.split('does not hold')[1]), r.split('does not hold')[1]);
ok('2 PLE_GAPS=off adds nothing', (await gapsText(makeTask(base, {PLE_GAPS: 'off'}))) === '');
await runScript(relay, 'rule_sentences');
r = readFileSync(NOTES + '/rule_lines.tsv', 'utf8');
ok('3 a rule that runs over a page break stays whole', /shall keep the valve closed for at least 30 minutes/.test(r), r);

const sign = async (t) => { writeFileSync(base + '/m.md', t); return (await signatureProblems(makeTask(base, {}, {outputs: {required: [], paths: [base + '/m.md'], bare: []}}))).join(); };
ok('4 a typed signature is found', /\/s\/ J\. Doe/.test(await sign('Checked by: /s/ J. Doe, PE')) && /concurred/.test(await sign('J. Doe reviewed and concurred on 3 May.')) && /Signature check/.test(await sign('Signature: Jane Doe')));
ok('4a a heading over a blank signature block is not a signature', await sign('Reviewed and approved for issue\n\nName: ____________\nSignature: ____________') === '');
ok('4b a name over a blank line still is', /\/s\//.test(await sign('/s/ J. Doe\n\nReviewer: ____________')));
r = await sign('Signature: ____________\nSignature: pending\n| Signature | |\nThe memo must be reviewed and approved before use.\nSignature: [open]');
ok('5 an open line is not', r === '', r);

const h = await handOver(makeTask(base), rows);
ok('6 unseen files come in one message', h.given.length === 3 && /Short letter/.test(h.text), h.text.length);
writeFileSync(`${NOTES}/text/d/long.pdf.txt`, 'word '.repeat(5000));
const cut = await handOver(makeTask(base), [{path: 'd/long.pdf', bytes: 9, chars: 25000}]);
ok('6c a long one is cut and says so', /first 15000 of 25000 characters/.test(cut.text) && cut.text.length < 17000, cut.text.length);
rmSync(`${NOTES}/text/d/long.pdf.txt`);

// A register inside an archive, when the checklist names only the archive.
const packed = mkdtempSync(path.join(tmpdir(), 'ple-packed-'));
const specs = ['SI-01_pumps', 'SI-02_pipes', 'SI-03_valves', 'SI-04_tanks'];
for (const name of specs) writeFileSync(`${NOTES}/text/d/${name}.pdf.txt`, `The load shall not exceed 7${specs.indexOf(name)} kN.`);
writeFileSync(NOTES + '/inventory.json', JSON.stringify([...rows, ...specs.map((name) => ({path: `d/${name}.pdf`}))]));
execFileSync('python3', ['-c', `import zipfile
z = zipfile.ZipFile("submission.zip", "w")
z.writestr("constraint_register.csv", "id,document,clause,value\\nR1,SI-01,1,70 kN\\nR2,Plan,1,30\\n" + "R3,Plan,2,text\\n" * 30)`], {cwd: packed});
const packedItem = {id: 'C1', kind: 'write', quote: 'Hand in submission.zip.', target: 'submission.zip', where: 'zip root', status: 'done', evidence: 'submission.zip'};
r = JSON.stringify(await runScript(relay, 'check_items', {items: [packedItem], workdir: packed, since: 0, reads: []}));
ok('6a a register inside an archive is compared with the documents', /cites only \d of the \d project documents/.test(r), r);
ok('6b "zip root" is not looked for as a heading', !/was not found/.test(r), r);
for (const name of specs) rmSync(`${NOTES}/text/d/${name}.pdf.txt`);
writeFileSync(NOTES + '/inventory.json', JSON.stringify(rows));
rmSync(packed, {recursive: true, force: true});

// A decision stands in the document, word for word, and not only in the checklist.
writeFileSync(base + '/m.md', 'The change order is rejected because **clause 4.2** makes the contractor pay for the pump.\n' + 'Other text. '.repeat(60));
const answer = async (evidence, o = {}) => JSON.stringify((await runScript(relay, 'check_items', {items: [{id: 'A1', kind: 'answer', target: 'm.md', status: 'done', evidence, ...o}], workdir: base, since: 0, reads: []})).problems);
r = await answer('The change order is rejected because clause 4.2 makes the contractor pay for the pump.');
ok('13 a deciding sentence that is in the document passes', r === '[]', r);
r = await answer('The change order is rejected, because clause 4.2 makes the contractor pay for the new pump');
ok('13a also with a word or comma changed', r === '[]', r);
r = await answer('The owner must accept the tank before 3 May and pay the balance');
ok('13b a decision that only the checklist holds is caught', /sentence in its evidence is not in/.test(r), r);
ok('13c a value or a place is no sentence, and a compute item is not read as one', (await answer('first page')) === '[]' && (await answer('The owner must accept the tank before the spring and pay the balance', {kind: 'compute'})) === '[]');

// A file under another name is a wrong entry in the checklist, not a missing file; nothing like it is.
const gone = async (target) => JSON.stringify((await runScript(relay, 'check_items', {items: [{id: 'W1', kind: 'write', target, status: 'done', evidence: 'x'}], workdir: base, since: 0, reads: []})).problems);
r = await gone('old_name.md');
ok('14 a renamed deliverable is only a hint', /"wording"/.test(r) && /Is it m\.md now/.test(r), r);
r = await gone('report.docx');
ok('14a a file that was never written still counts as missing', /"exists"/.test(r), r);

rmSync(base + '/m.md');

const begin = async (prompt, env = {}) => {
  const agent = makeAgent((pi) => registerStopCheck(pi, makeTask(base, env, {files: rows})));
  await agent.start(prompt);
  return agent;
};
let agent = await begin(`Put your report in ${base}/output/.`);
await agent.tool('bash', {command: "grep -n x 'd/Letter 4.docx' > /tmp/x.txt"});
ok('7 looking at files is no draft', (await agent.reply()) === '');
await agent.tool('write', {path: NOTES + '/checklist.json', content: '{"target": "output/report.docx"}'});
await agent.tool('bash', {command: "cat > /tmp/ple_notes/checklist.json <<'E'\n{\"target\": \"output/report.docx\"}\nE\npython3 x.py"});
ok('7a nor is the checklist that names the future file', (await agent.reply()) === '');
await agent.tool('bash', {command: "python3 - <<'E'\nd.save('output/report.docx')\nE"});
r = await agent.reply();
ok('8 a new document is, also when the task names only a folder', /Calib-12/.test(r), r);
r = await agent.stop();
ok('9 files that were handed over are not asked for again', !/never shown/.test(r), r);
agent = await begin(`Write ${base}/output/a.md`);
r = await agent.stop();
ok('10 at the first stop they come at the end of the list of problems', /end of this message/.test(r) && r.indexOf('Short letter') > r.indexOf('does not exist'), r);
agent = await begin(`Write ${base}/output/a.md`, {PLE_HAND: 'off'});
r = await agent.stop();
ok('11 PLE_HAND=off lists the names instead', !/Short letter/.test(r) && /Letter 4\.docx/.test(r), r);
for (const [what, command] of [['a table in the output folder', "python3 -c \"df.to_csv('output/loads.csv')\""], ['a building model', "model.write('submission/model.ifc')"], ['a zip', 'cd /w && zip -r output/submission.zip .']]) {
  agent = await begin('Do the work in task.md.');
  await agent.tool('bash', {command});
  ok(`12 ${what} is a draft`, /Calib-12/.test(await agent.reply()));
}
rmSync(base, {recursive: true});
finish();

// Stress scenarios: what a messy PLE task can throw at the harness.
// Run from the repo root:  node --experimental-strip-types tests/stress_scenarios.mjs
// Needs python3 with python-docx, openpyxl, pymupdf, ezdxf, pillow (as the task image has).
// No model, no network. Builds a messy task folder (tests/make_messy_task.py),
// converts it as the inventory would, then plays agent behaviours against every check.
import {execSync} from 'node:child_process';
import {readFileSync, writeFileSync, mkdirSync, rmSync, mkdtempSync, existsSync} from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {tmpdir} from 'node:os';
const R = path.join(path.dirname(fileURLToPath(import.meta.url)), '..') + '/';
const {registerChecklist} = await import(R + 'checklist.ts');
const {registerInventory} = await import(R + 'inventory.ts');
const {registerWriteCheck, registerDraftNudge, requiredOutputs} = await import(R + 'writecheck.ts');
const {quotaStop, registerResume, resumeWait} = await import(R + 'resume.ts');

const BASE = mkdtempSync(path.join(tmpdir(), 'ple-stress-'));
execSync(`python3 -W ignore ${R}tests/make_messy_task.py ${BASE}`);
const WD = BASE + '/task';
rmSync('/tmp/ple_notes', {recursive: true, force: true});
const relay = async (route, body) => {
  if (route === 'exec') { try { return {output: execSync(body.command, {shell: '/bin/bash', encoding: 'utf8', maxBuffer: 1e8, stdio: ['ignore', 'pipe', 'pipe']})}; } catch (e) { return {output: (e.stdout ?? '') + (e.stderr ?? '')}; } }
  if (route === 'read_file') return {content_b64: readFileSync(body.path).toString('base64')};
  throw new Error('route ' + route);
};
let failed = 0, passed = 0;
const ok = (name, cond, info = '') => { cond ? passed++ : failed++; const s = String(info); const k = s.indexOf('\n- '); console.log((cond ? 'PASS ' : 'FAIL ') + name + (cond || !info ? '' : `\n     -> ${(k >= 0 ? s.slice(k + 1) : s).slice(0, 500)}`)); };
const rd = (f) => (existsSync(f) ? readFileSync(f, 'utf8') : '');
const mkpi = () => { const h = {}; return {h, pi: {on: (e, f) => (h[e] ??= []).push(f)}}; };
const fire = async (h, e, ev) => { let out; for (const f of h[e] ?? []) { const r = await f(ev); if (r) out = r; } return out; };
const textOf = (x) => (x?.content ?? []).map((c) => c.text ?? '').join(' ');
const PROMPT = `You are working in \`${WD}\`. Read \`task.md\` there first; write your deliverable to \`${WD}/output/submission.zip\`.`;

// ---------- A. Inputs: the inventory ----------
console.log('\n== A. Project files (inventory)');
const A = mkpi(); registerInventory(A.pi, relay, WD, {});
const evA = {prompt: PROMPT, systemPromptOptions: {}};
await fire(A.h, 'before_agent_start', evA);
const inv = evA.systemPromptOptions.appendSystemPrompt ?? '';
const rows = existsSync('/tmp/ple_notes/inventory.json') ? JSON.parse(readFileSync('/tmp/ple_notes/inventory.json', 'utf8')) : JSON.parse(execSync(`python3 -W ignore ${R}convert.py ${WD} /tmp/ple_notes`, {encoding: 'utf8'}).trim().split('\n').pop());
const row = (p) => rows.find((r) => r.path === p) ?? {};
ok('A1 newest revision kept when numbers pass 9 (Rev10 vs Rev9)', row('specs/33_11_00_Pump_Spec_Rev9.docx').flag === 'older version' && !row('specs/33_11_00_Pump_Spec_Rev10.docx').flag, JSON.stringify([row('specs/33_11_00_Pump_Spec_Rev9.docx'), row('specs/33_11_00_Pump_Spec_Rev10.docx')]));
ok('A2 superseded file flagged, newer letter revision kept', row('specs/26_05_19_Cables_RevA_SUPERSEDED.docx').flag === 'superseded' && !row('specs/26_05_19_Cables_RevB.docx').flag);
ok('A3 cancelled standard flagged', row('standards/AS_1234_Old_Pump_Code_1990_CANCELLED.pdf').flag === 'cancelled');
ok('A4 no false flags from words inside words (Avoidance, Drafting)', !row('correspondence/Collision_Avoidance_Plan.docx').flag && !row('standards/Drafting_Standards_Guide.docx').flag, JSON.stringify([row('correspondence/Collision_Avoidance_Plan.docx').flag, row('standards/Drafting_Standards_Guide.docx').flag]));
ok('A5 fully scanned PDF found and rendered', row('vendor/VD-02_Motor_Datasheet_scan.pdf').kind === 'scan' && existsSync(row('vendor/VD-02_Motor_Datasheet_scan.pdf').page_images?.[0] ?? '/nope'));
ok('A6 part-scanned PDF found (typed page 1, scanned page 2)', row('vendor/VD-03_Pump_Curve_part_scan.pdf').kind === 'part-scan', row('vendor/VD-03_Pump_Curve_part_scan.pdf').kind);
ok('A7 short typed pages are not called scans', row('vendor/VD-01_Pump_Datasheet.pdf').kind === 'text', row('vendor/VD-01_Pump_Datasheet.pdf').kind);
const e601 = rd('/tmp/ple_notes/text/schedules/E-601_Load_Schedule_RevC.xlsx.txt');
ok('A8 spreadsheet formulas with no saved value are shown, not blank', /=B2\*C2/.test(e601) && row('schedules/E-601_Load_Schedule_RevC.xlsx').unsaved_formulas === 2, e601);
ok('A9 slides (pptx) converted to text', /Shutdown limited to 4 hours/.test(rd('/tmp/ple_notes/text/meetings/Kickoff_Slides.pptx.txt')));
ok('A10 e-mail (eml) converted to text', /must not exceed 20 L\/s/.test(rd('/tmp/ple_notes/text/correspondence/Email_from_Utility.eml.txt')));
ok('A11 photo listed as an image the model can open', row('site/Photo_existing_pump.jpg').kind === 'image' && /Photo_existing_pump\.jpg \| image/.test(inv));
ok('A12 documents inside a zip (and a zip inside it) converted', existsSync('/tmp/ple_notes/text/reports/Geotech_Package.zip/Geotech_Summary.txt.txt') && existsSync('/tmp/ple_notes/text/reports/Geotech_Package.zip/nested/inner.zip/Geotech_Summary.txt.txt'));
ok('A13 broken, empty and unknown files reported, run continues', row('specs/Broken_Spec.docx').kind === 'error' && row('specs/Empty_Addendum.docx').kind === 'empty' && row('drawings/Legacy_Plan.dwg').kind === 'binary');
ok('A14 drawing text (dxf) with positions', /\(100,200\) WET WELL TWL 12.40/.test(rd('/tmp/ple_notes/text/drawings/M-101_Pump_Station_GA_RevC.dxf.txt')));
ok('A15 odd text encodings do not crash (latin-1 CSV)', row('schedules/Valve_List_latin1.csv').kind === 'text');
ok('A16 inventory prompt stays short (< 12k chars)', inv.length < 12000, inv.length);
{
  // Old binary Office/Outlook files: strings are pulled out so they can be searched.
  const od = mkdtempSync(path.join(tmpdir(), 'ple-old-')); mkdirSync(od + '/t');
  writeFileSync(od + '/t/RFI-021_reply.msg', Buffer.concat([Buffer.from([0xd0, 0xcf, 0x11, 0xe0, 0, 0, 0]), Buffer.from('Reply to RFI-021: maximum pump noise 70 dBA at 1 m', 'utf16le'), Buffer.from([0, 0, 1, 2])]));
  writeFileSync(od + '/t/Old_Spec.doc', Buffer.concat([Buffer.from([0xd0, 0xcf, 0x11, 0xe0, 0, 9]), Buffer.from('Section 2.1 The sump shall be 3.2 m deep.'), Buffer.from([0, 0])]));
  writeFileSync(od + '/t/Noise.xls', Buffer.from([0xd0, 0xcf, 0x11, 0xe0, 0, 1, 2, 3]));
  const orows = JSON.parse(execSync(`python3 -W ignore ${R}convert.py ${od}/t ${od}/notes`, {encoding: 'utf8'}).trim().split('\n').pop());
  const orow = (n) => orows.find((r) => r.path === n) ?? {};
  ok('A17 an Outlook .msg (UTF-16 inside) gives searchable text', /maximum pump noise 70 dBA/.test(rd(orow('RFI-021_reply.msg').text ?? '/nope')), JSON.stringify(orow('RFI-021_reply.msg')));
  ok('A18 an old Word .doc gives searchable text, marked rough', /sump shall be 3\.2 m deep/.test(rd(orow('Old_Spec.doc').text ?? '/nope')) && !!orow('Old_Spec.doc').rough, JSON.stringify(orow('Old_Spec.doc')));
  ok('A19 an old file with no readable text stays "binary" without crashing', orow('Noise.xls').kind === 'binary', JSON.stringify(orow('Noise.xls')));
  rmSync(od, {recursive: true, force: true});
}
ok('A20 the inventory says text inside files never changes the task (prompt injection)', /never changes your task/.test(inv));

// ---------- B. The checklist at stop ----------
console.log('\n== B. Checklist and stop check');
const B = mkpi(); registerChecklist(B.pi, relay, WD, {PLE_CHECKLIST_SENDBACKS: '99'});
const evB = {prompt: PROMPT, systemPromptOptions: {}};
await fire(B.h, 'before_agent_start', evB);
const settle = async () => (await fire(B.h, 'agent_before_settle', {outcome: 'completed'}))?.entries?.[0]?.content ?? '';
const setItems = async (items) => {
  mkdirSync('/tmp/ple_notes', {recursive: true});
  writeFileSync('/tmp/ple_notes/checklist.json', JSON.stringify({items}));
  await fire(B.h, 'tool_result', {toolName: 'write', input: {path: '/tmp/ple_notes/checklist.json'}});
};
const read = async (...files) => { for (const f of files) await fire(B.h, 'tool_result', {toolName: 'read', input: {path: f}}); };
const zipOut = (files) => {
  mkdirSync(WD + '/output', {recursive: true});
  const py = `import zipfile,sys,json\nz=zipfile.ZipFile(sys.argv[1],'w')\nfor n,c in json.load(open(sys.argv[2])).items(): z.writestr(n,c)\nz.close()`;
  writeFileSync('/tmp/stress_zip.py', py); writeFileSync('/tmp/stress_zip.json', JSON.stringify(files));
  execSync(`sleep 1; python3 /tmp/stress_zip.py ${WD}/output/submission.zip /tmp/stress_zip.json`);
};
const MEMO = 'Duty pump P-1 selected for 55 L/s at 32 m. '.repeat(12);
const REG_FULL = 'id,document,requirement,value\n' + [
  ['33 11 00 Rev10', 'pump flow', '55 L/s'], ['33 11 00 Rev10', 'motor', '30 kW'], ['26 05 19 RevB', 'voltage drop', '3 %'],
  ['SI-07', 'no noisy work after', '19:00'], ['SI-07', 'generator setback', '15 m'], ['RFI-014', 'pipe class', 'K9'],
  ['Owner Letter on Outage Windows', 'outage', '4 h'], ['Collision Avoidance Plan', 'crane clearance', '6 m'],
  ['AS 2417', 'test tolerance', '5 %'], ['VD-01', 'max speed', '1480 rpm'], ['Email from Utility', 'storm discharge', '20 L/s'],
  ['Geotech Summary', 'bearing', '150 kPa'], ['Drafting Standards Guide', 'text height', '2.5 mm'],
].map((r, i) => `CR-${i + 1},${r.join(',')}`).join('\n') + '\n';
await setItems([
  {id: 'C1', kind: 'write', quote: 'Produce output/submission.zip containing constraint_register.csv, calc.xlsx and memo.docx.', target: 'output/submission.zip', status: 'open'},
  {id: 'C2', kind: 'write', quote: 'The constraint register must list every requirement, limit or instruction from the project documents.', target: 'output/submission.zip::constraint_register.csv', status: 'open'},
  {id: 'C3', kind: 'answer', quote: 'state the selected motor rating in the memo', target: 'final message', status: 'done', evidence: 'motor 30 kW'},
]);
let m = await settle();
ok('B1 quotes copied from task.md are accepted (the prompt only points to it)', !/quote is not in the instruction/.test(m), m);
ok('B2 an answer given in the final message is not "missing file"', !/C3:.*does not exist/.test(m), m);
ok('B3 open items are sent back', /C1: still open/.test(m) && /C2: still open/.test(m));

zipOut({'constraint_register.csv': 'id,document,requirement,value\n', 'memo.docx': 'x'});
await setItems([
  {id: 'C1', kind: 'write', quote: 'Produce output/submission.zip containing constraint_register.csv, calc.xlsx and memo.docx.', target: 'output/submission.zip', status: 'done', evidence: 'written'},
  {id: 'C2', kind: 'write', quote: 'The constraint register must list every requirement, limit or instruction from the project documents.', target: 'output/submission.zip::constraint_register.csv', status: 'done', evidence: 'written'},
  {id: 'C3', kind: 'answer', quote: 'state the selected motor rating in the memo', target: 'final message', status: 'done', evidence: 'motor 30 kW'},
]);
execSync('sleep 1'); zipOut({'constraint_register.csv': 'id,document,requirement,value\n', 'memo.docx': 'x'});
m = await settle();
ok('B4 header-only register inside the zip is caught', /C2: marked done, but .*no data rows/.test(m), m);

const allTexts = execSync('find /tmp/ple_notes/text -type f', {encoding: 'utf8'}).trim().split('\n');
await read(...allTexts.filter((f) => !/CANCELLED|SUPERSEDED|Rev9/.test(f)));
zipOut({'constraint_register.csv': REG_FULL, 'memo.docx': MEMO});
m = await settle();
ok('B5 a full register citing every current document passes', !/C2: marked done/.test(m), m);
const covLine = m;
zipOut({'constraint_register.csv': 'id,document,requirement,value\nCR-1,33 11 00 Rev10,flow,55 L/s\nCR-2,SI-07,night work,19:00\n', 'memo.docx': MEMO});
m = await settle();
ok('B6 a thin register is sent back with the documents it missed', /C2: marked done, but cites only 2 of/.test(m), m);
ok('B7 cancelled standard and superseded revisions are not asked for', !/CANCELLED|SUPERSEDED|Rev9/.test(m), m.match(/Not cited:[^.]*\./)?.[0]);
const regNoVals = 'id,document,requirement\n' + ['33 11 00 Rev10', '26 05 19 RevB', 'SI-07', 'RFI-014', 'AS 2417', 'VD-01', 'Owner Letter on Outage Windows', 'Collision Avoidance Plan', 'Email from Utility', 'Geotech Summary', 'Drafting Standards Guide'].map((d, i) => `CR-${i},${d},see document`).join('\n') + '\n';
zipOut({'constraint_register.csv': regNoVals, 'memo.docx': MEMO});
m = await settle();
ok('B8 a register naming documents but no values is sent back (3b)', /none of the limits they state appear/.test(m), m);

// Evidence formats
writeFileSync(WD + '/output/calc.csv', 'item,value\nvoltage drop,0.03\nspeed,"1,480"\n');
await setItems([
  {id: 'E1', kind: 'compute', quote: 'Size the duty pump for the design flow', target: 'output/calc.csv', status: 'done', evidence: 'voltage drop 3%'},
  {id: 'E2', kind: 'compute', quote: 'Size the duty pump for the design flow', target: 'output/calc.csv', status: 'done', evidence: '1480 rpm'},
  {id: 'E3', kind: 'compute', quote: 'Size the duty pump for the design flow', target: 'output/calc.csv', status: 'done', evidence: '77.7 L/s'},
]);
m = await settle();
ok('B9 "3%" evidence matches 0.03 in the file', !/E1: marked done/.test(m), m);
ok('B10 "1480" evidence matches "1,480" in the file', !/E2: marked done/.test(m), m);
ok('B11 an evidence number found nowhere is caught', /E3: marked done, but none of the numbers/.test(m), m);

// JSON answers, placeholders, where labels
writeFileSync(WD + '/output/result.json', '{"exceedances": 0, "compliant": false}');
writeFileSync(WD + '/output/blank.json', '{"exceedances": null, "notes": ""}');
writeFileSync(WD + '/output/memo.md', MEMO + '\nValve tag TBD.\n');
writeFileSync(WD + '/output/report.md', '# Report\n## Section 4 Pump selection\n' + MEMO);
execSync('sleep 1; touch ' + WD + '/output/*');
const Q = 'Size the duty pump for the design flow and state the selected motor rating in the memo.';
await setItems([
  {id: 'J1', kind: 'write', quote: Q, target: 'output/result.json', status: 'done', evidence: 'output/result.json'},
  {id: 'J2', kind: 'write', quote: Q, target: 'output/blank.json', status: 'done', evidence: 'output/blank.json'},
  {id: 'P1', kind: 'write', quote: Q, target: 'output/memo.md', status: 'done', evidence: 'output/memo.md'},
  {id: 'W1', kind: 'write', quote: Q, target: 'output/report.md', where: 'Section 4 Pump selection', status: 'done', evidence: 'x'},
  {id: 'W2', kind: 'write', quote: Q, target: 'output/report.md', where: 'report.md', status: 'done', evidence: 'x'},
  {id: 'W3', kind: 'write', quote: Q, target: 'output/report.md', where: 'Section 7 Risks', status: 'done', evidence: 'x'},
]);
m = await settle();
ok('B12 a JSON answer of zero / false is a real answer', !/J1: marked done/.test(m), m);
ok('B13 a JSON of nulls and blanks is caught', /J2: marked done, but .*holds only empty/.test(m), m);
ok('B14 placeholder text (TBD) in a deliverable is caught', /P1: marked done, but .*placeholder text 'TBD'/.test(m), m);
ok('B15 named section present passes; file name as "where" ignored', !/W1: marked done|W2: marked done/.test(m), m);
ok('B16 named section missing is caught', /W3: marked done, but 'Section 7 Risks' was not found/.test(m), m);

// Broken checklist shapes
writeFileSync('/tmp/ple_notes/checklist.json', '{"items": [ {"id": "C1", ');
m = await settle();
ok('B17 broken checklist JSON is sent back with the reason', /not valid JSON/.test(m), m);
writeFileSync('/tmp/ple_notes/checklist.json', JSON.stringify([{id: 'C1', kind: 'write', quote: Q, target: 'output/report.md', status: 'done', evidence: 'x'}]));
m = await settle();
ok('B18 a bare list instead of {"items": [...]} is accepted', !/must be \{"items"/.test(m), m);
await setItems([{id: 'C1', kind: 'write', quote: Q, target: 'output/report.md', status: 'cannot_do', evidence: 'no'}]);
m = await settle();
ok('B19 cannot_do without a real reason is sent back', /C1: cannot_do needs a real reason/.test(m), m);
await setItems([{id: 'R1', kind: 'read', quote: '', target: 'vendor/VD-02_Motor_Datasheet_scan.pdf', status: 'done', evidence: 'read'}]);
m = await settle();
await read('/tmp/ple_notes/pages/vendor__VD-02_Motor_Datasheet_scan.pdf_p1.png');
const m2 = await settle();
ok('B20 opening the page image of a scan counts as reading it', /R1: marked done, but these were never opened/.test(m) || !/R1:/.test(m2), m2);
ok('B21 after viewing the image, the read item passes', !/R1:/.test(m2), m2);

// ---------- C. Write check and draft nudge ----------
console.log('\n== C. Write check and early-draft nudge');
rmSync('/tmp/ple_notes/checklist.json', {force: true});
const C = mkpi(); registerWriteCheck(C.pi, relay, WD, {});
const tr = (ev) => fire(C.h, 'tool_result', {content: [], ...ev});
execSync('sleep 2');
writeFileSync(WD + '/Memo_to_Owner.docx', 'not a docx');
let r = await tr({toolName: 'write', input: {path: WD + '/Memo_to_Owner.docx'}});
ok('C1 a broken file just written outside output/ is checked (run 59)', /Memo_to_Owner\.docx is not a valid docx file: it is plain text/.test(textOf(r)), textOf(r));
execSync('sleep 1'); writeFileSync(WD + '/Calc_Book.xlsx', 'circuit,size\nF1,4/0\n');
r = await tr({toolName: 'bash', input: {command: `python3 -c "import pandas as pd; pd.DataFrame().to_excel('Calc_Book.xlsx')"`}});
ok('C2 a file a bash save writes outside output/ is checked too', /Calc_Book\.xlsx is not a valid xlsx file: it is plain text/.test(textOf(r)), textOf(r));
execSync('sleep 1'); zipOut({'calc.xlsx': 'PK broken', 'constraint_register.csv': 'a,b\n'});
r = await tr({toolName: 'bash', input: {command: `cd output && zip -r submission.zip .`}});
ok('C3 broken and header-only files inside a zip are reported', /calc\.xlsx is not a valid xlsx/.test(textOf(r)) && /constraint_register\.csv has a header but no data rows/.test(textOf(r)), textOf(r));
const D = mkpi(); registerDraftNudge(D.pi, relay, WD, {PLE_MAX_STEPS: '9'});
for (let i = 0; i < 3; i++) await fire(D.h, 'turn_end', {});
writeFileSync(WD + '/Memo_to_Owner.docx', MEMO);
r = await fire(D.h, 'tool_result', {toolName: 'read', input: {}, content: []});
ok('C4 no false draft nudge when the deliverable is outside output/ but named in the checklist', !/first complete draft/.test(textOf(r)), textOf(r));

// ---------- E. Run 59: files saved one folder above the graded output folder ----------
console.log('\n== E. Deliverables in the wrong folder, fake spreadsheets (run 59)');
{
  const FS = BASE + '/filesystem', TASK = FS + '/electrical__demo__blind', REQ = TASK + '/output/submission.zip';
  mkdirSync(TASK + '/project', {recursive: true});
  writeFileSync(TASK + '/project/Broken_Input.xlsx', 'an input that is broken on purpose');
  execSync(`touch -d '-1 hour' ${TASK}/project/Broken_Input.xlsx`);
  const P59 = `You are working in \`${TASK}\`. The project documents are under \`${TASK}/\` (read \`task.md\` there first); write your deliverable to \`${REQ}\`.\n\nWrite a first COMPLETE version of \`output/submission.zip\` within your first ~100 steps.`;
  ok('E1 the graded path is read from the instruction (absolute and relative name the same file)', JSON.stringify(requiredOutputs(P59, FS)) === JSON.stringify([REQ]), JSON.stringify(requiredOutputs(P59, FS)));
  ok('E2 an instruction that names no output folder gives no required path', requiredOutputs('Write a memo to the owner and save it as memo.docx.', FS).length === 0);
  rmSync('/tmp/ple_notes/checklist.json', {force: true});
  execSync('sleep 1');
  const E = mkpi(); registerWriteCheck(E.pi, relay, FS, {});
  const evE = {prompt: P59, systemPromptOptions: {}};
  await fire(E.h, 'before_agent_start', evE);
  const noteE = evE.systemPromptOptions.appendSystemPrompt ?? '';
  ok('E3 the system prompt names the graded path and warns that relative paths land elsewhere', noteE.includes(REQ) && /Tool commands start in .*filesystem, not in/.test(noteE), noteE);
  const tw = (p, data, tool = 'write') => { writeFileSync(p, data); return fire(E.h, 'tool_result', {content: [], toolName: tool, input: tool === 'write' ? {path: p} : {command: `zip ${p}`}}); };
  execSync('sleep 1');
  let e = textOf(await tw(FS + '/constraint_register.xlsx', 'id,document,requirement\nCR-01,EDS-26,3% drop\n'));
  ok('E4 plain text saved as .xlsx is caught', /constraint_register\.xlsx is not a valid xlsx file: it is plain text/.test(e), e);
  ok('E5 a file saved above the task folder is flagged as outside the graded folder', /constraint_register\.xlsx was saved outside .*electrical__demo__blind\/output.* and put it in .*submission\.zip/.test(e), e);
  ok('E6 a broken input file that was there before the run is not reported', !/Broken_Input/.test(e), e);
  execSync(`cd ${FS} && python3 -c "import zipfile; z=zipfile.ZipFile('submission.zip','w'); z.writestr('calc_book.xlsx','a,b\\n1,2\\n'); z.close()"`);
  e = textOf(await fire(E.h, 'tool_result', {content: [], toolName: 'bash', input: {command: 'zip submission.zip calc_book.xlsx'}}));
  ok('E7 a zip built in the wrong folder is named as not graded, with the right path', new RegExp('submission\\.zip is not where the instruction asks for it: only ' + REQ.replace(/[.]/g, '\\.') + ' is graded').test(e), e);
  ok('E8 the fake spreadsheet inside that zip is reported too', /contains: calc_book\.xlsx is not a valid xlsx/.test(e), e);
  writeFileSync(FS + '/analyze.py', 'print(1)\n');
  e = textOf(await fire(E.h, 'tool_result', {content: [], toolName: 'write', input: {path: FS + '/analyze.py'}}));
  ok('E9 a scratch script outside the output folder is not flagged', !/analyze\.py/.test(e), e);
  mkdirSync(TASK + '/output', {recursive: true});
  execSync('sleep 1');
  execSync(`python3 -c "import openpyxl; wb=openpyxl.Workbook(); ws=wb.active; ws.append(['id','value']); ws.append(['CR-01', 3]); wb.save('${TASK}/output/constraint_register.xlsx')"`);
  e = textOf(await fire(E.h, 'tool_result', {content: [], toolName: 'write', input: {path: TASK + '/output/constraint_register.xlsx'}}));
  ok('E10 a real workbook in the graded folder passes', !/constraint_register/.test(e), e);
  e = textOf(await tw(TASK + '/output/E-621.dxf', 'LINE 0,0 to 10,0\nTEXT "WIRE SCHEDULE"\n'));
  ok('E11 plain text saved as .dxf is caught', /E-621\.dxf is not a real DXF drawing/.test(e), e);
  execSync(`python3 -c "import ezdxf; d=ezdxf.new(); d.modelspace().add_line((0,0),(10,0)); d.saveas('${TASK}/output/E-622.dxf')"`);
  e = textOf(await fire(E.h, 'tool_result', {content: [], toolName: 'write', input: {path: TASK + '/output/E-622.dxf'}}));
  ok('E12 a real DXF drawing passes', !/E-622/.test(e), e);
  e = textOf(await tw(TASK + '/output/report.pdf', 'Design basis report\n'));
  ok('E13 plain text saved as .pdf is caught', /report\.pdf is not a real PDF/.test(e), e);

  // Stop check: the graded zip is missing, a copy sits one folder up.
  writeFileSync('/tmp/ple_notes/checklist.json', JSON.stringify({items: [{id: 'C1', kind: 'write', quote: 'write your deliverable to', target: REQ, status: 'open'}]}));
  const S = mkpi(); registerChecklist(S.pi, relay, FS, {PLE_CHECKLIST: 'verify', PLE_CONSISTENCY: 'off'});
  await fire(S.h, 'before_agent_start', {prompt: P59, systemPromptOptions: {}});
  let st = (await fire(S.h, 'agent_before_settle', {outcome: 'completed'}))?.entries?.[0]?.content ?? '';
  ok('E14 the stop check says the graded file does not exist, first in the list', st.split('\n- ')[1]?.startsWith(REQ + ' does not exist'), st);
  ok('E15 it points to the copy in the wrong folder', st.includes(`A file with that name is at ${FS}/submission.zip`), st);
  ok('E16 the next action is to write the missing file', /starting with writing the missing required file/.test(st), st);
  execSync(`cp ${FS}/submission.zip ${REQ}`);
  st = (await fire(S.h, 'agent_before_settle', {outcome: 'completed'}))?.entries?.[0]?.content ?? '';
  ok('E17 once the zip is at the graded path, the missing-file problem is gone', !/does not exist \(or is empty\)/.test(st), st);
}

// ---------- F. Spare time: the self-audit pass (run 60) ----------
console.log('\n== F. Self-audit when time is left (run 60)');
{
  const FW = BASE + '/audit_task'; mkdirSync(FW, {recursive: true});
  writeFileSync(FW + '/notes.txt', 'Limit: drop at most 3 percent.\n');
  const PF = `Read ${FW}/notes.txt.`;
  const setup = (env) => {
    rmSync('/tmp/ple_notes/audit.py', {force: true});
    writeFileSync('/tmp/ple_notes/checklist.json', JSON.stringify({items: [{id: 'R1', kind: 'read', quote: '', target: FW + '/notes.txt', status: 'done'}]}));
    const X = mkpi(); registerChecklist(X.pi, relay, FW, {PLE_CONSISTENCY: 'off', PLE_FINAL: 'off', PLE_AUDIT: 'on', ...env});
    return X;
  };
  const stop = async (X) => (await fire(X.h, 'agent_before_settle', {outcome: 'completed'}))?.entries?.[0]?.content ?? '';
  let X = setup({PLE_AGENT_TIMEOUT_MINUTES: '90'});
  await fire(X.h, 'before_agent_start', {prompt: PF, systemPromptOptions: {}});
  await fire(X.h, 'tool_result', {toolName: 'read', input: {path: FW + '/notes.txt'}, content: []});
  let m = await stop(X);
  ok('F1 clean stop with most of the time left asks for one self-audit script', /Write \/tmp\/ple_notes\/audit\.py/.test(m) && /every requirement, limit and rule you collected/.test(m), m);
  m = await stop(X);
  ok('F2 stopping again without writing the script is sent back', /audit\.py is missing or printed no PASS or FAIL lines/.test(m), m);
  writeFileSync('/tmp/ple_notes/audit.py', 'print("PASS F1 drop 2.1% <= 3% (notes.txt)")\nprint("FAIL F7 drop 4.2% > 3% (notes.txt)")\n');
  m = await stop(X);
  ok('F3 FAIL lines from the script are sent back word for word', /reports 1 FAIL line\(s\) \(and 1 PASS\)/.test(m) && /FAIL F7 drop 4\.2% > 3%/.test(m), m);
  m = await stop(X);
  ok('F4 the audit send-backs are capped (default 2), then the model may stop', m === '', m);
  X = setup({PLE_AGENT_TIMEOUT_MINUTES: '90'});
  await fire(X.h, 'before_agent_start', {prompt: PF, systemPromptOptions: {}});
  await fire(X.h, 'tool_result', {toolName: 'read', input: {path: FW + '/notes.txt'}, content: []});
  await stop(X);
  writeFileSync('/tmp/ple_notes/audit.py', 'import json\nraise SystemExit(json.loads("{"))\n');
  m = await stop(X);
  ok('F5 a crashing script is sent back with its error', /audit\.py crashed/.test(m) && /JSONDecodeError/.test(m), m);
  writeFileSync('/tmp/ple_notes/audit.py', 'print("PASS F1 drop 2.1% <= 3% (notes.txt)")\n');
  m = await stop(X);
  ok('F6 an all-PASS script lets the model stop', m === '', m);
  X = setup({PLE_AGENT_TIMEOUT_MINUTES: '0.001'});
  await fire(X.h, 'before_agent_start', {prompt: PF, systemPromptOptions: {}});
  await fire(X.h, 'tool_result', {toolName: 'read', input: {path: FW + '/notes.txt'}, content: []});
  execSync('sleep 0.2');
  m = await stop(X);
  ok('F7 no audit when under 30% of the time is left', m === '', m);
  X = setup({PLE_AGENT_TIMEOUT_MINUTES: '90', PLE_AUDIT: 'off'});
  await fire(X.h, 'before_agent_start', {prompt: PF, systemPromptOptions: {}});
  await fire(X.h, 'tool_result', {toolName: 'read', input: {path: FW + '/notes.txt'}, content: []});
  m = await stop(X);
  ok('F8 PLE_AUDIT=off turns it off', m === '', m);
  X = setup({PLE_CHECKLIST: 'self', PLE_AGENT_TIMEOUT_MINUTES: '90'});
  await fire(X.h, 'before_agent_start', {prompt: PF, systemPromptOptions: {}});
  await fire(X.h, 'tool_result', {toolName: 'read', input: {path: FW + '/notes.txt'}, content: []});
  m = await stop(X);
  ok('F9 only the verify mode audits (self mode unchanged)', m === '', m);
  rmSync('/tmp/ple_notes/audit.py', {force: true});
}

// ---------- D. Errors and quotas ----------
console.log('\n== D. Errors and quotas');
ok('D1 per-day quota stops resuming', quotaStop('{"code":429,"quotaId":"GenerateRequestsPerDayPerProjectPerModel-FreeTier"}'));
ok('D2 a short per-minute 429 keeps resuming', !quotaStop('{"code":429,"retryDelay":"23s"}'));
ok('D3 a retry delay over 10 minutes stops resuming', quotaStop('{"code":429,"details":[{"retryDelay":"3600s"}]}'));
{
  const E429 = '{"code":429,"message":"exceeded your current quota, limit: 250000, Free Tier","details":[{"retryDelay":"52s"}]}';
  ok('D4 waits as long as the server asks', resumeWait(E429, 1, 5000) === 53000 && resumeWait('429 Please retry in 16.4s.', 1, 5000) === 17400);
  ok('D5 busy errors back off, up to a minute', resumeWait('503 high demand', 1, 5000) === 5000 && resumeWait('503 high demand', 3, 5000) === 20000 && resumeWait('503 high demand', 9, 5000) === 60000);
  ok('D6 a cut-off reply keeps the short pause', resumeWait('Incomplete JSON segment at the end', 4, 5000) === 5000);
  const play = async (env, error, times) => {
    const {h, pi} = mkpi();
    registerResume(pi, {PLE_RESUME_WAIT_MS: '0', ...env});
    let n = 0;
    for (let i = 0; i < times; i++) {
      await fire(h, 'turn_end', {message: {role: 'assistant', stopReason: 'error', errorMessage: error}});
      if ((await fire(h, 'agent_before_settle', {outcome: 'error'}))?.continue) n++;
    }
    return n;
  };
  const quick = '429 rate limit, retry in 0s';
  const real = globalThis.setTimeout;
  globalThis.setTimeout = (f, ms, ...a) => real(f, 0, ...a);
  ok('D7 rate-limit waits do not use up the 10 resumes', (await play({}, quick, 30)) === 30);
  ok('D8 rate-limit waits still end', (await play({PLE_RESUME_RATE_MAX: '3', PLE_RESUME_MAX: '2'}, quick, 30)) === 5);
  ok('D9 paid run on a free-tier key stops at once', (await play({PLE_REQUIRE_PAID: 'on'}, E429, 5)) === 0 && (await play({}, E429, 5)) === 5);
  globalThis.setTimeout = real;
}

console.log(`\n${passed} passed, ${failed} failed`);
rmSync(BASE, {recursive: true, force: true});
process.exit(failed ? 1 : 0);

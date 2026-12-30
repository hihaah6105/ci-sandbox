import {execSync} from 'node:child_process';
import {readFileSync, writeFileSync, mkdirSync} from 'node:fs';
// Offline smoke test of the extensions with a fake agent and a local relay.
// Run from the repo root:  node --experimental-strip-types tests/smoke_extensions.mjs
// No model, no network. Uses a temp task folder and /tmp/ple_notes.
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {mkdtempSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
const R = path.join(path.dirname(fileURLToPath(import.meta.url)), '..') + '/';
const {registerChecklist} = await import(R + 'checklist.ts');
const {registerInventory} = await import(R + 'inventory.ts');
const {registerResume} = await import(R + 'resume.ts');
const {registerWriteCheck, registerDraftNudge} = await import(R + 'writecheck.ts');
const WD = mkdtempSync(path.join(tmpdir(), 'ple-smoke-')) + '/task';
rmSync('/tmp/ple_notes', {recursive: true, force: true});
for (const d of ['site', 'specs', 'output']) mkdirSync(WD + '/' + d, {recursive: true});
writeFileSync(WD + '/task.md', 'Write output/constraint_register.csv listing every requirement from the project documents, and write output/MOP.md describing the procedure.\n');
writeFileSync(WD + '/site/SI-04_Site_Instruction.txt', 'Hold time shall be 336 h.\n');
writeFileSync(WD + '/site/SI-05_Site_Instruction.txt', 'Discharge must not exceed 50 gpm.\n');
writeFileSync(WD + '/specs/23_25_16_Cleaning.txt', 'Velocity shall be at least 5 fps.\n');
const handlers = {};
const pi = {on: (e, h) => (handlers[e] ??= []).push(h)};
const relay = async (route, body) => {
  if (route === 'exec') { try { return {output: execSync(body.command, {shell: '/bin/bash', encoding: 'utf8', maxBuffer: 1e8})}; } catch (e) { return {output: (e.stdout ?? '') + (e.stderr ?? '')}; } }
  if (route === 'read_file') return {content_b64: readFileSync(body.path).toString('base64')};
  throw new Error('route ' + route);
};
const fire = async (e, ev) => { let out; for (const h of handlers[e] ?? []) { const r = await h(ev); if (r) out = r; } return out; };
const env = {PLE_CHECKLIST_SENDBACKS: '9', PLE_FINAL: 'off'};  // no mode/inventory variables, as in the official runner; more send-backs so every case can be checked
registerInventory(pi, relay, WD, env); registerChecklist(pi, relay, WD, {...env, PLE_AUDIT: 'on'}); registerResume(pi, {PLE_RESUME_WAIT_MS: '0'});
let failed = 0;
const ok = (name, cond) => { if (!cond) failed++; console.log((cond ? 'PASS ' : 'FAIL ') + name); };
// 1. start: prompt gets checklist note + inventory
const ev = {prompt: readFileSync(WD + '/task.md', 'utf8'), systemPromptOptions: {}};
await fire('before_agent_start', ev);
const sp = ev.systemPromptOptions.appendSystemPrompt ?? '';
ok('checklist note appended by default', sp.includes('Working method (checklist)'));
ok('register rule (rung 3) in note', sp.includes('constraint or requirements register'));
ok('inventory appended by default', sp.includes('Project file inventory'));
// 2. stop with no checklist -> sent back
let r = await fire('agent_before_settle', {outcome: 'completed'});
ok('sent back when no checklist', r?.continue === true && /no checklist/i.test(r.entries[0].content));
// 3. checklist + stub deliverables
mkdirSync('/tmp/ple_notes', {recursive: true});
writeFileSync(WD + '/output/constraint_register.csv', 'id,document,requirement\nCR-01,23 25 16,v >= 5 fps\n');
writeFileSync(WD + '/output/MOP.md', '# MOP\nShort.');
const items = [
 {id:'C1',kind:'write',quote:'Write output/constraint_register.csv listing every requirement from the project documents',target:'output/constraint_register.csv',status:'done',evidence:'output/constraint_register.csv'},
 {id:'C2',kind:'write',quote:'write output/MOP.md describing the procedure',target:'output/MOP.md',status:'done',evidence:'output/MOP.md'}];
writeFileSync('/tmp/ple_notes/checklist.json', JSON.stringify({items}));
await fire('tool_result', {toolName: 'write', input: {path: '/tmp/ple_notes/checklist.json'}});
for (const f of ['site/SI-04_Site_Instruction.txt','site/SI-05_Site_Instruction.txt','specs/23_25_16_Cleaning.txt'])
  await fire('tool_result', {toolName: 'read', input: {path: WD + '/' + f}});
execSync('sleep 1; touch ' + WD + '/output/*');
r = await fire('agent_before_settle', {outcome: 'completed'});
const msg = r?.entries?.[0]?.content ?? '';
ok('register coverage send-back (rung 3)', /cites only 1 of the 3 project documents/.test(msg));
ok('short MOP send-back (rung 2.3)', /under 300 characters/.test(msg));
ok('review order: thin file before uncovered sources (rung 4d)', msg.indexOf('under 300') >= 0 && msg.indexOf('under 300') < msg.indexOf('cites only'));
// 3b. unread requirement document (text copy only) and values check
mkdirSync('/tmp/ple_notes/text/task/site', {recursive: true});
writeFileSync('/tmp/ple_notes/text/task/site/SI-07_Site_Instruction.pdf.txt', 'Rinse water shall not exceed 40 NTU.\n');
writeFileSync(WD + '/output/constraint_register.csv', 'id,document,requirement\nCR-01,23 25 16,velocity\nCR-02,SI-04,hold\nCR-03,SI-05,discharge\n');
r = await fire('agent_before_settle', {outcome: 'completed'});
const msg3 = r?.entries?.[0]?.content ?? '';
ok('values missing flagged (rung 3b)', /none of the limits they state appear/.test(msg3) && /SI-04/.test(msg3));
writeFileSync(WD + '/output/constraint_register.csv', 'id,document,requirement,value\nCR-01,23 25 16,velocity,5 fps\nCR-02,SI-04,hold,336 h\nCR-03,SI-05,discharge,50 gpm\n');
writeFileSync('/tmp/ple_notes/text/task/site/SI-08_Site_Instruction.pdf.txt', 'Crews must not exceed 2.\n');
writeFileSync('/tmp/ple_notes/text/task/site/SI-09_Site_Instruction.pdf.txt', 'Work shall stop above 95 F.\n');
writeFileSync('/tmp/ple_notes/text/task/site/SI-10_Site_Instruction.pdf.txt', 'Flushing is prohibited after 18:00.\n');
r = await fire('agent_before_settle', {outcome: 'completed'});
const msg4 = r?.entries?.[0]?.content ?? '';
ok('unopened requirement documents named (rung 3)', /SI-07_Site_Instruction.pdf.txt \(not opened yet\)/.test(msg4));
rmSync('/tmp/ple_notes/text', {recursive: true, force: true});
// 4. fix deliverables -> no send-back
writeFileSync(WD + '/output/constraint_register.csv', 'id,document,requirement\nCR-01,23 25 16,v 5 fps\nCR-02,SI-04,336 h\nCR-03,SI-05,50 gpm\n');
writeFileSync(WD + '/output/MOP.md', '# MOP\n' + 'Flush, clean, rinse and passivate each circuit. '.repeat(10));
r = await fire('agent_before_settle', {outcome: 'completed'});
ok('complete with time left: one self-audit pass is asked (run 60)', /Write \/tmp\/ple_notes\/audit\.py/.test(r?.entries?.[0]?.content ?? ''), r?.entries?.[0]?.content);
writeFileSync('/tmp/ple_notes/audit.py', 'print("PASS hold time 336 h (SI-04)")\n');
r = await fire('agent_before_settle', {outcome: 'completed'});
ok('no send-back when complete and the audit passes', !r);
rmSync('/tmp/ple_notes/audit.py', {force: true});
// 8. run 52: a file name or a vague phrase in "where" is not a false done
{
  const items8 = [
   {id:'W1',kind:'write',quote:'Write output/constraint_register.csv listing every requirement from the project documents',target:'output/constraint_register.csv',where:'constraint_register.csv',status:'done',evidence:'output/constraint_register.csv'},
   {id:'W2',kind:'write',quote:'write output/MOP.md describing the procedure',target:'output/MOP.md',where:'Full document',status:'done',evidence:'output/MOP.md'},
   {id:'W3',kind:'write',quote:'write output/MOP.md describing the procedure',target:'output/MOP.md',where:'Section 9 Passivation',status:'done',evidence:'output/MOP.md'}];
  writeFileSync('/tmp/ple_notes/checklist.json', JSON.stringify({items: items8}));
  execSync('sleep 1; touch ' + WD + '/output/*');
  const r8b = await fire('agent_before_settle', {outcome: 'completed'});
  const m8 = r8b?.entries?.[0]?.content ?? '';
  ok('file name or vague "where" not sent back (run 52)', !/W1:|W2:/.test(m8));
  ok('missing real section still sent back', /W3: marked done, but 'Section 9 Passivation' was not found/.test(m8));
}

// 5. resume: cut-off resumes, daily quota stops
await fire('turn_end', {message: {role: 'assistant', stopReason: 'error', errorMessage: 'Google stream ended without a finish reason', content: []}});
r = await fire('agent_before_settle', {outcome: 'error'});
ok('resume after cut-off (rung 1.2)', r?.continue === true);
await fire('turn_end', {message: {role: 'assistant', stopReason: 'error', errorMessage: '{"code":429,"quotaId":"GenerateRequestsPerDayPerProjectPerModel-FreeTier"}', content: []}});
r = await fire('agent_before_settle', {outcome: 'error'});
ok('daily quota stops resume (rung 2.2)', !r);

// 6. write check (rung 4a/4c): problems reported on the tool result right after the write
const pi2h = {}; const pi2 = {on: (e, h) => (pi2h[e] ??= []).push(h)};
registerWriteCheck(pi2, relay, WD, {});
const fire2 = async (ev) => { let out; for (const h of pi2h.tool_result ?? []) { const x = await h(ev); if (x) out = x; } return out; };
const textOf = (x) => (x?.content ?? []).map((c) => c.text ?? '').join(' ');
execSync('sleep 2');
writeFileSync(WD + '/output/flow_calc.csv', 'segment,flow_gpm\n');
r = await fire2({toolName: 'write', input: {path: WD + '/output/flow_calc.csv'}, content: [{type: 'text', text: 'ok'}]});
ok('header-only CSV flagged right after write (rung 4a)', /flow_calc\.csv has a header but no data rows/.test(textOf(r)) && /^ok/.test(textOf(r)));
r = await fire2({toolName: 'bash', input: {command: 'python3 x.py > out.txt'}, content: []});
ok('same problem not repeated (rung 4a)', !r);
r = await fire2({toolName: 'read', input: {path: WD + '/output/flow_calc.csv'}, content: []});
ok('reads are not checked (rung 4a)', !r);
execSync(`python3 -c "import openpyxl; wb=openpyxl.Workbook(); ws=wb.active; ws.append(['a','b']); ws.append([1,'=A2*2']); wb.save('${WD}/output/sizing.xlsx')"`);
writeFileSync(WD + '/output/summary.json', '{"total": null, "items": []}');
writeFileSync(WD + '/output/bad.docx', 'not a zip');
r = await fire2({toolName: 'bash', input: {command: 'python3 x.py --in notes.txt'}, content: []});
ok('bash without a deliverable path is not checked (run 52)', !r);
r = await fire2({toolName: 'bash', input: {command: 'python3 make.py output/sizing.xlsx'}, content: []});
const t6 = textOf(r);
ok('xlsx formula with no saved value flagged (rung 4c)', /sizing\.xlsx has 1 formula cell/.test(t6));
ok('empty JSON and broken docx flagged (rung 4a)', /summary\.json holds only empty/.test(t6) && /bad\.docx is not a valid docx/.test(t6));
const pi3h = {}; registerWriteCheck({on: (e, h) => (pi3h[e] ??= []).push(h)}, relay, WD, {PLE_WRITECHECK: 'off'});
ok('write check off switch', !pi3h.tool_result);

// 7. early-draft nudge (rung 4b)
const WD7 = mkdtempSync(path.join(tmpdir(), 'ple-draft-')); mkdirSync(WD7 + '/output');
const p7h = {}; registerDraftNudge({on: (e, h) => (p7h[e] ??= []).push(h)}, relay, WD7, {PLE_MAX_STEPS: '30'});
const tr7 = async () => { let o; for (const h of p7h.tool_result) { const x = await h({toolName: 'read', input: {}, content: []}); if (x) o = x; } return o; };
for (let i = 0; i < 9; i++) for (const h of p7h.turn_end) await h({});
ok('no nudge before a third of the steps (rung 4b)', !(await tr7()));
for (const h of p7h.turn_end) await h({});
const n7 = textOf(await tr7());
ok('nudge when no deliverable by a third of the steps (rung 4b)', /first complete draft/.test(n7));
ok('nudge only once (rung 4b)', !(await tr7()));
const WD8 = mkdtempSync(path.join(tmpdir(), 'ple-draft-')); mkdirSync(WD8 + '/output'); writeFileSync(WD8 + '/output/a.csv', 'x\n1\n');
const p8h = {}; registerDraftNudge({on: (e, h) => (p8h[e] ??= []).push(h)}, relay, WD8, {PLE_MAX_STEPS: '15'});
for (let i = 0; i < 6; i++) for (const h of p8h.turn_end) await h({});
let r8; for (const h of p8h.tool_result) r8 = await h({toolName: 'read', input: {}, content: []});
ok('no nudge when a deliverable exists (rung 4b)', !r8);

const WD9 = mkdtempSync(path.join(tmpdir(), 'ple-draft-')); mkdirSync(WD9 + '/output');
const p9h = {}; registerDraftNudge({on: (e, h) => (p9h[e] ??= []).push(h)}, relay, WD9, {PLE_MAX_STEPS: '160', PLE_AGENT_TIMEOUT_MINUTES: '0.0003'});
execSync('sleep 0.1');
let r9; for (const h of p9h.tool_result) r9 = await h({toolName: 'read', input: {}, content: []});
ok('nudge after a third of the time budget (run 52)', /first complete draft/.test(textOf(r9)));

console.log(failed ? `${failed} FAILED` : 'ALL PASSED');
process.exit(failed ? 1 : 0);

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
const env = {};  // official runner: no PLE_ variables
registerInventory(pi, relay, WD, env); registerChecklist(pi, relay, WD, env); registerResume(pi, {PLE_RESUME_WAIT_MS: '0'});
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
ok('register coverage send-back (rung 3)', /cites only 1 of the 3 documents/.test(msg));
ok('short MOP send-back (rung 2.3)', /under 300 characters/.test(msg));
// 4. fix deliverables -> no send-back
writeFileSync(WD + '/output/constraint_register.csv', 'id,document,requirement\nCR-01,23 25 16,v\nCR-02,SI-04,336 h\nCR-03,SI-05,50 gpm\n');
writeFileSync(WD + '/output/MOP.md', '# MOP\n' + 'Flush, clean, rinse and passivate each circuit. '.repeat(10));
r = await fire('agent_before_settle', {outcome: 'completed'});
ok('no send-back when complete', !r);
// 5. resume: cut-off resumes, daily quota stops
await fire('turn_end', {message: {role: 'assistant', stopReason: 'error', errorMessage: 'Google stream ended without a finish reason', content: []}});
r = await fire('agent_before_settle', {outcome: 'error'});
ok('resume after cut-off (rung 1.2)', r?.continue === true);
await fire('turn_end', {message: {role: 'assistant', stopReason: 'error', errorMessage: '{"code":429,"quotaId":"GenerateRequestsPerDayPerProjectPerModel-FreeTier"}', content: []}});
r = await fire('agent_before_settle', {outcome: 'error'});
ok('daily quota stops resume (rung 2.2)', !r);

console.log(failed ? `${failed} FAILED` : 'ALL PASSED');
process.exit(failed ? 1 : 0);

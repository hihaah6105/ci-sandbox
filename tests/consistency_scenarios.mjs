// Deliverables that contradict each other. The first cases have the shape of real
// contradictions found in graded runs.
// Run from the repo root:  node --experimental-strip-types tests/consistency_scenarios.mjs
import {execSync} from 'node:child_process';
import {mkdirSync, mkdtempSync, rmSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {consistencyProblems} from '../extension/consistency.ts';
import {registerStopCheck} from '../extension/stop_check.ts';
import {cleanContainer, finish, makeAgent, makeTask, ok, writeChecklist} from './support.mjs';

await cleanContainer();
const BASE = mkdtempSync(path.join(tmpdir(), 'ple-consist-'));
let n = 0;
const task = (files) => {
  const wd = `${BASE}/t${++n}`;
  mkdirSync(wd + '/output', {recursive: true});
  for (const [f, c] of Object.entries(files)) {
    mkdirSync(path.dirname(`${wd}/output/${f}`), {recursive: true});
    writeFileSync(`${wd}/output/${f}`, c);
  }
  return wd;
};
const run = async (files, env = {}) => (await consistencyProblems(makeTask(task(files), env))).join('\n');
// A minimal DXF: one TEXT entity per line given.
const dxf = (lines) => ['0', 'SECTION', '2', 'ENTITIES', ...lines.flatMap((t, i) => ['0', 'TEXT', '8', '0', '10', '0', '20', String(100 - i * 2), '40', '1', '1', t]), '0', 'ENDSEC', '0', 'EOF'].join('\n');
const dxfCells = (rows) => ['0', 'SECTION', '2', 'ENTITIES', ...rows.flatMap((r, i) => r.flatMap((t, j) => ['0', 'TEXT', '8', '0', '10', String(j * 20), '20', String(100 - i * 2), '40', '1', '1', t])), '0', 'ENDSEC', '0', 'EOF'].join('\n');
const SCHED = 'circuit,size,length_ft,vd_pct,install\n' + Array.from({length: 12}, (_, i) => `B-${String(i + 1).padStart(2, '0')},${i < 6 ? 12 : 10},${100 + i * 10},${(0.4 + i * 0.05).toFixed(2)},Raceway interior`).join('\n') + '\n';
const rowsOf = (csv) => csv.trim().split('\n').slice(1).map((l) => l.split(','));

console.log('\n== E. Files that must agree');
let m = await run({'wire_schedule.csv': SCHED, 'E-1.dxf': dxf(['WIRE SCHEDULE', 'CIRC | SZ | LEN | VD%', ...rowsOf(SCHED).slice(0, 3).map((r) => r.slice(0, 4).join(' | '))])});
ok('E1 a drawing that shows 3 of 12 table rows is caught', /draws only 3 of the 12 rows/.test(m), m);
const wrong = rowsOf(SCHED).map((r) => r.slice(0, 4)); wrong[4][2] = '999';
m = await run({'wire_schedule.csv': SCHED, 'E-1.dxf': dxf(['CIRC | SZ | LEN | VD%', ...wrong.map((r) => r.join(' | '))])});
ok('E2 a drawing row whose numbers differ from the table is caught', /not in that row.*B-05: 999/.test(m), m);
m = await run({'wire_schedule.csv': SCHED, 'E-1.dxf': dxfCells(rowsOf(SCHED).map((r) => [`Circuit: ${r[0]}`, `Size: ${r[1]} CU`, `Length: ${r[2]}ft`, `VD: ${r[3]}%`]))});
ok('E3 a full drawing with "Label: value" cells and units passes', m === '', m);
m = await run({'wire_schedule.csv': SCHED, 'E-1.dxf': dxf(['CIRC | SZ | LEN', ...rowsOf(SCHED).slice(0, 8).map((r) => `${r[0]}: Lighting panel | ${r[1]} | ${r[2]}`)])});
ok('E3a a row that starts "B-01: Lighting panel" is row B-01', /draws only 8 of the 12 rows/.test(m) && !/not in that row/.test(m), m);
const plan = 'circuit_id,stage,skid_id,flow_gpm\n' + ['C1', 'C2', 'C3', 'C4'].map((c) => `${c},INITIAL_FLUSH,FS-600-A,100`).join('\n') + '\n';
const sched = 'activity_id,circuit_id,stage,start_h,finish_h,skid_id,crew_id\n' + ['C1', 'C2', 'C3', 'C4'].map((c, i) => `A${i + 1},${c},INITIAL_FLUSH,${i * 10},${i * 10 + 8},FS-1200-A,CREW${i + 1}`).join('\n') + '\n';
m = await run({'flush_plan.csv': plan, 'schedule.csv': sched});
ok('E4 schedule books a different skid than the plan sizes', /disagree on skid_id for 4 of 4/.test(m), m);
const chem = 'circuit_id,stage,skid_id,dose\n' + ['C1', 'C2', 'C3', 'C4'].map((c) => `${c},CHEM_CLEAN,CS-1,5`).join('\n') + '\n';
m = await run({'flush_plan.csv': plan, 'chemistry_plan.csv': chem});
ok('E5 two files about different stages of the same circuits are not called contradictory', m === '', m);
m = await run({'a.csv': 'circuit,r_ohm,vd_pct\nB-1,1.9316,0.45\nB-2,3.07,0.5\nB-3,0.77,0.61\n', 'b.csv': 'circuit,r_ohm,vd_pct\nB-1,1.93,0.45%\nB-2,3.1,0.50\nB-3,0.770,0.61\n'});
ok('E6 rounding and % signs are not disagreements (1.93 vs 1.9316, 0.45 vs 0.45%)', m === '', m);
m = await run({'a.csv': 'circuit,description,size\nB-1,Lighting branch circuit level 1,12\nB-2,Receptacles east wing,12\nB-3,Fan coil units,10\n', 'b.csv': 'circuit,description,size\nB-1,Lighting L1,12\nB-2,Recepts east,12\nB-3,FCU supply,10\n'});
ok('E7 prose worded differently is not a disagreement', m === '', m);
m = await run({'a.csv': 'unit,value,source\nUSD,124500,Total\nUSD,5000,Paragraph 8\nft,320,Sheet E-1\n', 'b.csv': 'unit,value,source\nUSD,124500,Paragraph 8\nUSD,5000,Total\nft,320,Sheet E-2\n'});
ok('E8 measured numbers are never used as the key that matches rows', m === '', m);
m = await run({'schedule.csv': 'activity_id,start_h,finish_h,crew_id\nA1,0,4,CREW1\nA2,0,4,CREW1\nA3,2,6,CREW2\n'});
ok('E9 one crew booked on two jobs at once is caught', /books the same crew_id for two rows at once 1 time.*CREW1: A1 \[0-4\] and A2 \[0-4\]/.test(m), m);
m = await run({'schedule.csv': 'activity_id,start_h,finish_h,crew_id,skid_id\nA1,0,4,CREW1,NONE\nA2,4,8,CREW1,NONE\nA3,8,12,CREW1,-\n'});
ok('E10 back-to-back bookings and NONE/- resources are fine', m === '', m);
m = await run({'schedule.csv': 'task_id,start,end,equipment\nT1,2027-01-04 08:00,2027-01-04 16:00,PUMP-2\nT2,2027-01-04 12:00,2027-01-04 18:00,PUMP-2\n'});
ok('E11 overlapping date-time bookings are caught', /books the same equipment.*PUMP-2/.test(m), m);
m = await run({'schedule.csv': 'step_id,start_h,duration_h,rig\nS1,0,10,RIG-A\nS2,5,3,RIG-A\n'});
ok('E12 start + duration schedules are checked too', /books the same rig.*RIG-A/.test(m), m);
m = await run({'schedule.csv': 'activity_id,start_h,finish_h,crew_id\nA1,0,4,CREW1;CREW2\nA2,1,3,CREW2\n'});
ok('E13 a row booking two crews ("CREW1;CREW2") is split', /CREW2/.test(m), m);
const zipped = (() => { const wd = task({'flush_plan.csv': plan}); execSync(`cd ${wd}/output && python3 -c "import zipfile;z=zipfile.ZipFile('submission.zip','w');z.write('flush_plan.csv');z.writestr('schedule.csv', open('/dev/stdin').read());z.close()" <<'X'\n${sched}X`, {shell: '/bin/bash'}); return wd; })();
m = (await consistencyProblems(makeTask(zipped))).join('\n');
ok('E14 files inside the submission zip are compared too, without double reports', (m.match(/disagree on skid_id/g) ?? []).length === 1, m);
const xl = (() => { const wd = task({'schedule.csv': 'circuit,size\nB-1,12\nB-2,10\nB-3,8\n'}); execSync(`python3 -c "import openpyxl;wb=openpyxl.Workbook();ws=wb.active;ws.title='calc';[ws.append(r) for r in [['circuit','size','note'],['B-1',12,'x'],['B-2',8,'y'],['B-3',8,'z']]];wb.save('${wd}/output/calc_book.xlsx')"`); return wd; })();
m = (await consistencyProblems(makeTask(xl))).join('\n');
ok('E15 a spreadsheet sheet and a CSV that disagree are caught', /calc_book\.xlsx\[calc\].*disagree on size for 1 of 3.*B-2/.test(m) || /disagree on size for 1 of 3/.test(m), m);
m = await run({'broken.dxf': '0\nSECTION\n2\nENTI', 'bad.xlsx': 'PK nope', 'bin.csv': '\x00\x01\x02', 'one.csv': 'a,b\n1,2\n'});
ok('E16 broken, binary and tiny files do not crash it', m === '', m);
m = await run({'wire_schedule.csv': SCHED, 'E-1.dxf': dxf(['CIRC | SZ', ...rowsOf(SCHED).slice(0, 3).map((r) => r.slice(0, 2).join(' | '))])}, {PLE_CONSIST: 'off'});
ok('E17 PLE_CONSIST=off turns it off', m === '', m);
const big = (k) => 'id,group,a,b,c\n' + Array.from({length: 3000}, (_, i) => `R-${i},G${i % 7},${i},${i * 2 + k},${i % 13}`).join('\n') + '\n';
let t0 = Date.now(); m = await run({'x.csv': big(0), 'y.csv': big(0), 'z.csv': big(1)});
ok('E18 three 3000-row tables are checked in under 15 s', Date.now() - t0 < 15000, `${Date.now() - t0} ms`);
ok('E19 ... and the one real disagreement among them is found', /disagree on b/.test(m), m);
m = await run({'w.csv': 'circuit,size,sets\nF-01,350 kcmil,2\nF-02,500 kcmil,4\nF-03,4/0,1\n', 'E-2.dxf': dxf(['CIRC | SZ | SETS', 'F-01 | 350 kcmil | 2', 'F-02 | 500 kcmil | 4', 'F-03 | 4/0 | 1'])});
ok('E20b sizes with units ("350 kcmil") match in drawing and table', m === '', m);
m = await run({'out_a.csv': 'circuit,size\nB-1,12\nB-2,10\n', 'out_b.csv': 'circuit,size\nB-1,14\nB-2,12\n'});
ok('E20 two-row tables are too small to judge (no report)', m === '', m);

// False alarms seen on saved designs.
const parts = 'item,code,cost\nC-1,DIG,10\nC-1,PIPE,30\nC-2,DIG,15\nC-2,PIPE,40\nC-3,DIG,5\nC-3,PIPE,20\n';
m = await run({'summary.csv': 'item,cost\nC-1,40\nC-2,55\nC-3,25\n', 'takeoff.csv': parts});
ok('E23 a total and its parts are not a contradiction', m === '', m);
m = await run({'summary.csv': 'item,size\nC-1,4\nC-2,6\nC-3,8\n', 'takeoff.csv': 'item,code,size\nC-1,DIG,4\nC-1,PIPE,4\nC-2,DIG,5\nC-2,PIPE,5\nC-3,DIG,8\nC-3,PIPE,8\n'});
ok('E24 ... but one fact repeated on several rows is still compared', /disagree on size for 1 of 3/.test(m), m);
m = await run({'sequence.csv': 'activity_id,start_day,finish_day,crew,gang_id\nA1,0,2,concrete,G1\nA2,0,2,concrete,G2\nA3,2,3,rebar,G1\n'});
ok('E25 two gangs of one trade may work at once', m === '', m);
m = await run({'sequence.csv': 'activity_id,start_day,finish_day,crew,gang_id\nA1,0,2,concrete,G1\nA2,1,2,concrete,G1\nA3,2,3,rebar,G1\n'});
ok('E26 ... but one gang may not', /books the same/.test(m), m);

// Through the stop check.
const wd = task({'flush_plan.csv': plan, 'schedule.csv': sched});
const agent = makeAgent((pi) => registerStopCheck(pi, makeTask(wd)));
const TASK = 'Write output/flush_plan.csv and output/schedule.csv.';
m = await agent.start(`Work in ${wd}. ${TASK}`);
ok('E21 the working method tells the agent its files must agree', /files must agree with each other/.test(m));
writeChecklist(['flush_plan', 'schedule'].map((f, i) => ({id: `C${i}`, kind: 'write', quote: TASK, target: `output/${f}.csv`, status: 'done', evidence: `output/${f}.csv`})));
m = await agent.stop();
ok('E22 the stop check sends a contradiction back', /disagree on skid_id/.test(m), m);

rmSync(BASE, {recursive: true, force: true});
finish();

# PLE agent harness: Pi starter + evidence extensions

Dev harness for Kaggle's *Physical-Engineering's Last Exam* (PLE). It is the
official Pi coding-agent starter, unchanged, plus four extensions that load
with its task tools (`task-tools.ts`). Frozen 2026-12-23. All extensions are on
by default, because the official runner sets no `PLE_` variables.

## What the extensions do

| Rung | File | What it adds |
|---|---|---|
| 1 | `checklist.ts` | The model writes `/tmp/ple_notes/checklist.json` (one item per thing the instruction asks for, with the instruction's own words). When it tries to stop, open items and false "done" ticks send it back (up to 3 times). |
| 1.2 | `resume.ts` | A reply lost to a cut-off stream gets up to 6 "carry on" nudges. |
| 2 | `inventory.ts` + `convert.py` | Before the model starts: a text copy of every project file, a marker in the text where each picture or drawing is, page images for scans, and a file inventory (scans, pictures, older revisions, big files) in the prompt. File types are decided by content, so unlisted types still open. `see.py see <file> <page> [crop]` saves any page as an image for the model. |
| 2.1 | `checklist.ts` | Prose evidence is not matched against files (run 50 shrank a good answer to pass it); a warning if a deliverable shrinks by half. |
| 2.2 | `resume.ts` | No resumes on a per-day quota error. |
| 2.3 | `checklist.ts` | Header-only CSV/TSV/XLSX, all-empty JSON and write-ups under 300 characters are not "done". |
| 3 | `checklist.ts` | A constraint register must cite at least half of the project documents that state requirements (read or not; unread ones are named), and must hold their limit values. |
| 4a | `writecheck.ts` | Right after each write, deliverable files changed since the last check are re-opened; empty, header-only, broken or all-empty files are reported on that same tool result. |
| 4b | `writecheck.ts` | After about a third of the steps with no deliverable written, a one-time nudge to write a full first draft now. |
| 4c | `writecheck.ts`, `checklist.ts` | Spreadsheet formulas with no saved value (they read as blank) are flagged. |
| 4d | `checklist.ts` | Send-backs list problems in a fixed order: files exist, complete, agree with each other, sources covered, values, open items, wording. |
| 5 | `consistency.ts` | At the stop check: the model's own files must not contradict each other. Tables that share a name-like key (B-01, C1 + stage) must give one value per fact; a DXF drawing of a table must show every row with the same numbers; a schedule must not book one crew, skid or unit for two rows at once. Found from the grader reports of runs 48-53. |
| 6 | `ledger.ts` | Off unless `PLE_LEDGER=on`. The model keeps one row per binding rule in `/tmp/ple_notes/ledger.json`; the stop check compares it with the source text and the deliverables: open or unmet rules, numbers that break their own limit, and met rules whose document, clause and item are not named together in a deliverable. In the self-check stage, a rule counts as met only if the model's `audit.py` prints PASS for it on the real files and stops passing on altered copies. Tried with a model once, before that last part existed. |

Nothing in the extensions knows any task or answer: every check compares the
model's own claims with the instruction, its tool log, or the files it wrote.

Other files: `harness.py`/`serve.py`/`taskbridge.py` (starter plumbing),
`pacer.py` (free-tier rate pacing and Google stream repair), `submission*.yaml`
(entries; `submission.stage2.yaml` is the Stage 2 entry), `modal_gemma/` and
`lightning_gemma/` (self-hosted Gemma 4 for dev), `old_contract_first/` (the
earlier harness, unused).

## Switches (for dev baselines only)

`PLE_CHECKLIST=off|self|verify` (default verify), `PLE_INVENTORY=off|on`
(default on), `PLE_WRITECHECK=off`, `PLE_DRAFT=off`, `PLE_CONSIST=off`, `PLE_RESUME=off`, `PLE_CHECKLIST_SENDBACKS` (3), `PLE_RESUME_MAX` (10).

## Test offline

```
node --experimental-strip-types tests/smoke_extensions.mjs
```
Fakes the agent and runs every hook on a temp task: no model, no network.

```
node --experimental-strip-types tests/stress_scenarios.mjs
```
48 stress scenarios on a deliberately messy task folder built by
`tests/make_messy_task.py` (revisions Rev9/Rev10, a cancelled standard, scans,
formulas with no saved value, slides, e-mail, photos, nested zips, broken
files, documents with and without ID numbers). Needs python-docx, openpyxl,
pymupdf, ezdxf and pillow, as the task image has.

```
python3 tests/convert_cases.py          # hard samples of every file type
python3 tests/picture_reaches_model.py  # does a picture reach each allowed model?
```
Both run without a model or network. The second needs `npm ci` and websockets.

```
node --experimental-strip-types tests/consistency_scenarios.mjs
node --experimental-strip-types tests/ledger_scenarios.mjs
python3 tests/cost_limit.py  # needs websockets
```
23 scenarios for rung 5: drawings missing rows or showing other numbers,
files disagreeing on a skid or size, double-booked crews (hours, dates or
start + duration), and the cases that must not be reported (rounding, units,
prose worded differently, files about different stages, back-to-back jobs).

`python3 tools/judge_audit.py <verifier folder>...` (dev only) checks a rubric
judge's credit against the text it was shown. Run 48's spillway 1.000 had 11
credited items whose quoted evidence is not in the memo.

## Dev runs

`.github/workflows/ple-dev-run.yml` (manual) runs chosen tasks with a chosen
config. Scores from it are local dev scores, not official results.

## Measuring what each part does (dev runs only)

`PLE_STAGES=on` copies the output folder into the run log each time the harness
sends the model back, with the cost so far. `tools/stages.py table LOG` shows
what each stage cost, and `tools/stages.py build` prepares one entry per stage
for `eval/run.py --artifacts`. The dev workflow turns it on; it is off by default.

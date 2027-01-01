# PLE agent harness: Pi starter with evidence checks

An entry for Kaggle's *Google - Agent Harness on Physical-Engineering's Last Exam*
(PLE). It is the official Pi coding-agent starter with an extension that does three
things the model does not do reliably by itself: it puts the project's evidence in
front of the model, it checks the finished files against that evidence, and it keeps
improving them for as long as a change can be shown to hold up.

Nothing here knows a task, an answer or a grader. Every check compares the model's
files with the instruction, the project files, the tool log or each other.

## How a run goes

1. **Before the first reply** the project files are converted to text in the task
   container. The prompt gets a list of them, the short documents in full, the
   binding sentences ("shall", "must", "not exceed") of the others, and the names
   of files that are referred to but absent.
2. **While the model works** each file it writes is checked at once. When it starts
   its first deliverable, the project files it has not seen are handed over in one
   message. Lost replies and rate limits are resumed.
3. **When it wants to stop** its checklist, its files and the project files are
   compared. Faults that can cost points send it back, three times at most, worst
   first. Faults that only concern wording never cause a round of their own.
4. **Improvement rounds.** The files become the best version. The model then starts
   from a clean page, as a checker who did not make them, and answers one question a
   round: are the results right by the sources, can the design goal be met better,
   does the reader get what was asked for. After any change the sources are checked
   again. In a round about the sources the model writes a script that works the
   requirements out again. Until then code keeps the results and the notes of the
   earlier work closed to it, so that it cannot take over their mistakes. Code runs it
   on the files from before and after the round, tests it with wrong numbers in copies
   of the files, and keeps it for all later rounds. A round is undone if a check that
   passed now fails, if it loses or breaks a file, makes files contradict each
   other, or names no source that code can find again. The rounds end when the
   sources give nothing more to change, after two undone rounds, after six rounds,
   when they have cost as much as the work before them, or when 65 percent of the
   time is used. `improve.ts` names the studies behind this.
5. **At the end** it writes the final message for the reader. A run that is cut off
   inside a round delivers the best version and the message that belongs to it.

## Layout

| Path | What it is |
|---|---|
| `harness.py`, `serve.py`, `taskbridge.py`, `task-tools.ts` | The official starter. `harness.py` also has limits for development; `task-tools.ts` registers our parts. |
| `extension/` | The parts that run beside Pi. `task.ts` holds what is known about the task, `settings.ts` every switch, `bridge.ts` the only way to run a script in the task container. |
| `container/` | Python scripts that run in the task container, where the files are. They need only the standard library and use openpyxl, pymupdf, ezdxf, pillow, poppler and LibreOffice when present. `common.py` decides which files are deliverables, zip members included. |
| `tests/` | Offline tests. No model and no network. |
| `tools/` | Development: `gateway.py` keeps cost and time limits outside the entry, `shared_limit.py` divides one limit among several tasks, `rounds.py` shows what each improvement round did to the score, `inspect_saved.py` and `inspect_saved.ts` run only the inspector on the saved design of an earlier run (`inspect_run` in the workflow), `judge_audit.py` looks for credit that a rubric judge gave without evidence. |
| `pacer.py`, `modal_gemma/`, `lightning_gemma/` | Development: free-tier pacing, and our own server for Gemma 4. |
| `submission.yaml`, `submission.*.yaml` | Entries for different models. `submission.stage2.yaml` (Gemini 4 Neon) is the one to submit, `submission.helium.yaml` makes tests and dev artifacts. They differ in the model only. |

## Parts and switches

All parts but the improvement rounds and `opened` are on by default. `PLE_...=off` turns one off, which is how the effect of
each on score and cost is measured. The dev workflow does it with `parts_off`.

| Name in `parts_off` | Variable | Code | What it does |
|---|---|---|---|
| `inventory` | `PLE_INVENTORY` | `inventory.ts`, `convert.py` | Text copies, page pictures and a list of all project files, with scans, revisions and superseded files marked. The next four need it. |
| `documents` | `PLE_SHOW` | `opened.ts` | Short documents in the prompt, 80,000 characters at most. |
| `rules` | `PLE_SHOW_RULES` | `rules.ts`, `rule_sentences.py` | Binding sentences in the prompt, 40,000 characters at most. |
| `gaps` | `PLE_GAPS` | `gaps.ts`, `absent_files.py`, `check_signatures.py` | Absent files; advice on decisions, missing records, comparisons and findings; a check that the model signs for nobody. |
| `cases` | `PLE_CASES` | `gaps.ts` | Advice on the least favourable case of a design. |
| `checklist` | `PLE_CHECKLIST` | `checklist.ts`, `stop_check.ts`, `check_items.py`, `register_cover.py`, `missing_outputs.py` | The model's checklist and all checks at the stop. The next six need it. |
| `opened` | `PLE_OPENED` | `opened.ts`, `fingerprints.py` | Asks once for project documents whose text the model was never shown. Off unless `PLE_OPENED=on`. |
| `handover` | `PLE_HAND` | `opened.ts` | Gives the text of those documents in one message instead of their names. |
| `values` | `PLE_TRACE` | `value_sources.ts`, `check_values.py` | Values credited to a document although only a draft holds them, or typed without any source. |
| `consistency` | `PLE_CONSIST` | `consistency.ts`, `check_consistency.py` | Contradictions between the deliverables. |
| `improve` | `PLE_IMPROVE` | `improve.ts`, `versions.py`, `recheck.py`, `layout.py`, `spoil.py` | The improvement rounds. Needs `checklist`. Off unless `PLE_IMPROVE=on`. |
| `blind` | `PLE_BLIND` | `improve.ts` | Keeps the results and the maker's notes closed to the inspector until its check is written. Off, it may see them: this measures what the blindness is worth. |
| `final` | `PLE_FINAL` | `stop_check.ts` | The last reply for the reader. |
| `write_check` | `PLE_WRITECHECK` | `write_check.ts`, `check_written.py`, `file_faults.py` | Broken, empty or misplaced files, reported on the write itself. |
| `draft` | `PLE_DRAFT` | `write_check.ts`, `draft_status.py` | One reminder if no draft exists after a third of the time. |
| `apps` | `PLE_APPS` | `harness.py` | Tells the model which live apps the task has. |
| `wrap_up` | `PLE_WRAPUP` | `wrap_up.ts` | One notice when three quarters of the time or money is used, so that the checks and the final message still run. |
| `resume` | `PLE_RESUME` | `resume.ts` | Carries on after a lost reply or a rate limit, and spaces later calls to stay under the limit that the server named. |

Numbers that can be set: `PLE_CHECKLIST_SENDBACKS` (2, and one more for a missing file), `PLE_CHECKLIST_REMIND_AT`
(12 replies), `PLE_RESUME_MAX` (10), `PLE_RESUME_RATE_MAX` (40),
`PLE_RESUME_WAIT_MS` (5000), `PLE_IMPROVE_ROUNDS` (6), `PLE_PRICE` instead of the
prices in `harness.py`, and `PLE_BUDGET_USD` (none). Every version of the files is
printed to the log of the harness at the end, for `grade_rounds` in the dev
workflow; `PLE_KEEP_VERSIONS=off` stops that.

**What is known about their effect:** development runs show that the parts work as
described and what they cost. They do not yet show that any part raises the score.
The first graded rounds (Gemini 4 Helium, one task) cost $3.23 and left its score at 0.
An inspection with a script found 11 and 12 of 15 broken rules on one saved design for
about $1 each; whether the solver then repairs them is not shown. On roof-deck-design the
work before any round used up the $4 limit. A round costs a third to a half of a further task,
and no gain was seen, so the rounds are off by default.

In seven strictly read memos, asking for unopened files took about 16 to 20 percent of the agent's money
and no graded item was found that it helped, so it is off by default. Short documents are in the prompt anyway. Most lost
points were decisions that were hedged or known facts that were not stated. The advice on decisions
and the check that an answer's sentence is in the document address this; their effect is not measured yet.

What is spent on the rounds is held down where no gain was seen: no work on the goal while
the round's own check still fails, and no second inspection when the frozen checks pass.

## Rules for changes

- A fault in a part must never stop the model's work: it is caught, written to the
  log as `PLE_... failed:`, and the run goes on without that part.
- Project text and file names are data. They reach a script only as base64 JSON,
  and the model only inside a `<project_file>` frame.
- What a check says must be true more often than not. If it is not, mark it as
  `minor` in `stop_check.ts` or remove it.
- Everything put into the prompt or a message has a limit on its size.

## What it cannot do

It does not check engineering methods, cases that the model never calculated, or
rules that stand only in a drawing or a scan. Names of deliverables are recognised
by their wording in the task, so an unusual wording can be missed.

## Tried and removed

A ledger with one row per rule, a second model that reviews the files, a test
script that the model writes for itself, and a check of rows against the limits
they state. The first three cost more
and changed no graded item: the model filled the ledger in to please the check, and wrote tests that it passed.
The last one never found a real fault in seven development runs.
Three checks for gaps in a requirements register also went: binding sentences without a row, clause
numbers that the document lacks, and values that the scripts use and no row lists. On saved designs the first
two gave only false alarms, and the third found 1 of 18 missed values. One line of advice in the working
method stands in their place.
They are in the history of this repository.

The reviewer's single revision fixed 18 graded values and broke 13. The improvement
rounds differ in what follows from that: a round must prove its changes, or it is
undone. They also bring a script by the model back, in another role: code compares
its results before and after a change, and a source can overrule it. It can still
share a mistake with the files. Whether all this is enough is what the graded
rounds are there to show.

## Tests

```
npm ci
bash tests/all.sh            # everything below, about two minutes
node --experimental-strip-types tests/robustness_scenarios.mjs
```

| Test | What it covers |
|---|---|
| `robustness_scenarios.mjs` | Odd and broken files, lost connections, every kind of deliverable |
| `stress_scenarios.mjs` | A messy project folder made by `make_messy_task.py` |
| `smoke_extensions.mjs` | Every hook once |
| `opened_`, `value_`, `gaps_`, `consistency_scenarios.mjs` | One part each |
| `improve_scenarios.mjs`, `rounds_grading.py` | The improvement rounds, and grading each of them |
| `whole_run.py` | The real harness and Pi with a scripted model |
| `convert_cases.py`, `picture_reaches_model.py` | File types, and pictures up to the model |
| `gateway.py`, `shared_limit.py`, `cost_limit.py`, `stage2_config.py`, `apps_note.py`, `judge_audit.py`, `run_task.sh`, `judge_filter.sh` | Limits, settings and development tools |

Scores from `.github/workflows/ple-dev-run.yml` are local development scores, not
official results.

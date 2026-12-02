"""
harness.py - A staged PLE harness built from what the baseline archive measured.

Order of work, and why each stage exists:

  0. contract   Parse the required deliverable paths and schemas out of the brief
                before any model call. Measured: the baseline first touched its
                required deliverable at a median 65% of the run, and
                foundation-strategy never referenced submission.zip once in 73
                steps.
  1. skeleton   Write a valid, marked placeholder for every missing deliverable
                immediately. The Pi prompt already asked the agent to do this and
                the agent didn't; so the harness does it, not the model. Worth a
                modelled +1.7 to +4.3 dev points.
  2. work       An agent loop over four tools, with a bounded working state
                instead of a growing transcript (see state.py).
  3. gate       Deterministic conformance checks the model cannot argue with.
                Measured: verification was 3.1% of baseline tool calls, and both
                MEP tasks scored 0.0 while reporting their own checks as passing.
  4. finish     Re-run the gate, and say plainly in the final message what passed
                and what did not. A placeholder still on disk is reported as
                unfinished, never as done.

Constraints are frozen once recorded: the `record` tool refuses to change a
constraint's limit. In the baseline, foundation-strategy spent its final steps
editing its own safety factors (phi_v, slide_pass 2.0 -> 1.5) and watching cost
fall, and scored 0.0.
"""
from __future__ import annotations

import asyncio, json, os, re, time

import contract as contract_mod
import document as document_mod
import retrieval as retrieval_mod
import vision as vision_mod
import gate as gate_mod
import model as model_mod
import skeleton as skeleton_mod
import state as state_mod

RESERVE_SEC = int(os.environ.get("PLE_RESERVE_SEC", "180"))     # kept for the final gate
MAX_STEPS = int(os.environ.get("PLE_MAX_STEPS", "160"))
GATE_EVERY = int(os.environ.get("PLE_GATE_EVERY", "15"))
MAX_IDLE = int(os.environ.get("PLE_MAX_IDLE", "3"))   # replies with no tool call
IDLE_ROUNDS = int(os.environ.get("PLE_IDLE_ROUNDS", "4"))  # how hard to push past that
DRAFT_BY_STEP = int(os.environ.get("PLE_DRAFT_BY_STEP", "12"))
PUSH_EVERY = int(os.environ.get("PLE_PUSH_EVERY", "5"))  # re-insist this often
# How many times `done` may be refused for self-reported incomplete work.
# Capped so a model that always hedges cannot be held in the loop forever.
MAX_PUSHBACK = int(os.environ.get("PLE_MAX_PUSHBACK", "2"))

# Formats that are archives underneath: plain text written to one destroys it.
BINARY_EXT = (".docx", ".doc", ".xlsx", ".xls", ".pptx", ".pdf", ".zip", ".dwg")

# A plain-text trace of every step, written on the machine running the harness.
# Nothing secret goes in it: endpoints and tool names, never keys or headers.
DEBUG_LOG = os.environ.get("PLE_DEBUG_LOG", "/tmp/ple-harness.log")


def _dbg(line):
    try:
        with open(DEBUG_LOG, "a", encoding="utf8") as fh:
            fh.write(f"{time.strftime('%H:%M:%S')}  {line}\n")
    except Exception:
        pass

SYSTEM = """You are a licensed professional engineer completing a billable deliverable.

How this harness works, and what it expects of you:

- The deliverable contract has already been parsed from the brief and is shown in
  your working state. Valid placeholder files already exist at those paths. Your
  job is to replace their contents with real work, at exactly those paths.
- Record what you learn with the `record` tool: evidence (value, unit, source
  file), constraints (limit, unit, hard or soft, governing clause), decisions
  (what you chose and how much slack it leaves), and checks you ran. Your working
  state is what carries between steps, not the conversation.
- Constraints are frozen once recorded. If a design will not pass, change the
  design, never the constraint, the safety factor, or the analysis assumption.
  Trying to loosen a recorded limit will be refused.
- Compute with code rather than in your head. Where feasibility is monotone in a
  catalogue (a larger conductor always lowers voltage drop) search the catalogue
  instead of reasoning about it.
- Read every format with a tool, not by guessing: `pdftotext -layout` for PDFs,
  python-docx for .docx, openpyxl for .xlsx. What this container actually has is
  listed under "Container" in your working state; check there before assuming.
- To produce the deliverable, call `write_document` with the whole document as
  markdown. The harness builds the real .docx, .xlsx or .pdf for you, so do not
  script python-docx or openpyxl. Markdown pipe tables become real worksheet rows.
  `write_file` refuses binary formats because text written to them is corrupt.
- Write a complete draft EARLY, from whatever you know at the time, and improve it
  afterwards. Every write_document call replaces the whole file, so there is no
  cost to a first version that is wrong. A document that exists and is partly
  wrong scores; a perfect document you never wrote scores zero. Reading more is
  not progress while the deliverable is still empty.
- `look_at_page` renders one page of a PDF or Office file and shows it to you.
  Use it when a text extraction came back empty - that means the file is a scan
  or a pure drawing, not that the page is blank - and when you need the geometry
  of a drawing rather than its stray labels. It is budgeted; spend it on sheets
  that decide something.
- If your state lists MCP app servers, the project's live systems (issue tracker,
  wiki, mail, file store) are reachable over HTTP from bash at those URLs. Part of
  the evidence you need - and sometimes part of the deliverable itself, such as
  raising a tracker item - lives in them, not in the files.
- Where a change to your design alters the demand on other parts - diaphragm
  stiffness redistributing load, a pipe network, a routed service - re-check
  every constraint after every change, and converge before you compare cost.
  Extra stiffness is not spare capacity.
- A deterministic conformance gate checks the files on disk. It runs during the
  run and again at the end. You cannot call `done` until it passes.
- State your uncertainty. Never claim a file exists, or a check passed, without
  having actually produced or run it.
"""


_EXTRACTORS = ("pdftotext", "pypdf", "PdfReader", "pdfplumber", "fitz")


def _scan_note(command, output):
    """If a text extraction just came back empty, say so and name the way out."""
    if not any(t in command for t in _EXTRACTORS):
        return ""
    m = re.search(r"[^\s'\"]+\.pdf", command, re.I)
    if not m:
        return ""
    return vision_mod.diagnose(m.group(0), output, pages=1)


def _cut(result):
    """The protocol flags a truncated result; never let that pass silently."""
    return "  [EVALUATOR TRUNCATED THIS OUTPUT - you have not seen all of it]" \
        if isinstance(result, dict) and result.get("truncated") else ""


def _pending(findings):
    """Deliverables that are still the untouched placeholder, or missing outright.

    The interim gate reports a placeholder as WARN, not FAIL - correct, because
    mid-run a placeholder is expected. But "still a placeholder at step 12" is
    exactly the condition that needs forcing, so read the findings directly
    rather than the verdict.
    """
    return [p for lvl, p, msg in (findings or [])
            if "placeholder" in msg.lower() or "does not exist" in msg.lower()
            or "is empty" in msg.lower()]


def _push(con, findings, drafted):
    """Say exactly which file is missing and exactly how to produce it."""
    want = ([p for p in _pending(findings) if p not in drafted]
            or [p for p in (con.get("deliverables") or []) if p not in drafted])
    bad = [f"- {p}: {msg}" for lvl, p, msg in (findings or [])
           if lvl == gate_mod.FAIL or "placeholder" in msg.lower()]
    target = want[0] if want else (con.get("output_dir") or "output/")
    return (
        "STOP READING AND WRITE THE DELIVERABLE.\n\n"
        "The conformance gate is still failing:\n"
        + ("\n".join(bad) or f"- nothing has been written to {target}") + "\n\n"
        f"Call write_document with path {target!r} and the complete document as "
        "markdown, now, using what you already know. An unfinished document scores "
        "far better than no document, and you can replace it as many times as you "
        "like - every call overwrites the whole file. Do not read anything else "
        "until it exists.")


async def _exists(session, path):
    r = await session.exec(f'test -f {json.dumps(path)} && echo YES || echo NO', timeout_sec=30)
    return "YES" in (r.get("output") or "")


async def _read(session, path):
    try:
        return await session.read_file(path)
    except Exception:
        return None


PROBE = (
    "for c in pdftotext pdftoppm soffice unzip qpdf; do "
    "command -v $c >/dev/null 2>&1 && echo have:$c; done; "
    "python3 -c \"import importlib.util as u; "
    "print(chr(10).join('have:py:'+m for m in "
    "['docx','openpyxl','pypdf','fitz','PIL','pandas','ezdxf','ifcopenshell'] "
    "if u.find_spec(m)))\" 2>/dev/null"
)


async def _capabilities(session, st):
    """Record the container's readers/writers and the task's app servers."""
    for s in (getattr(session, "mcp_servers", None) or []):
        if not isinstance(s, dict):
            continue
        url = str(s.get("url") or "").strip()
        if url:
            name = str(s.get("name") or s.get("id") or "app")
            st.add_fact(f"app server {name}", url, "", "task mcp_servers")
    try:
        r = await session.exec(PROBE, timeout_sec=120)
        found = sorted({ln.strip()[5:] for ln in (r.get("output") or "").splitlines()
                        if ln.strip().startswith("have:")})
    except Exception as e:
        st.add_note(f"capability probe failed: {e}")
        return
    st.add_fact("container tools", ", ".join(found) or "none detected", "", "probe at step 0")
    _dbg(f"capabilities: {found}")


async def _survey(session, st, brief, workdir):
    """Rank the corpus against the brief before the agent reads anything.

    Never allowed to break a run: any failure here costs the shortlist, not the
    task. Returns the plan dict, or None.
    """
    try:
        r = await session.exec(
            f"find {json.dumps(workdir)} -type f "
            r"\( -iname '*.pdf' -o -iname '*.doc*' -o -iname '*.xls*' -o -iname '*.csv' "
            r"-o -iname '*.eml' -o -iname '*.msg' -o -iname '*.dxf' -o -iname '*.dwg' "
            r"-o -iname '*.ifc' -o -iname '*.zip' -o -iname '*.txt' -o -iname '*.md' \) "
            "2>/dev/null | head -4000", timeout_sec=120)
        paths = [ln.strip() for ln in (r.get("output") or "").splitlines() if ln.strip()]
        if not paths:
            return None
        plan = retrieval_mod.plan(brief, paths, limit=25)
        for row in plan["shortlist"][:15]:
            st.note_file(row["path"], row["why"][:100])
        for path, why in list(plan["superseded"].items())[:10]:
            st.note_file(path, "SUPERSEDED - " + why[:88])
        st.add_note(f"surveyed {plan['total']} files"
                    + (f", ignored {plan['dropped_duplicates']} duplicate copies"
                       if plan["dropped_duplicates"] else ""))
        _dbg(f"survey: {plan['total']} files, {len(plan['superseded'])} superseded")
        return plan
    except Exception as e:
        st.add_note(f"corpus survey failed, continuing without a shortlist: {e}")
        return None


async def _listing(session, con, workdir):
    """What is actually sitting in the output directory right now."""
    d = contract_mod.resolve((con.get("output_dir") or "output/").rstrip("/"), workdir)
    try:
        r = await session.exec(f'ls -A {json.dumps(d)} 2>/dev/null', timeout_sec=30)
    except Exception:
        return []
    return [ln.strip() for ln in (r.get("output") or "").splitlines() if ln.strip()]


async def _gate(session, con, created, final, workdir="/"):
    """Run the conformance gate. Reads happen inline, not through a thread."""
    blobs = {}
    paths = list(con.get("deliverables") or []) + [p for p in created if p not in (con.get("deliverables") or [])]
    for p in paths:
        blobs[p] = await _read(session, p)

    def read(path):
        if path in blobs:
            return blobs[path]
        return next((v for k, v in blobs.items() if gate_mod._same_tail(k, path)), None)

    listing = await _listing(session, con, workdir) if not (con.get("deliverables") or []) else None
    return gate_mod.check(con, read, final=final, extra_paths=created, output_files=listing)


async def solve(session) -> str:
    t0 = time.monotonic()
    brief = session.instruction
    workdir = getattr(session, "workdir", "/") or "/"

    # ---- stage 0: the contract -------------------------------------------
    con = contract_mod.build(brief)
    con["deliverables"] = [contract_mod.resolve(p, workdir) for p in con["deliverables"]]
    await session.log(f"contract: {json.dumps({k: con[k] for k in ('deliverables', 'primary_format')})}")

    st = state_mod.State(con)
    conv = state_mod.Conversation(SYSTEM, st)

    # ---- stage 0b: what this environment actually offers ------------------
    # The 1.0 baseline run on backfeed-energization-reply spent its first six
    # steps discovering pdftotext/python-docx/soffice and port-scanning for the
    # task's app servers. Both are knowable up front, so spend one call instead.
    await _capabilities(session, st)
    survey = await _survey(session, st, brief, workdir)

    # ---- stage 1: placeholders now, never overwriting anything -----------
    created = []
    for rel, blob in skeleton_mod.build(con).items():
        path = contract_mod.resolve(rel, workdir)
        if await _exists(session, path):
            st.add_note(f"{path} already exists; left untouched")
            continue
        try:
            parent = path.rsplit("/", 1)[0]
            if parent:
                await session.exec(f'mkdir -p {json.dumps(parent)}', timeout_sec=30)
            await session.write_file(path, blob)
            created.append(path)
            st.add_check(f"placeholder written at {path}", "ok")
        except Exception as e:
            st.add_note(f"could not write placeholder {path}: {e}")
    await session.log(f"placeholders created: {created}")
    _dbg(f"=== {con.get('deliverables')} workdir={workdir}")
    _dbg(f"placeholders created: {created}")

    # ---- stage 2: work ----------------------------------------------------
    try:
        client = model_mod.Client()
        _dbg(f"client: flavour={getattr(client, 'flavour', '?')} "
             f"model={getattr(client, 'model', '?')!r} url={getattr(client, 'url', '?')} "
             f"tools={[t['name'] for t in model_mod.TOOLS]}")
    except model_mod.ModelError as e:
        _dbg(f"no client: {e}")
        verdict, findings = await _gate(session, con, created, final=True, workdir=workdir)
        return (f"Could not reach a model endpoint ({e}). Placeholder deliverables "
                f"are in place so the task is gradable.\n\n{gate_mod.report(verdict, findings)}")

    conv.add("user", f"TASK BRIEF\n\n{brief}")
    if survey:
        conv.add("user", retrieval_mod.render(survey))
    steps = 0
    idle = 0
    last_text = ""
    drafted = set()
    looked = {}          # path -> pages rendered, for the vision budget
    nagged = False
    pushed_back = 0
    exit_reason = "steps"
    # Run 8: the agent read for 23 steps and never wrote the memo. The briefs
    # themselves ask for an early version ("within your first ~N steps"), which
    # contract.py already parses, so hold it to that deadline rather than hoping.
    draft_by = con.get("first_version_by_step") or DRAFT_BY_STEP
    while steps < MAX_STEPS:
        left = session.time_left()
        if left is not None and left < RESERVE_SEC:
            st.add_note("stopping work to leave time for the final gate")
            exit_reason = "time"
            break
        steps += 1
        try:
            msgs = conv.messages()
            _dbg(f"step {steps}: sending {len(msgs)} messages, "
                 f"~{state_mod.est_tokens(json.dumps(msgs))} est tokens")
            reply = await asyncio.to_thread(client.chat, msgs, model_mod.TOOLS)
        except model_mod.ModelError as e:
            st.add_note(f"model error, stopping: {e}")
            _dbg(f"step {steps}: MODEL ERROR, stopping -> {e}")
            exit_reason = f"model_error: {str(e)[:120]}"
            break
        _dbg(f"step {steps}: meta={reply.get('meta')} usage={reply['usage']} "
             f"calls={[c['name'] for c in reply['tool_calls']]} "
             f"text={reply['text'][:400]!r}")
        u = reply["usage"]
        try:
            await session.usage(client.model, input_tokens=u["in"], output_tokens=u["out"],
                                cache_read_tokens=u.get("cache_read", 0))
        except Exception:
            pass
        if reply["text"]:
            last_text = reply["text"]
            conv.add("assistant", reply["text"])

        if not reply["tool_calls"]:
            idle += 1
            verdict, findings = await _gate(session, con, created, final=False, workdir=workdir)
            if verdict != gate_mod.FAIL and not _pending(findings):
                if idle >= MAX_IDLE:
                    st.add_note(f"model produced no tool call {idle} times in a row; stopping")
                    _dbg(f"step {steps}: {idle} idle replies, gate not failing, stopping")
                    exit_reason = "idle"
                    break
                conv.add("user", "Keep going, or call done - the gate passes.")
                continue
            # Run 8 ended here with 57 of 60 minutes unspent. An idle reply while
            # the gate is failing is not a reason to stop; it is a reason to say
            # exactly what is missing and insist.
            if idle >= MAX_IDLE * IDLE_ROUNDS:
                st.add_note(f"model idled {idle} times with the gate still failing; stopping")
                exit_reason = "idle_despite_failing_gate"
                break
            conv.add("user", _push(con, findings, drafted))
            continue
        idle = 0

        finished = False
        for call in reply["tool_calls"]:
            name, args = call["name"], call["args"]
            out = ""
            if name == "bash":
                r = await session.exec(str(args.get("command", "")), timeout_sec=300)
                out = (f"exit={r.get('exit_code')}{_cut(r)}\n"
                       + state_mod.clip(r.get("output")))
                # A model handed an empty string cannot tell "blank page" from
                # "this PDF has no text layer". Say which it is.
                note = _scan_note(str(args.get("command", "")), r.get("output") or "")
                if note:
                    out += "\n" + note
            elif name == "read_file":
                p = contract_mod.resolve(str(args.get("path", "")), workdir)
                b = await _read(session, p)
                out = "not found" if b is None else state_mod.clip(b.decode("utf8", "replace"))
                st.note_file(p, "read")
            elif name == "write_file":
                p = contract_mod.resolve(str(args.get("path", "")), workdir)
                if p.lower().endswith(BINARY_EXT):
                    out = (f"REFUSED: {p} is a binary document format. Writing text to it "
                           "would corrupt it and the conformance gate would fail to open "
                           "it. Build it with a script instead - python-docx for .docx, "
                           "openpyxl for .xlsx, zipfile for .zip - and run that with bash.")
                    st.add_note(f"refused a text write to {p}")
                else:
                    try:
                        n = await session.write_file(p, str(args.get("content", "")))
                        out = f"wrote {n} bytes to {p}"
                    except Exception as e:
                        out = f"write failed: {e}"
            elif name == "write_document":
                p = contract_mod.resolve(str(args.get("path", "")), workdir)
                md = str(args.get("markdown", ""))
                blob, why = document_mod.build(p, md)
                if blob is None:
                    out = f"REFUSED: {why}"
                elif len(md.strip()) < 200:
                    out = (f"REFUSED: {len(md.strip())} characters is not a deliverable. "
                           "Write the complete document in one call - every section the "
                           "brief asks for, with the numbers and the sources you recorded.")
                else:
                    try:
                        parent = p.rsplit("/", 1)[0]
                        if parent:
                            await session.exec(f'mkdir -p {json.dumps(parent)}', timeout_sec=30)
                        n = await session.write_file(p, blob)
                        drafted.add(p)
                        st.add_check(f"document written at {p}", f"{n} bytes")
                        out = (f"wrote {n} bytes to {p} from {len(md)} characters of markdown. "
                               "The placeholder is gone. Check it reads correctly, then "
                               "improve it; call write_document again to replace it.")
                    except Exception as e:
                        out = f"write failed: {e}"
            elif name == "http":
                url = str(args.get("url", ""))
                try:
                    r = await session.http(
                        url, method=str(args.get("method") or "GET").upper(),
                        headers={"content-type": str(args.get("content_type")
                                                     or "application/json")},
                        body=str(args.get("body") or "").encode(),
                        timeout_sec=60)
                    raw = r.get("body") or b""
                    text = (raw.decode("utf8", "replace")
                            if isinstance(raw, (bytes, bytearray)) else str(raw))
                    out = f"status={r.get('status')}{_cut(r)}\n" + state_mod.clip(text)
                except Exception as e:
                    out = (f"http failed: {e}. Only the app servers listed in your state "
                           "are reachable.")
            elif name == "look_at_page":
                p = contract_mod.resolve(str(args.get("path", "")), workdir)
                try:
                    page = max(int(args.get("page") or 1), 1)
                except (TypeError, ValueError):
                    page = 1
                spent = sum(looked.values())
                if spent >= vision_mod.MAX_PAGES_PER_TASK:
                    out = (f"REFUSED: the look budget for this task is spent "
                           f"({spent}/{vision_mod.MAX_PAGES_PER_TASK} pages). Work from "
                           "the text you have.")
                elif looked.get(p, 0) >= vision_mod.MAX_PAGES_PER_FILE:
                    out = (f"REFUSED: already looked at {looked[p]} pages of {p}. "
                           "Looking at more of the same document is rarely worth it.")
                else:
                    cmd, png = vision_mod.render_command(p, page, "/tmp/ple-render")
                    if cmd is None:
                        out = (f"REFUSED: {p} is not a page-based document, so there is "
                               "nothing to render. Read it as text.")
                    else:
                        rr = await session.exec(cmd, timeout_sec=180)
                        blob = None
                        if rr.get("exit_code") == 0:
                            try:
                                blob = await session.read_file(png)
                            except Exception:
                                blob = None
                        part, why = vision_mod.to_block(blob, png)
                        if part is None:
                            out = (f"could not render {p} page {page}: "
                                   f"{why or state_mod.clip(rr.get('output'))[:300]}")
                        else:
                            looked[p] = looked.get(p, 0) + 1
                            st.add_check(f"looked at {os.path.basename(p)} p{page}", "rendered")
                            conv.add("user", [
                                {"type": "text",
                                 "text": f"[look_at_page] {p}, page {page}. Describe what it "
                                         "shows and record anything you need with `record`; "
                                         "this image is not kept in later turns."},
                                part])
                            out = (f"rendered page {page} of {p} "
                                   f"({sum(looked.values())}/{vision_mod.MAX_PAGES_PER_TASK} "
                                   "looks used); the image is in the message above")
            elif name == "record":
                out = _record(st, args)
            elif name == "done":
                verdict, findings = await _gate(session, con, created, final=True, workdir=workdir)
                said = gate_mod.unfinished_language(str(args.get("summary") or ""))
                left_now = session.time_left()
                spare = (steps < MAX_STEPS - 5
                         and (left_now is None or left_now > RESERVE_SEC * 2))
                if verdict == gate_mod.FAIL:
                    out = ("REFUSED: the conformance gate fails, so the work is not done.\n"
                           + gate_mod.report(verdict, findings))
                    st.add_check("done refused by gate", verdict)
                elif (len(said) >= 2 or gate_mod.short_prose(findings)) \
                        and spare and pushed_back < MAX_PUSHBACK:
                    # Run 11 stopped at step 41 of 80 with ~50 minutes unspent,
                    # on a memo whose own closing section said the spillway
                    # sizing the brief asked for had not been done. The gate
                    # passed because the file opened. Budget that is left over
                    # is budget to finish the work with.
                    pushed_back += 1
                    st.add_note(f"done refused at step {steps}: self-reported unfinished "
                                f"({', '.join(said)})")
                    why = []
                    if len(said) >= 2:
                        why.append("your own summary says the work is not finished - it says "
                                   + "; ".join('"%s"' % x for x in said))
                    for sp in gate_mod.short_prose(findings):
                        why.append(f"{sp} is far shorter than a finished answer to this brief")
                    out = ("REFUSED: " + "; and ".join(why)
                           + f". You have {MAX_STEPS - steps} steps left. Take each question the "
                             "brief asks, in turn, and write the answer into the deliverable with "
                             "the calculation and the record it came from. Then call done again. "
                             "If something genuinely cannot be determined from the records "
                             "available, say which record is missing and why, and call done "
                             "again - that is an answer, and padding is not.")
                else:
                    last_text = str(args.get("summary") or last_text)
                    finished = True
                    exit_reason = "done"
                    out = "accepted"
            else:
                out = f"unknown tool {name}"
            _dbg(f"step {steps}: tool {name}({json.dumps(args)[:200]}) -> {str(out)[:300]!r}")
            conv.add("user", f"[{name}] {state_mod.clip(out)}")
        if finished:
            break

        # The draft deadline. Reading is not progress if nothing is ever written.
        if not drafted and steps >= draft_by and (steps - draft_by) % PUSH_EVERY == 0:
            verdict, findings = await _gate(session, con, created, final=False, workdir=workdir)
            if verdict == gate_mod.FAIL or _pending(findings):
                conv.add("user", _push(con, findings, drafted))
                if not nagged:
                    st.add_note(f"draft deadline passed at step {steps} with nothing written")
                    nagged = True
        elif steps % GATE_EVERY == 0:
            verdict, findings = await _gate(session, con, created, final=False, workdir=workdir)
            st.add_check(f"interim gate at step {steps}", verdict)
            conv.add("user", gate_mod.report(verdict, findings))

    # ---- stage 3/4: final gate and an honest final message ---------------
    verdict, findings = await _gate(session, con, created, final=True, workdir=workdir)
    stats = conv.stats()
    stats.update(steps=steps, seconds=int(time.monotonic() - t0),
                 exit_reason=exit_reason, documents_written=sorted(drafted))
    await session.log("state stats: " + json.dumps(stats))
    _dbg(f"final gate: {verdict}\n{gate_mod.report(verdict, findings)}")
    _dbg("stats: " + json.dumps(stats))

    lines = [last_text.strip() or "Work completed.", "", gate_mod.report(verdict, findings)]
    if verdict == gate_mod.FAIL:
        lines.insert(0, "NOT COMPLETE - the conformance gate did not pass. Details below.\n")
    if st.constraints:
        lines += ["", "Constraints applied:"]
        lines += [f"- {n} {lim} {u} ({h}) [{src}]" for n, lim, u, h, src in st.constraints[:40]]
    if st.decisions:
        lines += ["", "Decisions and slack:"]
        lines += [f"- {i}: {c}" + (f" (slack {s})" if s else "") for i, c, s in st.decisions[:40]]
    lines += ["", f"harness: {json.dumps(stats)}"]
    return "\n".join(lines)


def _record(st, args):
    kind = str(args.get("kind", "note")).lower()
    name = str(args.get("name", ""))
    value = str(args.get("value", ""))
    unit = str(args.get("unit", ""))
    source = str(args.get("source", ""))
    if kind == "fact":
        st.add_fact(name, value, unit, source)
        return f"recorded evidence: {name} = {value} {unit}"
    if kind == "constraint":
        for n, lim, u, h, src in st.constraints:
            if n == name[:60] and lim != str(value)[:30]:
                return (f"REFUSED: constraint '{name}' is already frozen at {lim} {u} from {src}. "
                        "Change the design, not the constraint.")
        st.add_constraint(name, value, unit, bool(args.get("hard")), source)
        return f"recorded constraint: {name} {value} {unit}"
    if kind == "decision":
        st.add_decision(name, value, str(args.get("slack", "")))
        return f"recorded decision: {name} = {value}"
    if kind == "check":
        st.add_check(name, value)
        return f"recorded check: {name} -> {value}"
    st.add_note(f"{name} {value}".strip())
    return "noted"

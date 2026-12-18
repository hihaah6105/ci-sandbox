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

import asyncio, hashlib, io, json, os, re, time, zipfile

import contract as contract_mod
import needs as needs_mod
import outline as outline_mod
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
# Steps reserved at the end for writing rather than reading. See the endgame
# block in solve(). A flat 10 ate most of the budget on short runs - at
# MAX_STEPS=12 it fired at step 2 - so it scales, with a floor of 3.
_ENDGAME_ENV = os.environ.get("PLE_ENDGAME_STEPS")


def _endgame_steps(max_steps):
    if _ENDGAME_ENV:
        return max(1, min(int(_ENDGAME_ENV), max_steps - 1))
    return max(3, min(10, max_steps // 8))


ENDGAME_STEPS = _endgame_steps(MAX_STEPS)
PUSH_EVERY = int(os.environ.get("PLE_PUSH_EVERY", "5"))  # re-insist this often
# How many times `done` may be refused for self-reported incomplete work.
# Capped so a model that always hedges cannot be held in the loop forever.
MAX_PUSHBACK = int(os.environ.get("PLE_MAX_PUSHBACK", "2"))
# Refusals when the deterministic gate says the package is wrong. Its
# complaints are concrete, so a few retries are worth paying for - but not
# the whole budget. See gate_refused in solve().
MAX_GATE_REFUSALS = int(os.environ.get("PLE_MAX_GATE_REFUSALS", "3"))
# Malformed or failing tool calls tolerated before the run stops itself
# and writes an honest final message, rather than looping on errors.
MAX_TOOL_ERRORS = int(os.environ.get("PLE_MAX_TOOL_ERRORS", "12"))
# Marker used to carry the shell's working directory back out of a bash
# call, so the next call starts where the last one finished.
_CWD_MARK = "__PLE_CWD__:"
_CWD_RE = re.compile(r"\n?" + re.escape(_CWD_MARK) + r"(.*)\n?")
# How many times the same section may be served before the harness answers
# with a pointer instead. Two, so a deliberate re-check still works and the
# third identical request does not.
MAX_SERVES = int(os.environ.get("PLE_MAX_SERVES", "2"))
# A section is served whole up to this size; sections are already bounded by
# being sections, so this is a backstop, not the usual path.
SECTION_CLIP = int(os.environ.get("PLE_SECTION_CLIP", "12000"))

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

- The brief's requirements are listed in your working state as R1, R2, ... They
  were worked out before anything was read. Answer every one of them in the
  deliverable. If a requirement cannot be settled from the records that exist,
  say which record is missing and why - that is an answer too. Do not call done
  with a requirement silently unaddressed.
- To read a long document: call `outline` on it first to see its pages,
  worksheets or headings, then `read_section` the part you want. Do not run
  pdftotext and guess line ranges with sed - that returns the same text over
  and over and spends your steps on reading you have already paid for. An
  observation identical to one you have already seen comes back as a pointer,
  not as text.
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
- IF YOUR CONTRACT IS AN ARCHIVE (a submission.zip with named members), you do
  not write the .zip and you do not zip anything yourself. Call write_document
  once per member, with the member's own name as the path - write_document
  "flush_plan.csv", not "output/pkg/flush_plan.csv". The harness keeps one copy
  of each member and rebuilds the archive after every call, and tells you which
  members are still missing. Writing the same member to a second directory does
  nothing: it is the same member and it replaces the first.
- A member is the thing its name says it is, not a memo about it. A .csv member
  is a header row and data rows and nothing else - no prose, no preamble. A
  .json member is the object the brief describes. Only a .md member is prose.
  The length guidance below is for a document deliverable; a member is as long
  as its rows require.
- An empty file is refused. If a column cannot be computed yet, write the row
  with the cell marked and the record it needs named, rather than leaving the
  file blank - a blank file and a missing file score the same.
- Write a complete draft EARLY, from whatever you know at the time, and improve it
  afterwards. Every write_document call replaces the whole file, so there is no
  cost to a first version that is wrong. A document that exists and is partly
  wrong scores; a perfect document you never wrote scores zero. Reading more is
  not progress while the deliverable is still empty.
- HOW LONG (document deliverables; for an archive see the member rule above):
  these deliverables are long. A graded answer to a memo task runs to
  several thousand words - letterhead and addressee block, a bottom line, one
  numbered section per question the brief asks, every number carried to the
  precision you computed it at, the record and revision each number came from,
  and attachments holding the arithmetic, the draft sheet or specification
  language, and the list of records consulted. A short, tidy memo that states a
  conclusion without the sections, the numbers and the sources is scored as
  though it were empty - that is the single most common way to score near zero
  here. Length alone earns nothing; the sections, numbers and citations do, and
  they take that much room.
- Answer every question the brief asks, explicitly and separately. If a question
  cannot be answered from the records available, write that, name the record that
  is missing, and say what it would settle. A stated gap earns credit. A question
  passed over in silence earns nothing.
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


def _push(con, findings, drafted, staged=()):
    """Say exactly which file is missing and exactly how to produce it."""
    want = ([p for p in _pending(findings) if p not in drafted]
            or [p for p in (con.get("deliverables") or []) if p not in drafted])
    bad = [f"- {p}: {msg}" for lvl, p, msg in (findings or [])
           if lvl == gate_mod.FAIL or "placeholder" in msg.lower()]
    target = want[0] if want else (con.get("output_dir") or "output/")
    # A package is not writable with write_document, so until 2026-12-09 this
    # message demanded a call the harness was guaranteed to refuse, every five
    # steps, for 13 of the 29 dev tasks. Name the next missing member instead.
    if is_package(con):
        done_mem = sorted(staged or ())
        todo = [m for m in member_names(con) if m not in set(done_mem)]
        return (
            "STOP READING AND WRITE THE DELIVERABLE.\n\n"
            f"The archive needs {len(member_names(con))} members. "
            + (f"Written so far: {', '.join(done_mem)}.\n" if done_mem
               else "Nothing has been written yet.\n")
            + (f"Still missing: {', '.join(todo)}.\n\n" if todo else "\n")
            + (f"Call write_document with path {todo[0]!r} now, using what you "
               "already know, then the next one. The harness rebuilds the archive "
               "after every member, so a member that is wrong costs one call to "
               "replace. Do not write the .zip yourself and do not read anything "
               "else until every member exists.\n"
               "A member is the table or document it is named for: a .csv is a "
               "header row and data rows, a .json is the object the brief "
               "describes, a .md is prose. Where a number is not yet computed, "
               "name the record it needs rather than leaving the cell blank."
               if todo else "Every member exists; check the archive and finish."))
    return (
        "STOP READING AND WRITE THE DELIVERABLE.\n\n"
        "The conformance gate is still failing:\n"
        + ("\n".join(bad) or f"- nothing has been written to {target}") + "\n\n"
        f"Call write_document with path {target!r} and the complete document as "
        "markdown, now, using what you already know. An unfinished document scores "
        "far better than no document, and you can replace it as many times as you "
        "like - every call overwrites the whole file. Do not read anything else "
        "until it exists.")


# ---------------------------------------------------------------------------
# Package deliverables.
#
# 13 of the 29 dev tasks deliver a submission.zip holding several named
# members. Until 2026-12-09 the harness had no way to produce one: write_file
# refuses .zip as a binary format, write_document refuses .zip because a zip is
# not markdown, and _push told the model to call write_document on the .zip
# anyway. Runs 23/24/25 all show the consequence - the model invents its own
# staging folder (output/pkg, output/build, output/stage), gets pushed again,
# invents another, and the graded archive stays empty or near-empty.
#
# The fix is to own the staging. Every write whose basename is a declared
# member lands in ONE canonical directory whatever path the model asked for,
# and the archive is rebuilt from that directory after each write. The model
# cannot thrash across directories because there is only one.
#
# The staging directory lives outside the graded tree, so nothing extra is left
# beside the deliverable.
PKG_DIR = "/tmp/ple_package"


def is_package(con):
    """True when the deliverable is an archive with named members."""
    return ((con.get("primary_format") or "").lower() == "zip"
            and bool(con.get("zip_members")))


def member_names(con):
    return [str(m.get("name") or "").strip()
            for m in (con.get("zip_members") or []) if str(m.get("name") or "").strip()]


def member_for(path, con):
    """The declared member this path is trying to be, or '' if it is not one.

    Matched on basename, so output/flush_plan.csv, pkg/flush_plan.csv and a bare
    flush_plan.csv are all the same member and all land in the same place.
    """
    if not is_package(con):
        return ""
    base = str(path or "").replace("\\", "/").rsplit("/", 1)[-1].strip().lower()
    for name in member_names(con):
        if base == name.lower():
            return name
    return ""


def staged_path(name):
    return f"{PKG_DIR}/{name}"


async def assemble(session, con, workdir):
    """Rebuild the archive from the staging directory. Returns (written, missing).

    Never raises: a failure here must cost the assembly, not the run.
    """
    target = None
    for d in (con.get("deliverables") or []):
        if str(d).lower().endswith(".zip"):
            target = contract_mod.resolve(str(d), workdir)
            break
    if not target:
        return [], member_names(con)
    want = member_names(con)
    have = []
    for name in want:
        try:
            b = await session.read_file(staged_path(name))
        except Exception:
            b = None
        if b:
            have.append((name, b))
    if not have:
        return [], want
    # Start from what is already in the archive - the skeleton wrote a valid
    # stub for every declared member - and overlay the members the agent has
    # really written. Assembling from the staging directory alone would shrink
    # the archive on the first real write and could leave it with fewer members
    # than the placeholder had.
    base = {}
    try:
        old_blob = await session.read_file(target)
        if old_blob:
            with zipfile.ZipFile(io.BytesIO(old_blob)) as z0:
                for n in z0.namelist():
                    if n in want:
                        base[n] = z0.read(n)
    except Exception:
        base = {}
    for name, b in have:
        base[name] = b
    buf = io.BytesIO()
    try:
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for name in want:
                if name in base:
                    z.writestr(name, base[name])
        parent = target.rsplit("/", 1)[0]
        if parent:
            await session.exec(f'mkdir -p {json.dumps(parent)}', timeout_sec=30)
        await session.write_file(target, buf.getvalue())
    except Exception as e:
        _dbg(f"assemble failed: {e}")
        return [n for n, _ in have], [n for n in want if n not in dict(have)]
    got = [n for n, _ in have]
    return got, [n for n in want if n not in got]


def member_feedback(name, con, text):
    """Deterministic check of one written member against the brief's own schema.

    Reports missing columns and row count. It states what the brief asked for
    and what arrived; it never supplies a value. Run 25 wrote a one-row
    schedule.csv against "one row per activity" and nothing told it so.
    """
    spec = None
    for m in (con.get("zip_members") or []):
        if str(m.get("name") or "").lower() == str(name).lower():
            spec = m
            break
    if not spec:
        return ""
    want = [c for c in (spec.get("columns") or [])]
    rule = str(spec.get("note") or "")
    body = str(text or "")
    bits = []
    if name.lower().endswith(".csv") and want:
        lines = [ln for ln in body.splitlines() if ln.strip()]
        header = [h.strip().strip('"').lower() for h in (lines[0].split(",") if lines else [])]
        gone = [c for c in want if c.lower() not in header]
        if gone:
            bits.append(f"missing columns: {', '.join(gone)}")
        rows = max(0, len(lines) - 1)
        bits.append(f"{rows} data row(s)")
        if rule and rows <= 1:
            bits.append(f"the brief asks for {rule} - one row is almost certainly not all of them")
        blank = 0
        for ln in lines[1:]:
            cells = [c.strip() for c in ln.split(",")]
            blank += sum(1 for c in cells if c in ("", "--", "-", "TBD", "N/A", "n/a"))
        if blank:
            bits.append(f"{blank} empty or placeholder cell(s) - a blank cell scores nothing; "
                        "put the value in, or name the record that would settle it")
    return ("  check: " + "; ".join(bits)) if bits else ""


def assembly_note(target, got, missing):
    line = (f"{target} rebuilt: {len(got)} of {len(got) + len(missing)} members "
            f"({', '.join(got) or 'none'}).")
    if missing:
        line += ("\nStill missing: " + ", ".join(missing)
                 + ".\nWrite the next one with write_document, path "
                 + repr(missing[0]) + ".")
    else:
        line += "\nEvery declared member is present."
    return line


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


async def _mcp_tools(session, url):
    """Ask one MCP server what tools it offers. Returns a list of names.

    The task frame carries `mcp_servers`, and taskbridge's `session.http` is
    already MCP-aware, so the model could always reach these servers - but it
    was never told what was behind them, so it would have had to guess the
    JSON-RPC itself. One `tools/list` call at step 0 turns an unknown URL into
    a named capability. Never raises: a server that does not answer is simply
    not described.
    """
    req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list",
                      "params": {}}).encode()
    try:
        r = await session.http(url, method="POST",
                               headers={"content-type": "application/json",
                                        "accept": "application/json, text/event-stream"},
                               body=req, timeout_sec=30)
    except Exception as e:
        _dbg(f"mcp tools/list failed for {url}: {e}")
        return []
    raw = r.get("body") or b""
    text = raw.decode("utf8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
    # Streamable HTTP may answer as SSE: pull the data lines out before parsing.
    if "data:" in text and not text.lstrip().startswith("{"):
        text = "\n".join(ln[5:].strip() for ln in text.splitlines()
                          if ln.startswith("data:"))
    names = []
    for chunk in (text or "").splitlines() or [""]:
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            doc = json.loads(chunk)
        except Exception:
            continue
        for t in ((doc.get("result") or {}).get("tools") or []):
            n = str(t.get("name") or "").strip()
            if n and n not in names:
                names.append(n)
    return names


async def _capabilities(session, st):
    """Record the container's readers/writers and the task's app servers."""
    for s in (getattr(session, "mcp_servers", None) or []):
        if not isinstance(s, dict):
            continue
        url = str(s.get("url") or "").strip()
        if url:
            name = str(s.get("name") or s.get("id") or "app")
            tools = await _mcp_tools(session, url)
            st.contract.setdefault("app_servers", []).append(
                {"name": name, "url": url, "tools": tools})
            st.add_fact(f"app server {name}", url,
                        (f"{len(tools)} tools" if tools else ""), "task mcp_servers")
            if tools:
                _dbg(f"mcp {name}: {len(tools)} tools")
    try:
        r = await session.exec(PROBE, timeout_sec=120)
        found = sorted({ln.strip()[5:] for ln in (r.get("output") or "").splitlines()
                        if ln.strip().startswith("have:")})
    except Exception as e:
        st.add_note(f"capability probe failed: {e}")
        return
    st.add_fact("container tools", ", ".join(found) or "none detected", "", "probe at step 0")
    _dbg(f"capabilities: {found}")


async def _survey(session, st, brief, workdir, reqs=()):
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
        # The model's reading of the brief ranks the documents, not just the
        # words the brief happens to use.
        extra = {}
        for r in (reqs or []):
            for t, w in (r.get("terms") or {}).items():
                extra[t] = max(extra.get(t, 0.0), float(w))
            for h in (r.get("where") or []):
                extra.setdefault(h, 2.0)
        plan = retrieval_mod.plan(brief, paths, limit=25, extra=extra)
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


# A whole-document dump, as the model habitually writes it. Run 12 called
# `outline` and `read_section` zero times in 61 steps and used pdftotext plus
# sed throughout, so declaring a better tool and asking for it in the system
# prompt is not enough. The first dump of a document is answered with that
# document's outline instead of its text. Only the first: this redirects a
# habit, it never blocks the shell, and a second attempt goes straight through.
# It only ever matched pdftotext on a .pdf, and the dev briefs name .xlsx 23
# times and .docx 14 against .pdf 4 - so the habit it was built to redirect
# went straight through on nearly every task. These are the ways a model
# actually dumps a compound document, and the formats where reading the whole
# thing is expensive and an outline genuinely helps.
_DUMPERS = re.compile(
    r"pdftotext\b|unzip\b|strings\b|antiword\b|catdoc\b|--convert-to\b"
    r"|docx2txt\b|xlsx2csv\b|in2csv\b|textract\b"
    r"|docx\.Document|load_workbook|read_excel|get_sheet|BeautifulSoup"
    r"|extract_text|PdfReader|fitz\.open|Presentation\(", re.I)
_DOCPATH = re.compile(
    r"""["']([^"']+\.(?:pdf|docx|xlsx|xlsm|pptx|doc|xls))["']"""
    r"""|(\S+\.(?:pdf|docx|xlsx|xlsm|pptx|doc|xls))\b""", re.I)
# A dump already aimed at one part of the file is not the problem; nor is a
# command that is writing the file rather than reading it.
_TARGETED = re.compile(
    r"-f\s*\d|-l\s*\d|sed\s+-n|grep\b|head\b|tail\b|\bwc\b"
    r"|>\s*\S+\.(?:pdf|docx|xlsx|xlsm|pptx)|\bsave\(|\bzipfile\.ZipFile\(", re.I)


def _dump_target(command):
    """The document a command would dump whole, or None."""
    c = command or ""
    if _TARGETED.search(c):
        return None
    if not _DUMPERS.search(c):
        return None
    m = _DOCPATH.search(c)
    if not m:
        return None
    return m.group(1) or m.group(2)


async def _delivered_text(session, con, workdir):
    """Readable text of everything the contract asks for, concatenated."""
    out = []
    for path in (con.get("deliverables") or []):
        try:
            blob = await _read(session, contract_mod.resolve(path, workdir))
        except Exception:
            blob = None
        if not blob:
            continue
        name = path.rsplit("/", 1)[-1]
        chars = gate_mod.readable_text(blob, name)
        if isinstance(chars, int):
            # readable_text returns a count; pull the text itself for matching.
            try:
                out.append(gate_mod.readable_blob(blob, name) or "")
            except Exception:
                out.append(blob.decode("utf8", "replace"))
        else:
            out.append(blob.decode("utf8", "replace"))
    return "\n".join(out)


async def _outline_of(session, path, cache):
    """Index a document once and keep it. Returns (sections, note)."""
    if path in cache:
        return cache[path], ""
    low = path.lower()
    secs, note = [], ""
    if low.endswith((".xlsx", ".xlsm", ".xls", ".docx", ".doc")):
        blob = await _read(session, path)
        if blob is None:
            return [], f"{path}: not found"
        secs = outline_mod.index(path, blob=blob)
    elif low.endswith(".pdf"):
        # pdftotext -layout keeps the page breaks, which is the structure.
        r = await session.exec(
            f"pdftotext -layout {json.dumps(path)} - 2>/dev/null", timeout_sec=300)
        # A failed extraction returns the shell's complaint, not the document.
        # Without this check that complaint becomes a one-section "outline",
        # and the redirect below answers a real command with it.
        text = (r.get("output") or "") if r.get("exit_code") in (0, None) else ""
        if not text.strip():
            note = ("no text layer - this looks like a scan or a vector drawing; "
                    "use look_at_page for it")
        secs = outline_mod.index(path, text=text)
    else:
        blob = await _read(session, path)
        if blob is None:
            return [], f"{path}: not found"
        secs = outline_mod.index(path, text=blob.decode("utf8", "replace"))
    cache[path] = secs
    return secs, note


def _ledger_note(reads, path, sec_id, step):
    """None if this section may be served, otherwise what to say instead."""
    key = (path, sec_id)
    seen = reads.get(key)
    if not seen or seen["n"] < MAX_SERVES:
        return None
    return (f"ALREADY READ: you read [{sec_id}] of {path} at step {seen['first']} "
            f"and again since ({seen['n']} times). Re-reading it will return the "
            "same text and spend another step. What it said is in your working "
            "state; if you did not record it, record it now from what you have, "
            "or read a different section.")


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

    # What the brief asks for, worked out before a single file is opened. The
    # same structure ranks the documents, ranks the sections inside them, and
    # decides when the work is finished.
    reqs = needs_mod.parse(brief)        # the floor, replaced below if a model answers
    reqs_how = "parser"

    # ---- stage 0b: what this environment actually offers ------------------
    # The 1.0 baseline run on backfeed-energization-reply spent its first six
    # steps discovering pdftotext/python-docx/soffice and port-scanning for the
    # task's app servers. Both are knowable up front, so spend one call instead.
    await _capabilities(session, st)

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

    # One call, before any work: have the model read the brief and say what it
    # asks for. It reads English far better than the patterns in needs.py, and
    # it knows where an engineering value normally lives, which the patterns
    # cannot. The list is taken once and frozen here, so the agent cannot
    # quietly drop a requirement later when the work turns out to be hard.
    try:
        ask = [{"role": "system", "content": "You read engineering briefs precisely."},
               {"role": "user", "content": needs_mod.prompt(brief)}]
        said = await asyncio.to_thread(client.chat, ask, [], 6000)
        reqs, reqs_how = needs_mod.adopt(said.get("text") or "", brief)
        try:
            u = said["usage"]
            await session.usage(client.model, input_tokens=u["in"],
                                output_tokens=u["out"],
                                cache_read_tokens=u.get("cache_read", 0))
        except Exception:
            pass
    except Exception as e:
        _dbg(f"requirements: model call failed ({e}); keeping the parser's list")
        reqs_how = f"parser (model call failed: {str(e)[:80]})"
    await session.log(f"requirements [{reqs_how}]: "
                      + "; ".join(f"{r['id']} {r['text'][:60]}" for r in reqs))
    _dbg(f"requirements [{reqs_how}]: {json.dumps(reqs)[:1200]}")
    st.add_note(f"requirements frozen before work began [{reqs_how}]")

    # Only now, with the brief actually understood, rank the corpus.
    survey = await _survey(session, st, brief, workdir, reqs)

    # The brief and the requirements are pinned, not spoken. See
    # state.Conversation.messages for why: as turns they scrolled away and took
    # the deliverable schema with them, and they could not be cached.
    fixed = f"# TASK BRIEF (verbatim, present on every call)\n\n{brief}"
    if reqs:
        fixed += "\n\n" + needs_mod.render(reqs)
    # The contract is static for the whole run, so it rides in the cached block
    # rather than in the state. In transcript mode the state block is never
    # sent, and without this the model would never learn which file to write.
    fixed += "\n\n" + st.contract_text()
    conv.fixed = fixed
    clip_terms = {}
    for r in (reqs or []):
        for t, w in (r.get("terms") or {}).items():
            clip_terms[t] = max(clip_terms.get(t, 0.0), float(w))
    if survey:
        conv.add("user", retrieval_mod.render(survey))
    steps = 0
    idle = 0
    last_text = ""
    drafted = set()
    staged = set()   # package members written so far
    looked = {}          # path -> pages rendered, for the vision budget
    nagged = False
    pushed_back = 0
    endgame = False
    tool_errors = 0
    cwd = ""          # last directory a bash call ended in; "" = session default
    asked = {}        # (tool, target) -> times asked
    last_answer = {}  # (tool, target) -> what we answered first
    first_asked = {}  # (tool, target) -> step of the first ask
    urgent = ""      # pushed to the very end of the next prompt, once
    # The gate-FAIL refusal used to be unbounded: a deliverable the gate cannot
    # accept (a path it does not recognise, a placeholder marker that survives a
    # rewrite) made every later `done` bounce, so the run burned every remaining
    # step and ended on the step cap instead of finishing. Three tries, then the
    # run ends and the final message says plainly what the gate still objects to.
    gate_refused = 0
    outlines = {}        # path -> sections, indexed once
    reads = {}           # (path, section) -> {"n", "first"}
    digests = {}         # sha1(observation) -> (step, what produced it)
    redirected = set()   # documents whose first whole-file dump became an outline
    seen_lines = set()   # line digests already served, for overlapping re-reads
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
        conv.ledger(_ledger_text(reqs, st, drafted, con, steps, MAX_STEPS, urgent))
        urgent = ""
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
                # Run 19 ended here, at step 41 of 60, having just written: "I
                # have 22 steps left and nothing acceptable on disk yet. I'll
                # recompute the hydraulics, volumes and skid fit in one script,
                # then write the package with real numbers." It had a plan and
                # 19 unspent steps, and we counted it as giving up because the
                # structural gate happened to pass. A stated intention is the
                # opposite of idleness: hand it back and make it execute.
                plan = _stated_plan(last_text)
                openq = [r for r in (reqs or [])
                         if not _req_answered(r, st)] if reqs else []
                if plan and steps < MAX_STEPS - 2:
                    idle = 0
                    conv.add("user",
                             "You just described what you were going to do and then "
                             "stopped without doing it:\n\n  " + plan[:400]
                             + f"\n\nDo it now. {MAX_STEPS - steps} steps remain"
                             + (f"; {len(openq)} requirements are still open."
                                if openq else "."))
                    continue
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
            conv.add("user", _push(con, findings, drafted, staged))
            continue
        idle = 0

        finished = False
        for call in reply["tool_calls"]:
            name, args = call["name"], call["args"]
            out = ""
            # Runs 17 and 18 both died here. The model emitted
            #   read_file {"path": "d=docx.Document('specs/....docx"}
            # - a fragment of its own python pasted into a path - and the
            # malformed call reached the kit, which raised
            #   TaskError: exec: the command is empty or not text
            # straight out of solve(). The whole task ended at step 29 of 60.
            #
            # A model will always emit a malformed call eventually. Stage 2
            # counts unrecovered crashes against the score, so a bad argument
            # has to come back to the model as a tool error it can correct,
            # never as an exception. Two layers: check the arguments we know
            # the shape of, then catch whatever still gets through.
            try:
                # Repeat suppression. A call with the same tool and the same
                # target cannot tell the model anything it was not told the
                # first time, and at ~3,579 output tokens a step it is the most
                # expensive thing a run can do: run 19 made the same read
                # eleven times, about $1.86 of output at Opus rates.
                sig = _call_sig(name, args, workdir)
                if sig:
                    asked[sig] = asked.get(sig, 0) + 1
                bad = _bad_args(name, args)
                # The ALREADY READ pointer handles the first repeats and
                # names the step the content was served at; it is informative
                # and the tests cover it. This escalation is for the case that
                # pointer has visibly failed to land - run 19 asked eleven
                # times - so it starts only after the pointer has had its turn.
                if sig and asked[sig] >= 5 and not bad:
                    # Deliberately NOT a tool_error: repeating a read is
                    # wasteful, not malformed, and ending the run over it would
                    # throw away the chance to write. Past five, the model is
                    # stuck, and the useful response is to make it deliver what
                    # it already has rather than to stop it.
                    if asked[sig] >= 7:
                        urgent = (f"You have asked for {sig[1]} {asked[sig]} times. "
                                  "You are stuck. Stop reading and write what you "
                                  "already know into the deliverable, marking "
                                  "anything you could not determine and why.")
                    out = (f"ERROR: request {asked[sig]} for the same thing "
                           f"({sig[0]} {sig[1]}). The answer will not change. "
                           + (f"At step {first_asked.get(sig)} you were told: "
                              f"{str(last_answer.get(sig))[:200]} "
                              if sig in last_answer else "")
                           + "Do something different: another file, another "
                             "section, or write what you have into the deliverable.")
                    _dbg(f"step {steps}: suppressed repeat {sig} x{asked[sig]}")
                elif bad:
                    out = f"REFUSED: {bad}"
                    tool_errors += 1
                    _dbg(f"step {steps}: rejected {name}({json.dumps(args)[:160]}) -> {bad}")
                elif name == "bash":
                    target = _dump_target(str(args.get("command", "")))
                    if target and target not in outlines and target not in redirected:
                        redirected.add(target)
                        secs, note = await _outline_of(session, target, outlines)
                        # One section is not a table of contents; it tells the
                        # model nothing it could not get by reading the file.
                        if len(secs) >= 2:
                            st.add_note(f"step {steps}: dump of {target} answered with its outline")
                            out = ("Before dumping the whole file, here is what is in it. "
                                   "Read the part you want with read_section rather than "
                                   "extracting it all and hunting with sed.\n\n"
                                   + outline_mod.render(target, secs, reqs,
                                                        needs_mod.CONSTRAINT_WORDS)
                                   + "\n\n(Run the same command again if you really do "
                                     "need the whole text.)")
                            conv.add("user", f"[{name}] {state_mod.clip(out, terms=clip_terms)}")
                            continue
                    # Persistent working directory. `exec` starts a fresh shell
                    # every call, so a `cd` evaporates: run 16 spent about ten
                    # steps re-running `cd /tmp 2>/dev/null || cd $(dirname
                    # $(find / -name plans.txt ...))` to find files it had made
                    # itself. We enter the last directory before the command and
                    # read the new one back out of a trailing marker.
                    raw_cmd = str(args.get("command", ""))
                    # Only ever RESTORE a directory an earlier command actually
                    # left us in. Forcing a starting directory of our own
                    # changes where every command runs, which breaks any
                    # command that relied on the session default - caught by
                    # test_reread, where the imposed path does not exist.
                    # NEWLINES, not semicolons. Run 23 appended `; __rc=$?...`
                    # on the same line as the command and Opus writes most of
                    # its python as `python3 - <<'E' ... E`: the appended text
                    # landed on the delimiter line, so `E;` never terminated
                    # the heredoc, bash swallowed the rest of the wrapper into
                    # the script, and every such command died with a syntax
                    # error. Opus then spent 60 steps fighting a broken shell
                    # and wrote no deliverable at all. A newline leaves the
                    # delimiter alone.
                    enter = f"cd {json.dumps(cwd)} 2>/dev/null\n" if cwd else ""
                    wrapped = (enter
                               + raw_cmd
                               + f'\n__rc=$?\nprintf "\\n{_CWD_MARK}%s\\n" "$(pwd)"\n'
                                 "exit $__rc")
                    r = await session.exec(wrapped, timeout_sec=300)
                    text = r.get("output") or ""
                    m_cwd = _CWD_RE.search(text)
                    if m_cwd:
                        cwd = m_cwd.group(1).strip() or cwd
                        text = _CWD_RE.sub("", text).rstrip()
                    out = (f"exit={r.get('exit_code')}"
                           + (f" [cwd {cwd}]" if cwd else "") + f"{_cut(r)}\n"
                           + state_mod.clip(text))
                    # A model handed an empty string cannot tell "blank page" from
                    # "this PDF has no text layer". Say which it is.
                    note = _scan_note(raw_cmd, text)
                    if note:
                        out += "\n" + note
                elif name == "outline":
                    pth = contract_mod.resolve(str(args.get("path", "")), workdir)
                    secs, note = await _outline_of(session, pth, outlines)
                    out = outline_mod.render(pth, secs, reqs, needs_mod.CONSTRAINT_WORDS)
                    if note:
                        out += "\n" + note
                    st.note_file(pth, f"outlined, {len(secs)} sections")
                elif name == "read_section":
                    pth = contract_mod.resolve(str(args.get("path", "")), workdir)
                    sec_id = str(args.get("section", "")).strip()
                    secs, note = await _outline_of(session, pth, outlines)
                    if not secs:
                        out = note or f"{pth}: nothing readable"
                    else:
                        pick = next((x for x in secs if x["id"] == sec_id), None)
                        if pick is None:
                            out = (f"no section {sec_id!r} in {pth}. Its sections are: "
                                   + ", ".join(f"[{x['id']}] {x['label'][:40]}"
                                               for x in secs[:20]))
                        else:
                            stop = _ledger_note(reads, pth, sec_id, steps)
                            if stop:
                                out = stop
                            else:
                                rec = reads.setdefault((pth, sec_id),
                                                       {"n": 0, "first": steps})
                                rec["n"] += 1
                                body = pick["text"]
                                if len(body) > SECTION_CLIP:
                                    body = body[:SECTION_CLIP] + "\n...[section truncated]..."
                                out = f"[{sec_id}] {pick['loc']} - {pick['label']}\n\n{body}"
                                st.note_file(pth, f"read {sec_id}: {pick['label'][:40]}")
                elif name == "read_file":
                    pth_r = contract_mod.resolve(str(args.get("path", "")), workdir)
                    low_r = pth_r.lower()
                    # Run 19 asked for submission.zip ELEVEN times and got the same
                    # refusal every time, then read two PNGs five times more: about
                    # 26 of 72 trajectory entries, ~$1.86 of output at Opus rates.
                    #
                    # Refusing was the mistake. Every one of those calls had the
                    # right intent - look inside the package, look at the scan - and
                    # we answered "no" instead of answering the question. Three runs
                    # now say the same thing: advice in a refusal changes nothing, a
                    # different tool result changes everything. So serve it.
                    if low_r.endswith(".zip"):
                        b = await _read(session, pth_r)
                        if b is None:
                            out = "not found"
                        else:
                            try:
                                with zipfile.ZipFile(io.BytesIO(b)) as z:
                                    names = z.namelist()
                                body = gate_mod.readable_blob(b, pth_r) or ""
                                out = (f"{pth_r}: {len(names)} members\n  "
                                       + "\n  ".join(names[:40])
                                       + ("\n\n--- text of the text members ---\n"
                                          + state_mod.clip(body, 6000) if body.strip() else ""))
                            except Exception as e:
                                out = f"{pth_r} is not a readable archive: {e}"
                            st.note_file(pth_r, "read as archive")
                    elif low_r.endswith((".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx")):
                        # Serve the outline rather than recommending it.
                        secs, note = await _outline_of(session, pth_r, outlines)
                        out = (outline_mod.render(secs, pth_r) + "\n\n"
                               + "Call read_section with one of these ids for its text."
                               ) if secs else (note or f"could not open {pth_r}")
                        st.note_file(pth_r, "outlined")
                    elif low_r.endswith((".png", ".jpg", ".jpeg", ".tif", ".tiff",
                                         ".bmp", ".gif", ".webp")):
                        # An image IS a page. Send it through the vision path the
                        # model never thought to call.
                        out = await _serve_image(session, conv, st, looked, pth_r)
                    else:
                        b = await _read(session, pth_r)
                        out = ("not found" if b is None
                               else state_mod.clip(b.decode("utf8", "replace")))
                        st.note_file(pth_r, "read")
                elif name == "write_file":
                    p = contract_mod.resolve(str(args.get("path", "")), workdir)
                    _mem = member_for(p, con)
                    if _mem:
                        p = staged_path(_mem)
                    if not str(args.get("content", "")).strip():
                        out = (f"REFUSED: that call would write 0 bytes to {p}. An empty "
                               "file passes no check and reads as missing work. Write the "
                               "content, or say in your state which record is missing.")
                        st.add_note(f"refused an empty write to {p}")
                    elif p.lower().endswith(BINARY_EXT):
                        out = (f"REFUSED: {p} is a binary document format. Writing text to it "
                               "would corrupt it and the conformance gate would fail to open "
                               "it. Build it with a script instead - python-docx for .docx, "
                               "openpyxl for .xlsx, zipfile for .zip - and run that with bash.")
                        st.add_note(f"refused a text write to {p}")
                    else:
                        try:
                            await session.exec(
                                f'mkdir -p {json.dumps(p.rsplit("/", 1)[0])}', timeout_sec=30)
                            n = await session.write_file(p, str(args.get("content", "")))
                            out = f"wrote {n} bytes to {p}"
                            if _mem:
                                staged.add(_mem)
                                got, missing = await assemble(session, con, workdir)
                                tgt = (con.get("deliverables") or ["submission.zip"])[0]
                                out += "\n" + assembly_note(tgt, got, missing)
                                if not missing:
                                    drafted.add(tgt)
                        except Exception as e:
                            out = f"write failed: {e}"
                elif name == "write_document":
                    p = contract_mod.resolve(str(args.get("path", "")), workdir)
                    md = str(args.get("markdown", ""))
                    # A package member goes to the one staging path whatever
                    # directory was asked for, so the archive cannot be built in
                    # three places at once (runs 23/24/25).
                    mem = member_for(p, con)
                    if mem:
                        p = staged_path(mem)
                    elif is_package(con) and p.lower().endswith(".zip"):
                        out = ("REFUSED: the archive is assembled by the harness, not written "
                               "directly. Write each member with write_document - "
                               + ", ".join(member_names(con))
                               + " - and the archive is rebuilt after every one.")
                        st.add_note("refused a direct write to the archive")
                    blob, why = (None, None)
                    if not out:
                        blob, why = document_mod.build(p, md)
                    # A member may legitimately be short: a schedule.csv can be a
                    # header and three rows. Only a whole-document deliverable
                    # carries the long-form floor.
                    floor = 20 if mem else 200
                    if out:
                        pass
                    elif blob is None:
                        out = f"REFUSED: {why}"
                    elif not md.strip():
                        out = (f"REFUSED: that call would write an empty {p}. An empty file "
                               "passes no check and reads as missing work.")
                    elif len(md.strip()) < floor:
                        out = (f"REFUSED: {len(md.strip())} characters is not a deliverable. "
                               "Write the complete document in one call - every section the "
                               "brief asks for, with the numbers and the sources you recorded.")
                    else:
                        try:
                            parent = p.rsplit("/", 1)[0]
                            if parent:
                                await session.exec(f'mkdir -p {json.dumps(parent)}', timeout_sec=30)
                            n = await session.write_file(p, blob)
                            st.add_check(f"document written at {p}", f"{n} bytes")
                            if mem:
                                staged.add(mem)
                                got, missing = await assemble(session, con, workdir)
                                tgt = (con.get("deliverables") or ["submission.zip"])[0]
                                fb = member_feedback(mem, con, md)
                                out = (f"wrote {n} bytes as member {mem}.\n"
                                       + (fb + "\n" if fb else "")
                                       + assembly_note(tgt, got, missing))
                                if not missing:
                                    drafted.add(tgt)
                            else:
                                drafted.add(p)
                                out = (f"wrote {n} bytes to {p} from {len(md)} characters of "
                                       "markdown. The placeholder is gone. Check it reads "
                                       "correctly, then improve it; call write_document again "
                                       "to replace it.")
                                if p not in (con.get("deliverables") or []):
                                    out += ("\n\nNOTE: this path is not a deliverable in your "
                                            "contract, so nothing here is graded. The graded "
                                            "paths are: "
                                            + ", ".join(con.get("deliverables") or []))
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
                    # Three states, not two: nothing written at all (the gate's
                    # placeholder check), something written with a requirement
                    # never touched (here), and done. Run 12 stopped at step 35 of
                    # 80 with the brief's central question unanswered.
                    missing, junk = [], []
                    try:
                        delivered = await _delivered_text(session, con, workdir)
                        missing = needs_mod.unaddressed(reqs, delivered)
                    except Exception as e:
                        _dbg(f"completeness check skipped: {e}")
                    # A data file carrying TBD, NaN or XXX has not been filled in.
                    # Several graders zero the whole package for one such cell.
                    try:
                        for path in (con.get("deliverables") or []):
                            blob = await _read(session, contract_mod.resolve(path, workdir))
                            if blob:
                                junk += gate_mod.placeholder_cells(blob, path.rsplit("/", 1)[-1])
                    except Exception as e:
                        _dbg(f"placeholder scan skipped: {e}")
                    left_now = session.time_left()
                    spare = (steps < MAX_STEPS - 5
                             and (left_now is None or left_now > RESERVE_SEC * 2))
                    if verdict == gate_mod.FAIL and gate_refused < MAX_GATE_REFUSALS and spare:
                        gate_refused += 1
                        out = ("REFUSED: the conformance gate fails, so the work is not done.\n"
                               + gate_mod.report(verdict, findings)
                               + f"\n\nThis is refusal {gate_refused} of {MAX_GATE_REFUSALS}. "
                                 "Fix what it names and call done again. After that the run ends "
                                 "with whatever is on disk, so if the gate is objecting to "
                                 "something you cannot fix, write the deliverable as completely "
                                 "as the records allow and say in your summary what is wrong.")
                        st.add_check("done refused by gate", verdict)
                    elif (len(said) >= 2 or missing or junk) and spare and pushed_back < MAX_PUSHBACK:
                        # Run 11 stopped at step 41 of 80 with ~50 minutes unspent,
                        # on a memo whose own closing section said the spillway
                        # sizing the brief asked for had not been done. The gate
                        # passed because the file opened. Budget that is left over
                        # is budget to finish the work with.
                        pushed_back += 1
                        st.add_note(f"done refused at step {steps}: "
                                    + (f"self-reported unfinished ({', '.join(said)}); " if said else "")
                                    + (f"untouched {[r['id'] for r in missing]}" if missing else ""))
                        why = []
                        if len(said) >= 2:
                            why.append("your own summary says the work is not finished - it says "
                                       + "; ".join('"%s"' % x for x in said))
                        for r in missing:
                            why.append(f"the deliverable says nothing about {r['id']} "
                                       f"({r['text'][:90]})")
                        for member, lineno, value in junk[:6]:
                            why.append(f"{member} line {lineno} reads {value!r}, which is a "
                                       "placeholder, not an answer - work the number out or "
                                       "leave the cell blank if it does not apply")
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
            except Exception as e:
                # The second layer. Anything the argument check did not
                # anticipate - a kit TaskError, a decode failure, a tool that
                # raises on a shape we have not seen - becomes a message the
                # model can act on. The run continues; a crash scores zero.
                tool_errors += 1
                out = (f"ERROR running {name}: {type(e).__name__}: {str(e)[:300]}. "
                       "The call did not run. Check the arguments and try again, "
                       "or use a different tool.")
                st.add_note(f"tool error at step {steps}: {name}: {str(e)[:120]}")
                _dbg(f"step {steps}: EXCEPTION in {name} -> {e!r}")
                if tool_errors >= MAX_TOOL_ERRORS:
                    st.add_note(f"{tool_errors} tool errors, stopping")
                    exit_reason = "tool_errors"
                    finished = True
            if sig and sig not in last_answer:
                last_answer[sig] = out
                first_asked[sig] = steps
            _dbg(f"step {steps}: tool {name}({json.dumps(args)[:200]}) -> {str(out)[:300]!r}")
            # Never pay twice for the same bytes. Run 11 re-extracted the same
            # PDFs at shifting line ranges for roughly 24 of its 41 steps; the
            # text came back identical and was charged for every time. If an
            # observation is one already seen, hand back a pointer to where it
            # was seen instead of the text.
            shown = out
            if isinstance(out, str) and len(out) > 400:
                h = hashlib.sha1(out.encode("utf8", "replace")).hexdigest()
                prev = digests.get(h)
                if prev:
                    shown = (f"IDENTICAL to what {prev[1]} returned at step "
                             f"{prev[0]} - nothing new. Re-running a command "
                             "that has already run returns the same text and "
                             "spends another step. Record what it said, or go "
                             "somewhere else.")
                    st.add_note(f"step {steps}: {name} repeated step {prev[0]}'s output")
                else:
                    digests[h] = (steps, name)
                    # A hash only catches an exact repeat. Run 11's five
                    # re-reads were overlapping sed ranges - 500-572, then
                    # 520-560, then 520-572 - so every one hashed differently
                    # while being almost entirely text already paid for.
                    # Comparing line by line catches those.
                    lines = [hashlib.sha1(x.strip().encode("utf8", "replace")).hexdigest()[:16]
                             for x in out.splitlines() if len(x.strip()) > 12]
                    if len(lines) >= 20:
                        old_n = sum(1 for x in lines if x in seen_lines)
                        if old_n / len(lines) >= 0.9:
                            shown = (f"{old_n} of {len(lines)} lines here have already been "
                                     "read in an earlier step - this is the same material "
                                     "under a different range. What you have not seen is in "
                                     "the rest of the file; use outline and read_section to "
                                     "reach it, or record what you already have.")
                            st.add_note(f"step {steps}: {name} re-read {old_n}/{len(lines)} known lines")
                        seen_lines.update(lines)
            conv.add("user", f"[{name}] {state_mod.clip(shown, terms=clip_terms)}")
        if finished:
            break

        # The endgame. Run 16 hit the step cap with 1,396 bytes on disk while
        # the reference answer for that task is 40,000 characters, because it
        # spent all 80 steps reading and left the writing until a "later" that
        # never came. With a handful of steps left, reading stops.
        if steps >= MAX_STEPS - ENDGAME_STEPS and not endgame:
            endgame = True
            st.add_note(f"endgame entered at step {steps}")
            target = (con.get("deliverables") or ["the deliverable"])[0]
            urgent = (
                     f"STOP READING. {MAX_STEPS - steps} steps left, and the run ends "
                     f"when they are gone - whatever is on disk at that moment is what "
                     f"gets graded.\n\nSpend every remaining step writing {target}. Use "
                     "write_document and put in everything you have: every number you "
                     "recorded with the record it came from, every requirement in the "
                     "ledger above, and for anything you could not determine, say which "
                     "record was missing and why. An explicit 'not determined, because X "
                     "is not in the record' earns credit; silence earns none.")
            conv.add("user", urgent)

        # The draft deadline. Reading is not progress if nothing is ever written.
        if not drafted and steps >= draft_by and (steps - draft_by) % PUSH_EVERY == 0:
            verdict, findings = await _gate(session, con, created, final=False, workdir=workdir)
            if verdict == gate_mod.FAIL or _pending(findings):
                urgent = _push(con, findings, drafted, staged)
                conv.add("user", urgent)
                if not nagged:
                    st.add_note(f"draft deadline passed at step {steps} with nothing written")
                    nagged = True
        elif steps % GATE_EVERY == 0:
            verdict, findings = await _gate(session, con, created, final=False, workdir=workdir)
            st.add_check(f"interim gate at step {steps}", verdict)
            conv.add("user", gate_mod.report(verdict, findings))

    # ---- stage 3/4: final gate and an honest final message ---------------
    try:
        mirrored = await _mirror_deliverables(session, con, workdir, st)
    except Exception as e:
        mirrored = []
        st.add_note(f"deliverable mirror failed: {str(e)[:120]}")
    verdict, findings = await _gate(session, con, created, final=True, workdir=workdir)
    stats = conv.stats()
    stats.update(steps=steps, seconds=int(time.monotonic() - t0),
                 exit_reason=exit_reason, documents_written=sorted(drafted),
                 requirements=len(reqs), requirements_from=reqs_how,
                 pushed_back=pushed_back, gate_refused=gate_refused, endgame=endgame,
                 tool_errors=tool_errors, mirrored=mirrored)
    await session.log("state stats: " + json.dumps(stats))
    _dbg(f"final gate: {verdict}\n{gate_mod.report(verdict, findings)}")
    _dbg("stats: " + json.dumps(stats))

    lines = [last_text.strip() or "Work completed.", "", gate_mod.report(verdict, findings)]
    if verdict == gate_mod.FAIL:
        lines.insert(0, "NOT COMPLETE - the conformance gate did not pass. Details below.\n")
    warn = gate_mod.supersession_warnings(
        [src for *_, src in st.facts] + [src for *_, src in st.constraints])
    if warn:
        lines += ["", "Record authority - which document governs:"]
        lines += [f"- {w}" for w in warn]
    if st.constraints:
        lines += ["", "Constraints applied:"]
        lines += [f"- {n} {lim} {u} ({h}) [{src}]" for n, lim, u, h, src in st.constraints[:40]]
    if st.decisions:
        lines += ["", "Decisions and slack:"]
        lines += [f"- {i}: {c}" + (f" (slack {s})" if s else "") for i, c, s in st.decisions[:40]]
    lines += ["", f"harness: {json.dumps(stats)}"]
    return "\n".join(lines)


def _ledger_text(reqs, st, drafted, con, steps, max_steps, urgent=""):
    """The live requirements table, rebuilt every step and sent last.

    Run 16 wrote seven requirements at step 1 and then never looked at them:
    `unaddressed` only runs inside `done`, and that run hit the step cap
    without ever calling `done`, so every completeness check we own was dead
    code. A table the model can see on every call is the working memory the
    8,000-token state cap took away - and because it rides at the END of the
    messages it costs one cache miss on the tail instead of invalidating the
    whole prefix.
    """
    if not reqs and state_mod.MODE != "transcript":
        return ""
    recorded = []
    for q, v, u, src in st.facts:
        recorded.append((f"{q} {v} {u}".lower(), f"{q} = {v} {u}".strip(), src))
    for n, lim, u, h, src in st.constraints:
        recorded.append((f"{n} {lim} {u}".lower(), f"{n} {lim} {u} ({h})".strip(), src))

    rows, open_n = [], 0
    for r in reqs:
        terms = [t for t in (r.get("terms") or {}) if len(t) > 3]
        hit = None
        for blob, shown, src in recorded:
            if sum(1 for t in terms if t in blob) >= max(1, min(2, len(terms))):
                hit = (shown, src)
                break
        if hit:
            rows.append(f"  [x] {r['id']}: {r['text'][:70]}\n        -> {hit[0]}  [{hit[1][:50]}]")
        else:
            open_n += 1
            where = r.get("where") or ""
            rows.append(f"  [ ] {r['id']}: {r['text'][:70]}"
                        + (f"\n        look in: {where[:60]}" if where else ""))

    target = (con.get("deliverables") or ["the deliverable"])[0]
    out = ["## REQUIREMENTS LEDGER (rebuilt every step - this is your memory)",
           "", *rows, "",
           f"{len(reqs) - open_n} of {len(reqs)} answered, {open_n} open."]
    left = max_steps - steps
    if open_n:
        out.append("For each open line: find the number, `record` it with its source, "
                   f"then write that section into {target} with write_document.")
    if not drafted:
        out.append(f"NOTHING IS WRITTEN YET. Write {target} now, with a heading for "
                   "every line above, even if the sections are still empty.")
    out.append(f"{left} of {max_steps} steps left. Every finding goes into the "
               "document as you get it - a run that stops with findings only in "
               "this table scores what an empty document scores.")
    warn = gate_mod.supersession_warnings(
        [src for *_, src in st.facts] + [src for *_, src in st.constraints], limit=4)
    if warn:
        out += ["", "RECORD AUTHORITY - resolve before you finish:"]
        out += [f"  ! {w}" for w in warn]
    tables = st.render_tables(cap=state_mod.TAIL_CAP)
    if tables.strip():
        out += ["", tables]
    # Anything urgent goes LAST, after the tables. The tail is the end of the
    # prompt and the end of the prompt is what a model weights hardest; with
    # the ledger after it, a "stop reading and write" lands a thousand
    # characters from the edge and reads like background.
    if urgent:
        out += ["", urgent]
    return "\n".join(out)


# A reply that announces an action ("I'll recompute...", "Next I will write
# ...") is an intention, not idleness. Only the future-tense forms count: a
# past-tense "I wrote the memo" is a report, and pushing on that would nag.
_PLAN = re.compile(
    r"\b(?:I(?:'ll| will| am going to| should| need to)|let me|next[,]? I)\b[^.\n]{0,200}",
    re.I)


def _stated_plan(text):
    """The sentence in which the model said what it was about to do, or ''."""
    if not text:
        return ""
    m = _PLAN.search(str(text))
    return m.group(0).strip() if m else ""


def _req_answered(r, st):
    """Whether anything recorded so far plausibly answers this requirement."""
    terms = [t for t in (r.get("terms") or {}) if len(t) > 3]
    if not terms:
        return True
    rows = [f"{q} {v} {u}".lower() for q, v, u, _ in st.facts]
    rows += [f"{n} {lim} {u}".lower() for n, lim, u, _, _ in st.constraints]
    need = max(1, min(2, len(terms)))
    return any(sum(1 for t in terms if t in row) >= need for row in rows)


async def _mirror_deliverables(session, con, workdir, st):
    """Copy each written deliverable to the /filesystem/filesystem/ twin.

    Four of the 29 dev tasks - eor-review-corrections, foundation-strategy,
    frame-extension-method and lv-cable-sizing - declare TWO paths for the same
    artifact, /filesystem/X/... and /filesystem/filesystem/X/..., and all four
    are checks or checks-judge graded, so there is no judge to be generous
    about which one exists. No brief mentions the mirrored path: all 29 were
    checked, and it appears nowhere, so the agent cannot learn it by reading.

    We do not read the oracle to find this - that would be using the grader.
    We look at the container: if /filesystem/filesystem exists, the twin is
    real, and writing the same bytes twice costs one shell call against the
    risk of a silent zero on 14% of the dev set.
    """
    probe = await session.exec("test -d /filesystem/filesystem && echo YES || echo NO",
                               timeout_sec=30)
    if "YES" not in (probe.get("output") or ""):
        return []
    done_ = []
    for path in (con.get("deliverables") or []):
        full = contract_mod.resolve(path, workdir)
        if not full.startswith("/filesystem/") or full.startswith("/filesystem/filesystem/"):
            continue
        twin = "/filesystem/filesystem/" + full[len("/filesystem/"):]
        r = await session.exec(
            f"test -f {json.dumps(full)} && mkdir -p $(dirname {json.dumps(twin)}) "
            f"&& cp -f {json.dumps(full)} {json.dumps(twin)} && echo COPIED",
            timeout_sec=60)
        if "COPIED" in (r.get("output") or ""):
            done_.append(twin)
            st.add_check(f"mirrored to {twin}", "ok")
    return done_


def _call_sig(name, args, workdir):
    """A (tool, target) key for calls whose answer cannot change, else None.

    bash is deliberately excluded: the same command can legitimately be re-run
    after the filesystem has changed. A read of a named path cannot.
    """
    if name not in ("read_file", "outline", "read_section", "look_at_page"):
        return None
    if not isinstance(args, dict):
        return None
    pth = args.get("path")
    if not isinstance(pth, str) or not pth.strip():
        return None
    target = contract_mod.resolve(pth, workdir)
    extra = args.get("section") or args.get("page")
    if extra is not None:
        target = f"{target}#{extra}"
    return (name, target)


async def _serve_image(session, conv, st, looked, path):
    """Put an image in front of the model, whatever tool asked for it."""
    spent = sum(looked.values())
    if spent >= vision_mod.MAX_PAGES_PER_TASK:
        return (f"the look budget for this task is spent "
                f"({spent}/{vision_mod.MAX_PAGES_PER_TASK} images). Work from the text.")
    try:
        blob = await session.read_file(path)
    except Exception as e:
        return f"could not read {path}: {e}"
    part, why = vision_mod.to_block(blob, path)
    if part is None:
        return f"could not show {path}: {why}"
    looked[path] = looked.get(path, 0) + 1
    st.add_check(f"looked at {os.path.basename(path)}", "shown")
    conv.add("user", [{"type": "text",
                       "text": f"[image] {path}. Describe what it shows and `record` "
                               "anything you need; it is not kept in later turns."},
                      part])
    return (f"showing {path} ({sum(looked.values())}/"
            f"{vision_mod.MAX_PAGES_PER_TASK} images used)")


def _bad_args(name, args):
    """Why this tool call cannot be run, or '' if it is well formed."""
    if not isinstance(args, dict):
        return f"the arguments to {name} are not an object"

    def text(key):
        v = args.get(key)
        return v if isinstance(v, str) else None

    if name == "bash":
        cmd = text("command")
        if not cmd or not cmd.strip():
            return ("the `command` argument is empty or not text. Send the shell "
                    "command as a string.")
    if name in ("read_file", "write_file", "write_document", "outline",
                "read_section", "look_at_page"):
        pth = text("path")
        if not pth or not pth.strip():
            return f"the `path` argument to {name} is empty or not text."
        if "\n" in pth or len(pth) > 400:
            return (f"the `path` argument to {name} is not a file path - it looks "
                    "like code or prose that ended up in the wrong field. Send "
                    "only the path.")
        # A path carrying python or shell syntax is a mis-serialised call, not
        # a file: running it would at best fail confusingly a step later.
        if any(t in pth for t in ("docx.Document(", "open(", "=", "<<", "&&", "|")):
            return (f"the `path` argument to {name} contains code ({pth[:60]!r}). "
                    "If you meant to run that, call bash with a `command`; if you "
                    "meant to read a file, send its path alone.")
    if name == "write_document" and not isinstance(args.get("markdown"), str):
        return "the `markdown` argument is missing or not text."
    return ""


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

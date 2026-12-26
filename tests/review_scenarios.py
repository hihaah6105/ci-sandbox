"""Rung 7: rule finder, separate reviewer, revision and keep-the-better, end to end.

Real Pi, real extensions and real harness.solve; only the model is a stand-in
(a small local server with scripted replies) and the "container" is this machine.
Run from the repo root:  python3 tests/review_scenarios.py [path to pi]
"""
import asyncio, base64, http.server, json, os, pathlib, shutil, subprocess, sys, tempfile, threading, time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
SEEN, SCRIPT = [], {}


class Model(http.server.BaseHTTPRequestHandler):
  """Answers like an OpenAI-style endpoint, from SCRIPT[pass], one step per call."""
  protocol_version = "HTTP/1.1"

  def log_message(self, *_):
    pass

  def do_POST(self):
    body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
    text = json.dumps(body["messages"])
    who = "reviewer" if "independent checker of an engineering" in text else "reviser" if "An independent checker, who has not seen" in text else "solver"
    SEEN.append((who, text))
    steps = SCRIPT[who]
    step = steps.pop(0) if steps else "Nothing more to do."
    delta = {"role": "assistant", "content": step} if isinstance(step, str) else {
        "role": "assistant", "tool_calls": [{"index": 0, "id": f"call{len(SEEN)}", "type": "function",
        "function": {"name": "bash", "arguments": json.dumps({"command": step[0]})}}]}
    usage = {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100}
    chunks = [{"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
              {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop" if isinstance(step, str) else "tool_calls"}], "usage": usage}]
    data = "".join("data: " + json.dumps({"id": "x", "object": "chat.completion.chunk", "created": 1, "model": "stub", **c}) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
    self.send_response(200)
    self.send_header("Content-Type", "text/event-stream")
    self.send_header("Content-Length", str(len(data)))
    self.end_headers()
    self.wfile.write(data.encode())


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Model)
threading.Thread(target=server.serve_forever, daemon=True).start()
os.environ.update(MODEL_NAME="stub", MODEL_API_KEY="none", MODEL_BASE_URL=f"http://127.0.0.1:{server.server_port}/v1",
                  PLE_REVIEW="on", PLE_LEDGER="on", PLE_CHECKLIST_SENDBACKS="0", PLE_AUDIT="off", PLE_MAX_COST_USD="1",
                  PLE_PRICE="0.30,0.03,2.50", PLE_AGENT_TIMEOUT_MINUTES="30")
os.environ.pop("ANTHROPIC_BASE_URL", None); os.environ.pop("GOOGLE_GEMINI_BASE_URL", None)
import harness

if len(sys.argv) > 1:
  harness.PI = sys.argv[1]
NOTES = pathlib.Path("/tmp/ple_notes")


class Session:
  """The parts of taskbridge.Session that the harness and its relay use."""

  def __init__(self, workdir, instruction):
    self.workdir, self.instruction, self.mcp_servers = str(workdir), instruction, []
    self.deadline, self.final_message, self.logs = None, "", []
    self.cancelled = asyncio.Event()

  def time_left(self):
    return None if self.deadline is None else self.deadline - time.monotonic()

  async def log(self, text):
    self.logs.append(text)

  async def usage(self, *_, **__):
    pass

  async def exec(self, command, timeout_sec=120):
    p = await asyncio.create_subprocess_exec("bash", "-c", command, cwd=self.workdir, stdout=-1, stderr=-2)
    out, _ = await asyncio.wait_for(p.communicate(), timeout_sec)
    return {"ok": True, "exit_code": p.returncode, "output": out.decode("utf8", "replace"), "truncated": False, "timed_out": False}

  async def read_result(self, path):
    try:
      data = pathlib.Path(path).read_bytes()
    except OSError as e:
      return {"ok": False, "error": str(e)}
    return {"ok": True, "content_b64": base64.b64encode(data).decode(), "size": len(data), "truncated": False}

  async def read_file(self, path):
    return pathlib.Path(path).read_bytes()

  async def write_file(self, path, data, append=False):
    pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)
    data = data.encode() if isinstance(data, str) else data
    with open(path, "ab" if append else "wb") as f:
      f.write(data)
    return len(data)


SPEC = """Section 1. General notes for the pump station.
The head loss of a pump line shall not exceed
15 ft. Pipes must be at least 3 in wide.
Cast iron fittings are prohibited. Paint colour is chosen by the owner.
"""
CHECK = """import csv,sys
for r in csv.DictReader(open(sys.argv[1]+"/r.csv")):
    ok = float(r["Head ft"]) <= 15
    print(("PASS" if ok else "FAIL"), "head-"+r["Tag"], r["Head ft"], "<= 15")
"""
FINDINGS = {"findings": [
    {"rule": "The head loss of a pump line shall not exceed 15 ft", "source": "spec.txt section 1", "items": ["P-2"], "file": "r.csv", "found": "22.0", "expected": "<= 15", "why": "Too small a pipe."},
    {"rule": "Every pump shall be painted bright green before the handover", "source": "spec.txt", "items": ["P-1"], "file": "r.csv", "found": "5.0", "expected": "green", "why": "Invented rule."},
    {"rule": "Pipes must be at least 3 in wide", "source": "spec.txt", "items": ["P-1"], "file": "r.csv", "found": "77.25", "expected": "3", "why": "Invented value."}]}
FIRST = "Tag,Head ft\nP-1,5.0\nP-2,22.0\n"
put = lambda path, text: f"mkdir -p $(dirname {path}); echo {base64.b64encode(text.encode()).decode()} | base64 -d > {path}"
BASE = pathlib.Path(tempfile.mkdtemp(prefix="ple-review-"))
count = failed = 0


def ok(name, cond, info=""):
  global failed
  failed += not cond
  print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"\n     -> {str(info)[:1500]}"))


def play(revision, check=CHECK, findings=FINDINGS, first=FIRST, review_step=None, solver_extra=None):
  """One whole run; returns the session, the final table and what each pass saw."""
  global count
  count += 1
  for d in (NOTES, pathlib.Path("/tmp/ple_review")):
    shutil.rmtree(d, ignore_errors=True)
  wd = BASE / f"t{count}"
  wd.mkdir()
  (wd / "spec.txt").write_text(SPEC)
  SEEN.clear()
  SCRIPT.clear()
  SCRIPT.update(
      solver=[(put("/tmp/ple_notes/secret_ledger.txt", "SOLVER-CLAIM all rules met"),), (put(f"{wd}/output/r.csv", first),) if first else "No files.", *([solver_extra] if solver_extra else []), "First message."],
      reviewer=[("ls /tmp/ple_notes; cat /tmp/ple_notes/rule_lines.tsv; cat /tmp/ple_notes/secret_ledger.txt",),
                (put("/tmp/ple_review/check.py", check),), (put("/tmp/ple_review/findings.json", json.dumps(findings)),),
                (review_step or "true",), "REVIEWER-TALK done."],
      reviser=[("ls /tmp/ple_notes /tmp/ple_review",), (put(f"{wd}/output/r.csv", revision),), "I updated the checklist.", "Checklist item C1 is done.", "Revised message."])
  s = Session(wd, "Write output/r.csv with the head of each pump line. Follow spec.txt.")
  asyncio.run(harness.solve(s))
  got = wd / "output" / "r.csv"
  return s, got.read_text() if got.exists() else None, {w: [t for x, t in SEEN if x == w] for w in ("solver", "reviewer", "reviser")}


s, table, seen = play("Tag,Head ft\nP-1,5.0\nP-2,12.0\n")
logs = "\n".join(s.logs)
ok("1 a good revision is kept", table == "Tag,Head ft\nP-1,5.0\nP-2,12.0\n" and '"kept": "revision"' in logs, logs[-1500:])
ok("2 the final message is the solver's, not the reviewer's", s.final_message == "Revised message.", s.final_message)
ok("3 the reviewer starts empty and cannot see the solver's notes", seen["reviewer"] and "SOLVER-CLAIM" not in "".join(seen["reviewer"]) and "First message." not in "".join(seen["reviewer"]), logs)
ok("4 the reviewer gets the rule sentences found by code", "L1\\thard\\tspec.txt\\tThe head loss" in "".join(seen["reviewer"]) and "Paint colour" not in "".join(t for t in seen["reviewer"][1:2]), "".join(seen["reviewer"][1:2])[-1200:])
r = "".join(seen["reviser"])
ok("5 the solver continues its own session and gets the real finding", "First message." in r and "shall not exceed 15 ft" in r and "22.0" in r, r[-1500:])
ok("6 an invented rule and an invented value are dropped", "bright green" not in r and "77.25" not in r and '"kept": 1' in logs, logs[-1500:])
ok("7 the solver has its notes back and cannot see the reviewer's script", "secret_ledger.txt" in r and "check.py" not in r.split("ls /tmp/ple_notes")[-1], r[-900:])
ok("8 every pass counts towards the cost", f"agent cost ${0.00055 * len(SEEN):.2f}" in logs, logs[-400:])

saved = {l.split()[1] for l in s.logs if l.startswith("PLE_SAVE")}
ok("8b the earlier files, the findings and the script are saved in the run log", {"files_before_review.tgz", "review_check.py", "findings.json"} <= saved, saved)

s, table, _ = play("Tag,Head ft\nP-1,50.0\nP-2,30.0\n")
ok("9 a revision that breaks more rules is undone, with its message", table == FIRST and s.final_message == "First message.", (table, s.final_message, s.logs[-3:]))

s, table, _ = play("Tag,Head ft\nP-1,50.0\nP-2,30.0\n", check='print("PASS a 1 == 1")\n')
ok("10 a script of typed-in lines decides nothing", '"comparable": false' in "\n".join(s.logs) and table != FIRST, s.logs[-3:])

s, table, seen = play("never", findings={"findings": []}, first="Tag,Head ft\nP-1,5.0\nP-2,9.0\n", review_step=f"echo spoiled > $(ls -d {BASE}/t4)/output/r.csv")
ok("11 nothing found: no revision, and the reviewer's own change is undone", not seen["reviser"] and table == "Tag,Head ft\nP-1,5.0\nP-2,9.0\n", (table, s.logs[-3:]))

s, table, seen = play("never", first=None)
ok("12 no deliverables: the review is skipped", not seen["reviewer"] and "no deliverables" in "\n".join(s.logs), s.logs[-3:])
harness.review.FIRST_SHARE = 0.0025  # 4.5 s of 30 minutes
s, table, seen = play("Tag,Head ft\nP-1,5.0\nP-2,12.0\n", solver_extra=("sleep 60",))
ok("13 a first pass cut off in the middle of a command is still reviewed and revised", "time share" in "\n".join(s.logs) and "12.0" in table and s.final_message == "Revised message.", (table, s.final_message, s.logs[-5:]))
harness.review.ON = False
os.environ["PLE_REVIEW"] = "off"
s, table, seen = play("never")
ok("14 switched off: one pass, no reviewer, no rule list", table == FIRST and not seen["reviewer"] and not (NOTES / "rule_lines.tsv").exists() and s.final_message == "First message.", s.logs[-3:])
shutil.rmtree(BASE, ignore_errors=True)
shutil.rmtree(NOTES, ignore_errors=True)
print(f"\n{'ALL PASSED' if not failed else str(failed) + ' FAILED'}")
sys.exit(bool(failed))

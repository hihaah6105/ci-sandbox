"""One whole run: the real harness.solve, the real Pi and the real extension.

Only the model is a stand-in, a small local server with scripted replies, and the
task container is this machine. Checks what the unit tests cannot: that Pi calls
our handlers, sends the model back, carries on after a lost reply, and that the
last reply is the one the reader gets.

Usage: python3 tests/whole_run.py [path to pi]    (after npm ci)
"""
import asyncio
import base64
import contextlib
import http.server
import io
import json
import os
import pathlib
import shutil
import sys
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
SEEN, SCRIPT = [], []
LOST = "lost"  # a reply that ends in a server error


class Model(http.server.BaseHTTPRequestHandler):
  """Answers like an OpenAI-style endpoint, one step of SCRIPT per call."""

  protocol_version = "HTTP/1.1"

  def log_message(self, *_):
    pass

  def do_POST(self):
    SEEN.append(json.dumps(json.loads(self.rfile.read(int(self.headers["Content-Length"])))["messages"]))
    step = SCRIPT.pop(0) if SCRIPT else "Nothing more to do."
    if step == LOST:
      body = b'{"error": {"message": "Incomplete JSON segment at the end"}}'
      self.send_response(400)
      self.send_header("Content-Type", "application/json")
      self.send_header("Content-Length", str(len(body)))
      self.end_headers()
      self.wfile.write(body)
      return
    says = isinstance(step, str)
    delta = {"role": "assistant", "content": step} if says else {
        "role": "assistant", "tool_calls": [{"index": 0, "id": f"call{len(SEEN)}", "type": "function",
                                             "function": {"name": step[0], "arguments": json.dumps(step[1])}}]}
    chunks = [{"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
              {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop" if says else "tool_calls"}],
               "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100}}]
    data = "".join("data: " + json.dumps({"id": "x", "object": "chat.completion.chunk", "created": 1, "model": "stub", **c})
                   + "\n\n" for c in chunks) + "data: [DONE]\n\n"
    self.send_response(200)
    self.send_header("Content-Type", "text/event-stream")
    self.send_header("Content-Length", str(len(data)))
    self.end_headers()
    self.wfile.write(data.encode())


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Model)
threading.Thread(target=server.serve_forever, daemon=True).start()
for name in ("ANTHROPIC_BASE_URL", "GOOGLE_GEMINI_BASE_URL"):
  os.environ.pop(name, None)
os.environ.update(MODEL_NAME="stub", MODEL_API_KEY="none", PLE_RESUME_WAIT_MS="10",
                  MODEL_BASE_URL=f"http://127.0.0.1:{server.server_port}/v1")
import harness  # noqa: E402  reads the environment

if len(sys.argv) > 1:
  harness.PI = sys.argv[1]


class Session:
  """The parts of taskbridge.Session that the harness and its relay use."""

  def __init__(self, workdir, instruction):
    self.workdir, self.instruction, self.mcp_servers = str(workdir), instruction, []
    self.deadline, self.final_message, self.logs = time.monotonic() + 3600, "", []
    self.cancelled = asyncio.Event()

  def time_left(self):
    return self.deadline - time.monotonic()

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


failed = 0


def ok(name, condition, info=""):
  global failed
  failed += not condition
  print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"\n     -> {str(info)[:1500]}"))


for folder in ("/tmp/ple_notes", "/tmp/ple_harness"):
  shutil.rmtree(folder, ignore_errors=True)
work = pathlib.Path(tempfile.mkdtemp(prefix="ple-whole-"))
(work / "spec.txt").write_text("The head loss of a pump line shall not exceed 15 ft.\n")
ASK = "Write output/memo.md with the head loss of line P-2."
MEMO = "Line P-2 has a head loss of 12.5 ft, below the limit of 15 ft in spec.txt. " * 6
item = {"id": "C1", "kind": "write", "quote": ASK, "target": "output/memo.md", "status": "done", "evidence": "12.5 ft"}
write = lambda path, text: ("write", {"path": path, "content": text})
SCRIPT[:] = [
    ("read", {"path": "spec.txt"}),
    LOST, LOST, LOST,  # the first call and Pi's own two retries
    write("output/table.csv", "line,head_ft\n"),
    "All done.",  # too early: no memo and no checklist
    write("output/memo.md", MEMO),
    write("output/table.csv", "line,head_ft\nP-2,12.5\n"),
    write("/tmp/ple_notes/checklist.json", json.dumps({"items": [item]})),
    "I have updated the checklist item C1.",
    "The memo is in output/memo.md: line P-2 loses 12.5 ft, below the 15 ft of spec.txt.",
]
session = Session(work, ASK)
os.environ["PLE_IMPROVE"] = "off"
answer = asyncio.run(harness.solve(session))
logs = "\n".join(session.logs)
prompt = SEEN[0]
ok("1 the prompt holds the working method, the project file and its rule",
   all(x in prompt for x in ("Working method", "Project file inventory", "shall not exceed 15 ft")), prompt[:800])
ok("2 a lost reply is followed by a request to carry on", any("was cut off by a connection error" in s for s in SEEN), logs[-1500:])
ok("3 a table without rows is reported on the write itself", any("has a header but no data rows" in s for s in SEEN), logs[-1500:])
ok("4 a stop without the memo is sent back", any("check 1 of 3" in s and "memo.md does not exist" in s for s in SEEN), logs[-1500:])
ok("5 the reader gets the last reply, not the talk about the checklist", answer.startswith("The memo is in output/memo.md"), answer)
ok("6 the script was used up and no part failed", not SCRIPT and " failed:" not in logs, (SCRIPT, logs[-1500:]))

# A second run, with the improvement rounds. The first one keeps a supported change,
# the second is undone, and the run ends with a message about the kept files.
os.environ.pop("PLE_IMPROVE")
RECORD, QUOTE = "/tmp/ple_notes/improvements.json", "head loss of a pump line shall not exceed 15 ft"
BETTER = MEMO.replace("12.5", "11.9")


def change(now, quote):
  return write(RECORD, json.dumps({"changes": [{"file": "output/memo.md", "was": "12.5", "now": now, "source": "spec.txt", "quote": quote}]}))


def start(script):
  for folder in ("/tmp/ple_notes", "/tmp/ple_harness", str(work / "output")):
    shutil.rmtree(folder, ignore_errors=True)
  SEEN.clear()
  SCRIPT[:] = [("read", {"path": "spec.txt"}), write("output/memo.md", MEMO),
               write("/tmp/ple_notes/checklist.json", json.dumps({"items": [item]})),
               "First message: P-2 loses 12.5 ft.", *script]
  return Session(work, ASK)


def text_of_memo():
  return (work / "output/memo.md").read_text()


session = start([
    ("read", {"path": "output/memo.md"}), "The rules are written.",
    write("output/memo.md", BETTER), change("11.9", QUOTE), "Round one is done.",
    write("output/memo.md", MEMO.replace("12.5", "3.3")), "Round two is done.", "I will not mend it.",
    "The rules are written.", "The sources hold.",
    "Last message: P-2 loses 11.9 ft."])
printed = io.StringIO()
with contextlib.redirect_stdout(printed):
  answer = asyncio.run(harness.solve(session))
logs = "\n".join(session.logs)
rounds = [i for i, s in enumerate(SEEN) if "Improvement round 1" in s]
ok("7 a round starts from a clean page that still holds the task and the rules",
   rounds and "First message" not in SEEN[rounds[0]] and ASK in SEEN[rounds[0]] and "Working method" in SEEN[rounds[0]]
   and "shall not exceed 15 ft" in SEEN[rounds[0]], (rounds, SEEN[rounds[0]][-3000:] if rounds else logs[-2000:]))
ok("7b the inspector cannot open the results before its check",
   rounds and "Closed until your rules" in SEEN[rounds[0] + 1] and "12.5 ft" not in SEEN[rounds[0] + 1].replace(ASK, ""),
   SEEN[rounds[0] + 1][-2500:] if rounds else "")
ok("8 the supported change is kept and the unsupported one undone", text_of_memo() == BETTER and '"result":"undone"' in logs, logs[-2500:])
ok("9 the reader gets the message written after the rounds", answer == "Last message: P-2 loses 11.9 ft.", answer)
ok("10 the script was used up and no part failed", not SCRIPT and " failed:" not in logs, (SCRIPT, logs[-2500:]))

# The versions in the log can be rebuilt and graded.
log = work / "run.log"
log.write_text(printed.getvalue())
entry = work / "entry"
entry.mkdir()
(entry / "submission.yaml").write_text("name: x\n")
sys.path.insert(0, str(ROOT / "tools"))
import rounds as rounds_tool  # noqa: E402

rows = rounds_tool.read(log, work / "versions")
made = rounds_tool.build(rows, work / "versions", entry, "demo", work / "built")
memos = [next(p.glob("artifacts/demo/files/**/memo.md")).read_text() for p in made]
ok("11 every version can be graded: first, kept, undone", memos == [MEMO, BETTER, MEMO.replace("12.5", "3.3")]
   and (made[0] / "artifacts/demo/final_message.md").read_text() == "First message: P-2 loses 12.5 ft.", [r["label"] for r in rows])

# Nothing to improve: no more calls than the questions need, and the first message stands.
session = start(["The rules are written.", "Nothing is wrong.", "All is answered."])
answer = asyncio.run(harness.solve(session))
ok("12 rounds that change nothing leave the files and the message alone",
   answer == "First message: P-2 loses 12.5 ft." and text_of_memo() == MEMO and len(SEEN) == 7, (answer, len(SEEN)))

# Cut off in the middle of a round by the cost limit.
harness.MAX_COST, harness.PRICE[:] = 8.5 * 1100 / 1e6, [1.0, 1.0, 1.0]
os.environ["PLE_PRICE"] = "0.000001,0.000001,0.000001"  # the model itself is not told
session = start(["The rules are written.", write("output/memo.md", "half a memo"), ("bash", {"command": "sleep 1"}), ("bash", {"command": "sleep 5"}), ("bash", {"command": "sleep 5"}), "end"])
answer = asyncio.run(harness.solve(session))
logs = "\n".join(session.logs)
ok("13 a run cut off inside a round delivers the best version and its message",
   "stopped at the cost limit" in logs and "the best version is back" in logs and text_of_memo() == MEMO
   and answer == "First message: P-2 loses 12.5 ft.", (answer, logs[-1500:]))
shutil.rmtree(work)
sys.exit(1 if failed else 0)

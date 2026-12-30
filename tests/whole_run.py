"""One whole run: the real harness.solve, the real Pi and the real extension.

Only the model is a stand-in, a small local server with scripted replies, and the
task container is this machine. Checks what the unit tests cannot: that Pi calls
our handlers, sends the model back, carries on after a lost reply, and that the
last reply is the one the reader gets.

Usage: python3 tests/whole_run.py [path to pi]    (after npm ci)
"""
import asyncio
import base64
import http.server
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
shutil.rmtree(work)
sys.exit(1 if failed else 0)

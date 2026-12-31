"""Stand-ins for tests that run the real harness with the real Pi.

A small local server gives scripted replies in the place of the model, and this
machine is the task container.
"""
import asyncio
import base64
import http.server
import json
import os
import pathlib
import threading
import time

SEEN, SCRIPT = [], []
QUOTA = "quota"  # the answer of our gateway at the cost limit
LOST = "lost"  # a reply that ends in a server error


class Model(http.server.BaseHTTPRequestHandler):
  """Answers like an OpenAI-style endpoint, one step of SCRIPT per call."""

  protocol_version = "HTTP/1.1"

  def log_message(self, *_):
    pass

  def do_POST(self):
    SEEN.append(json.dumps(json.loads(self.rfile.read(int(self.headers["Content-Length"])))["messages"]))
    step = SCRIPT.pop(0) if SCRIPT else "Nothing more to do."
    if step in (LOST, QUOTA):
      body = b'{"error": {"message": "Incomplete JSON segment at the end"}}' if step == LOST else b'{"error": {"message": "per day limit: the cost limit"}}'
      self.send_response(400 if step == LOST else 429)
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


def serve():
  """Starts the model and points the harness at it. Call it before importing harness."""
  server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Model)
  threading.Thread(target=server.serve_forever, daemon=True).start()
  for name in ("ANTHROPIC_BASE_URL", "GOOGLE_GEMINI_BASE_URL"):
    os.environ.pop(name, None)
  os.environ.update(MODEL_NAME="stub", MODEL_API_KEY="none", PLE_RESUME_WAIT_MS="10",
                    MODEL_BASE_URL=f"http://127.0.0.1:{server.server_port}/v1")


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

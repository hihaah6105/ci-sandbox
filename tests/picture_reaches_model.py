"""Does a picture in a project file reach the model? The real harness and Pi run
against a pretend model server that records what it is sent.

Usage: python3 tests/picture_reaches_model.py    (after npm ci)
No model, no network. Needs websockets, pymupdf and pillow.
"""
import asyncio, base64, http.server, io, json, os, pathlib, subprocess, sys, tempfile, threading

import pymupdf
from PIL import Image, ImageDraw

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import harness

SENT = []
ROOT = tempfile.mkdtemp(prefix="ple_seen_")
COMMAND = "python3 /tmp/ple_notes/see.py see report.pdf 1 0,0.5,1,1"


class Model(http.server.BaseHTTPRequestHandler):
  """Asks for the page picture, opens it, then stops. Speaks the three APIs."""

  def log_message(self, *_):
    pass

  def do_POST(self):
    body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
    SENT.append((self.path, body))
    text = json.dumps(body)
    step = len(SENT)
    call = ("bash", {"command": COMMAND}) if step == 1 else None
    if step == 2:
      at = text.rindex("/tmp/ple_notes/pages/")
      call = ("read", {"path": text[at:text.index(".png", at) + 4]})
    self.send_response(200)
    self.send_header("Content-Type", "text/event-stream")
    self.end_headers()
    for name, ev in self.events(call):
      self.wfile.write(((f"event: {name}\n" if name else "") + f"data: {ev if isinstance(ev, str) else json.dumps(ev)}\n\n").encode())

  def events(self, call):
    if "generateContent" in self.path or "streamGenerateContent" in self.path:
      part = {"functionCall": {"name": call[0], "args": call[1], "id": "c1"}, "thoughtSignature": "c2ln"} if call else {"text": "done"}
      return [("", {"candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 1, "totalTokenCount": 6}})]
    if "messages" in self.path:
      block = {"type": "tool_use", "id": f"t{len(SENT)}", "name": call[0], "input": {}} if call else {"type": "text", "text": ""}
      delta = {"type": "input_json_delta", "partial_json": json.dumps(call[1])} if call else {"type": "text_delta", "text": "done"}
      ev = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "x", "content": [], "stop_reason": None, "usage": {"input_tokens": 5, "output_tokens": 1}}},
            {"type": "content_block_start", "index": 0, "content_block": block}, {"type": "content_block_delta", "index": 0, "delta": delta},
            {"type": "content_block_stop", "index": 0}, {"type": "message_delta", "delta": {"stop_reason": "tool_use" if call else "end_turn"}, "usage": {"output_tokens": 1}}, {"type": "message_stop"}]
      return [(e["type"], e) for e in ev]
    delta = {"role": "assistant", "tool_calls": [{"index": 0, "id": f"t{len(SENT)}", "type": "function", "function": {"name": call[0], "arguments": json.dumps(call[1])}}]} if call else {"role": "assistant", "content": "done"}
    return [("", {"id": "x", "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": delta, "finish_reason": "tool_calls" if call else "stop"}]}), ("", "[DONE]")]


class Session:
  def __init__(self):
    self.workdir, self.mcp_servers, self.instruction = ROOT, [], "Read the chart in report.pdf."
    self.final_message, self.deadline, self.logs = "", None, []
    self.cancelled = asyncio.Event()

  def time_left(self):
    return None

  async def log(self, text):
    self.logs.append(text)

  async def usage(self, *_, **__):
    pass

  async def exec(self, command, timeout_sec=120):
    r = await asyncio.to_thread(subprocess.run, ["bash", "-c", command], cwd=ROOT, capture_output=True)
    return {"exit_code": r.returncode, "output": (r.stdout + r.stderr).decode("utf-8", "replace"), "truncated": False, "timed_out": False}

  async def read_result(self, path):
    data = pathlib.Path(ROOT, path).read_bytes()
    return {"ok": True, "content_b64": base64.b64encode(data).decode(), "size": len(data), "truncated": False}

  async def write_file(self, path, data, append=False):
    pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)  # as docs/protocol.md says
    pathlib.Path(path).write_bytes(data if isinstance(data, bytes) else data.encode())
    return len(data)


def images(body):
  """Base64 pictures anywhere in a request."""
  found = []
  def walk(o):
    if isinstance(o, dict):
      if "inlineData" in o:
        found.append(o["inlineData"]["data"])
      elif o.get("type") == "image" and isinstance(o.get("source"), dict):
        found.append(o["source"]["data"])
      elif o.get("type") == "image_url":
        found.append(o["image_url"]["url"].split(",", 1)[1])
      else:
        for v in o.values(): walk(v)
    elif isinstance(o, list):
      for v in o: walk(v)
  walk(body)
  return found


def main():
  pic = Image.new("RGB", (600, 300), "red")
  ImageDraw.Draw(pic).text((20, 20), "PUMP CURVE", fill="white")
  b = io.BytesIO(); pic.save(b, "PNG")
  doc = pymupdf.open(); page = doc.new_page()
  for i in range(25):
    page.insert_text((60, 60 + 14 * i), "Ordinary report text that fills the page. " * 2, fontsize=9)
  page.insert_image(pymupdf.Rect(60, 450, 550, 700), stream=b.getvalue())
  doc.save(ROOT + "/report.pdf")
  server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Model)
  threading.Thread(target=server.serve_forever, daemon=True).start()
  url = f"http://127.0.0.1:{server.server_port}"
  os.environ.update(PLE_CHECKLIST="off", PLE_WRITECHECK="off", PLE_DRAFT="off", NO_PROXY="127.0.0.1", no_proxy="127.0.0.1", MODEL_BASE_URL=url + "/v1", MODEL_API_KEY="k")
  want = {"gemini-4-argon": True, "gemini-4-carbon": True, "gemini-4-neon": True, "gemini-4-hydrogen": True, "gemini-helium": True,
          "gemini-3.8-flash": True, "gemini-3.1-pro-preview": True, "claude-opus-5-5": True,
          "gpt-oss-120b": False, "glm-5.2": False, "gemma-4-26b": False, "llama-4-maverick": False}
  fails = 0
  for model, sees in want.items():
    SENT.clear()
    for k in ("ANTHROPIC_BASE_URL", "GOOGLE_GEMINI_BASE_URL"):
      os.environ.pop(k, None)
    os.environ["MODEL_NAME"] = model
    if model.startswith("claude"):
      os.environ.update(ANTHROPIC_BASE_URL=url, ANTHROPIC_API_KEY="k")
    elif model.startswith("gemini"):
      os.environ.update(GOOGLE_GEMINI_BASE_URL=url, GEMINI_API_KEY="k")
    session = Session()
    try:
      asyncio.run(asyncio.wait_for(harness.solve(session), 90))
    except Exception as e:  # noqa: BLE001
      session.logs.append(repr(e))
    last = SENT[-1][1] if SENT else {}
    got = images(last)
    red = False
    if got:
      im = Image.open(io.BytesIO(base64.b64decode(got[-1]))).convert("RGB")
      red = im.getpixel((im.width // 2, im.height // 2))[0] > 200
    told = "You cannot view images" not in json.dumps(SENT[0][1]) if SENT else None
    think = (last.get("generationConfig") or {}).get("thinkingConfig") or last.get("thinking") or last.get("output_config") or last.get("reasoning_effort")
    good = len(SENT) == 3 and red == sees and told == sees
    if model.startswith(("gemini-4", "gemini-helium")):
      good = good and not think  # these models refuse the token budget Pi 1.1.0 would send
    fails += not good
    print(f"{'PASS' if good else 'FAIL'} {model}: picture {'arrives' if red else 'does not arrive'}, model is told it {'can' if told else 'cannot'} see; thinking {think}; output limit {(last.get('generationConfig') or {}).get('maxOutputTokens') or last.get('max_tokens') or last.get('max_completion_tokens')}")
    if not good:
      print("   ", len(SENT), "requests;", [x for x in session.logs if "error" in x.lower()][-3:])
  sys.exit(1 if fails else 0)


main()

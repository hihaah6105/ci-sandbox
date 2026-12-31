"""tools/gateway.py with a stand-in for Google, and the real harness and Pi.

Usage: python3 tests/gateway.py    (after npm ci). No model, no outside network.
"""
import asyncio, http.server, json, os, pathlib, sys, tempfile, threading, time, urllib.error, urllib.request

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parent / "tools")]
os.environ.update(NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
import gateway

KEY, REAL, M = "k" * 24, "real-google-key", "gemini-3.8-flash"
SEEN, PLAN = [], []  # PLAN: what the stand-in does next; empty = a normal reply
USE = {"promptTokenCount": 1_000_000, "cachedContentTokenCount": 400_000, "candidatesTokenCount": 60_000, "thoughtsTokenCount": 40_000}
COST = .6 * .75 + .4 * .075 + .1 * 3.75  # 0.855
fails = 0


def check(name, ok, more=""):
  global fails
  fails += not ok
  print(("PASS " if ok else "FAIL ") + name, "" if ok else more)


class Google(http.server.BaseHTTPRequestHandler):
  def log_message(self, *_):
    pass

  def do_POST(self):
    body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
    SEEN.append((self.path, dict(self.headers), body))
    do = PLAN.pop(0) if PLAN else 200
    if do == "slow":
      time.sleep(1.5); return
    if isinstance(do, tuple):
      self.send_response(do[0]); self.end_headers(); self.wfile.write(do[1]); return
    self.send_response(200)
    if "openai" in self.path:
      self.end_headers()
      self.wfile.write(json.dumps({"choices": [{"message": {"content": "OK"}}], "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 30}}).encode()); return
    if do == "flex":
      self.send_header("x-gemini-service-tier", "flex")
    self.send_header("Content-Type", "text/event-stream"); self.end_headers()
    ev = lambda text, **k: ("data: " + json.dumps({"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, **k.pop("c", {})}], **k}) + "\r\n\r\n").encode()
    self.wfile.write(ev("do", usageMetadata={"promptTokenCount": 1_000_000}))
    if do == "cut":
      self.wfile.write(b'data: {"candi'); return
    self.wfile.write(ev("ne", c={"finishReason": "STOP"}, usageMetadata=USE))


google = gateway.serve("127.0.0.1", 0, Google)
threading.Thread(target=google.serve_forever, daemon=True).start()


def start(max_cost=100.0, minutes=0.0, judge=False, flex=False, strict=False):
  meter = gateway.Meter([.75, .075, 3.75], max_cost, minutes, flex, strict)
  s = gateway.serve("127.0.0.1", 0, gateway.handler(M, meter, KEY, REAL, f"http://127.0.0.1:{google.server_port}", pause=0.01, judge=judge))
  threading.Thread(target=s.serve_forever, daemon=True).start()
  SEEN.clear(); PLAN.clear()
  return meter, f"http://127.0.0.1:{s.server_port}"


def post(url, body, key=KEY, header="x-goog-api-key"):
  req = urllib.request.Request(url, json.dumps(body).encode(), {header: key, "Content-Type": "application/json"})
  try:
    with urllib.request.urlopen(req, timeout=20) as r:
      return r.status, r.read()
  except urllib.error.HTTPError as e:
    return e.code, e.read()


ASK = {"contents": [{"role": "user", "parts": [{"text": "hi"}]}]}
PATH = f"/v1beta/models/{M}:streamGenerateContent?alt=sse"

meter, url = start()
code, said = post(url + PATH, ASK)
path, heads, body = SEEN[0]
heads = {k.lower(): v for k, v in heads.items()}
check("a streamed reply passes through whole", code == 200 and b'"ne"' in said and said.endswith(b"\r\n\r\n"), said)
check("Google gets the real key and never the gateway's", heads["x-goog-api-key"] == REAL and KEY not in json.dumps([path, heads]) and path == PATH, path)
check("the highest thinking level is asked for when none is set", body["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "HIGH"}, body)
check("the bill uses the last totals, with thinking as output", abs(meter.cost - COST) < 1e-9, meter.cost)
post(url + PATH, {**ASK, "generationConfig": {"thinkingConfig": {"thinkingLevel": "LOW"}}})
check("a level the harness sets is kept", SEEN[-1][2]["generationConfig"]["thinkingConfig"]["thinkingLevel"] == "LOW")
levels = {m: gateway.with_thinking({}, m)["generationConfig"]["thinkingConfig"]["thinkingLevel"] for m in ("gemini-helium", "gemini-4-neon", "gemini-4-argon")}
check("Helium and Neon get their own highest level, as on the official gateway", levels == {"gemini-helium": "XHIGH", "gemini-4-neon": "XHIGH", "gemini-4-argon": "HIGH"}, levels)
n = len(SEEN)
codes = [post(url + PATH, ASK, key="wrong")[0], post(url + PATH.replace(M, "gemini-3.1-pro-preview"), ASK)[0],
         post(url + PATH, {**ASK, "tools": [{"googleSearch": {}}]})[0], post(url + "/v1beta/files", ASK)[0]]
check("wrong key, another model, web search and other routes never reach Google", codes == [401, 404, 400, 404] and len(SEEN) == n, codes)
code, _ = post(url + "/v1/chat/completions", {"model": M, "messages": []}, "Bearer " + KEY, "Authorization")
check("the kit's reach test works", code == 200 and SEEN[-1][2]["reasoning_effort"] == "high" and meter.tokens[2] == 200_020, (code, meter.tokens))

meter, url = start(max_cost=COST * 1.5)
codes = [post(url + PATH, ASK)[0] for _ in range(4)]
check("past the cost limit nothing more is sent", codes == [200, 200, 429, 429] and len(SEEN) == 2, codes)
meter, url = start(max_cost=COST * 1.01, strict=True)
codes = [post(url + PATH, ASK)[0] for _ in range(2)]
check("strict: a call that could cross the limit is not sent", codes == [200, 429] and len(SEEN) == 1 and meter.cost < meter.max_cost and abs(meter.held) < 1e-9, (codes, meter.held))
long = {"contents": [{"parts": [{"text": "x" * 1_200_000}]}], "generationConfig": {"maxOutputTokens": 65536}}
price = [1.5, .075, 7.5]
fresh, size = gateway.worst_cost(long, price)
again = gateway.worst_cost(long, price, (size - 3000, 330_000))[0]
new = gateway.worst_cost(ASK, price, (size, 330_000))[0]
check("strict: what the last call sent counts as cached, a new start as fresh", fresh > 1.09 and .5 < again < .53 and .49 < new < .5, (fresh, again, new))
check("strict: a call remembers its real input", meter.last[1] == 1_000_000, meter.last)
picture = {"contents": [{"parts": [{"inlineData": {"mimeType": "image/png", "data": "A" * 3_000_000}}]}], "generationConfig": {"maxOutputTokens": 1000}}
short = gateway.shorten(long, price, (size, 330_000), .20)
room = short["generationConfig"]["maxOutputTokens"]
check("strict: with little left a shorter reply is allowed", 20_000 < room < 26_000 and gateway.worst_cost(short, price, (size, 330_000))[0] <= .20, room)
check("strict: too little for a useful reply changes nothing, and the call is refused", gateway.shorten(long, price, (size, 330_000), .05) is long)
check("strict: a picture counts as a picture, not as text", gateway.worst_cost(picture, [1, 1, 1])[0] < .007, gateway.worst_cost(picture, [1, 1, 1]))
meter, url = start(minutes=1)
post(url + PATH, ASK); meter.first -= 61
check("past the time limit nothing more is sent", post(url + PATH, ASK)[0] == 429 and len(SEEN) == 1)
meter, url = start()
PLAN[:] = [(503, b"{}"), (503, b"{}")]
check("a busy Google is asked again", post(url + PATH, ASK)[0] == 200 and len(SEEN) == 3 and meter.calls == 1)
PLAN[:] = [(429, b'{"error":{"message":"retry in 7s"}}')]
code, said = post(url + PATH, ASK)
check("a per-minute limit is passed on with its waiting time", code == 429 and b"retry in 7s" in said)
PLAN[:] = [(429, b'{"error":{"message":"free_tier_requests"}}')]
post(url + PATH, ASK); n = len(SEEN)
check("a free key stops the run", post(url + PATH, ASK)[0] == 429 and len(SEEN) == n)
meter, url = start()
PLAN[:] = ["cut"]
post(url + PATH, ASK)
check("a reply cut before its final totals still costs something", meter.cost >= .75, meter.cost)

meter, url = start(judge=True)
ask = {"model": M, "messages": [], "temperature": 0}
codes = [post(url + "/v1/chat/completions", ask, "Bearer " + KEY, "Authorization")[0], post(url + PATH, ASK)[0]]
check("the judge's requests go through unchanged, and it serves chat only", codes == [200, 404] and [b for *_, b in SEEN] == [ask], (codes, SEEN))

# The real harness and Pi, with the entry's Stage 2 defaults.
import harness


tier = lambda: [b.get("service_tier") for _, _, b in SEEN]
meter, url = start(flex=True)
PLAN[:] = ["flex"]
post(url + PATH, ASK)
check("Flex: asked for, and half price when the reply says so", tier() == ["flex"] and abs(meter.cost - COST / 2) < 1e-9 and meter.on_flex == 1, (tier(), meter.cost))
post(url + PATH, ASK)
check("Flex: full price when the reply does not say so", abs(meter.cost - COST * 1.5) < 1e-9, meter.cost)
SEEN.clear(); PLAN[:] = [(503, b"{}"), 200]
code, said = post(url + PATH, ASK)
check("Flex: a refused call goes to the standard tier at once", code == 200 and b"ne" in said and tier() == ["flex", None], tier())
SEEN.clear(); PLAN[:] = ["slow", 200]; gateway.FLEX_WAIT = 0.5
code, said = post(url + PATH, ASK)
check("Flex: a call that waits too long does too, and the first is still counted", code == 200 and tier() == ["flex", None] and meter.unknown == 1, (tier(), meter.unknown))
PLAN[:] = [(400, b"{}"), 200]
post(url + PATH, ASK); SEEN.clear(); post(url + PATH, ASK)
check("Flex: after three such calls the rest are standard", tier() == [None], tier())
meter, url = start(); post(url + PATH, ASK)
check("Flex is off unless asked for", tier() == [None])


class Session:
  def __init__(self):
    self.workdir = tempfile.mkdtemp(prefix="ple_gw_")
    self.mcp_servers, self.instruction = [], "Say done."
    self.final_message, self.deadline, self.logs, self.used = "", None, [], []
    self.cancelled = asyncio.Event()

  def time_left(self):
    return None

  async def log(self, text):
    self.logs.append(text)

  async def usage(self, *a, **k):
    self.used.append((a, k))

  async def exec(self, command, timeout_sec=120):
    p = await asyncio.create_subprocess_shell(command, cwd=self.workdir, stdout=-1, stderr=-2)
    out, _ = await p.communicate()
    return {"exit_code": p.returncode, "output": out.decode("utf8", "replace"), "truncated": False, "timed_out": False}

  async def read_result(self, path):
    return {"ok": False, "content_b64": "", "size": 0, "truncated": False}

  async def write_file(self, path, data, append=False):
    pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(path).write_bytes(data if isinstance(data, bytes) else data.encode())
    return len(data)


def solve(url):
  for k in [k for k in os.environ if k.startswith(("ANTHROPIC_", "PLE_"))]:
    del os.environ[k]
  os.environ.update(MODEL_NAME=M, GOOGLE_GEMINI_BASE_URL=url, GEMINI_API_KEY=KEY, MODEL_BASE_URL=url + "/v1", MODEL_API_KEY=KEY, PLE_RESUME_WAIT_MS="10")
  s = Session()
  try:
    asyncio.run(asyncio.wait_for(harness.solve(s), 150))
  except Exception as e:  # noqa: BLE001
    s.logs.append(repr(e))
  return s


meter, url = start()
s = solve(url)
check("Pi runs through the gateway", len(SEEN) > 0 and meter.calls == len(SEEN) and meter.unknown == 0, s.logs[-5:])
if SEEN:
  print("     thinking Pi asks for:", SEEN[0][2]["generationConfig"].get("thinkingConfig"), "| calls:", len(SEEN))
meter, url = start(max_cost=.5)
s = solve(url)
log = "\n".join(map(str, s.logs))
check("the unchanged harness ends at the limit instead of retrying", len(SEEN) == 1 and "stopped" in log and "quota" in log, (len(SEEN), log[-1500:]))
sys.exit(1 if fails else 0)

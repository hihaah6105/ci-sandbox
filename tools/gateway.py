"""A small model gateway: serves google-cloud/<model> from our own Gemini key.

Artifacts we submit must come from an entry whose model_api is one of the
competition's google-cloud names. The kit then sends model calls to
MODEL_PROXY_URL. Its own gateway (kit/model_proxy) needs a Google Cloud project;
docs/models.md allows another gateway that serves the same names, "e.g." one that
routes to your own key. This one runs on the test machine, outside the entry.

It serves one model, over the two routes we need:
  /v1beta/models/<model>:generateContent and :streamGenerateContent  (Pi)
  /v1/chat/completions                                 (the kit's reach test)
A second copy with --judge serves the judge model, which the grader then reaches at
this machine's own address. Trials 3 and 6 lost their grades because the grader
sits behind a network filter that can block address lookups (harbor issue 3312);
an address on this machine needs no lookup. It also gives grading a cost limit.

Like the official gateway it asks for the highest thinking level when a request
sets none (the judge's requests are left alone), and refuses tools that Google runs itself, such as web search.

It also stops the spending. The entry must run exactly as submitted, so our cost
and time limits cannot be written into it; they are kept here instead. Past
either limit every call gets a "per day limit" error, which our harness already
treats as final. The call that crosses the limit is finished, so the bill can end
a little above it. With --strict a call may only ask for as long a reply as the rest
of the money pays for, and is refused if that is too short to be of use. This counts
what the last call sent as cached, so one lost cache can still cross the limit, by
about 0.45 dollars at 300,000 tokens on Helium; tools/shared_limit.py keeps that back.

With --flex each agent call first asks for Google's Flex tier, which costs half and
may wait minutes in a queue. A call that is refused, or has not started to answer in
FLEX_WAIT seconds, is sent again at the standard tier; after FLEX_TRIES such calls
the rest go standard, because changing tiers may lose the prompt cache. A reply is
billed at the Flex price only if it says that Flex served it.

  UPSTREAM_KEY=... MODEL_PROXY_KEY=... python3 tools/gateway.py \
      --model gemini-helium --price 1.50,0.075,7.50 --max-cost 4.5 --minutes 90
"""

from __future__ import annotations

import argparse
import hmac
import http.server
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

UPSTREAM = "https://generativelanguage.googleapis.com"
# The names kit/model_proxy/effort_default.py refuses (40357c9, 26 Dec 2026).
SERVER_TOOLS = {re.sub("_", "", n).lower() for n in (
    "google_search", "google_search_retrieval", "enterprise_web_search",
    "url_context", "code_execution", "google_maps", "computer_use",
    "file_search", "retrieval")}
LEVELS = ("thinkingLevel", "thinking_level", "thinkingBudget", "thinking_budget")
EFFORTS = ("reasoning_effort", "thinking", "reasoning", "extra_body")
STOP = "PLE_GATEWAY {} reached. This works like a per day limit: do not retry."
# Node gives up on a reply that has not started after 300 s, so stay below that.
FLEX_WAIT, FLEX_TRIES, FLEX_PRICE = 240, 3, 0.5
MAX_REPLY = 65_536  # tokens, where a request sets no limit
MIN_REPLY = 8_000  # tokens, thinking included; a shorter limit would only cut the work off
PICTURE_TOKENS = 5_000  # more than a picture or a PDF page costs
RETRY = (500, 502, 503, 504)


def server_tools(body: dict) -> list[str]:
  tools = body.get("tools") or []
  found = [k for t in (tools if isinstance(tools, list) else [tools])
           if isinstance(t, dict) for k in t
           if k.replace("_", "").lower() in SERVER_TOOLS]
  return found + (["web_search_options"] if body.get("web_search_options") else [])


# As in kit/model_proxy/effort_default.py: these go up to xhigh, the others to high.
XHIGH = ("gemini-4-neon", "gemini-4-hydrogen", "gemini-helium")


def highest(model: str) -> str:
  return "xhigh" if model.startswith(XHIGH) else "high"


def with_thinking(body: dict, model: str) -> dict:
  """The highest thinking level, unless the request chose a level or a budget."""
  if "generation_config" in body and "generationConfig" not in body:
    body["generationConfig"] = body.pop("generation_config")
  config = body.get("generationConfig") or {}
  key = "thinking_config" if "thinking_config" in config else "thinkingConfig"
  thinking = config.get(key) or {}
  if not any(thinking.get(k) is not None for k in LEVELS):
    body["generationConfig"] = {**config, key: {**thinking, "thinkingLevel": highest(model).upper()}}
  return body


def served_flex(headers, raw: bytes) -> bool:
  """True only if the reply says so, in a header or in its body."""
  said = headers.get("x-gemini-service-tier") or ""
  found = re.findall(rb'"service_?tier"\s*:\s*"([^"]*)"', raw, re.I)
  return (said or (found[-1].decode("utf8", "replace") if found else "")).lower().endswith("flex")


def usage_of(raw: bytes) -> tuple[int, int, int] | None:
  """Fresh input, cached input and output tokens; None if the reply has none."""
  text = raw.decode("utf8", "replace")
  if '"usageMetadata"' not in text and '"usage"' not in text:
    return None
  try:
    docs = [json.loads(text)]
  except ValueError:
    docs = []
    for line in text.splitlines():
      if line.startswith("data:"):
        try:
          docs.append(json.loads(line[5:]))
        except ValueError:
          pass
  best = None
  for d in docs:
    for one in d if isinstance(d, list) else [d]:
      if not isinstance(one, dict):
        continue
      u, o = one.get("usageMetadata"), one.get("usage")
      if u:  # running totals: the last event holds the bill
        cached = u.get("cachedContentTokenCount") or 0
        total_in = (u.get("promptTokenCount") or 0) + (u.get("toolUsePromptTokenCount") or 0)
        out = (u.get("candidatesTokenCount") or 0) + (u.get("thoughtsTokenCount") or 0)
      elif o:
        cached = (o.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        total_in = o.get("prompt_tokens") or 0
        # total - prompt also counts thinking, which completion_tokens may not
        out = max(o.get("completion_tokens") or 0, (o.get("total_tokens") or 0) - total_in)
      else:
        continue
      best = (max(total_in - cached, 0), cached, out)
  return best


def worst_cost(body: dict, price, last=(0, 0)) -> tuple[float, int]:
  """What a call costs with the longest reply it allows, and the size of its text.

  `last` is the text size and the input tokens of the call before. A longer request
  continues that one, whose part is cached. A shorter one is a new start. Counting
  everything as fresh once stopped a run at 2.50 of 3.63 dollars.
  """
  pictures = 0

  def no_picture(value):
    nonlocal pictures
    if isinstance(value, dict):
      if isinstance(value.get("data"), str) and ("mimeType" in value or "mime_type" in value):
        pictures += 1
        return {}
      return {k: no_picture(v) for k, v in value.items()}
    return [no_picture(v) for v in value] if isinstance(value, list) else value

  config = body.get("generationConfig") or {}
  longest = config.get("maxOutputTokens") or body.get("max_completion_tokens") or body.get("max_tokens") or MAX_REPLY
  text = len(json.dumps(no_picture(body), ensure_ascii=False).encode())
  if last[1] and text >= last[0]:
    sent = last[1] * price[1] + ((text - last[0]) / 3 + pictures * PICTURE_TOKENS) * price[0]
  else:
    sent = (text / 3 + pictures * PICTURE_TOKENS) * price[0]
  return (sent + longest * price[2]) / 1e6, text


def shorten(body: dict, price, last, left: float) -> dict:
  """Allows only as long a reply as `left` dollars can pay, if that is still a useful one.

  Two runs ended with money unspent, because the longest reply costs half a dollar
  and hardly any reply is that long.
  """
  config = body.get("generationConfig") or {}
  longest = config.get("maxOutputTokens") or MAX_REPLY
  over = worst_cost(body, price, last)[0] - left
  room = int(longest - over * 1e6 / price[2])
  if MIN_REPLY <= room < longest:
    return {**body, "generationConfig": {**config, "maxOutputTokens": room}}
  return body


class Meter:
  """Adds up the bill and says when to stop."""

  def __init__(self, price, max_cost: float, minutes: float, flex: bool = False, strict: bool = False):
    self.strict, self.held, self.last = strict, 0.0, (0, 0)
    self.price, self.max_cost, self.seconds = price, max_cost, minutes * 60
    self.cost = 0.0
    self.calls = self.unknown = 0
    self.flex, self.on_flex, self.flex_failed = flex, 0, 0
    self.tokens = [0, 0, 0]
    self.first = None
    self.free_tier = False
    self.lock = threading.Lock()

  def stop(self, work: bool = True, worst: float = 0.0) -> str:
    """Why this call may not be made, or "". The clock starts at Pi's first call.

    With `strict`, `worst` is held back until `release`.
    """
    with self.lock:
      now = time.monotonic()
      if work:
        self.first = self.first or now
      if self.free_tier:
        return "a free key's limit"
      if self.cost >= self.max_cost:
        return f"the cost limit of ${self.max_cost:g}"
      if self.strict and self.cost + self.held + worst > self.max_cost:
        return f"the cost limit of ${self.max_cost:g} (${self.cost:.2f} is used and this call could cost ${worst:.2f})"
      if self.seconds and self.first and now - self.first >= self.seconds:
        return f"the time limit of {self.seconds / 60:g} minutes"
      self.held += worst
      return ""

  def release(self, worst: float) -> None:
    with self.lock:
      self.held -= worst

  def flex_fail(self, why: str) -> None:
    with self.lock:
      self.flex_failed += 1
      if self.flex_failed >= FLEX_TRIES:
        self.flex = False
      print(f"PLE_GATEWAY flex call sent again as standard: {why}", flush=True)

  def add(self, used, sent: int, got: int, flex: bool = False) -> None:
    with self.lock:
      self.calls += 1
      if used is None:  # cut before the bill arrived: guess high, never zero
        self.unknown += 1
        used = (sent // 3, 0, got // 3)
      for i in range(3):
        self.tokens[i] += used[i]
      self.on_flex += flex
      self.cost += sum(n * p for n, p in zip(used, self.price)) / 1e6 * (FLEX_PRICE if flex else 1)
      print("PLE_GATEWAY " + json.dumps({
          "calls": self.calls, "cost": round(self.cost, 4), "fresh": self.tokens[0],
          "cached": self.tokens[1], "output": self.tokens[2],
          "guessed": self.unknown, "flex": self.on_flex}), flush=True)


def handler(model: str, meter: Meter, key: str, upstream_key: str, upstream: str,
            pause: float = 3.0, judge: bool = False):
  native = re.compile(rf"/v1beta/models/{re.escape(model)}:(generateContent|streamGenerateContent)")

  class Gateway(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 1800

    def log_message(self, *_):
      pass  # a request line can carry the key

    def refuse(self, code: int, message: str):
      status = {401: "UNAUTHENTICATED", 404: "NOT_FOUND", 429: "RESOURCE_EXHAUSTED"}.get(code, "INVALID_ARGUMENT")
      data = json.dumps({"error": {"code": code, "message": message, "status": status}}).encode()
      self.reply(code, data)

    def reply(self, code: int, data: bytes, ctype: str = "application/json"):
      self.send_response(code)
      self.send_header("Content-Type", ctype)
      self.send_header("Content-Length", str(len(data)))
      self.send_header("Connection", "close")
      self.end_headers()
      self.wfile.write(data)
      self.close_connection = True

    def do_GET(self):
      self.refuse(200 if self.path == "/health" else 404, "ok" if self.path == "/health" else "not served")

    def do_POST(self):
      try:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
      except ValueError:
        return self.refuse(400, "Content-Length is needed")
      url = urllib.parse.urlsplit(self.path)
      query = urllib.parse.parse_qs(url.query)
      given = (self.headers.get("x-goog-api-key") or query.pop("key", [""])[0]
               or (self.headers.get("Authorization") or "").removeprefix("Bearer "))
      if not hmac.compare_digest(given.encode(), key.encode()):
        return self.refuse(401, "wrong MODEL_PROXY_KEY")
      is_native, chat = not judge and native.fullmatch(url.path), url.path == "/v1/chat/completions"
      try:
        data = json.loads(body)
        assert isinstance(data, dict)
      except (ValueError, AssertionError):
        return self.refuse(400, "the request is not a JSON object")
      if not (is_native or (chat and data.get("model") == model)):
        return self.refuse(404, f"this gateway serves {model} only")
      found = server_tools(data)
      if found:
        return self.refuse(400, f"no web access through the model: remove {', '.join(found)}")
      if meter.strict and is_native:
        data = shorten(data, meter.price, meter.last, meter.max_cost - meter.cost - meter.held)
      worst, size = worst_cost(data, meter.price, meter.last) if meter.strict else (0.0, 0)
      why = meter.stop(bool(is_native), worst)
      if why:
        print("PLE_GATEWAY stopped: " + why, flush=True)
        return self.refuse(429, STOP.format(why))
      if is_native:
        data = with_thinking(data, model)
        target = url.path + ("?" + urllib.parse.urlencode(query, doseq=True) if query else "")
        auth = {"x-goog-api-key": upstream_key}
      else:
        if not judge and not any(data.get(k) is not None for k in EFFORTS):
          data["reasoning_effort"] = highest(model)
        if data.get("stream"):  # without this a streamed reply shows no bill
          data["stream_options"] = {**(data.get("stream_options") or {}), "include_usage": True}
        target, auth = "/v1beta/openai/chat/completions", {"Authorization": "Bearer " + upstream_key}
      flex = None
      if is_native and meter.flex:
        flex = json.dumps({**data, "service_tier": "flex"}).encode()
      try:
        used = self.forward(upstream + target, json.dumps(data).encode(), auth, flex)
        if is_native and used:
          meter.last = (size, used[0] + used[1])
      finally:
        meter.release(worst)

    def try_flex(self, url: str, body: bytes, auth: dict[str, str]):
      """The open reply, or None: then the call goes to the standard tier."""
      req = urllib.request.Request(url, body, {"Content-Type": "application/json", **auth})
      try:
        r = urllib.request.urlopen(req, timeout=FLEX_WAIT)
      except urllib.error.HTTPError as e:
        meter.flex_fail(f"HTTP {e.code}")
      except OSError as e:
        meter.flex_fail(type(e).__name__)
        meter.add(None, len(body), 0, True)  # it may still be billed
      else:
        try:  # only the wait for the first piece is short
          r.fp.raw._sock.settimeout(1800)
        except AttributeError:
          pass
        return r

    def forward(self, url: str, body: bytes, auth: dict[str, str], flex: bytes | None = None):
      r = self.try_flex(url, flex, auth) if flex else None
      for attempt in range(4 if r is None else 0):
        req = urllib.request.Request(url, body, {"Content-Type": "application/json", **auth})
        try:
          r = urllib.request.urlopen(req, timeout=1800)
          break
        except urllib.error.HTTPError as e:
          code, said = e.code, e.read()
          if code == 429 and re.search(rb"free.?tier", said, re.I):
            meter.free_tier = True
            return self.refuse(429, STOP.format("a free key's limit"))
        except OSError as e:
          code, said = 502, json.dumps({"error": {"code": 502, "message": f"upstream: {type(e).__name__}", "status": "UNAVAILABLE"}}).encode()
        if code not in RETRY or attempt == 3:
          print(f"PLE_GATEWAY upstream HTTP {code}", flush=True)
          return self.reply(code, said)
        time.sleep(pause * 2 ** attempt)
      got = b""
      whole = False
      try:
        with r:
          self.send_response(r.status)
          self.send_header("Content-Type", r.headers.get("Content-Type") or "application/json")
          self.send_header("Transfer-Encoding", "chunked")
          self.send_header("Connection", "close")
          self.end_headers()
          self.close_connection = True
          while piece := r.read1(65536):
            got += piece
            self.wfile.write(b"%x\r\n" % len(piece) + piece + b"\r\n")
            self.wfile.flush()
          whole = True
      except Exception as e:  # noqa: BLE001  either side hung up; the bill still counts
        print(f"PLE_GATEWAY reply cut: {type(e).__name__}", flush=True)
      finally:
        used = usage_of(got)
        meter.add(used, len(body), len(got), served_flex(r.headers, got))
      if whole:  # no end mark after a cut, so the reader can tell
        self.wfile.write(b"0\r\n\r\n")
      return used

  return Gateway


def serve(host: str, port: int, handler_class) -> http.server.ThreadingHTTPServer:
  server = http.server.ThreadingHTTPServer((host, port), handler_class)
  server.daemon_threads = True
  return server


def main() -> None:
  ap = argparse.ArgumentParser()
  ap.add_argument("--model", required=True)
  ap.add_argument("--price", required=True, help="US dollars per million: fresh,cached,output")
  ap.add_argument("--max-cost", type=float, required=True)
  ap.add_argument("--minutes", type=float, default=0, help="0 = no time limit")
  ap.add_argument("--judge", action="store_true", help="serve the judge: chat only, requests unchanged")
  ap.add_argument("--flex", action="store_true", help="ask for the half-price Flex tier first")
  ap.add_argument("--strict", action="store_true", help="refuse a call that could cross the cost limit")
  ap.add_argument("--host", default="0.0.0.0")  # containers reach it over Docker's bridge
  ap.add_argument("--port", type=int, default=4000)
  a = ap.parse_args()
  price = [float(p) for p in a.price.split(",")]
  if len(price) != 3 or min(price) <= 0 or a.max_cost <= 0:
    sys.exit("three prices and a cost limit above 0 are needed")
  key, upstream_key = os.environ.get("MODEL_PROXY_KEY", ""), os.environ.get("UPSTREAM_KEY", "").strip()
  if len(key) < 20 or not upstream_key:
    sys.exit("MODEL_PROXY_KEY (20 characters or more) and UPSTREAM_KEY are needed")
  meter = Meter(price, a.max_cost, a.minutes, a.flex, a.strict)
  print(f"PLE_GATEWAY serving {a.model} on port {a.port}, limit ${a.max_cost:g}", flush=True)
  serve(a.host, a.port, handler(a.model, meter, key, upstream_key, UPSTREAM, judge=a.judge)).serve_forever()


if __name__ == "__main__":
  main()

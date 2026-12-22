"""Free-tier pacing for the Pi starter: a tiny local relay for model calls.

Dev only. Google AI Studio's free tier caps gemini-3.5-flash-lite at about
15 requests and 250,000 input tokens a minute. Pi resends the whole
conversation on every call, so a few calls on a long task cross the token cap,
and Google answers 429 "You exceeded your current quota ... billing". Pi treats
any error mentioning billing or quota as permanent, so runs 30 and 31 stopped
after ~15 calls (seen in run 31's agent log).

This relay sits between Pi and Google. It forwards each request unchanged,
spaces requests to `rpm` a minute, and when Google says "retry in N s" it waits
that long and sends the same request again, so Pi never sees a per-minute 429.
A daily-quota 429 is passed through, since waiting cannot fix it. It does not
alter what Pi sends or receives.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time
import urllib.error
import urllib.request

_HOP = {"connection", "keep-alive", "transfer-encoding", "content-length",
        "host", "proxy-connection", "upgrade", "te", "trailer"}
MAX_WAITS = 12
MAX_CUT_RETRIES = 3


def _log(msg: str) -> None:
  print(f"[pacer] {msg}", file=sys.stderr, flush=True)


def retry_seconds(body: bytes) -> float:
  """Reads Google's suggested wait from a 429 body; 60 s if absent."""
  text = body.decode("utf8", "replace")
  m = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', text) or re.search(
      r"retry in (\d+(?:\.\d+)?)s", text)
  return float(m.group(1)) + 1.0 if m else 60.0


def _forward(url: str, method: str, headers: dict[str, str], body: bytes):
  req = urllib.request.Request(url, data=body or None, method=method,
                               headers=headers)
  try:
    with urllib.request.urlopen(req, timeout=600) as r:
      return r.status, list(r.headers.items()), r.read()
  except urllib.error.HTTPError as e:
    return e.code, list(e.headers.items()), e.read()


def sse_state(head: list[tuple[str, str]], body: bytes) -> str:
  """'ok', 'repairable' or 'cut' for a streamed (SSE) reply; 'ok' if not SSE.

  Runs 42, 44 and 47: Pi stopped on "Incomplete JSON segment at the end".
  The Google SDK throws that when the stream ends with text after the last
  blank-line delimiter (@google/genai processStreamResponse). Run 47 showed
  the cut-offs passing a whole-JSON check, so the usual case is a final event
  that is whole JSON but lacks its closing blank line: 'repairable'. A final
  event that is not whole JSON is 'cut' and the request is sent again.
  """
  ctype = next((v for k, v in head if k.lower() == "content-type"), "")
  if "event-stream" not in ctype:
    return "ok"
  text = body.decode("utf8", "replace").replace("\r\n", "\n").replace("\r", "\n")
  datas = [ln[5:].strip() for ln in text.split("\n") if ln.startswith("data:")]
  if not datas:
    return "cut"
  for d in datas:
    try:
      json.loads(d)
    except ValueError:
      return "cut"
  return "ok" if text.endswith("\n\n") else "repairable"


class Pacer:
  """Local HTTP relay. `url` is what Pi should use as its base URL."""

  def __init__(self, upstream: str, rpm: float):
    self.upstream = upstream.rstrip("/")
    self.gap = 60.0 / rpm
    self.next = 0.0
    self.lock = asyncio.Lock()
    self.server = None
    self.url = ""

  async def __aenter__(self) -> "Pacer":
    self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
    port = self.server.sockets[0].getsockname()[1]
    self.url = f"http://127.0.0.1:{port}"
    _log(f"relaying {self.upstream} at {60 / self.gap:g}/min via {self.url}")
    return self

  async def __aexit__(self, *exc) -> None:
    self.server.close()
    await self.server.wait_closed()

  async def _slot(self) -> None:
    async with self.lock:
      now = time.monotonic()
      at = max(now, self.next)
      self.next = at + self.gap
    if at > now:
      await asyncio.sleep(at - now)

  async def _handle(self, reader, writer) -> None:
    try:
      head = await reader.readuntil(b"\r\n\r\n")
      lines = head.decode("latin-1").split("\r\n")
      method, target, _ = lines[0].split(" ", 2)
      headers = {}
      for line in lines[1:]:
        if ":" in line:
          k, v = line.split(":", 1)
          headers[k.strip()] = v.strip()
      n = int(next((v for k, v in headers.items()
                    if k.lower() == "content-length"), "0"))
      body = await reader.readexactly(n) if n else b""
      fwd = {k: v for k, v in headers.items() if k.lower() not in _HOP}
      url = self.upstream + target
      cuts = 0
      for attempt in range(MAX_WAITS + MAX_CUT_RETRIES + 1):
        await self._slot()
        status, rhead, rbody = await asyncio.to_thread(
            _forward, url, method, fwd, body)
        state = sse_state(rhead, rbody) if status == 200 else "ok"
        if state == "repairable":
          _log(f"PLE_PACER stream ended without its closing blank line ({len(rbody)} bytes); added it")
          rbody = rbody.rstrip(b"\r\n") + b"\r\n\r\n"
        elif state == "cut" and cuts < MAX_CUT_RETRIES:
          cuts += 1
          _log(f"PLE_PACER cut-off stream ({len(rbody)} bytes); resending ({cuts}/{MAX_CUT_RETRIES})")
          continue
        if status not in (429, 503) or attempt >= MAX_WAITS:
          break
        if status == 429 and b"PerDay" in rbody:
          _log("daily quota exhausted; passing the 429 through")
          break
        wait = retry_seconds(rbody) if status == 429 else 15.0 * (attempt + 1)
        _log(f"HTTP {status}; waiting {wait:.0f}s ({attempt + 1}/{MAX_WAITS})")
        async with self.lock:
          self.next = max(self.next, time.monotonic() + wait)
      out = [f"HTTP/1.1 {status} X"]
      out += [f"{k}: {v}" for k, v in rhead if k.lower() not in _HOP]
      out += [f"Content-Length: {len(rbody)}", "Connection: close", "", ""]
      writer.write("\r\n".join(out).encode("latin-1") + rbody)
      await writer.drain()
    except Exception as exc:  # never take the run down from here
      _log(f"relay error: {exc!r}")
      try:
        msg = f"pacer relay error: {exc!r}".encode()
        writer.write(b"HTTP/1.1 502 X\r\nContent-Length: %d\r\n"
                     b"Connection: close\r\n\r\n" % len(msg) + msg)
        await writer.drain()
      except Exception:
        pass
    finally:
      writer.close()

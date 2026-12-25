"""Cost limit: Pi is stopped once its replies reach PLE_MAX_COST_USD.

Run from the repo root:  python3 tests/cost_limit.py
No model, no network: a small script plays Pi and prints usage events.
"""
import asyncio, json, os, pathlib, sys, time

os.environ.update(PLE_MAX_COST_USD="1", PLE_PRICE="0.30,0.03,2.50")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import harness, taskbridge


class Session:
  def __init__(self):
    self.logs, self.deadline, self.final_message = [], None, ""

  def time_left(self):
    return None

  async def log(self, text):
    self.logs.append(text)

  async def usage(self, *_, **__):
    pass


# Each reply: 1M fresh ($0.30) + 1M cached ($0.03) + 28K output ($0.07) = $0.40
EVENT = {"type": "message_end", "message": {"role": "assistant", "content": [
    {"type": "text", "text": "hi"}], "usage": {"input": 1_000_000, "cacheRead": 1_000_000, "output": 28_000}}}


async def play(replies):
  session = Session()
  run = harness.Run(session, "m")
  fake = f"import time\nfor _ in range({replies}): print({json.dumps(json.dumps(EVENT))}, flush=True); time.sleep(.2)"
  start = time.monotonic()
  done = await harness.until_over_budget(run, taskbridge.run_process(
      [sys.executable, "-c", fake], session, on_line=run.on_line, stop_before_sec=1))
  return run, session, done, time.monotonic() - start


run, session, done, took = asyncio.run(play(2))
assert done is not None and done.code == 0 and abs(run.cost - 0.80) < 1e-9, (done, run.cost)
print("PASS under the limit: runs to its end, cost adds up to $0.80")
run, session, done, took = asyncio.run(play(100))
assert done is None and run.replies in (3, 4) and took < 10, (done, run.replies, took)
assert any("cost limit" in x for x in session.logs), session.logs
print(f"PASS over the limit: stopped after {run.replies} replies at ${run.cost:.2f}")

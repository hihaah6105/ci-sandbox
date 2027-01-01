"""Gate 1: is the Qwen server fit for a run? Python only, nothing to install.

Usage:  python modal_qwen/check_server.py https://...serve-a.modal.run
It asks for the key without showing it. The first answer can take minutes.
"""
import getpass
import json
import os
import sys
import time
import urllib.request

TOOLS = [{"type": "function", "function": {"name": "bash", "description": "Run a shell command", "parameters": {
    "type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}}}]


def ask(base, key, messages, limit):
  body = {"model": "qwen3.6-35b-a3b", "messages": messages, "tools": TOOLS, "max_tokens": limit}
  request = urllib.request.Request(base + "/v1/chat/completions", json.dumps(body).encode(),
                                   {"Content-Type": "application/json", "Authorization": "Bearer " + key})
  began = time.time()
  with urllib.request.urlopen(request, timeout=1200) as reply:
    answer = json.load(reply)
  return answer["choices"][0]["message"], answer.get("timings") or {}, time.time() - began


def check(base, key, out=print):
  """Returns True if the server passes."""
  base = base.strip().rstrip("/").removesuffix("/v1")
  _, _, wait = ask(base, key, [{"role": "user", "content": "Say hi."}], 16)
  out(f"awake after {wait:.0f} s")
  notes = "\n".join(f"Line {i}: pipe P-{i} is {i * 7 % 90 + 10} m long." for i in range(1500))
  talk = [{"role": "user", "content": notes + "\n\nUse the bash tool to list the files in the current folder."}]
  first, t1, _ = ask(base, key, talk, 2000)
  calls = first.get("tool_calls") or []
  tool = bool(calls) and calls[0]["function"]["name"] == "bash"
  read, speed = t1.get("prompt_n") or 0, t1.get("predicted_per_second") or 0
  out(f"read {read} tokens at {t1.get('prompt_per_second') or 0:.0f} a second; writes {speed:.0f} a second")
  out(f"tool call: {'yes' if tool else 'NO'}")
  again = None
  if tool:
    talk += [first, {"role": "tool", "tool_call_id": calls[0]["id"], "content": "spec.txt\nplan.csv"}]
    _, t2, _ = ask(base, key, talk, 300)
    again = t2.get("prompt_n")
    out(f"second call read {again} tokens again")
  good = {"correct tool call": tool, "writes at least 15 tokens a second": speed >= 15,
          "remembers the conversation": again is not None and read > 0 and again < read / 4}
  for name, passed in good.items():
    out(("PASS  " if passed else "FAIL  ") + name)
  return all(good.values())


if __name__ == "__main__":
  if len(sys.argv) != 2:
    sys.exit(__doc__)
  sys.exit(0 if check(sys.argv[1], (os.environ.get("QWEN_KEY") or getpass.getpass("Key (not shown): ")).strip()) else 1)

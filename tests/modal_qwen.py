"""The Qwen setup, without a model or network: the workflow's own steps and the server check.

Usage: python3 tests/modal_qwen.py     Needs pyyaml.
"""
import http.server
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "modal_qwen"))
import check_server  # noqa: E402

flow = yaml.safe_load((ROOT / ".github/workflows/ple-dev-run.yml").read_text())
steps = {s.get("name"): s for s in flow["jobs"]["run-task"]["steps"]}
inputs = flow[True]["workflow_dispatch"]["inputs"]
KEY, MODEL = "right-key", "qwen3.6-35b-a3b"
failed = 0


def ok(name, condition, info=""):
  global failed
  failed += not condition
  print(("PASS " if condition else "FAIL ") + name + ("" if condition else f"\n     -> {str(info)[:1500]}"))


def choose(server="a", url="https://me--ple-qwen-serve-a.modal.run", config="submission.modal-qwen.yaml"):
  """Runs the step that writes submission.yaml, in a copy."""
  work = pathlib.Path(tempfile.mkdtemp())
  entry = work / "entry"
  entry.mkdir()
  for f in [*ROOT.glob("submission*.yaml"), ROOT / "harness.py"]:
    (entry / f.name).write_bytes(f.read_bytes())
  vals = {k: str(v.get("default", "")) for k, v in inputs.items()} | {"config": config, "server": server}
  script = steps["Choose the model config"]["run"]
  for k, v in vals.items():
    script = script.replace("${{ inputs." + k + " }}", v)
  env = {**os.environ, "GITHUB_WORKSPACE": str(work), "AGENT_LIMIT": "1.00", "PARTS_OFF": "", "MODAL_URL": url, "QWEN_SERVER": server}
  r = subprocess.run(["bash", "-e", "-c", script], env=env, capture_output=True, text=True)
  return yaml.safe_load((entry / "submission.yaml").read_text()), r


for letter in "abc":
  s, r = choose(letter)
  ok(f"server {letter} gets its own address", r.returncode == 0 and s["model_base_url"] == f"https://me--ple-qwen-serve-{letter}.modal.run/v1", s)
ok("the model name matches the server's", s["model_api"] == "openai-compatible/" + MODEL and f'"{MODEL}"' in (ROOT / "modal_qwen/ple_qwen.py").read_text())
ok("memory fits the server, no part is off", "PLE_CONTEXT_WINDOW=90000 " in s["serve"] and "=off" not in s["serve"].replace("PLE_REQUIRE_PAID=off", ""), s["serve"])
ok("an address with /v1 or a slash works", all(choose("b", "https://me--ple-qwen-serve-a.modal.run" + end)[0]["model_base_url"].endswith("serve-b.modal.run/v1") for end in ("/", "/v1", "/v1/")))
ok("a missing or foreign address is refused", all(choose("a", u)[1].returncode for u in ("", "https://example.org", "http://me--ple-qwen-serve-a.modal.run")))
s, r = choose(url="https://x.example", config="submission.modal-gemma.yaml")
ok("the Gemma setup is unchanged", r.returncode == 0 and s["model_base_url"] == "https://x.example/v1" and "PLE_CONTEXT_WINDOW=60000 " in s["serve"], r.stderr)


class Server(http.server.BaseHTTPRequestHandler):
  forgets = plain = False

  def log_message(self, *_):
    pass

  def do_POST(self):
    body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
    good = self.headers["Authorization"] == "Bearer " + KEY and body["model"] == MODEL
    second = body["messages"][-1]["role"] == "tool"
    message = {"role": "assistant", "content": "hi"}
    if not second and not self.plain:
      message = {"role": "assistant", "content": None, "tool_calls": [{"id": "1", "type": "function", "function": {"name": "bash", "arguments": "{}"}}]}
    timings = {"prompt_n": 40 if second and not self.forgets else 20000, "prompt_per_second": 900, "predicted_per_second": 30}
    data = json.dumps({"choices": [{"message": message}], "timings": timings}).encode()
    self.send_response(200 if good else 401)
    self.send_header("Content-Length", str(len(data)))
    self.end_headers()
    self.wfile.write(data)


web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
threading.Thread(target=web.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{web.server_port}"
os.environ["no_proxy"] = os.environ["NO_PROXY"] = "127.0.0.1"
quiet = lambda *_: None
ok("the check passes a good server", check_server.check(base, KEY, quiet))
Server.forgets = True
ok("the check fails a forgetful server", not check_server.check(base, KEY, quiet))
Server.forgets, Server.plain = False, True
ok("the check fails a server without tool calls", not check_server.check(base, KEY, quiet))

work = pathlib.Path(tempfile.mkdtemp())
(work / "entry").mkdir()
(work / "entry/submission.yaml").write_text(f"model_api: openai-compatible/{MODEL}\nmodel_base_url: {base}/v1\n")
wake = lambda key: subprocess.run(["bash", "-e", "-c", steps["Wake our own model server (Lightning or Modal)"]["run"]],
                                  cwd=work, env={**os.environ, "SERVER_KEY": key}, capture_output=True, text=True, timeout=60)
ok("the wake step passes, with a stray line break in the key", (r := wake(KEY + "\n")).returncode == 0 and KEY not in r.stdout, r.stdout + r.stderr)
ok("the wake step stops on a wrong key", (r := wake("wrong")).returncode == 1 and "refused the key" in r.stdout, r.stdout + r.stderr)
sys.exit(failed > 0)

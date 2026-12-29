#!/usr/bin/env bash
# The trial 6 fault, reproduced and avoided, with real Docker, Harbor's real
# network filter and a stand-in for the judge model. Free. Needs Docker.
# Usage: bash tests/judge_filter.sh KIT_DIR HARBOR_FILTER_DIR
set -u
ROOT=$(cd "$(dirname "$0")/.." && pwd); export PLE_FILTER_DIR=$2; cd "$1"; fails=0
export JUDGE_API_KEY=kkkkkkkkkkkkkkkkkkkkkkkk JUDGE_MODEL=m NO_PROXY=127.0.0.1,localhost
PYTHONPATH="$ROOT/tools" python3 - <<'PY' &
import http.server, json, threading, gateway
class Google(http.server.BaseHTTPRequestHandler):
  def log_message(self, *_): pass
  def do_POST(self):
    self.rfile.read(int(self.headers["Content-Length"])); self.send_response(200); self.end_headers()
    self.wfile.write(json.dumps({"choices": [{"message": {"content": "OK"}}], "usage": {"prompt_tokens": 5, "completion_tokens": 1}}).encode())
up = gateway.serve("127.0.0.1", 4031, Google); threading.Thread(target=up.serve_forever, daemon=True).start()
gateway.serve("0.0.0.0", 4030, gateway.handler("m", gateway.Meter([1, 1, 1], 1, 0), "k" * 24, "real", "http://127.0.0.1:4031", judge=True)).serve_forever()
PY
PID=$!; trap 'kill $PID; docker network rm ple-probe >/dev/null 2>&1' EXIT; sleep 1
try() { # name, judge address, filter arguments, expected
  JUDGE_BASE_URL=$2 PLE_FILTER_ARGS=$3; . "$ROOT/.github/judge_check.sh"; build_filter || { echo "FAIL no filter"; exit 1; }
  if probe; then got=reached; else got=blocked; fi
  if [ $got = "$4" ]; then echo "PASS $1: $got"; else echo "FAIL $1: $got"; fails=1; fi
}
DNS="--dns $(awk '/^nameserver/{print $2; exit}' /etc/resolv.conf)"  # Docker then asks from inside the filter
try "judge on this machine, normal lookups" http://localhost:4030/v1 "" reached
try "judge on this machine, lookups blocked" http://localhost:4030/v1 "$DNS" reached
JUDGE_API_KEY=wrong try "a wrong key is noticed" http://localhost:4030/v1 "" blocked
look() { docker run -d --name ple-filter --network ple-probe --cap-add NET_ADMIN --cap-add NET_RAW $1 -e EGRESS_CONTROL_INITIAL_NETWORK_MODE=allowlist \
  -e EGRESS_CONTROL_INITIAL_ALLOWED_HOSTS=generativelanguage.googleapis.com --entrypoint /opt/egress-sidecar/entrypoint.sh ple-filter >/dev/null; sleep 4
  docker run --rm --network container:ple-filter busybox:1.37 nslookup -type=a generativelanguage.googleapis.com 2>&1 | grep -q "Name:" && got=found || got=blocked; docker rm -f ple-filter >/dev/null; }
look ""; [ $got = found ] && echo "PASS control: a normal lookup works behind the filter" || { echo "FAIL control"; fails=1; }
look "$DNS"; [ $got = blocked ] && echo "PASS the fault: the same lookup is blocked" || { echo "FAIL fault not reproduced"; fails=1; }
exit $fails

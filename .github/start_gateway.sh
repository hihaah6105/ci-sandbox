# Sourced by the workflow: starts copies of tools/gateway.py.   Needs GEMINI_API_KEY.
#   start_gateway model PRICE MAX_COST MINUTES MODEL    the kit's MODEL_PROXY_ settings
#   PLE_FLEX=on asks for the half-price Flex tier first.
#   PLE_STRICT=on refuses a call that could cross MAX_COST.
#   start_gateway judge PRICE MAX_COST JUDGE_MODEL    the JUDGE_ settings
GATEWAY_PIDS=""
trap 'kill $GATEWAY_PIDS 2>/dev/null' EXIT

start_gateway() {
  local kind=$1 last=$4 model=${5:-} key port log url
  key=$(python3 -c 'import secrets; print(secrets.token_hex(24))')
  echo "::add-mask::$key"
  if [ "$kind" = judge ]; then
    port=${PLE_JUDGE_PORT:-4001} log="$RUNNER_TEMP/judge.log"
    set -- "$2" "$3" --model "$last" --judge
  else
    port=${PLE_GATEWAY_PORT:-4000} log="$RUNNER_TEMP/gateway.log"
    set -- "$2" "$3" --model "$model" --minutes "$last"
    if [ "${PLE_FLEX:-off}" = on ]; then set -- "$@" --flex; fi
    if [ "${PLE_STRICT:-off}" = on ]; then set -- "$@" --strict; fi
  fi
  url="http://localhost:$port"
  UPSTREAM_KEY="$GEMINI_API_KEY" MODEL_PROXY_KEY="$key" python3 "$GITHUB_WORKSPACE/entry/tools/gateway.py" \
    --price "$1" --max-cost "$2" "${@:3}" --port "$port" > "$log" 2>&1 &
  local pid=$!
  GATEWAY_PIDS="$GATEWAY_PIDS $pid"
  for try in $(seq 1 20); do
    curl -fsS --noproxy localhost -o /dev/null "$url/health" 2>/dev/null && break
    if [ "$try" = 20 ] || ! kill -0 $pid 2>/dev/null; then
      echo "::error::the $kind gateway did not start, so nothing was spent"; cat "$log"; exit 1
    fi
    sleep 0.5
  done
  if [ "$kind" = judge ]; then
    export JUDGE_BASE_URL="$url/v1" JUDGE_API_KEY="$key" JUDGE_MODEL="$last"
  else
    export MODEL_PROXY_URL="$url" MODEL_PROXY_KEY="$key"
  fi
  echo "$kind gateway is up"
}

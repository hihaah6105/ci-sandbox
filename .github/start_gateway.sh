# Sourced by the workflow: starts tools/gateway.py and points the kit at it.
# Usage: source start_gateway.sh PRICE MAX_COST MINUTES   (needs GEMINI_API_KEY)
MODEL_PROXY_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(24))')
echo "::add-mask::$MODEL_PROXY_KEY"
export MODEL_PROXY_KEY MODEL_PROXY_URL="http://localhost:${PLE_GATEWAY_PORT:-4000}"
UPSTREAM_KEY="$GEMINI_API_KEY" python3 "$GITHUB_WORKSPACE/entry/tools/gateway.py" --model gemini-3.8-flash \
  --price "$1" --max-cost "$2" --minutes "$3" --port "${PLE_GATEWAY_PORT:-4000}" > "$RUNNER_TEMP/gateway.log" 2>&1 &
GATEWAY_PID=$!
trap 'kill $GATEWAY_PID 2>/dev/null' EXIT
for try in $(seq 1 20); do
  curl -fsS --noproxy localhost -o /dev/null "$MODEL_PROXY_URL/health" 2>/dev/null && break
  if [ "$try" = 20 ] || ! kill -0 $GATEWAY_PID 2>/dev/null; then
    echo "::error::the model gateway did not start, so nothing was spent"; cat "$RUNNER_TEMP/gateway.log"; exit 1
  fi
  sleep 0.5
done
echo "model gateway is up"

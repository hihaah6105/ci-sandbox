# Sourced by run_task.sh. Asks the judge one tiny question the way the grader
# does: from a container behind Harbor's own network filter, with the kit's
# settings for it. Needs JUDGE_BASE_URL, JUDGE_API_KEY and JUDGE_MODEL.
HOST=$(python3 -c 'import sys, urllib.parse as u; print(u.urlsplit(sys.argv[1]).hostname or "")' "${JUDGE_BASE_URL:-}")
FILTER_DIR=${PLE_FILTER_DIR:-$(ls -d "$(uv tool dir 2>/dev/null)"/harbor/lib/python*/site-packages/harbor/environments/docker/harbor-docker-egress-control-sidecar 2>/dev/null | head -1)}

build_filter() { [ -n "$FILTER_DIR" ] && docker build -q -t ple-filter "$FILTER_DIR" >/dev/null 2>&1; }

probe() {
  local host=$HOST url=$JUDGE_BASE_URL code=1 body
  case $HOST in localhost|127.0.0.1)  # the kit gives the grader this address instead
    host=$(docker network inspect bridge -f '{{(index .IPAM.Config 0).Gateway}}')
    url=${JUDGE_BASE_URL/$HOST/$host} ;;
  esac
  body="{\"model\":\"$JUDGE_MODEL\",\"messages\":[{\"role\":\"user\",\"content\":\"Reply OK\"}]}"
  docker network create ple-probe >/dev/null 2>&1 || true
  docker rm -f ple-filter >/dev/null 2>&1 || true
  docker run -d --name ple-filter --network ple-probe --cap-add NET_ADMIN --cap-add NET_RAW ${PLE_FILTER_ARGS:-} \
    -v "$PWD/kit/compose/egress-gost.yaml:/opt/egress-sidecar/gost.yaml:ro" \
    -e EGRESS_CONTROL_INITIAL_NETWORK_MODE=allowlist -e EGRESS_CONTROL_INITIAL_ALLOWED_HOSTS="$host" \
    --entrypoint /opt/egress-sidecar/entrypoint.sh ple-filter >/dev/null 2>&1 || return 1
  for _ in $(seq 1 30); do
    docker exec ple-filter test -f /tmp/harbor-docker-egress-control-sidecar.ready 2>/dev/null && break
    sleep 1
  done
  # The key goes in through the environment, so it is not in any command line.
  if JUDGE_API_KEY="$JUDGE_API_KEY" timeout 120 docker run --rm --network container:ple-filter \
    -e JUDGE_API_KEY -e URL="$url/chat/completions" -e BODY="$body" busybox:1.37 \
    sh -c 'wget -T 100 -qO- --header "Content-Type: application/json" --header "Authorization: Bearer $JUDGE_API_KEY" --post-data "$BODY" "$URL"' 2>/dev/null | grep -q '"choices"'; then code=0; fi
  docker rm -f ple-filter >/dev/null 2>&1 || true
  return $code
}

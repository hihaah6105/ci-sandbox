#!/usr/bin/env bash
# Dev route: Gemma 4 26B A4B (an allowed PLE model) on a Lightning AI Studio,
# free plan, one T4 GPU. Self-hosted open weights: no data leaves the machine
# except to our own GitHub runner (PLE FAQ allows self-hosted open-weight
# models and a local open-weight judge for dev runs).
#
# Run in the Studio terminal:   bash start.sh
#   TUNNEL=1 bash start.sh      also opens a free Cloudflare quick tunnel and
#                               prints its https address (use this only if the
#                               Studio's own port link asks GitHub to log in).
# First run builds llama.cpp (~10 min) and downloads a quantised model
# (~12-17 GB); later runs reuse both (Studio files persist across restarts).
# Put the https address and the key printed below into the GitHub secrets
# MODAL_GEMMA_URL and MODAL_GEMMA_KEY (the workflow's "modal-gemma" config
# works for any OpenAI-compatible URL). Never paste the key into a chat.
set -euo pipefail
WORK="${WORK:-$HOME/gemma}"
mkdir -p "$WORK"
cd "$WORK"
nvidia-smi --query-gpu=name,memory.total --format=csv

if [ ! -x llama.cpp/build/bin/llama-server ]; then
  [ -d llama.cpp ] || git clone --depth 1 https://github.com/ggml-org/llama.cpp
  ARCH=$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader | head -1 | tr -d '.')
  (cd llama.cpp && cmake -B build -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES="$ARCH" -DLLAMA_BUILD_TESTS=OFF \
     && cmake --build build --config Release -j "$(nproc)" --target llama-server)
fi

pip install -q huggingface_hub
# A T4 has 16 GB: the 4-bit file (16.9 GB) does not fit, so on a GPU under
# 20 GB pick the largest smaller quant that leaves ~2.5 GB for the context cache.
VRAM_GB=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -1 | awk '{print $1*1.048576/1000}')
MODEL=$(VRAM_GB="$VRAM_GB" python3 - <<'PY2'
import os, sys
from huggingface_hub import HfApi, hf_hub_download
repo = "unsloth/gemma-4-26B-A4B-it-GGUF"
vram = float(os.environ["VRAM_GB"])
files = [f for f in HfApi().list_repo_tree(repo, expand=True)
         if getattr(f, "size", None) and f.path.endswith(".gguf") and "mmproj" not in f.path.lower() and "/" not in f.path]
if vram >= 20:
    pick = next(f for f in files if f.path.endswith("UD-Q4_K_M.gguf"))
else:
    fit = [f for f in files if f.size / 1e9 <= vram - 2.5]
    fit.sort(key=lambda f: (f.size, "UD-" in f.path))
    pick = fit[-1]
print(f"picked {pick.path} ({pick.size/1e9:.1f} GB) for {vram:.0f} GB GPU", file=sys.stderr)
print(hf_hub_download(repo, pick.path, local_dir="gemma_weights"))
PY2
)
CTX=65536
KEYFILE="$WORK/api_key.txt"
[ -s "$KEYFILE" ] || python3 -c "import secrets;print(secrets.token_urlsafe(32))" > "$KEYFILE"
chmod 600 "$KEYFILE"

if [ "${TUNNEL:-0}" = "1" ]; then
  [ -x ./cloudflared ] || { curl -fsSL -o cloudflared https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 && chmod +x cloudflared; }
  ./cloudflared tunnel --no-autoupdate --url http://localhost:8080 > tunnel.log 2>&1 &
  for i in $(seq 1 30); do grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' tunnel.log >/dev/null 2>&1 && break; sleep 2; done
  echo "Tunnel address (put it in the GitHub secret MODAL_GEMMA_URL):"
  grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' tunnel.log | head -1 || echo "(not ready: see $WORK/tunnel.log)"
fi

echo
echo "API key (copy into the GitHub secret MODAL_GEMMA_KEY; it is also in $KEYFILE):"
cat "$KEYFILE"
echo
echo "Check from your browser once the server says it is listening: <address>/health should show"
echo "a short text like {\"status\":\"ok\"}. That means GitHub can reach it. A Lightning login page means it cannot: rerun with TUNNEL=1."
echo

# 64K context with q8_0 KV cache (the workflow keeps prompts under 60K).
exec llama.cpp/build/bin/llama-server -m "$MODEL" -ngl 99 -c "$CTX" -np 1 --jinja -fa on \
  --cache-type-k q8_0 --cache-type-v q8_0 --alias gemma-4-26b \
  --api-key-file "$KEYFILE" --host 0.0.0.0 --port 8080

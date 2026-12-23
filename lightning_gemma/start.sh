#!/usr/bin/env bash
# Dev route: Gemma 4 26B A4B on a Lightning AI Studio (free plan, one L4 GPU).
# Run in the Studio terminal:  bash lightning_gemma/start.sh
# First run builds llama.cpp (~10 min) and downloads the 4-bit model (~17 GB);
# later runs reuse both (Studio files persist across its 4-hour restarts).
# Then expose port 8080 with the Studio's port feature and put that https URL
# and the key printed below into the GitHub secrets MODAL_GEMMA_URL and
# MODAL_GEMMA_KEY (the workflow's "modal-gemma" config works for any
# OpenAI-compatible URL). Never paste the key into a chat.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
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
# Free plan: only the T4 (16 GB) is offered without a card. The 4-bit file is
# 16.9 GB, so on a GPU under 20 GB pick the largest smaller quant that leaves
# ~2.5 GB for the context cache.
VRAM_GB=$(nvidia-smi --query-gpu=memory.total --format=csv,noheader,nounits | head -1 | awk '{print $1*1.048576/1000}')  # GB, same unit as Hugging Face file sizes
MODEL=$(VRAM_GB="$VRAM_GB" python3 - <<'PY2'
import os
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
import sys
print(f"picked {pick.path} ({pick.size/1e9:.1f} GB) for {vram:.0f} GB GPU", file=sys.stderr)
print(hf_hub_download(repo, pick.path, local_dir="gemma_weights"))
PY2
)
CTX=65536
KEYFILE="$WORK/api_key.txt"
[ -s "$KEYFILE" ] || python3 -c "import secrets;print(secrets.token_urlsafe(32))" > "$KEYFILE"
chmod 600 "$KEYFILE"
echo "API key (copy into the GitHub secret MODAL_GEMMA_KEY; it is also in $KEYFILE):"
cat "$KEYFILE"

# 64K context with q8_0 KV cache (the workflow keeps prompts under 60K).
exec llama.cpp/build/bin/llama-server -m "$MODEL" -ngl 99 -c "$CTX" -np 1 --jinja -fa on \
  --cache-type-k q8_0 --cache-type-v q8_0 --alias gemma-4-26b \
  --api-key-file "$KEYFILE" --host 0.0.0.0 --port 8080

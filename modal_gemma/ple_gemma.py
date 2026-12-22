"""Dev only: Gemma 4 26B-A4B (an allowed PLE model) on Modal, OpenAI-compatible.

Never a submission route: official artifacts use the google-cloud/<id> model.
Runs llama.cpp's server on one L4 GPU (24 GB) with the 4-bit GGUF that the
Kaggle speed test used (2026-12-22: 32K-token prompt in 19.5 s, 35 tokens/s
on 2x T4). The container shuts down after 5 idle minutes, so an idle server
costs nothing. Requests need the key stored in the Modal secret "ple-gemma"
(LLAMA_API_KEY); the GitHub workflow sends the same value.

Setup (once):  modal run modal_gemma/ple_gemma.py      # downloads the model
Start/update:  modal deploy modal_gemma/ple_gemma.py   # prints the web address
"""
import os
import subprocess

import modal

REPO = "unsloth/gemma-4-26B-A4B-it-GGUF"
FILE = "gemma-4-26B-A4B-it-UD-Q4_K_M.gguf"   # 16.9 GB, same as the Kaggle test
CTX = 98304            # Pi sends 30-80K tokens per call late in a task
VOL_DIR = "/models"

volume = modal.Volume.from_name("ple-gemma-weights", create_if_missing=True)

image = (
    modal.Image.from_registry("ghcr.io/ggml-org/llama.cpp:server-cuda", add_python="3.12")
    .entrypoint([])
    .pip_install("huggingface_hub[hf_transfer]")
    .env({"HF_HUB_ENABLE_HF_TRANSFER": "1"})
)

app = modal.App("ple-gemma", image=image)


@app.function(volumes={VOL_DIR: volume}, timeout=3600)
def download():
  """Puts the model file in the volume (about 17 GB, a few minutes)."""
  from huggingface_hub import hf_hub_download
  path = os.path.join(VOL_DIR, FILE)
  if not os.path.exists(path):
    hf_hub_download(REPO, FILE, local_dir=VOL_DIR)
    volume.commit()
  print("model ready:", path, os.path.getsize(path) // 2**20, "MiB")


def _server_bin() -> str:
  for p in ("/app/llama-server", "/usr/local/bin/llama-server", "/llama-server"):
    if os.path.exists(p):
      return p
  return "llama-server"


@app.function(
    gpu="L4",
    volumes={VOL_DIR: volume},
    secrets=[modal.Secret.from_name("ple-gemma")],
    timeout=24 * 3600,
    scaledown_window=300,   # stop after 5 idle minutes
    max_containers=1,       # one task at a time; never more than one GPU
)
@modal.concurrent(max_inputs=4)
@modal.web_server(port=8080, startup_timeout=900)
def serve():
  path = os.path.join(VOL_DIR, FILE)
  if not os.path.exists(path):
    raise RuntimeError("model missing: run `modal run modal_gemma/ple_gemma.py` once")
  subprocess.Popen([
      _server_bin(), "-m", path, "--host", "0.0.0.0", "--port", "8080",
      "-ngl", "99", "-c", str(CTX), "-np", "1", "--jinja", "-fa", "on",
      "--cache-type-k", "q8_0", "--cache-type-v", "q8_0",
      "--alias", "gemma-4-26b",
      "--api-key", os.environ["LLAMA_API_KEY"],
  ])


@app.local_entrypoint()
def main():
  download.remote()

"""Dev only: Qwen 3.6 35B-A3B (Alibaba, Apache 2.0) on Modal, OpenAI-compatible.

Never a submission route: an entry must use a google-cloud/<id> model. This is the
comparison with another model family, paid from Modal's free monthly credit.

Three separate servers, a, b and c, so that three runs never share one memory of
the conversation. Each uses one L4 GPU (24 GB) only while it is called, and stops
after 5 idle minutes. Set the workspace budget on modal.com before the first use.

  modal run modal_qwen/ple_qwen.py       downloads the model (about 20 GB), no GPU
  modal deploy modal_qwen/ple_qwen.py    prints the three web addresses

Callers need the key in the Modal secret "ple-qwen" (LLAMA_API_KEY).
"""
import os
import subprocess

import modal

REPO = "unsloth/Qwen3.6-35B-A3B-GGUF"
FILE = "Qwen3.6-35B-A3B-UD-IQ4_NL_XL.gguf"  # 19.5 GB; the next size up leaves too little room
CONTEXT = 98304  # the workflow keeps Pi under 90,000
FOLDER = "/models"

volume = modal.Volume.from_name("ple-qwen-weights", create_if_missing=True)
image = (
    modal.Image.from_registry(
        # llama.cpp server-cuda as of 1 Jan 2027, pinned so every task meets the same server
        "ghcr.io/ggml-org/llama.cpp@sha256:1626a2b4224eb377afd993594a26a9b33aac5c4bc90fad3c642735eec585af30",
        add_python="3.12",
    )
    .entrypoint([])
    .pip_install("huggingface_hub")
)
app = modal.App("ple-qwen", image=image)

FLAGS = [
    "--host", "0.0.0.0", "--port", "8080", "--alias", "qwen3.6-35b-a3b",
    "-ngl", "99", "-c", str(CONTEXT), "-np", "1", "-fa", "on",
    "--cache-type-k", "q8_0", "--cache-type-v", "q8_0",
    # Part of this model's memory cannot be rolled back, so llama.cpp reads the whole
    # conversation again after any change in the middle. Keeping old thoughts in the
    # conversation avoids such changes; the checkpoints limit what is read again.
    "--jinja", "--chat-template-kwargs", '{"preserve_thinking": true}',
    "--ctx-checkpoints", "32", "--checkpoint-min-step", "2048", "--cache-ram", "4096",
    # Qwen's own advice for precise work with thinking on.
    "--temp", "0.6", "--top-p", "0.95", "--top-k", "20", "--min-p", "0",
]


def start():
  path = os.path.join(FOLDER, FILE)
  if not os.path.exists(path):
    raise RuntimeError("model missing: run `modal run modal_qwen/ple_qwen.py` once")
  binary = next((p for p in ("/app/llama-server", "/usr/local/bin/llama-server") if os.path.exists(p)), "llama-server")
  # The key goes by the environment, so it is not in the list of processes.
  subprocess.Popen([binary, "-m", path, *FLAGS], env={**os.environ, "LLAMA_API_KEY": os.environ["LLAMA_API_KEY"].strip()})


@app.function(volumes={FOLDER: volume}, timeout=3600)
def download():
  from huggingface_hub import hf_hub_download

  path = os.path.join(FOLDER, FILE)
  if not os.path.exists(path):
    hf_hub_download(REPO, FILE, local_dir=FOLDER)
    volume.commit()
  print("model ready:", os.path.getsize(path) // 10**6, "MB")


SERVER = dict(
    gpu="L4",
    cpu=2,
    memory=8192,
    volumes={FOLDER: volume},
    secrets=[modal.Secret.from_name("ple-qwen")],
    timeout=24 * 3600,
    scaledown_window=300,
    max_containers=1,
)


@app.function(**SERVER)
@modal.concurrent(max_inputs=4)
@modal.web_server(port=8080, startup_timeout=900)
def serve_a():
  start()


@app.function(**SERVER)
@modal.concurrent(max_inputs=4)
@modal.web_server(port=8080, startup_timeout=900)
def serve_b():
  start()


@app.function(**SERVER)
@modal.concurrent(max_inputs=4)
@modal.web_server(port=8080, startup_timeout=900)
def serve_c():
  start()


@app.local_entrypoint()
def main():
  download.remote()

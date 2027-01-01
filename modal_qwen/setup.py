"""Sets up the Qwen servers on your Modal account, once. Starts no GPU.

First: python -m pip install modal, then python -m modal setup (signs you in).
Then:  python modal_qwen/setup.py

It makes a new key, saves it in Modal, copies it to the clipboard for GitHub and
never shows it. Running it again makes another key, so GitHub needs that one then.
"""
import pathlib
import secrets
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent


def modal(*args):
  subprocess.run([sys.executable, "-m", "modal", *args], check=True)


def main():
  if input("Is the workspace budget on modal.com set to $25? Type yes: ").strip().lower() != "yes":
    sys.exit("Set it first: modal.com/settings/usage. Nothing was done.")
  key = secrets.token_urlsafe(32)
  made = subprocess.run([sys.executable, "-m", "modal", "secret", "create", "--force", "ple-qwen", "LLAMA_API_KEY=" + key],
                        capture_output=True, text=True)
  if made.returncode:
    sys.exit("Modal did not save the key. " + (made.stdout + made.stderr).replace(key, "(key)")[-800:])
  print("1 of 3: key saved in Modal")
  modal("run", str(HERE / "ple_qwen.py"))
  print("2 of 3: model downloaded")
  modal("deploy", str(HERE / "ple_qwen.py"))
  print("3 of 3: servers ready. The address to save is the one with -serve-a in it.")
  if sys.platform == "win32":
    subprocess.run("clip", input=key, text=True, check=True)
    input("Press Enter when you are ready to paste the key: it is on the clipboard now, for the GitHub secret MODAL_QWEN_KEY.")


if __name__ == "__main__":
  main()

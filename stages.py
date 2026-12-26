"""Saves the deliverables and the running cost at each stage of a dev run.

The harness sends the model back several times: checklist, self-audit, review,
revision. One score at the end cannot show which of these helped. So whenever
the model has stopped and the harness is about to send it back, this copies the
output folder into the run log with the cost and tokens so far.

PLE_STAGES=on turns it on. The default is off: a submission never does this.
Nothing is shown to the model. tools/stages.py turns the log back into folders.
"""

from __future__ import annotations

import base64
import json
import os
import time
from typing import Any

import review

ON = os.environ.get("PLE_STAGES") == "on"
MAX_B64 = 6_000_000  # for all stages of one run together

# argv: workdir, archive path
_PACK = review._COMMON + r"""
import hashlib
out = out_dir(sys.argv[1])
digest, count = hashlib.sha256(), 0
if out:
    for root, dirs, files in os.walk(out):
        dirs.sort()
        for f in sorted(files):
            p = os.path.join(root, f)
            digest.update(os.path.relpath(p, out).encode() + b"\0" + open(p, "rb").read() + b"\0")
            count += 1
    open(sys.argv[2], "wb").write(pack(out))
print(json.dumps({"out": out, "sha": digest.hexdigest() if out else "", "count": count}))
"""


class Stages:
  """Records one line, and a copy of changed files, per stage of a run."""

  def __init__(self, session: Any, run: Any):
    self.session, self.run = session, run
    self.number, self.sent, self.start = 0, 0, time.monotonic()
    self.files: dict[str, str] = {}  # content hash -> saved name

  async def save(self, before: str) -> None:
    """Saves the state just before `before` (such as "checklist") starts.

    A fault here is logged and never stops the run.
    """
    if not ON:
      return
    try:
      await self._save(before)
    except Exception as exc:  # pylint: disable=broad-except
      await self.session.log(f"stages: not saved, {type(exc).__name__}: {str(exc)[:200]}")

  async def _save(self, before: str) -> None:
    self.number += 1
    row = {
        "stage": self.number, "before": before,
        "seconds": round(time.monotonic() - self.start),
        "cost": round(self.run.cost, 5), "calls": self.run.replies,
        **self.run.tokens,
    }
    path = f"/var/tmp/.ple_stage_{os.getpid()}.tgz"
    got = await review._python(self.session, _PACK, self.session.workdir, path)
    row.update(out=got.get("out") or "", files=got.get("count") or 0)
    sha, name = got.get("sha"), f"stage_{self.number}.tgz"
    if sha and sha not in self.files:
      b64 = base64.b64encode(await self.session.read_file(path)).decode()
      if self.sent + len(b64) > MAX_B64:
        row["too_large"] = len(b64)
      else:
        self.sent += len(b64)
        await self._send(name, b64)
        self.files[sha] = name
    await self.session.exec(f"rm -f {path}")
    row["saved_as"] = self.files.get(sha or "", "")
    message = self.session.final_message or ""
    await self._send(f"stage_{self.number}_message.md", base64.b64encode(message.encode()).decode())
    await self.session.log("PLE_STAGE " + json.dumps(row))

  async def _send(self, name: str, b64: str) -> None:
    n = max(1, -(-len(b64) // 1600))
    for i in range(n):
      await self.session.log(f"PLE_SAVE {name} {i + 1}/{n} {b64[i * 1600:(i + 1) * 1600]}")

# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Pi coding agent harness (`@earendil-works/pi-coding-agent`).

Runs one headless Pi session per task. Pi runs in the serve container while the
task's files live in the task container. `task-tools.ts` replaces Pi's built-in
`read`, `write`, `edit`, and `bash` tools with versions that operate on the task
container through `taskbridge.Relay`, and the task's MCP servers are proxied
through the same relay. Pi's agent loop handles model calls, tool execution,
retries, and conversation compaction, returning its last response as the final
message.

The model is configured from the environment variables set by the evaluator in
`models.json` for each task. Claude and Gemini models use their native APIs
under Pi's built-in provider names (`anthropic` and `google`) so Pi's catalog
supplies their limits, thinking support, and image input capabilities. Any other
model uses the OpenAI-compatible `MODEL_BASE_URL` and `MODEL_API_KEY` under a
custom `model` provider with `UNKNOWN_MODEL` limits.
"""

from __future__ import annotations

import asyncio
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import time
from typing import Any

import pacer
import review
import stages
import taskbridge

HERE = pathlib.Path(__file__).resolve().parent
# npm ci, from package-lock.json
PI = shutil.which("pi") or str(HERE / "node_modules" / ".bin" / "pi")
# pi's --thinking level: off, minimal, low, medium, high, xhigh or max
THINKING = "max"
# stop pi this long before the deadline (less on short tasks) so its answer
# arrives
STOP_BEFORE_SEC = 90
CATALOG_TIMEOUT_SEC = 30
# Request features the Google Cloud route for Claude refuses. pi leaves them
# out, and the Anthropic API works without them too.
COMPAT = {
    "supportsStrictTools": False,
    "supportsMidConvoEffort": False,
    "supportsMidConvoSystemMessages": False,
    "supportsMidConvoToolChanges": False,
}
# A model pi's catalog does not know gets these limits; tune them for yours.
UNKNOWN_MODEL = {"input": ["text"], "contextWindow": 128000, "maxTokens": 16384}
# Dev: some hosted endpoints (NVIDIA NIM) reject an output limit above
# about 8K, so the dev workflow can lower it with PLE_MAX_OUTPUT_TOKENS.
if int(os.environ.get("PLE_MAX_OUTPUT_TOKENS") or 0) > 0:
  UNKNOWN_MODEL["maxTokens"] = int(os.environ["PLE_MAX_OUTPUT_TOKENS"])
# Dev: a self-hosted server (modal_gemma/ple_gemma.py) has a smaller context than
# 128K; Pi must compact before it, not get an error from the server.
if int(os.environ.get("PLE_CONTEXT_WINDOW") or 0) > 0:
  UNKNOWN_MODEL["contextWindow"] = int(os.environ["PLE_CONTEXT_WINDOW"])
# Dev: stop the agent once its own model calls reach this many US dollars. 0 is
# off, which is what a submission gets. PLE_PRICE is dollars per million fresh
# input, cached input and output tokens. The bill arrives after each reply, so
# the last call can go over; judge and compaction calls are not counted.
MAX_COST = float(os.environ.get("PLE_MAX_COST_USD") or 0)
PRICE = [float(x) for x in (os.environ.get("PLE_PRICE") or "0,0,0").split(",")]
if MAX_COST > 0 and (len(PRICE) != 3 or min(PRICE) <= 0):
  raise ValueError("PLE_MAX_COST_USD needs PLE_PRICE=input,cached,output")
# Pi 1.1.0 predates these models. With UNKNOWN_MODEL, Pi would drop every picture
# they are shown and compact at 128K tokens. The limits are the ones the official
# pi-opus README gives; "reasoning" stays unset, as it says, because Pi 1.1.0
# would then send a token budget that these models refuse with a 400.
GEMINI_4 = {
    "input": ["text", "image"],
    "contextWindow": 1048576,
    "maxTokens": 65536,
}
KNOWN_MODELS = {
    "gemini-4-argon": GEMINI_4,
    "gemini-4-carbon": GEMINI_4,
    "gemini-4-neon": GEMINI_4,
    "gemini-4-hydrogen": GEMINI_4,
    "gemini-helium": GEMINI_4,
}
NOTE = (
    "You are working on an engineering task. Your tools act on the task's Linux"
    " container, whose working directory is {workdir}; it has no internet"
    " access. Read the whole instruction and the files it points to, put every"
    " deliverable exactly where and in the format the instruction asks, and"
    " check what you wrote. When you are done, reply with a short summary of"
    " what you delivered and where."
)
# Pi reaches MCP servers only from `codemode` scripts and declares none of their
# tools, so in 5 saved runs the model never opened the task's apps.
APPS = (
    " This task also comes with live apps, such as mail, calendar or records:"
    " {names}. They can hold information the files do not. Early on, use the"
    " `codemode` tool to list what they offer (`searchTools()`, `describeTool()`)"
    " and read what bears on the task. Change or send something there only if"
    " the instruction asks for it."
)


def note(session: taskbridge.Session) -> str:
  """Returns the system prompt note, naming the task's apps if it has any."""
  text = NOTE.format(workdir=session.workdir)
  names = ", ".join(s["name"] for s in session.mcp_servers)
  if names and os.environ.get("PLE_APPS") != "off":
    text += APPS.format(names=names)
  return text


def provider() -> tuple[str, dict[str, Any]]:
  """Returns the Pi provider name and its `models.json` entry.

  Returns:
    A tuple of `(provider_name, provider_config)`.
  """
  if os.environ.get("ANTHROPIC_BASE_URL"):
    return "anthropic", {
        "baseUrl": os.environ["ANTHROPIC_BASE_URL"],
        "api": "anthropic-messages",
        "apiKey": "$ANTHROPIC_API_KEY",
        "compat": COMPAT,
    }
  if os.environ.get("GOOGLE_GEMINI_BASE_URL"):
    return "google", {
        "baseUrl": os.environ["GOOGLE_GEMINI_BASE_URL"] + "/v1beta",
        "api": "google-generative-ai",
        "apiKey": "$GEMINI_API_KEY",
    }
  return "model", {
      "baseUrl": os.environ["MODEL_BASE_URL"],
      "api": "openai-completions",
      "apiKey": "$MODEL_API_KEY",
  }


def in_catalog(name: str, model: str, env: dict[str, str]) -> bool:
  """Checks whether Pi's built-in model catalog recognizes `model`.

  If the probe hangs beyond `CATALOG_TIMEOUT_SEC` or fails, returns `False` so
  the model is configured explicitly with `UNKNOWN_MODEL` limits.

  Args:
    name: Provider name (`anthropic`, `google`, or `model`).
    model: Model identifier string.
    env: Subprocess environment variables for the Pi CLI probe.

  Returns:
    `True` if `(name, model)` appears in `pi --list-models`, else `False`.
  """
  try:
    out = subprocess.run(
        [PI, "--offline", "--list-models", model],
        env=env,
        capture_output=True,
        text=True,
        timeout=CATALOG_TIMEOUT_SEC,
        check=False,
    ).stdout
  except (subprocess.TimeoutExpired, OSError):
    return False
  return any(line.split()[:2] == [name, model] for line in out.splitlines())


def configure(
    agent_dir: pathlib.Path,
    relay: taskbridge.Relay,
    session: taskbridge.Session,
    env: dict[str, str],
) -> tuple[str, str]:
  """Writes Pi's model, settings, and MCP configuration files for a task.

  Args:
    agent_dir: Directory where Pi reads its configuration files.
    relay: Local HTTP relay for the task container and its MCP servers.
    session: Active task session.
    env: Environment dictionary passed to Pi subprocesses.

  Returns:
    A tuple of `(provider_name, model_name)`.
  """
  model = os.environ["MODEL_NAME"]
  name, config = provider()
  models = agent_dir / "models.json"
  # `pi --list-models` reads the provider here
  models.write_text(json.dumps({"providers": {name: config}}))
  if not in_catalog(name, model, env):
    config["models"] = [{"id": model, "name": model, **KNOWN_MODELS.get(model, UNKNOWN_MODEL)}]
    models.write_text(json.dumps({"providers": {name: config}}))
  settings = {
      "defaultProjectTrust": "never",
      "quietStartup": True,
      "cacheWarming": "off",
      # Run 52: Pi's own retries resend the same request, so a reply cut off
      # while writing a long tool call is cut again (29 cut-offs, 366 s of
      # back-off). Two quick retries, then resume.ts asks for smaller writes.
      "retry": {"maxRetries": 2, "maxAgentDelayMs": 60000},
  }
  (agent_dir / "settings.json").write_text(json.dumps(settings))
  servers = {
      s["name"]: {"url": relay.mcp_url(s["name"]), "timeout": 300}
      for s in session.mcp_servers
  }
  (agent_dir / "mcp.json").write_text(json.dumps({"mcpServers": servers}))
  return name, model


# Messages with which the harness sends the model back, and the stage each starts.
SEND_BACKS = {
    "ple-checklist": "checklist",
    "ple-audit": "self-audit",
    "ple-final": "final message",
}


class Run:
  """Tracks JSON stream events from a single Pi subprocess run."""

  def __init__(self, session: taskbridge.Session, model: str):
    self.session, self.model, self.replies = session, model, 0
    self.cost, self.over_budget = 0.0, asyncio.Event()
    # A review pass gets a share of the budget, and its replies are not the answer.
    self.limit, self.answers = MAX_COST, True
    self.tokens = {"input": 0, "cached": 0, "output": 0}
    self.stages = stages.Stages(session, self)

  async def on_event(self, event: dict[str, Any]) -> None:
    """Processes a parsed JSON event from Pi, updating final message and usage.

    Args:
      event: Decoded JSON event dictionary from Pi's stdout stream.
    """
    kind, message = event.get("type"), event.get("message") or {}
    if kind == "message_end" and message.get("role") == "assistant":
      self.replies += 1
      text = "\n".join(
          b.get("text", "")
          for b in message.get("content") or []
          if b.get("type") == "text"
      )
      if text.strip() and self.answers:
        self.session.final_message = text.strip()
      if message.get("stopReason") == "error":
        await self.session.log(
            f"pi: model error: {message.get('errorMessage')}"
        )
      # input_tokens counts cached prompt tokens too
      u = message.get("usage") or {}
      self.cost += (
          (u.get("input", 0) + u.get("cacheWrite", 0)) * PRICE[0]
          + u.get("cacheRead", 0) * PRICE[1]
          + u.get("output", 0) * PRICE[2]
      ) / 1e6
      self.tokens["input"] += u.get("input", 0) + u.get("cacheRead", 0) + u.get("cacheWrite", 0)
      self.tokens["cached"] += u.get("cacheRead", 0)
      self.tokens["output"] += u.get("output", 0)
      if 0 < self.limit <= self.cost:
        self.over_budget.set()
      await self.session.usage(
          self.model,
          input_tokens=u.get("input", 0)
          + u.get("cacheRead", 0)
          + u.get("cacheWrite", 0),
          output_tokens=u.get("output", 0),
          cache_read_tokens=u.get("cacheRead", 0),
      )
    elif kind == "entry_appended":
      sent = SEND_BACKS.get((event.get("entry") or {}).get("customType"))
      if sent:
        await self.stages.save(sent)
    elif kind == "tool_execution_start":
      await self.session.log(
          f"pi: {event.get('toolName')} {json.dumps(event.get('args'))[:300]}"
      )
    elif kind in ("auto_retry_start", "compaction_start"):
      await self.session.log(f"pi: {kind} {json.dumps(event)[:300]}")

  async def on_line(self, line: bytes) -> None:
    """Parses a raw stdout line from Pi as JSON and forwards it to `on_event`.

    Args:
      line: Raw line bytes emitted by Pi.
    """
    try:
      event = json.loads(line)
    except ValueError:
      return
    if isinstance(event, dict):
      await self.on_event(event)


async def until_over_budget(
    run: Run, work: Any, seconds: float | None = None
) -> Any:
  """Awaits `work`, or cancels it at the cost limit or after `seconds`.

  Cancelling `taskbridge.run_process` stops Pi and its children. Files already
  written are still graded.

  Args:
    run: The run whose cost is tracked.
    work: Coroutine that runs Pi.
    seconds: Time this pass may take, or `None` for no limit of its own.

  Returns:
    The result of `work`, or `None` if it was stopped.
  """
  task = asyncio.ensure_future(work)
  limit = asyncio.ensure_future(run.over_budget.wait())
  try:
    await asyncio.wait(
        {task, limit}, timeout=seconds, return_when=asyncio.FIRST_COMPLETED
    )
    if task.done():
      return task.result()
    why = "cost limit" if limit.done() else "time share of this pass"
    await run.session.log(f"dev: stopped at the {why}, ${run.cost:.2f}")
    return None
  finally:
    limit.cancel()
    if not task.done():
      task.cancel()
      await asyncio.wait({task})


async def review_and_revise(
    session: taskbridge.Session, run: Run, launch: Any, scratch: pathlib.Path
) -> None:
  """Has a second Pi check the files with an empty memory, then the first revise.

  Args:
    session: Active task session.
    run: The run, whose cost and final message carry over.
    launch: `launch(prompt, extra_args, extra_env, seconds)` runs one Pi pass.
    scratch: Folder on this side for the instruction file.
  """
  left = session.time_left()
  if left is not None and left < review.MIN_LEFT_SEC:
    return await session.log("review: skipped, too little time left")
  if MAX_COST > 0 and run.cost > 0.85 * MAX_COST:
    return await session.log("review: skipped, too little budget left")
  check = review.Review(session)
  if not await check.hide():
    return await session.log("review: skipped, no deliverables")
  await run.stages.save("reviewer")
  start, run.answers = run.cost, False
  if MAX_COST > 0:
    run.limit = run.cost + review.REVIEW_SHARE * (MAX_COST - run.cost)
  try:
    await launch(
        check.prompt(),
        ["--no-session", "--append-system-prompt", review.NOTE],
        {k: "off" for k in (
            "PLE_CHECKLIST", "PLE_LEDGER", "PLE_WRITECHECK", "PLE_DRAFT")},
        1800 if left is None else min(1800, review.REVIEW_SHARE * left),
    )
    prompt = await check.findings()
  finally:
    run.answers, run.limit = True, MAX_COST
    await check.restore_notes()
  await session.log(f"review: cost ${run.cost - start:.2f}")
  if not prompt:
    return await session.log("review: nothing to revise")
  await run.stages.save("revision")
  task_file = scratch / "instruction.md"
  task_file.write_text(session.instruction, encoding="utf-8")
  await launch(
      prompt,
      ["--continue", "--append-system-prompt", note(session)],
      {
          "PLE_INSTRUCTION_FILE": str(task_file),
          "PLE_CHECKLIST_SENDBACKS": "1",
          "PLE_AUDIT": "off",
      },
      None,
  )
  await run.stages.save("keep the better version")
  await check.keep_better()


async def solve(session: taskbridge.Session) -> str:
  """Runs Pi on a single task and returns the final response.

  Creates an isolated temporary agent home, configures tools and MCP servers to
  communicate through `taskbridge.Relay`, and feeds the task instruction on
  standard input.

  Args:
    session: Active task session.

  Returns:
    The final message produced by Pi.

  Raises:
    RuntimeError: If Pi exits before the model produces any assistant reply.
  """
  with tempfile.TemporaryDirectory(
      prefix="pi-",
      dir=os.environ.get("HOME") or None,
      ignore_cleanup_errors=True,
  ) as scratch:
    agent_dir, work = (
        pathlib.Path(scratch) / "agent",
        pathlib.Path(scratch) / "work",
    )
    agent_dir.mkdir()
    work.mkdir()
    async with taskbridge.Relay(session) as relay:
      env = relay.env()
      env.update(
          PI_CODING_AGENT_DIR=str(agent_dir),
          PI_OFFLINE="1",
          PI_SKIP_VERSION_CHECK="1",
          PI_TELEMETRY="0",
          NODE_NO_WARNINGS="1",
          TASK_WORKDIR=session.workdir,
          PLE_STATE_DIR=str(pathlib.Path(scratch) / "state"),
      )
      # Dev-only change to the starter: route Gemini calls through pacer.py,
      # which waits out free-tier per-minute 429s that Pi treats as fatal.
      # Inactive unless PLE_RATE_RPM > 0. Requests are forwarded unchanged.
      rpm = float(os.environ.get("PLE_RATE_RPM") or 0)
      upstream = os.environ.get("PLE_GEMINI_UPSTREAM") or os.environ.get(
          "GOOGLE_GEMINI_BASE_URL")
      if rpm > 0 and upstream:
        os.environ["PLE_GEMINI_UPSTREAM"] = upstream
        pace = await pacer.Pacer(upstream, rpm).__aenter__()
        os.environ["GOOGLE_GEMINI_BASE_URL"] = pace.url
      # Dev-only change: honour the workflow's agent_minutes cap. The kit
      # allows 6 hours per task, which on a paid model is a cost risk (run 37
      # ran past the 30 minutes we intended). Pi is stopped 90 s before the
      # earlier of the two deadlines; files it already wrote are still graded.
      cap_min = float(os.environ.get("PLE_AGENT_TIMEOUT_MINUTES") or 0)
      if cap_min > 0:
        cap = time.monotonic() + cap_min * 60
        session.deadline = cap if session.deadline is None else min(session.deadline, cap)
        await session.log(f"dev: agent time capped at {cap_min:g} min")
      name, model = await asyncio.to_thread(
          configure, agent_dir, relay, session, env
      )
      argv = [
          PI,
          "--print",
          "--mode",
          "json",
          "-nc",
          "-ns",
          "-np",
          "-na",
          "-e",
          str(HERE / "task-tools.ts"),
          "--provider",
          name,
          "--model",
          model,
          "--thinking",
          THINKING,
          "--session-dir",
          str(pathlib.Path(scratch) / "sessions"),
      ]
      run = Run(session, model)

      async def launch(prompt, extra_args, extra_env, seconds):
        run.over_budget.clear()
        # The draft reminder and the self-audit share out the time. A submission
        # sets no PLE_ variables, so they would count steps against 160 and
        # skip the audit on a long run with hours left. Give them the real time.
        limits = [t for t in (seconds, session.time_left()) if t is not None]
        if limits:
          minutes = max(1.0, (min(limits) - STOP_BEFORE_SEC) / 60)
          extra_env = {"PLE_AGENT_TIMEOUT_MINUTES": f"{minutes:.1f}", **extra_env}
        return await until_over_budget(
            run,
            taskbridge.run_process(
                argv + extra_args,
                session,
                env={**env, **extra_env},
                cwd=str(work),
                on_line=run.on_line,
                stdin=prompt.encode(),
                stop_before_sec=STOP_BEFORE_SEC,
                log_prefix="pi: ",
            ),
            seconds,
        )

      seconds, left = None, session.time_left()
      if review.ON:
        run.limit = review.FIRST_SHARE * MAX_COST
        seconds = None if left is None else review.FIRST_SHARE * left
      done = await launch(
          session.instruction,
          ["--append-system-prompt", note(session)]
          + ([] if review.ON else ["--no-session"]),
          {},
          seconds,
      )
      if review.ON and run.replies:
        try:
          await review_and_revise(session, run, launch, pathlib.Path(scratch))
        except (taskbridge.TaskError, ValueError, KeyError, OSError) as exc:
          await session.log(f"review: failed, {str(exc)[:300]}")
  await run.stages.save("end")
  if MAX_COST > 0:
    await session.log(f"dev: agent cost ${run.cost:.2f} of ${MAX_COST:.2f}")
  if not run.replies:
    raise RuntimeError(
        f"pi exited with {done.code if done else 'no code'} before the model answered:"
        f" {done.stderr[-2000:] if done else ''}"
    )
  return session.final_message or "(pi stopped without a final message)"

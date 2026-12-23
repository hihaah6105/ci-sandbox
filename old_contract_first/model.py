"""
model.py - One small client for the model endpoint the evaluator gives us.

The evaluator sets these environment variables (see the baseline harness):
  ANTHROPIC_BASE_URL + ANTHROPIC_API_KEY        -> Anthropic Messages API
  GOOGLE_GEMINI_BASE_URL + GEMINI_API_KEY       -> Gemini (via its OpenAI layer)
  MODEL_BASE_URL + MODEL_API_KEY                -> any OpenAI-compatible endpoint
  MODEL_NAME                                    -> the model id to call

Two wire formats cover everything we need: OpenAI chat-completions (free dev
models through OpenRouter or Groq, Gemini through its compatibility layer, and
the google-cloud route for non-Claude models) and Anthropic Messages (for the
paid cross-model gate). urllib only, so there is nothing to install.

Note on Opus 5.5: the sponsored route rejects temperature, top_p, top_k and a
forced tool choice, so none of those are ever sent.
"""
import json, os, time, urllib.error, urllib.request

TIMEOUT = int(os.environ.get("PLE_HTTP_TIMEOUT", "300"))
RETRIES = int(os.environ.get("PLE_HTTP_RETRIES", "5"))

# Rate limiting. Run 28 died at step 26 of 100 after 120 seconds on
# "HTTP 429: You exceeded your current quota": 26 calls in 120 s is ~13/min,
# right at the free tier's 15 RPM ceiling. The old backoff was
# min(2**attempt, 30) over 5 attempts - 31 seconds in total, which gives up
# INSIDE the 60-second window a per-minute quota needs to clear.
#
# Two separate mechanisms now:
#   PLE_RATE_RPM  paces outgoing calls so the quota is not hit in the first
#                 place (0 = unpaced, the right setting for a paid endpoint).
#   QUOTA_*       waits out a 429 properly when one happens anyway.
RATE_RPM = float(os.environ.get("PLE_RATE_RPM", "0") or 0)
QUOTA_RETRIES = int(os.environ.get("PLE_QUOTA_RETRIES", "4"))
QUOTA_WAIT = float(os.environ.get("PLE_QUOTA_WAIT", "65"))
# Total time this process may spend waiting on quota before concluding the
# limit is daily rather than per-minute. A per-minute quota clears in about a
# minute; a daily one never will, and burning the agent budget on it is worse
# than failing with a clear message.
QUOTA_BUDGET = float(os.environ.get("PLE_QUOTA_BUDGET", "900"))

_last_call = [0.0]      # monotonic time of the previous request
_quota_spent = [0.0]    # seconds this process has slept on 429s


def _pace():
    """Space requests so we stay under RATE_RPM."""
    if RATE_RPM <= 0:
        return
    gap = 60.0 / RATE_RPM
    wait = _last_call[0] + gap - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    _last_call[0] = time.monotonic()


def _retry_after(e, default):
    """Seconds to wait, honouring a Retry-After header when the server sends one."""
    try:
        raw = e.headers.get("Retry-After") if getattr(e, "headers", None) else None
    except Exception:
        raw = None
    if raw:
        try:
            return max(1.0, min(float(str(raw).strip()), 300.0))
        except (TypeError, ValueError):
            pass
    return default


class ModelError(RuntimeError):
    pass


def _post(url, headers, payload):
    body = json.dumps(payload).encode()
    last = None
    attempt = quota_hits = 0
    while attempt < RETRIES:
        _pace()
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                return json.loads(r.read().decode("utf8", "replace"))
        except urllib.error.HTTPError as e:
            detail = e.read()[:600].decode("utf8", "replace")
            last = f"HTTP {e.code}: {detail}"
            if e.code == 429:
                # A quota 429 is not an ordinary transient error: it needs the
                # window to roll over, and it does not consume a normal retry.
                quota_hits += 1
                if quota_hits > QUOTA_RETRIES:
                    raise ModelError(
                        f"quota exhausted after {quota_hits} waits "
                        f"({_quota_spent[0]:.0f}s slept): {last}") from None
                delay = _retry_after(e, QUOTA_WAIT)
                if _quota_spent[0] + delay > QUOTA_BUDGET:
                    raise ModelError(
                        f"quota budget of {QUOTA_BUDGET:.0f}s exhausted - the limit "
                        f"looks daily rather than per-minute, so waiting will not "
                        f"clear it: {last}") from None
                _quota_spent[0] += delay
                time.sleep(delay)
                continue
            # 5xx is worth waiting out; any other 4xx is our bug
            if e.code < 500:
                raise ModelError(last) from None
        except Exception as e:                       # network blip
            last = f"{type(e).__name__}: {e}"
        time.sleep(min(2 ** attempt, 30))
        attempt += 1
    raise ModelError(f"gave up after {RETRIES} attempts: {last}")


def _tools_openai(tools):
    return [{"type": "function",
             "function": {"name": t["name"], "description": t["description"],
                          "parameters": t["schema"]}} for t in tools]


def _tools_anthropic(tools):
    return [{"name": t["name"], "description": t["description"],
             "input_schema": t["schema"]} for t in tools]


def _as_parts(content):
    """Wire-shaped content as a list of blocks, whatever form it arrived in."""
    if isinstance(content, (list, tuple)):
        return list(content)
    return [{"type": "text", "text": str(content)}]


def _merge_anthropic(messages):
    """Non-system messages, with consecutive same-role turns folded together.

    The harness adds two user turns in a row on the first step (the brief, then
    the retrieval shortlist), and every tool result is another user turn. The
    Messages API is built around alternating turns, so fold runs of one role
    into a single message rather than depend on the server to do it. Two plain
    strings join as text; anything carrying an image joins as block lists.
    """
    conv = []
    for m in messages:
        if m["role"] == "system":
            continue
        role = "assistant" if m["role"] == "assistant" else "user"
        if conv and conv[-1]["role"] == role:
            prev, cur = conv[-1]["content"], m["content"]
            if isinstance(prev, str) and isinstance(cur, str):
                conv[-1]["content"] = prev + "\n\n" + cur
            else:
                conv[-1]["content"] = _as_parts(prev) + _as_parts(cur)
            # A merged turn is cached if either half asked to be: the mark has
            # to land on the last block of whatever ends up being sent.
            conv[-1]["cache"] = bool(conv[-1].get("cache") or m.get("cache"))
        else:
            conv.append({"role": role, "content": m["content"],
                         "cache": bool(m.get("cache"))})
    # The first turn must be the user's. Our construction always starts with
    # one, but a run must never die at step 1 over message shape again.
    if conv and conv[0]["role"] != "user":
        conv.insert(0, {"role": "user", "content": "Continue the task."})
    # Turn the flag into the wire form: cache_control goes on the LAST content
    # block of the marked message, and the cached prefix is everything up to
    # and including it. A string has to become a block list to carry it.
    out = []
    for m in conv:
        if not m.pop("cache", False):
            m.pop("cache", None)
            out.append(m)
            continue
        parts = _as_parts(m["content"])
        if not parts:
            out.append({"role": m["role"], "content": m["content"]})
            continue
        parts = list(parts)
        parts[-1] = dict(parts[-1])
        parts[-1]["cache_control"] = {"type": "ephemeral"}
        out.append({"role": m["role"], "content": parts})
    return out


def _openai_messages(messages):
    """OpenAI-shaped messages: one system message, and no fields of our own.

    The fixed brief rides in a second system entry with a `cache` flag for the
    Anthropic branch. An OpenAI-compatible endpoint has no such field and may
    reject an unknown key outright, so the two system entries are joined and
    the flag is dropped. Caching on that path, where it exists at all, is
    applied by the provider rather than requested by us.
    """
    head, rest = [], []
    for m in messages:
        if m["role"] == "system":
            text = m.get("content")
            if isinstance(text, str) and text.strip():
                head.append(text)
        else:
            rest.append({"role": m["role"], "content": m["content"]})
    out = []
    if head:
        out.append({"role": "system", "content": "\n\n".join(head)})
    return out + rest


class Client:
    def _parts(self, content):
        """Leave plain text alone; convert image parts for this wire format."""
        if isinstance(content, str) or not isinstance(content, (list, tuple)):
            return content
        out = []
        for part in content:
            if not isinstance(part, dict):
                out.append({"type": "text", "text": str(part)})
            elif part.get("type") == "image":
                b64, mt = part.get("b64", ""), part.get("media_type", "image/png")
                if self.flavour == "anthropic":
                    out.append({"type": "image", "source": {
                        "type": "base64", "media_type": mt, "data": b64}})
                else:
                    out.append({"type": "image_url", "image_url": {
                        "url": f"data:{mt};base64,{b64}"}})
            else:
                out.append({"type": "text", "text": str(part.get("text", ""))})
        return out

    def __init__(self):
        self.model = os.environ.get("MODEL_NAME", "")
        if os.environ.get("ANTHROPIC_BASE_URL"):
            self.flavour = "anthropic"
            self.url = os.environ["ANTHROPIC_BASE_URL"].rstrip("/") + "/v1/messages"
            self.headers = {"content-type": "application/json",
                            "anthropic-version": "2023-06-01",
                            "x-api-key": os.environ.get("ANTHROPIC_API_KEY", "")}
        else:
            self.flavour = "openai"
            base = (os.environ.get("MODEL_BASE_URL")
                    or os.environ.get("GOOGLE_GEMINI_BASE_URL", "")).rstrip("/")
            if not base:
                raise ModelError("no model endpoint in the environment "
                                 "(MODEL_BASE_URL / ANTHROPIC_BASE_URL / GOOGLE_GEMINI_BASE_URL)")
            if not base.endswith("/chat/completions"):
                base = base + ("" if base.endswith(("/v1", "/openai")) else "/v1") + "/chat/completions"
            self.url = base
            # Both keys can be present at once (the workflow passes an AI Studio
            # key and an Anthropic key), so pick by endpoint, never by priority.
            if "api.anthropic.com" in base:
                key = (os.environ.get("ANTHROPIC_API_KEY")
                       or os.environ.get("MODEL_API_KEY", ""))
            else:
                key = (os.environ.get("MODEL_API_KEY")
                       or os.environ.get("GEMINI_API_KEY", ""))
            self.headers = {"content-type": "application/json",
                            "authorization": f"Bearer {key}"}

    def chat(self, messages, tools, max_tokens=8192):
        """Returns {text, tool_calls:[{id,name,args}], usage:{in,out}}.

        A message's content is normally a string. It may instead be a list of
        parts, each {"type": "text", "text": ...} or {"type": "image",
        "media_type": ..., "b64": ...}, which _parts translates into whichever
        wire format this endpoint speaks.
        """
        messages = [dict(m, content=self._parts(m["content"])) for m in messages]
        if self.flavour == "anthropic":
            # System goes as blocks so the fixed one can carry a cache
            # breakpoint. The cache covers tools, then system, then messages up
            # to the mark, so tools and both system blocks are cached together:
            # measured at about 6,300 tokens per call, re-read at a tenth of
            # input price (a twentieth on Opus 5.5) instead of paid in full.
            # A prompt shorter than 512 tokens is simply not cached and no
            # error is returned, so the mark is always safe to send.
            system = []
            for m in messages:
                if m["role"] != "system" or not str(m.get("content") or "").strip():
                    continue
                block = {"type": "text", "text": m["content"]}
                if m.get("cache"):
                    block["cache_control"] = {"type": "ephemeral"}
                system.append(block)
            conv = _merge_anthropic(messages)
            data = _post(self.url, self.headers,
                         {"model": self.model, "max_tokens": max_tokens,
                          "system": system, "messages": conv,
                          "tools": _tools_anthropic(tools)})
            text, calls = "", []
            for block in data.get("content") or []:
                if block.get("type") == "text":
                    text += block.get("text", "")
                elif block.get("type") == "tool_use":
                    calls.append({"id": block.get("id", ""), "name": block.get("name", ""),
                                  "args": block.get("input") or {}})
            u = data.get("usage") or {}
            return {"text": text, "tool_calls": calls,
                    "meta": {"finish_reason": data.get("stop_reason")},
                    "usage": {"in": u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0),
                              "out": u.get("output_tokens", 0),
                              "cache_read": u.get("cache_read_input_tokens", 0)}}

        data = _post(self.url, self.headers,
                     {"model": self.model, "max_tokens": max_tokens,
                      "messages": _openai_messages(messages),
                      "tools": _tools_openai(tools)})
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        meta = {"finish_reason": choice.get("finish_reason"),
                "message_keys": sorted(msg.keys()),
                "n_choices": len(data.get("choices") or []),
                "top_keys": sorted(data.keys())}
        calls = []
        for tc in (msg.get("tool_calls") or []):
            fn = tc.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                args = {"_raw": fn.get("arguments")}
            calls.append({"id": tc.get("id", ""), "name": fn.get("name", ""), "args": args})
        u = data.get("usage") or {}
        return {"text": msg.get("content") or "", "tool_calls": calls, "meta": meta,
                "usage": {"in": u.get("prompt_tokens", 0), "out": u.get("completion_tokens", 0),
                          "cache_read": ((u.get("prompt_tokens_details") or {})
                                         .get("cached_tokens", 0))}}


TOOLS = [
    {"name": "bash", "description": "Run a bash command in the task container.",
     "schema": {"type": "object", "properties": {
         "command": {"type": "string", "description": "the command to run"}},
         "required": ["command"]}},
    {"name": "outline", "description":
        "List what is inside a document and where: pages of a PDF with their "
        "sheet or section titles, the worksheets of a spreadsheet, the headings "
        "of a Word file. Cheap, and indexed once per file. Sections that look "
        "like they answer one of the brief's requirements are marked. Use this "
        "BEFORE reading a long document, then read_section the part you want - "
        "do not guess line numbers with sed.",
     "schema": {"type": "object", "properties": {
         "path": {"type": "string"}}, "required": ["path"]}},
    {"name": "read_section", "description":
        "Read one section of a document by the id outline gave it, for example "
        "'p7' for page 7 or 'sh2' for the second worksheet. Returns that "
        "section whole. Asking for the same section repeatedly returns a "
        "pointer instead of the text, so record what you find as you go.",
     "schema": {"type": "object", "properties": {
         "path": {"type": "string"},
         "section": {"type": "string", "description": "the id from outline"}},
         "required": ["path", "section"]}},
    {"name": "read_file", "description": "Read a text file from the task container.",
     "schema": {"type": "object", "properties": {
         "path": {"type": "string"}}, "required": ["path"]}},
    {"name": "write_file", "description": "Write a text file in the task container.",
     "schema": {"type": "object", "properties": {
         "path": {"type": "string"}, "content": {"type": "string"}},
         "required": ["path", "content"]}},
    {"name": "write_document", "description":
        "Write the actual deliverable. Give the whole document as markdown and the "
        "harness builds the real .docx, .xlsx, .pdf, .md or .txt at that path. Use "
        "this instead of scripting python-docx or openpyxl. Markdown pipe tables "
        "become real worksheet rows in an .xlsx, one sheet per table. Write the "
        "complete document, not a fragment - every call replaces the whole file.",
     "schema": {"type": "object", "properties": {
         "path": {"type": "string", "description": "the deliverable path from your contract"},
         "markdown": {"type": "string", "description": "the entire document"}},
         "required": ["path", "markdown"]}},
    {"name": "look_at_page", "description":
        "Render one page of a PDF or Office document and look at it. For scans "
        "and drawings, where extracting text returns nothing useful because the "
        "information is in the geometry. Budgeted: a few pages per task.",
     "schema": {"type": "object", "properties": {
         "path": {"type": "string"},
         "page": {"type": "integer", "description": "1-based page number"}},
         "required": ["path"]}},
    {"name": "http", "description":
        "Call one of the task's app servers (issue tracker, wiki, mail, file store) "
        "listed under app server in your working state. Use it to read project data "
        "that is not in the files, and to make changes the brief asks for, such as "
        "raising a tracker item - app state is part of the graded deliverable.",
     "schema": {"type": "object", "properties": {
         "url": {"type": "string"}, "method": {"type": "string"},
         "body": {"type": "string"}, "content_type": {"type": "string"}},
         "required": ["url"]}},
    {"name": "record", "description":
        "Record evidence, a constraint, a decision or a check in the working state. "
        "Constraints are frozen once recorded: to change a design, change a decision, "
        "never a constraint.",
     "schema": {"type": "object", "properties": {
         "kind": {"type": "string", "enum": ["fact", "constraint", "decision", "check", "note"]},
         "name": {"type": "string"}, "value": {"type": "string"},
         "unit": {"type": "string"}, "source": {"type": "string"},
         "hard": {"type": "boolean"}, "slack": {"type": "string"}},
         "required": ["kind", "name"]}},
    {"name": "done", "description":
        "Finish. Only call this after the conformance gate passes.",
     "schema": {"type": "object", "properties": {
         "summary": {"type": "string"}}, "required": ["summary"]}},
]

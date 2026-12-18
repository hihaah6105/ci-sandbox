"""
state.py - The bounded working state that replaces the raw transcript.

This is the research claim, so it is built as a switch rather than a belief:
  PLE_STATE_MODE=transcript   resend the whole conversation (the baseline)
  PLE_STATE_MODE=bounded      resend a fixed-size state plus recent turns
Flipping that one variable is the whole A/B.

Measured motivation, from the baseline archive: completion tokens were 1.5% of
all tokens, 97% of prompt tokens were cached re-reads, and only 0.3% of
observation bytes were ever read twice - so the transcript carries each file
forever while the agent uses it once. Modelling a fixed state at 8k tokens put
the 29-task total at 23.6M tokens against 235M, about 10x.

Nothing here calls a model. est_tokens() is chars/4, the same estimator used to
produce those numbers, so the logged figures are comparable.
"""
import json, os

MODE = os.environ.get("PLE_STATE_MODE", "bounded").strip().lower()
STATE_TOKEN_CAP = int(os.environ.get("PLE_STATE_CAP", "8000"))
RECENT_TURNS = int(os.environ.get("PLE_RECENT_TURNS", "6"))
OBS_CLIP = int(os.environ.get("PLE_OBS_CLIP", "4000"))     # chars kept per observation
CACHE_GRID = int(os.environ.get("PLE_CACHE_GRID", "20"))   # turns between fixed cache marks
TAIL_CAP = int(os.environ.get("PLE_TAIL_CAP", "2500"))     # state digest sent at the tail


def est_tokens(text):
    return int(len(text) / 4)


def _blocks(text, size=400):
    """Split on line boundaries into blocks of roughly `size` characters."""
    out, cur, n = [], [], 0
    for line in text.splitlines(True):
        cur.append(line)
        n += len(line)
        if n >= size:
            out.append("".join(cur))
            cur, n = [], 0
    if cur:
        out.append("".join(cur))
    return out


def clip(text, limit=OBS_CLIP, terms=None):
    """Trim an observation to `limit` characters, keeping what was asked for.

    The first version kept the head and the tail and threw away the middle,
    with a comment claiming the middle is rarely load-bearing. For engineering
    documents that is backwards: the tables, the numbered conditions and the
    governing values live in the middle. Run 11 spent roughly 24 of its 41
    steps re-extracting the same PDFs at shifting line ranges, hunting for a
    middle that this function had discarded.

    With the brief's requirement terms in hand, blocks that mention them are
    kept and the rest is dropped, with a marker saying how much is missing so
    the agent knows to ask for a section rather than assume it has everything.
    Without terms it falls back to head-and-tail, which is still better than
    the head alone.
    """
    text = text if isinstance(text, str) else str(text)
    if len(text) <= limit:
        return text
    head_room = max(400, int(limit * 0.2))
    head = text[:head_room]
    if not terms:
        tail = int((limit - head_room) * 0.4)
        mid = limit - head_room - tail
        return (head + text[head_room:head_room + mid]
                + f"\n...[{len(text) - limit} characters not shown]...\n"
                + text[-tail:])

    blocks = _blocks(text[head_room:])
    scored = []
    for i, b in enumerate(blocks):
        low = b.lower()
        score = sum(w for t, w in terms.items() if t in low)
        scored.append((score, i, b))
    keep, used = set(), len(head)
    for score, i, b in sorted(scored, key=lambda r: (-r[0], r[1])):
        if score <= 0 or used + len(b) > limit:
            continue
        keep.add(i)
        used += len(b)
    out, dropped = [head], 0
    for i, b in enumerate(blocks):
        if i in keep:
            if dropped:
                out.append(f"\n...[{dropped} characters not shown; "
                           "read_section for the whole part]...\n")
                dropped = 0
            out.append(b)
        else:
            dropped += len(b)
    if dropped:
        out.append(f"\n...[{dropped} characters not shown; "
                   "read_section for the whole part]...\n")
    return "".join(out)


class State:
    """The five tables. Bounded by construction: rows are capped, not appended forever."""

    MAX = {"files": 120, "facts": 150, "constraints": 60, "decisions": 120, "checks": 60}

    def __init__(self, contract):
        self.contract = contract
        self.files = []        # (path, one-line note) - the document map
        self.facts = []        # (quantity, value, unit, source) - evidence
        self.constraints = []  # (name, limit, unit, hard/soft, source)
        self.decisions = []    # (item, choice, slack_note)
        self.checks = []       # (what, result)
        self.notes = []        # free-form, last few only

    def _add(self, bucket, row):
        rows = getattr(self, bucket)
        if row in rows:
            return
        rows.append(row)
        cap = self.MAX[bucket]
        if len(rows) > cap:
            del rows[: len(rows) - cap]

    def note_file(self, path, note=""):   self._add("files", (path, note[:100]))
    def add_fact(self, q, v, u, src):     self._add("facts", (q[:60], str(v)[:40], u[:16], src[:90]))
    def add_constraint(self, n, lim, u, hard, src):
        self._add("constraints", (n[:60], str(lim)[:30], u[:16], "hard" if hard else "soft", src[:90]))
    def add_decision(self, item, choice, slack=""):
        self._add("decisions", (item[:60], str(choice)[:60], str(slack)[:40]))
    def add_check(self, what, result):    self._add("checks", (what[:80], str(result)[:80]))

    def add_note(self, text):
        self.notes.append(str(text)[:300])
        del self.notes[:-8]

    def contract_text(self):
        """Just the contract: static for the whole run, so it can be cached.

        In transcript mode the state block is never sent as a turn, and this
        was the only place the deliverable paths appeared - so the model would
        never have been told what file to write. It now rides in the cached
        system block instead, where it belongs: it never changes.
        """
        c = self.contract
        parts = ["## Deliverable contract (fixed - do not change)"]
        for p_ in (c.get("deliverables") or []):
            parts.append(f"- MUST EXIST: {p_}")
        for m in (c.get("zip_members") or []):
            line = f"- archive member: {m['name']}"
            if m.get("note"):
                line += f" - {m['note']}"
            parts.append(line)
            # The brief's own column list, carried into the cached block so the
            # schema is in front of the agent at every step. Without it the
            # agent re-derived the schema each time it wrote a member, and run
            # 25 produced a one-row schedule.csv against a brief asking for one
            # row per activity.
            if m.get("columns"):
                parts.append(f"    columns: {', '.join(m['columns'])}")
        for a in (self.contract.get("app_servers") or []):
            # Discovered once at step 0 and static thereafter, so this belongs in
            # the cached block: the Evidence table clips a fact's detail to a few
            # characters, which turned "tools: search_email, get_message" into
            # "tools: search_em".
            line = f"- app server {a.get('name')} at {a.get('url')}"
            if a.get("tools"):
                line += "\n    call these with the http tool (JSON-RPC tools/call): " \
                        + ", ".join(a["tools"])
            parts.append(line)
        for sheet, cols in (c.get("sheets") or {}).items():
            parts.append(f"- sheet {sheet}: {', '.join(cols)}")
        for layer in (c.get("cad_layers") or []):
            parts.append(f"- CAD layer: {layer}")
        return "\n".join(parts)

    def render_tables(self, cap=None):
        """The moving tables only, no contract. The tail of a transcript call.

        Kept much smaller than the bounded state block, because in transcript
        mode every one of these rows is already in the conversation as the
        tool result that produced it. This is a digest, not the record.
        """
        return self.render(cap=cap, contract=False)

    def render(self, cap=None, contract=True):
        """Compact text form of the state, trimmed to the token cap."""
        cap = STATE_TOKEN_CAP if cap is None else cap
        c = self.contract
        parts = [self.contract_text()] if contract else []
        def table(title, rows, fmt):
            if not rows:
                return
            parts.append(f"\n## {title} ({len(rows)})")
            parts.extend(fmt(r) for r in rows)

        table("Files seen", self.files, lambda r: f"- {r[0]}" + (f" - {r[1]}" if r[1] else ""))
        table("Evidence", self.facts, lambda r: f"- {r[0]} = {r[1]} {r[2]}  [{r[3]}]")
        table("Constraints (frozen once set)", self.constraints,
              lambda r: f"- {r[0]} {r[1]} {r[2]} ({r[3]})  [{r[4]}]")
        table("Decisions", self.decisions,
              lambda r: f"- {r[0]}: {r[1]}" + (f"  slack {r[2]}" if r[2] else ""))
        table("Checks run", self.checks, lambda r: f"- {r[0]} -> {r[1]}")
        if self.notes:
            parts.append("\n## Recent notes")
            parts.extend(f"- {n}" for n in self.notes)

        text = "\n".join(parts)
        if est_tokens(text) <= cap:
            return text
        # Trim from the least load-bearing end: notes, then files, then evidence.
        keep = text
        for bucket in ("Recent notes", "Files seen", "Evidence", "Checks run"):
            marker = f"\n## {bucket}"
            if marker in keep and est_tokens(keep) > cap:
                keep = keep.split(marker)[0] + f"\n[{bucket} trimmed to fit the state budget]"
        return keep[: cap * 4]


IMAGE_TOKEN_COST = int(os.environ.get("PLE_IMAGE_TOKENS", "1500"))


def _has_image(content):
    return isinstance(content, list) and any(
        isinstance(p, dict) and p.get("type") == "image" for p in content)


def _already_sent(parts):
    return all(p.get("_sent") for p in parts
               if isinstance(p, dict) and p.get("type") == "image")


def _mark_sent(parts):
    for p in parts:
        if isinstance(p, dict) and p.get("type") == "image":
            p["_sent"] = True
    return parts


def _drop_images(parts):
    out = []
    for part in parts:
        if isinstance(part, dict) and part.get("type") == "image":
            out.append({"type": "text", "text": "[page image seen earlier, omitted here]"})
        else:
            out.append(part)
    return out


def _redact(msgs):
    """A copy with image payloads replaced by their approximate token cost, so
    the prompt estimate is not dominated by base64 that is not billed as text."""
    out = []
    for m in msgs:
        c = m.get("content")
        if isinstance(c, list):
            c = [({"type": "text", "text": "x" * (IMAGE_TOKEN_COST * 4)}
                  if isinstance(p, dict) and p.get("type") == "image" else p) for p in c]
        out.append({"role": m.get("role"), "content": c})
    return out


class Conversation:
    """Builds the message list for each model call, in either mode."""

    def __init__(self, system, state, fixed=""):
        self.system, self.state = system, state
        self.fixed = fixed or ""   # brief + requirements; never scrolls, cached
        self.turns = []            # (role, content) in order
        self.peak_tokens = 0
        self.total_prompt_estimate = 0

    MAX_TURNS_KEPT = 60     # bounded in memory too, not just on the wire

    def add(self, role, content):
        # Content may be a list of parts when it carries a page image; only
        # plain text gets stringified.
        self.turns.append((role, content if isinstance(content, list) else str(content)))
        if MODE != "transcript" and len(self.turns) > self.MAX_TURNS_KEPT:
            del self.turns[: len(self.turns) - self.MAX_TURNS_KEPT]

    def ledger(self, text):
        """The live requirements table, re-sent at the end of every call.

        It rides at the END of the message list, never the start. Anything
        placed before the turns would change on every call and break the cache
        prefix for everything after it - which is exactly the mistake the
        bounded mode made with its state block. At the end it costs one cache
        miss on the tail and keeps the whole history cached.
        """
        self._ledger = text or ""

    _ledger = ""

    def messages(self):
        if MODE == "transcript":
            body = list(self.turns)
        else:
            recent = self.turns[-(RECENT_TURNS * 2):]
            body = [("user", self.state.render())] + recent
        # An image is sent exactly once, on the call right after it was
        # rendered. Keeping it for the whole six-turn window re-sent the same
        # page twelve times, which the cost test caught; by then the model has
        # described what it saw and that description is in the state.
        # The brief and the frozen requirements ride in a second system block,
        # not as conversation turns. Two reasons, both learned the hard way.
        #
        # Correctness: as turns they scrolled out of the window after about six
        # exchanges, taking the deliverable schema with them. Run 13 then ran
        # `cat task.md` thirteen times trying to get it back, and still filed a
        # deliverable missing most of its columns.
        #
        # Caching: the cache covers tools, then system, then messages, up to
        # the marked block. A pinned *user* message would be merged with the
        # volatile state block by _merge_anthropic and the breakpoint would
        # land after changing content, caching nothing. A system block is a
        # separate field and caches cleanly.
        msgs = [{"role": "system", "content": self.system}]
        if self.fixed:
            msgs.append({"role": "system", "content": self.fixed, "cache": True})
        for role, content in body:
            if _has_image(content):
                content = _drop_images(content) if _already_sent(content) else _mark_sent(content)
            msgs.append({"role": "user" if role not in ("assistant",) else "assistant",
                         "content": content})
        if self._ledger:
            msgs.append({"role": "user", "content": self._ledger})

        # Rolling cache breakpoints. The cache matches an exact prefix, so in
        # transcript mode - where the history only ever grows - marking the end
        # of this call's history means the next call reads all of it back at a
        # twentieth of input price and pays the write only on the new turn.
        #
        # This is why bounded mode cached 26% of 1.16M tokens on run 16: every
        # dropped turn changed the prefix and invalidated everything after the
        # system block. Append-only is not just better for the model, it is
        # cheaper per token.
        #
        # Two rolling marks, not one: the default TTL is five minutes and a
        # slow step can expire the newest mark, so an older one further back
        # still saves most of the prefix. With the system mark that is three,
        # inside the limit of four.
        if MODE == "transcript":
            spots = [i for i, m in enumerate(msgs) if m["role"] != "system"]
            marks = set()
            if len(spots) >= 2:
                marks.add(spots[-2])
            # The older mark sits on a fixed grid rather than at the midpoint.
            # A midpoint moves one turn per step, and a mark in a new place is
            # a new cache entry to write; on the grid it stays put for twenty
            # steps, so it is written once and read nineteen times.
            anchor = ((len(spots) - 2) // CACHE_GRID) * CACHE_GRID
            if anchor >= CACHE_GRID:
                marks.add(spots[anchor])
            for i in marks:
                msgs[i] = dict(msgs[i], cache=True)

        n = est_tokens(json.dumps(_redact(msgs)))
        self.peak_tokens = max(self.peak_tokens, n)
        self.total_prompt_estimate += n
        return msgs

    def stats(self):
        return {"mode": MODE, "turns": len(self.turns), "peak_prompt_tokens": self.peak_tokens,
                "ledger_chars": len(self._ledger),
                "cumulative_prompt_tokens_estimate": self.total_prompt_estimate,
                "state_cap": STATE_TOKEN_CAP}

"""
needs.py - What the brief asks for, worked out before anything is read.

One structure drives three things that were previously unrelated:

  1. which documents to open first      (each requirement's terms score files)
  2. where to read inside a document    (the same terms score sections)
  3. when the work is finished          (every requirement answered, or
                                         explicitly recorded as undeterminable)

The briefs are written as a colleague talking. They ask for things in two
shapes, and both are picked up here:

  - a question handed over: "Tell me whether we can answer G-4 with what's on
    the sheet today", "say what has to be produced before the excavation can
    start", "where the overflow ends up once it leaves the berm"
  - an instruction to produce something: "Set out the basis you applied",
    "Give the register response you would record"

Nothing here knows any answer. It knows what was asked.
"""
from __future__ import annotations

import re

# Clause openers that hand over a question or demand a statement. Ordered
# longest-first so "tell me whether" wins over "whether".
# Two tiers, because the first attempt over-fired badly. A bare "what" or
# "where" matches almost any sentence of a brief written as prose: on the 29
# dev briefs that version hit the 12-requirement cap on 12 of them and still
# missed one of the four questions in emergency-spillway-check.
#
# STRONG openers hand over a question or demand a statement on their own.
STRONG = (
    "tell me", "tell us", "let me know", "i need to know", "i need a",
    "i want to know", "we need to know", "confirm", "set out", "spell out",
    "lay out", "say", "state", "give me", "give the", "give us", "identify",
    "determine", "recommend", "advise", "assess", "evaluate", "verify",
    "check", "address", "explain", "describe", "list", "provide",
    "answer", "settle", "work out", "establish", "decide", "flag",
    "reconcile", "quantify", "calculate", "compute", "size", "document",
)
# WH openers only count inside a sentence that already carries a strong
# opener, so "and whether the revisions trigger an amendment" is picked up as
# its own requirement while "what's on the sheet today" buried in a narrative
# sentence is not.
WH = ("whether", "what", "which", "where", "how", "why", "if")

# Openers that are about packaging the answer, not about engineering content.
# "Save it as X.docx" is the contract's job, not a requirement to answer.
HOUSEKEEPING = re.compile(
    r"\b(save (it|them|this|the|your)|write (it|them) to|put it in|name the file|"
    r"file name|save as|commit to one disposition|work to professional|"
    r"do not round|put units on|no verifier|graded offline|frozen verifier|"
    r"only checks you can run|submit your best|creating that directory|"
    r"what gets reviewed|files you copy|write a first complete version|"
    r"iterate on it in place|rewriting the zip|the grader will|optional side "
    r"file|remain exactly as stated|diagnostics only|runtime limit|score "
    r"formula|your final message|under `output/`|in this workspace)", re.I)

# Generic engineering-document vocabulary: where a constraint usually lives.
# These are properties of engineering documents in general, not of these 29
# tasks. A section whose heading carries one of these is more likely to hold a
# limit, an allowable, or a governing requirement than a section that does not.
# Kept deliberately small, and weighted only as a tie-breaker, because a long
# hand-written domain table is how a retrieval scheme gets fitted to the dev
# set and then fails on the hidden one.
CONSTRAINT_WORDS = (
    "criteria", "requirement", "requirements", "allowable", "limit", "limits",
    "minimum", "maximum", "design basis", "basis of design", "assumption",
    "assumptions", "recommendation", "recommendations", "conclusion",
    "conclusions", "notes", "general notes", "schedule", "legend", "summary",
    "specification", "spec", "standard", "code", "governing", "acceptance",
    "tolerance", "capacity", "rating", "factor of safety", "load", "loading",
)

_SENT = re.compile(r"(?<=[.!?])\s+")
# Split a sentence into the clauses that each carry their own ask.
# Split before the WH word, never through it: an earlier version consumed the
# "whether" and the clause after it stopped looking like a question at all,
# which silently dropped "whether the revisions trigger an amendment to the
# accepted master study" - one of the four things emergency-spillway-check
# actually asks.
_SPLIT = re.compile(
    r";\s*|,?\s+and\s+(?=whether\s|what\s|where\s|which\s|how\s|why\s)"
    r"|,\s+(?=whether\s|what\s|where\s|which\s|how\s|why\s)"
    r"|,?\s+and\s+(?=say\s|tell\s|give\s|set out\s|state\s|confirm\s)"
    r"|,\s+and\s+")
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9\-/+.]{1,}")

STOP = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "at",
    "by", "from", "it", "its", "this", "that", "these", "those", "is", "are",
    "was", "were", "be", "been", "has", "have", "had", "do", "does", "did",
    "can", "could", "will", "would", "should", "may", "might", "must", "me",
    "my", "we", "our", "you", "your", "i", "if", "then", "than", "as", "but",
    "not", "no", "any", "all", "one", "out", "up", "so", "what", "which",
    "where", "how", "why", "whether", "when", "who", "tell", "say", "give",
    "need", "know", "put", "work", "set", "them", "they", "their", "there",
    "once", "before", "after", "about", "into", "over", "under", "today",
    "rather", "each", "every", "both", "also", "just", "still", "like",
}

# A token that looks like a drawing number, comment id, permit or item code.
CODE = re.compile(r"^(?=.*\d)[A-Za-z]{0,4}[-/]?\d[A-Za-z0-9\-/.]*$")

# 12 capped 4 of the 29 dev briefs, which silently dropped asks the brief
# really makes. Twenty costs about 700 tokens, and those tokens are in the
# cached prefix, so they are paid for once per task.
MAX_REQUIREMENTS = 20


def _clean(s):
    return re.sub(r"\s+", " ", s or "").strip(" ,;.")


def terms_of(text):
    """Matching tokens for one requirement, strongest first.

    A code like G-4 or C-9 identifies the exact thing being asked about and is
    worth far more than a common noun, which is why retrieval already weights
    codes at 6.0. The same weighting is reused here so one requirement can
    score a file and a section with the same vocabulary.
    """
    out = {}
    for w in _WORD.findall(text or ""):
        low = w.lower().strip(".")
        if len(low) < 3 or low in STOP:
            continue
        out[low] = 6.0 if CODE.match(w) else (3.0 if w[:1].isupper() else 1.0)
    # Codes are often written with a digit the word regex splits off.
    for m in re.finditer(r"\b[A-Za-z]{1,4}-\d{1,3}[A-Za-z]?\b", text or ""):
        out[m.group(0).lower()] = 6.0
    return out


def _strong(text):
    low = (text or "").lower()
    return any(re.search(r"(^|[^a-z])" + re.escape(a) + r"\b", low) for a in STRONG)


def _is_ask(clause, sentence_has_strong):
    low = clause.lower().lstrip()
    if _strong(low):
        return True
    # A WH clause counts only as a continuation of a sentence that asked.
    return sentence_has_strong and any(
        low.startswith(w + " ") or low.startswith(w + "'") for w in WH)


def parse(brief):
    """Requirements in the order the brief raises them.

    Each is {"id", "text", "terms", "constraint"}. `constraint` marks a
    requirement that reads like it needs a limit or a criterion rather than a
    narrative answer, which is the kind most likely to live in a document's
    criteria or notes section.
    """
    brief = brief or ""
    reqs, seen = [], set()
    for sentence in _SENT.split(brief):
        s = _clean(sentence)
        if not s or HOUSEKEEPING.search(s):
            continue
        parts = [_clean(c) for c in _SPLIT.split(s)]
        parts = [c for c in parts if len(c) > 12]
        has_strong = _strong(s)
        for clause in (parts or [s]):
            if not _is_ask(clause, has_strong):
                continue
            key = clause.lower()[:70]
            if key in seen:
                continue
            seen.add(key)
            t = terms_of(clause)
            # A clause with one generic term is a fragment, not a requirement:
            # "give the basis", "what it rests on", "what would settle it".
            # Tested against the baseline archive, these three fragments alone
            # caused the completeness check to refuse two known-good
            # deliverables, one of which scored 1.000. They are also useless
            # for ranking - "settle" matches nothing worth reading.
            if len(t) < 2 and not any(CODE.match(x) for x in t):
                continue
            reqs.append({
                "id": f"R{len(reqs) + 1}",
                "text": clause[:220],
                "terms": t,
                "constraint": any(w in clause.lower() for w in CONSTRAINT_WORDS),
            })
            if len(reqs) >= MAX_REQUIREMENTS:
                return reqs
    return reqs


def render(reqs):
    """The requirement list as text for the model's working state."""
    if not reqs:
        return ""
    out = ["## What this brief asks for",
           "(worked out from the brief before anything was read; answer every "
           "one, or record why a record you need does not exist)"]
    for r in reqs:
        line = f"- {r['id']}: {r['text']}"
        if r.get("where"):
            line += f"  [normally found in: {', '.join(r['where'])}]"
        out.append(line)
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Reading the brief with the model, and using the code above as the floor.
#
# Everything above is pattern matching, and it is fitted to the 29 public dev
# briefs. The hidden set is 56 tasks weighted differently by discipline, so
# patterns tuned on English phrasing here are the part most likely not to
# travel. A model reads the brief far better than a regex, and it also knows
# something no word list of mine does: where in an engineering record a given
# value normally lives.
#
# The danger is that the agent ends up writing its own exam. If the model both
# sets the requirements and later judges whether it met them, a lenient list is
# an easy pass - which is how run 11 failed, one level up. Three guards:
#
#   frozen   the list is taken once, before any work, and never revised
#   floor    an explicit ask the parser found is appended if the model missed it
#   fallback malformed or empty output falls back to the parser entirely
# ---------------------------------------------------------------------------

PROMPT = """Read this engineering brief and list what it asks for.

Return ONLY a JSON array, no prose around it. One object per thing the brief
asks you to determine, decide, produce or answer. Merge duplicates. At most
{max} items, ordered as the brief raises them.

Each object:
  "text"  one sentence, in your words, naming exactly what has to be settled
  "terms" 3-8 lowercase search terms that would appear in a record answering
          it - include any drawing number, comment id, permit or item code
          verbatim, and the engineering term even if the brief words it
          loosely (a brief saying "holds up" about a spillway means capacity,
          freeboard, weir, discharge)
  "where" 2-5 lowercase words naming the kind of record or section this is
          normally found in - for example "design criteria", "general notes",
          "calculation sheet", "acceptance letter", "specification",
          "detail", "schedule", "correspondence"

Do not answer any of them. Do not invent requirements the brief does not make.
Housekeeping is not a requirement: where to save the file, formatting, units
conventions, or statements about how the work is graded.

BRIEF:
{brief}
"""

MAX_TERMS = 10


def prompt(brief, max_items=MAX_REQUIREMENTS):
    # No truncation. The 12,000-character cut here was removing part of 6 of
    # the 29 dev briefs before the model ever read them - 42% of
    # heat-rejection-life-cycle-cost - and the deliverable schema usually
    # sits in the back half. The longest brief is 20,879 characters.
    return PROMPT.format(max=max_items, brief=(brief or ""))


def _load_array(text):
    """The JSON array in a model reply, repaired if it was cut off.

    Run 13 fell back to the parser with "the model's list could not be used"
    on a task whose brief raises twelve requirements. A list that long does not
    fit in a small reply budget, and a truncated array is not valid JSON, so
    every requirement the model found was thrown away. Salvaging the complete
    objects keeps the ones it did finish.
    """
    import json
    start = text.find("[")
    if start < 0:
        return []
    body = text[start:]
    end = body.rfind("]")
    if end > 0:
        try:
            got = json.loads(body[:end + 1])
            if isinstance(got, list):
                return got
        except Exception:
            pass
    # Truncated: close the array after the last complete object.
    cut = body.rfind("}")
    while cut > 0:
        try:
            got = json.loads(body[:cut + 1] + "]")
            if isinstance(got, list) and got:
                return got
        except Exception:
            pass
        cut = body.rfind("}", 0, cut)
    return []


def _coerce(obj, n):
    """One model object into our requirement shape, or None."""
    if not isinstance(obj, dict):
        return None
    text = _clean(str(obj.get("text") or ""))[:220]
    if len(text) < 8:
        return None
    raw = obj.get("terms") or []
    if isinstance(raw, str):
        raw = re.split(r"[,;]\s*", raw)
    terms = {}
    for t in list(raw)[:MAX_TERMS]:
        w = _clean(str(t)).lower()
        if len(w) >= 2 and w not in STOP:
            terms[w] = 6.0 if CODE.match(w) else 1.0
    if not terms:
        terms = terms_of(text)
    if not terms:
        return None
    where = obj.get("where") or []
    if isinstance(where, str):
        where = re.split(r"[,;]\s*", where)
    where = [_clean(str(w)).lower() for w in list(where)[:5] if _clean(str(w))]
    return {"id": f"R{n}", "text": text, "terms": terms,
            "where": where,
            "constraint": any(c in (text + " " + " ".join(where)).lower()
                              for c in CONSTRAINT_WORDS),
            "source": "model"}


def _covered(req, adopted):
    """True if some adopted requirement already asks this.

    Compared against the adopted requirement's text as well as its terms. The
    parser's terms are whatever words the brief happened to use ("holds up"),
    while a model's are the engineering ones ("capacity", "freeboard"), so
    term-to-term overlap alone reads two phrasings of one question as two
    questions and bloats the list with near-duplicates.
    """
    mine = set(req["terms"])
    if not mine:
        return True
    codes = {t for t in mine if CODE.match(t)}
    for a in adopted:
        hay = set(a["terms"]) | set(_WORD.findall(a["text"].lower()))
        if codes & hay:
            return True
        if len(mine & hay) / len(mine) >= 0.34:
            return True
    return False


def adopt(raw_text, brief, max_items=MAX_REQUIREMENTS):
    """Model output plus the parser as a floor. Returns (reqs, how)."""
    floor = parse(brief)
    items = []
    text = raw_text if isinstance(raw_text, str) else ""
    data = _load_array(text)
    for obj in (data or [])[:max_items]:
        got = _coerce(obj, len(items) + 1)
        if got:
            items.append(got)
    if not items:
        for r in floor:
            r["where"] = []
            r["source"] = "parser"
        return floor, "parser (the model's list could not be used)"

    added = 0
    for r in floor:
        if len(items) >= max_items:
            break
        if not _covered(r, items):
            r = dict(r, id=f"R{len(items) + 1}", where=[], source="parser-floor")
            items.append(r)
            added += 1
    for i, r in enumerate(items, 1):
        r["id"] = f"R{i}"
    how = f"model ({len(items) - added})"
    if added:
        how += f" + {added} the parser found and the model missed"
    return items, how


def unaddressed(reqs, text):
    """Frozen requirements whose terms appear nowhere in the deliverable.

    Deliberately generous: one matching term is enough. The terms came from the
    model when it read the brief and include drawing numbers, comment ids and
    the engineering word for the thing asked about, so a requirement that has
    genuinely been answered will almost always carry one of them. The point is
    to catch a requirement that was never touched at all - the run-11 failure,
    where the memo simply never did the spillway sizing - not to judge how well
    an answer was written. Judging quality is the grader's job, and a stricter
    rule here would start refusing good work.
    """
    low = (text or "").lower()
    missing = []
    for r in reqs or []:
        terms = list((r.get("terms") or {}))
        # One term is not enough evidence to declare a requirement untouched,
        # whoever supplied it. A model list normally carries three to eight.
        if len(terms) < 2:
            continue
        if not any(t in low for t in terms):
            missing.append(r)
    return missing

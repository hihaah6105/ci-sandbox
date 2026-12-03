"""
retrieval.py - decide what to read first, deterministically, before any model call.

Measured motivation. In run 8 the agent spent all 23 of its steps reading and
never wrote the deliverable. The corpus is large (median 234 file references per
task in the baseline traces, max 527) and most of it is irrelevant or
superseded. But the brief names its own keys: across all 29 dev briefs at least
one brief token appears verbatim in a filename, and a filter built from those
tokens selects a median of 17% of the corpus (range 2-39%). 14% of filenames
carry a status or revision token, which is enough to build a supersession graph.

So: rank the corpus against the brief, mark superseded revisions, and hand the
agent a shortlist with reasons. No model, no network, pure text.

Two deliberate properties:

  * It never returns an empty shortlist. If nothing matches, it falls back to
    recency and folder priors. A triage step that can return "no idea" is a
    triage step the agent will ignore.
  * It never hides a file. Everything is ranked; low scorers are simply last,
    and superseded files are listed WITH the revision that beat them, because
    knowing a superseded document exists is itself evidence.
"""
from __future__ import annotations

import os
import re
from collections import defaultdict

# ---------------------------------------------------------------- extraction

# Project/permit/drawing codes: PXA-2024-0002, EP-25-0418, TM-22-500041, ALN-159.
CODE = re.compile(r"\b[A-Z][A-Z0-9]{1,8}(?:-[A-Z0-9]{2,6}){1,3}\b")
# Sheet and detail references: L-4, C-9, S-101, Detail 3, Sheet A-2.
SHEET = re.compile(r"\b(?:sheet|detail|drawing)?\s?([A-Z]{1,2}-?\d{1,3})\b", re.I)
DATE_SLASH = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b")
DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
DATE_PACKED = re.compile(r"\b(\d{2})(\d{2})(\d{4})\b")          # 12232024
PROPER = re.compile(r"\b[A-Z][a-z]{3,}\b")
# Longest unit first, or kVA is eaten by kV and mm by m. A trailing \b cannot be
# used because "%" is not a word character, so assert "no letter follows" instead.
QUANTITY = re.compile(
    r"\b\d[\d,.]*\s?(?:kVA|kV|kW|MW|MPa|kPa|psf|psi|ksi|kips|kip|L/s|gpm|cfm|"
    r"mm|cm|ft|in|m|A|V|%|days?|weeks?|months?)(?![A-Za-z0-9])")

# Words that look like names but carry no retrieval signal.
STOP = {
    "Write", "Please", "Check", "Their", "These", "Which", "Where", "There", "Should",
    "Would", "Could", "After", "Before", "About", "Using", "Based", "Final", "First",
    "Three", "Other", "Every", "Under", "Review", "Report", "Design", "Project",
    "Provide", "Include", "Return", "Deliver", "Submit", "Current", "Latest", "Within",
    "Their", "Email", "Message", "Attach", "Output", "Folder", "Please", "Confirm",
    "Update", "Ensure", "Produce", "Record", "Result", "Summary", "Section", "Appendix",
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
    "January", "February", "March", "April", "June", "July", "August", "September",
    "October", "November", "December",
}

KIND_WEIGHT = {"code": 6.0, "sheet": 3.0, "date": 2.0, "name": 2.0}


def keys(brief):
    """Retrieval keys from the brief, as {lowercased token: kind}.

    Codes outrank names because a code in a filename is near-proof of relevance,
    whereas a client's surname may be in every file in the project.
    """
    text = str(brief or "")
    out = {}
    for m in CODE.finditer(text):
        out.setdefault(m.group(0).lower(), "code")
    for m in SHEET.finditer(text):
        tok = m.group(1).lower()
        if len(tok) >= 3 and not tok.isdigit():
            out.setdefault(tok, "sheet")
    for m in DATE_SLASH.finditer(text):
        mm, dd, yy = m.groups()
        yy = yy if len(yy) == 4 else ("20" + yy)
        out.setdefault(f"{yy}-{int(mm):02d}-{int(dd):02d}", "date")
        out.setdefault(f"{int(mm):02d}{int(dd):02d}{yy}", "date")
    for m in DATE_ISO.finditer(text):
        out.setdefault(m.group(0), "date")
    for w in _proper_nouns(text):
        out.setdefault(w.lower(), "name")
    return out


_SENT_START = re.compile(r"(?:^|[.!?:;]\s|\n\s*[-*\d.)]*\s*)$")


def _proper_nouns(text):
    """Capitalised words that are really names, not sentences beginning with a verb.

    "Energize the Halbray site" yields Halbray, not Energize. A stop list cannot
    keep up with every verb an engineer might open a sentence with, so test the
    position instead: a real name appears somewhere that is not sentence-initial,
    or appears more than once, or sits in a run of capitalised words.
    """
    hits = [(m.group(0), m.start(), m.end()) for m in PROPER.finditer(text)]
    counts = {}
    for w, _, _ in hits:
        counts[w] = counts.get(w, 0) + 1
    keep = set()
    for w, s, e in hits:
        if w in STOP or len(w) < 5:
            continue
        # A word that only ever opens a sentence is probably a verb ("Energize
        # the Halbray site"). Being followed by a capital is not enough to save
        # it, because that is exactly what an opening verb looks like.
        mid_sentence = not _SENT_START.search(text[max(0, s - 24):s])
        if mid_sentence or counts[w] > 1:
            keep.add(w)
    return keep


def quantities(brief):
    """Numbers with units in the brief - the values the answer must respect."""
    seen, out = set(), []
    for m in QUANTITY.finditer(str(brief or "")):
        q = " ".join(m.group(0).split())
        if q.lower() not in seen:
            seen.add(q.lower())
            out.append(q)
    return out


# ------------------------------------------------------------- supersession

STATUS_RANK = [
    (re.compile(r"(?i)\bahj\b|conditions[_ -]?of[_ -]?approval|directive"), 90, "authority"),
    (re.compile(r"(?i)addendum|amendment"), 80, "addendum"),
    (re.compile(r"(?i)rfi|response|clarification"), 70, "rfi response"),
    (re.compile(r"(?i)executed|recorded|accepted|approved"), 65, "executed"),
    (re.compile(r"(?i)as[_ -]?built"), 60, "as-built"),
    (re.compile(r"(?i)\bifc\b|issued[_ -]?for[_ -]?construction"), 55, "issued"),
    (re.compile(r"(?i)\bpermit\b"), 45, "permit"),
    (re.compile(r"(?i)\bbid\b|tender"), 40, "bid"),
    (re.compile(r"(?i)checkprint|check[_ -]?print"), 30, "check print"),
    (re.compile(r"(?i)draft|prelim|preliminary|original|screening"), 20, "draft"),
    (re.compile(r"(?i)superseded|void|obsolete"), 5, "superseded"),
]
REV = re.compile(r"(?i)[_-](?:rev|r|v)[_-]?(\d{1,3})\b")
# Date tokens inside a filename, newest wins.
# \b is useless here: filenames separate tokens with underscores, and "_2026"
# has no word boundary between "_" and "2". Assert "not a digit" instead.
FNAME_DATE = [
    (re.compile(r"(?<!\d)(20\d{2})-(\d{2})-(\d{2})(?!\d)"),
     lambda m: m.group(1) + m.group(2) + m.group(3)),
    (re.compile(r"(?<!\d)(\d{2})(\d{2})(20\d{2})(?!\d)"),
     lambda m: m.group(3) + m.group(1) + m.group(2)),
    (re.compile(r"(?<!\d)(20\d{2})(?!\d)"), lambda m: m.group(1) + "0000"),
]
# Tokens stripped when deciding whether two files are revisions of one document.
_STRIP = re.compile(
    r"(?i)(_|-|\b)(rev\d*|r\d+|v\d+|draft|prelim(inary)?|final|original|superseded|void|"
    r"obsolete|checkprint|check_?print|recorded|executed|approved|accepted|as_?built|"
    r"issued|current|copy|\d{6,8}|20\d{2}-\d{2}-\d{2}|20\d{2})(?=_|-|\.|$)")


def status_of(name):
    """(rank, label) for a filename's status tokens. Unmarked files sit mid-table."""
    for pat, rank, label in STATUS_RANK:
        if pat.search(name):
            return rank, label
    return 50, ""


def date_of(name):
    """Sortable YYYYMMDD string found in the filename, or '' when there is none."""
    best = ""
    for pat, fmt in FNAME_DATE:
        for m in pat.finditer(name):
            got = fmt(m)
            if got > best:
                best = got
    return best


def rev_of(name):
    nums = [int(m.group(1)) for m in REV.finditer(name)]
    return max(nums) if nums else -1


def stem(path):
    """Normalised identity of a document, ignoring its revision markers."""
    base = os.path.basename(str(path))
    base = base.rsplit(".", 1)[0] if "." in base else base
    base = _STRIP.sub("", base)
    base = re.sub(r"[^A-Za-z0-9]+", " ", base).strip().lower()
    return re.sub(r"\s+", " ", base)


def supersede(paths):
    """{path: (winner_path, why)} for every path beaten by a newer revision.

    Only revisions of the SAME document are compared. Phase 1-2 drawings and
    Phase 3 drawings are different documents, not revisions of each other, so
    they are both left in play even though one is newer - deciding which phase
    governs is engineering judgement, not a filename rule.
    """
    groups = defaultdict(list)
    for p in paths:
        s = stem(p)
        if s:
            groups[s].append(p)
    beaten = {}
    for s, members in groups.items():
        if len(members) < 2:
            continue
        def rank(p):
            name = os.path.basename(p)
            return (date_of(name), rev_of(name), status_of(name)[0], name)
        ordered = sorted(members, key=rank, reverse=True)
        winner = ordered[0]
        wname = os.path.basename(winner)
        for loser in ordered[1:]:
            lname = os.path.basename(loser)
            if date_of(wname) > date_of(lname) and date_of(lname):
                why = f"superseded by {wname} (newer: {date_of(wname)})"
            elif rev_of(wname) > rev_of(lname):
                why = f"superseded by {wname} (higher revision)"
            elif status_of(wname)[0] > status_of(loser)[0]:
                why = f"superseded by {wname} ({status_of(wname)[1]} beats {status_of(lname)[1] or 'unmarked'})"
            else:
                continue          # genuinely ambiguous: leave both in play
            beaten[loser] = (winner, why)
    return beaten


# ----------------------------------------------------------------- dedupe

def dedupe(paths):
    """Drop the nested duplicate copy of the corpus.

    Observed in the task containers: every file appears twice, once at
    `Correspondence/x.pdf` and once at `filesystem/Correspondence/x.pdf`, with
    identical sizes. Where one path is a tail of another, keep the shorter.
    """
    kept, by_base = [], defaultdict(list)
    for p in paths:
        by_base[os.path.basename(str(p))].append(str(p))
    for base, group in by_base.items():
        if len(group) == 1:
            kept.append(group[0])
            continue
        group = sorted(set(group), key=len)
        survivors = []
        for p in group:
            if any(p != q and p.endswith("/" + q.lstrip("/")) for q in survivors):
                continue
            if any(p != q and q.endswith("/" + p.lstrip("/")) for q in survivors):
                continue
            survivors.append(p)
        kept.extend(survivors)
    return kept


# ------------------------------------------------------------------ ranking

FOLDER_PRIOR = (
    (re.compile(r"(?i)correspondence/agency|conditions|ahj"), 3.0),
    (re.compile(r"(?i)standard|reference|code"), 2.0),
    (re.compile(r"(?i)correspondence"), 2.0),
    (re.compile(r"(?i)contract|tender"), 1.5),
    (re.compile(r"(?i)report|stud(y|ies)|calc"), 1.5),
    (re.compile(r"(?i)cost|estimate|schedule"), 1.5),
    (re.compile(r"(?i)design|drafting|drawing|plan"), 1.0),
    (re.compile(r"(?i)meeting|note"), 0.5),
    (re.compile(r"(?i)archive|old|superseded|backup"), -2.0),
)
READ_COST = {".txt": 0.0, ".md": 0.0, ".eml": 0.0, ".csv": 0.0, ".json": 0.0,
             ".docx": 0.2, ".xlsx": 0.3, ".pdf": 0.5, ".dxf": 0.8, ".ifc": 1.0,
             ".zip": 1.0, ".dwg": 3.0}


def _folder_prior(path):
    return sum(w for pat, w in FOLDER_PRIOR if pat.search(path))


def plan(brief, paths, limit=25, extra=None):
    """Rank the corpus against the brief.

    Returns {"keys", "quantities", "shortlist", "superseded", "dropped_duplicates",
             "total"}. shortlist entries are {path, score, why}.
    """
    paths = [str(p) for p in (paths or []) if str(p).strip()]
    total_in = len(paths)
    paths = dedupe(paths)
    k = keys(brief)
    # Terms the model produced when it read the brief. They catch the thing a
    # filename-matcher cannot: a brief that says a spillway "holds up" never
    # contains the word "weir", but the record that answers it does.
    for term, weight in (extra or {}).items():
        term = str(term).lower().strip()
        if len(term) >= 2:
            k[term] = max(k.get(term, 0.0), float(weight)) if isinstance(k.get(term), float) \
                      else k.get(term, "name")
    
    beaten = supersede(paths)

    # Document frequency, so a token in every filename carries no weight.
    df = {key: 0 for key in k}
    low = [(p, p.lower()) for p in paths]
    for key in k:
        n = 0
        for _, lp in low:
            if key in lp:
                n += 1
        df[key] = n

    n_files = max(len(paths), 1)
    scored = []
    for p, lp in low:
        hits, score = [], 0.0
        for key, kind in k.items():
            if df[key] == 0 or key not in lp:
                continue
            share = df[key] / n_files
            if share > 0.60:                    # matches most of the corpus: no signal
                continue
            weight = KIND_WEIGHT.get(kind, 1.0) * (1.0 - share)
            score += weight
            hits.append(key)
        ext = os.path.splitext(p)[1].lower()
        score += _folder_prior(p)
        score -= READ_COST.get(ext, 0.5)
        rank, label = status_of(os.path.basename(p))
        score += (rank - 50) / 25.0
        why = []
        if hits:
            why.append("brief names " + ", ".join(sorted(hits)[:4]))
        if label:
            why.append(label)
        if p in beaten:
            score -= 8.0
            why.append(beaten[p][1])
        scored.append({"path": p, "score": round(score, 2), "why": "; ".join(why) or "no signal"})

    scored.sort(key=lambda r: (-r["score"], r["path"]))
    return {
        "keys": k,
        "quantities": quantities(brief),
        "shortlist": scored[:limit],
        "superseded": {k2: v[1] for k2, v in beaten.items()},
        "dropped_duplicates": total_in - len(paths),
        "total": len(paths),
    }


def render(result, limit=15):
    """The plan as text for the model's working state."""
    out = ["## Where to look first",
           f"({result['total']} files"
           + (f", {result['dropped_duplicates']} duplicate copies ignored" if result["dropped_duplicates"] else "")
           + "; ranked against the brief, not read yet - confirm before relying on any of it)"]
    for row in result["shortlist"][:limit]:
        out.append(f"- {row['path']}  [{row['why']}]")
    sup = result["superseded"]
    if sup:
        out.append(f"\n## Superseded ({len(sup)}) - do not cite these as current")
        for p, why in list(sup.items())[:10]:
            out.append(f"- {p}: {why}")
    if result["quantities"]:
        out.append("\n## Numbers the brief states")
        out.append("- " + "; ".join(result["quantities"][:12]))
    return "\n".join(out)

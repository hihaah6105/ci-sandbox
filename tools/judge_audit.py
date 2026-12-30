"""Dev tool: audit a rubric judge's grade.json against what the judge was shown.

Usage: python3 tools/judge_audit.py <verifier dir> [<verifier dir> ...]

For each rubric item the judge credited, checks whether its quoted evidence
actually appears in the rendered deliverable text the judge saw (renderings/
*.txt plus the final message). Suspect: a quote less than 80% present, or
evidence that repeats the grading notes. In one run the judge invented parts of
its quotes and gave 1.0 to a memo worth about 0.35 on a careful reading. An item
that is not suspect can still be wrong. The printout names items by number and
never shows task or grader text. Reads only the grader's own outputs; never used
by the agent.
"""
import glob, json, os, re, sys

def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()

def share(quote, text):
    """How much of a quote is in the text, by runs of 4 words. "..." splits it."""
    hit = total = 0
    for piece in re.split(r"\.\.\.|\u2026|\[[^\]]*\]", quote):
        w = norm(piece).split()
        runs = [" ".join(w[i:i + 4]) for i in range(max(1, len(w) - 3))] if w else []
        total += len(runs)
        hit += sum(1 for r in runs if " %s " % r in " %s " % text)
    return hit / total if total else 0.0

def audit(vdir):
    g = json.load(open(os.path.join(vdir, "grade.json")))
    texts = []
    for f in glob.glob(os.path.join(vdir, "renderings", "*.txt")):
        texts.append(open(f, errors="ignore").read())
    fm = glob.glob(os.path.join(vdir, "..", "deliverables", "final_message.md"))
    if fm:
        texts.append(open(fm[0], errors="ignore").read())
    seen = norm(" ".join(texts))
    plain = " ".join(texts).replace(",", "")
    credited = [x for x in g.get("grades", []) if (x.get("credited_fraction") or x.get("score") or 0) > 0]
    rubric = {x.get("index"): norm(" ".join(str(x.get(k) or "") for k in ("criterion", "title", "description", "requirement", "text", "name"))) for x in g.get("grades", [])}
    suspect = []
    for x in credited:
        ev = x.get("evidence") or ""
        quotes = [q for q in re.findall(r"[\"\u201c']([^\"\u201d]{12,}?)[\"\u201d'](?=[\s.,;:)]|$)", ev)]
        parts = quotes or [ev]
        worst = min((share(q, seen) for q in parts), default=0.0)
        # Evidence is checked sentence by sentence: one invented sentence among real quotes counts.
        said = [s for s in re.split(r"(?<=[.;!?])[\"\u201d']?\s+", ev) if len(norm(s).split()) >= 7]
        bare = min((share(s, seen) for s in said), default=1.0) if quotes else 1.0
        why = []
        if not ev.strip():
            why.append("no evidence given")
        elif len(re.findall(r"[a-z]{2,}", re.sub(r"[\w./-]+\.[a-z]{2,5}\b", " ", ev.lower()))) < 4:
            why.append("the evidence names a file and quotes nothing")
        elif worst < (0.8 if quotes else 0.35):
            why.append("%d%% of %s is in the files" % (round(100 * worst), "a quote" if quotes else "the evidence"))
        elif bare < 0.2:
            why.append("%d%% of a sentence is in the files" % round(100 * bare))
        nums = {n.rstrip(".").replace(",", "") for n in re.findall(r"\d[\d,]*\.?\d*", ev)}
        missing = [n for n in nums if len(n) > 1 and not re.search(r"(?<![\d.])%s(?!\d)" % re.escape(n), plain)]
        if missing:
            why.append("%d number(s) in the evidence are not in the files" % len(missing))
        if any(len(norm(q).split()) >= 8 and share(q, rubric.get(x.get("index"), "")) >= 0.6 for q in parts):
            why.append("repeats the grading notes")
        if why:
            suspect.append((x["index"], x.get("weight") or 1, "; ".join(why)))
    w_all = sum(x.get("weight", 1) for x in g.get("grades", []))
    w_sus = sum(w for _, w, _ in suspect)
    score = g.get("score")
    if score is None:  # older grades hold no total: work it out from the items
        score = sum(x.get("weight", 1) * (x.get("credited_fraction") or x.get("score") or 0) for x in g.get("grades", [])) / (w_all or 1)
    print(f"{vdir}\n  judge={g.get('judge_model')} score={score:.3f} credited={len(credited)} suspect={len(suspect)} "
          f"suspect weight={w_sus}/{w_all} -> score without suspect credit <= {max(0.0, score - w_sus / w_all):.3f}")
    for s in suspect:
        print("   suspect item", s)

for d in sys.argv[1:]:
    try:
        audit(d)
    except Exception as e:
        print(d, "ERROR", e)

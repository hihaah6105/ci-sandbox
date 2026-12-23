"""Dev tool: audit a rubric judge's grade.json against what the judge was shown.

Usage: python3 tools/judge_audit.py <verifier dir> [<verifier dir> ...]

For each rubric item the judge credited, checks whether its quoted evidence
actually appears in the rendered deliverable text the judge saw (renderings/
*.txt plus the final message). Credit whose evidence is not in the text, or
whose evidence repeats the rubric wording, is listed as suspect. Reads only
the grader's own outputs; never used by the agent.
"""
import glob, json, os, re, sys

def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()

def audit(vdir):
    g = json.load(open(os.path.join(vdir, "grade.json")))
    texts = []
    for f in glob.glob(os.path.join(vdir, "renderings", "*.txt")):
        texts.append(open(f, errors="ignore").read())
    fm = glob.glob(os.path.join(vdir, "..", "deliverables", "final_message.md"))
    if fm:
        texts.append(open(fm[0], errors="ignore").read())
    seen = norm(" ".join(texts))
    credited = [x for x in g.get("grades", []) if (x.get("credited_fraction") or x.get("score") or 0) > 0]
    suspect = []
    for x in credited:
        ev = x.get("evidence") or ""
        quotes = re.findall(r"[\"“']([^\"”']{12,})[\"”']", ev) or [ev]
        found = False
        for q in quotes:
            words = norm(q).split()
            # any run of 6 consecutive evidence words found in the text counts
            for i in range(0, max(1, len(words) - 5)):
                if " ".join(words[i:i + 6]) in seen:
                    found = True
                    break
            if found:
                break
        rubricish = bool(re.search(r"\bStates that\b|\bThe memo (states|explicitly)", ev))
        if not found or rubricish:
            suspect.append((x["index"], x.get("weight"), ev[:110].replace("\n", " ")))
    w_all = sum(x.get("weight", 1) for x in g.get("grades", []))
    w_sus = sum(w for _, w, _ in suspect)
    score = g.get("score")
    print(f"{vdir}\n  judge={g.get('judge_model')} score={score:.3f} credited={len(credited)} suspect={len(suspect)} "
          f"suspect weight={w_sus}/{w_all} -> score without suspect credit <= {max(0.0, (score or 0) - w_sus / w_all):.3f}")
    for s in suspect[:6]:
        print("   suspect item", s)

for d in sys.argv[1:]:
    try:
        audit(d)
    except Exception as e:
        print(d, "ERROR", e)

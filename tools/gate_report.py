"""Offline analysis only. Never give this script, or anything it prints, to the solving agent.

Reads grader output that already exists and shows how each task lost its hard checks.
Usage: python3 gate_report.py <verifier folder> <paper_score.py> [task name]

Decided on 25 Dec 2026, before any new task was graded:
  "shared" = a hard rule missed on at least 80% of the task's items
  the finding holds on a task if shared rules cause at least half of its lost hard checks,
  and that share is at least 20 points above what randomly placed misses would give
"""
import ast, glob, json, os, random, sys

SHARED_AT = 0.8


def constants(path):
    """Lists and dicts written as plain values in paper_score.py (the file is read, not run)."""
    out = {}
    for node in ast.parse(open(path, encoding="utf-8").read()).body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            try:
                out[node.targets[0].id] = ast.literal_eval(node.value)
            except ValueError:
                pass
    return out


def find_items(node, best=None):
    """The largest group of items that each carry the same named yes/no checks."""
    if isinstance(node, (dict, list)):
        kids = list(node.values()) if isinstance(node, dict) else node
        rows = []
        for kid in kids:
            checks = [v for v in kid.values() if isinstance(v, dict) and len(v) >= 5
                      and all(x in (True, False) for x in v.values())] if isinstance(kid, dict) else []
            if checks:
                rows.append((kid, max(checks, key=len)))
        if len(rows) >= 2 and len({frozenset(c) for _, c in rows}) == 1:
            size = len(rows) * len(rows[0][1])
            if best is None or size > best[0]:
                best = (size, rows)
        for kid in kids:
            best = find_items(kid, best)
    return best


def find_key(node, key):
    if isinstance(node, dict):
        if key in node:
            return node[key]
        node = list(node.values())
    if isinstance(node, list):
        for kid in node:
            hit = find_key(kid, key)
            if hit is not None:
                return hit
    return None


def outline(node, depth=0):
    """Field names and types only, never values, so an unread format can be supported later."""
    if isinstance(node, dict) and depth < 5:
        return {k: outline(v, depth + 1) for k, v in list(node.items())[:60]}
    if isinstance(node, list) and depth < 5:
        return [outline(node[0], depth + 1), f"x{len(node)}"] if node else []
    return type(node).__name__


def show(docs):
    return json.dumps(outline(docs)) if os.environ.get("REPO_PRIVATE") == "true" else "(outline hidden: public repo)"


def shared_part(misses, need):
    count = {}
    for m in misses:
        for rule in m:
            count[rule] = count.get(rule, 0) + 1
    return {r for r, c in count.items() if c >= need}, count


def report(verifier, scorer, task):
    known = constants(scorer)
    docs = []
    for path in sorted(glob.glob(os.path.join(verifier, "*.json"))):
        try:
            docs.append(json.load(open(path, encoding="utf-8")))
        except ValueError:
            pass
    best = None
    for doc in docs:
        best = find_items(doc, best)
    if best is None:
        return f"{task}: NOT READ (no per-item checks found; outline below if this repo is private)\n" + show(docs)
    rows = best[1]
    names = set(rows[0][1])
    hard = [r for r in known.get("HARD", ()) if r in names]
    if not hard:
        return f"{task}: NOT READ (no list of hard rules found; outline below if this repo is private)\n" + show(docs)
    unreadable = sum(kid.get("P") in (0, False) for kid, _ in rows)
    if unreadable == len(rows):
        return f"{task}: no readable package"
    matched, missing, needs = find_key(docs, "register_matched"), find_key(docs, "missing_hard_binding"), known.get("REQ_FAMILIES")
    if isinstance(matched, dict):
        uncited_rules = {r for r in hard if not matched.get(r)}
    elif isinstance(missing, list) and needs:
        uncited_rules = {r for req in missing for r in needs.get(req, ())}
    else:
        uncited_rules = None
    wrong = [{r for r in hard if not c[r]} for _, c in rows]
    misses = [w | ((uncited_rules or set()) & set(hard)) for w in wrong]
    lost = sum(map(len, misses))
    head = f"{task}: {len(rows)} items x {len(hard)} hard rules, {lost} lost"
    if unreadable:
        head += f" ({unreadable} items unreadable)"
    if not lost:
        return head + "; nothing to explain"
    need = SHARED_AT * len(rows)
    shared, count = shared_part(misses, need)
    part = sum(count[r] for r in shared) / lost
    by_design = {r for r in shared if sum(r in w for w in wrong) >= need}
    design = sum(count[r] for r in by_design) / lost
    rng, chance = random.Random(0), 0
    for _ in range(300):  # same number of misses per item, but on random rules
        s, c = shared_part([rng.sample(hard, len(m)) for m in misses], need)
        chance += sum(c[r] for r in s) / lost / 300
    lines = [head,
             f"  shared rules: {len(shared)}, {part:.0%} of the loss (random misses would give {chance:.0%})",
             f"    wrong in the design itself: {design:.0%}; shared only because uncited: {part - design:.0%}"]
    if uncited_rules is None:
        lines.append("    citations could not be read for this task, so uncited rules are not counted")
    lines.append(f"  items that miss 0, 1 or 2 hard rules: {sum(len(m) <= 2 for m in misses)} of {len(rows)}")
    lines.append(f"  finding holds here: {'yes' if part >= 0.5 and part - chance >= 0.2 else 'NO'}")
    return "\n".join(lines)


def scores(node, found):
    """Task names and scores from the kit's results.json, and nothing else."""
    if isinstance(node, dict):
        name = node.get("task") or node.get("id") or node.get("task_id")
        if isinstance(name, str) and isinstance(node.get("reward"), (int, float)):
            found[name] = node["reward"]
        for key, kid in node.items():
            if isinstance(kid, dict) and isinstance(kid.get("reward"), (int, float)):
                found[key] = kid["reward"]
            scores(kid, found)
    elif isinstance(node, list):
        for kid in node:
            scores(kid, found)
    return found


if __name__ == "__main__" and sys.argv[1] == "--scores":
    print("scores:", scores(json.load(open(sys.argv[2], encoding="utf-8")), {}) or "none found")
elif __name__ == "__main__":
    print(report(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else sys.argv[1]))

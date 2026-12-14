"""Top-level clean-up of the attempt-4 full-coverage tree (owner, 2026-12-14).

    python refine_fullcov_toplevel.py [--dry]

Input:  fullcov_1214/tree_compact.json (attempt 4).  Output: fullcov_1214/refine/ (journals, tree_refined.json,
REFINE.md). Uses fullcov_base_v4.py, a frozen copy of run_fullcov_pipeline.py at commit 1a88f61 (the code that
built attempt 4), for the API layer, coverage check and wrapper tidy-up. Spend goes on the same ledger and cap.

Steps, in order; the full 3,864-occurrence coverage check runs after every one:
  4. SPLIT   the 770-statement child "Develop software applications, systems, and features": one TaskNet call
             (live tn_cluster_template_sdev.txt) over its child groups; each cluster of 2+ becomes a sub-group.
  3. DISSOLVE the catch-all top-level groups (CATCH_ALLS); their children go to the pool.
  2. OVERLAP  top-level published groups. Pairs close in embedding (each group's 6 nearest, cosine >= COS_FLOOR)
             go to TaskNet's routing judge overlap_labels (aggregate/prompts, one draw, "partial" = yes, as in
             aggregate/judges.py). Routed pairs: v21 SAME judge (rebuild/merge_rule_v21.txt), 5 votes, A/B
             swapped on odd votes; >= 3 SAME merges (cap 4 groups per merge, TaskNet's MERGE_CAP). Routed pairs
             not merged: nest v2 (rebuild/nest_judge_v2.txt), 5 votes; B nests under A on a B_IN_A plurality.
             One parent per child (most votes, then cosine); the parent must have at least as many postings
             as the child (nest_v2_occ.py rule); a link that would close a cycle is skipped.
  FLOOR      top-level groups with fewer than FLOOR postings go to the pool (owner: 10).
  PLACE      TaskNet's disposer (dispose.txt) on every pool item against the published list; FILE needs two
             agreeing draws. Unfiled items stay in the tree flagged pool=True.
  TIDY       fullcov_base_v4.compact_tree (same-heading / >= 90% wrapper layers).
"""
from collections import Counter, defaultdict
import hashlib
import json
import random
import re
import sys
from string import Template

import numpy as np

import fullcov_base_v4 as base

OUT = base.OUT / "refine"
SRC = base.OUT / "tree_compact.json"
REBUILD = base.DATA.parents[1]
SPLIT_HEADING = "Develop software applications, systems, and features"
CATCH_ALLS = ["Support and collaborate with teammates",
              "Analyze software applications, systems, products, and technical challenges",
              "Operate software systems", "Develop software operational procedures"]
FLOOR = 10
K_NEAR, COS_FLOOR = 6, 0.55
VOTES, CHUNK, MERGE_CAP = 5, 25, 4
OCC = "Software Developers"


def walk(n):
    yield n
    for c in n.get("children", []):
        yield from walk(c)


def check(roots, expected, where):
    base.check(roots, expected, where)
    print(f"  coverage ok after {where}", flush=True)


def judge_prompt(name):
    lines = (REBUILD / name).read_text().splitlines()
    return "\n".join(x for x in lines if not x.startswith("#")).strip()


# ------------------------------------------------------------------ step 4: split
def split_child(roots):
    host = next(r for r in roots if any(c["heading"] == SPLIT_HEADING for c in r.get("children", [])))
    child = next(c for c in host["children"] if c["heading"] == SPLIT_HEADING)
    kids = child["children"]
    template = base.TEMPLATE.read_text()
    assert base.TEMPLATE.name == "tn_cluster_template_sdev.txt"
    lines = [f"{i}. {k['heading']} (reported by {base.postings(k)})" for i, k in enumerate(kids, 1)]
    prompt = template.replace("$items", "\n".join(lines))
    key = hashlib.sha256(prompt.encode()).hexdigest()[:16]
    groups = None
    for attempt in range(1, 4):
        suffix = "" if attempt == 1 else "\nUse each numbered input ID at most once across all clusters."
        jid = f"split:{key}:{attempt}"
        r = base.call(OUT / "split_journal.jsonl", [{"id": jid, "prompt": prompt + suffix}],
                      2000 + 12 * len(kids)).get(jid, {})
        try:
            if r.get("error") or r.get("finish_reason") not in {None, "stop"}:
                raise ValueError("incomplete")
            content = "\n".join(l for l in r["content"].splitlines() if not l.strip().lower().startswith("omit"))
            groups, _ = base.parse_global_response(content, kids)
            break
        except (ValueError, KeyError, TypeError):
            continue
    if groups is None:
        raise RuntimeError("split: no valid TaskNet response in 3 attempts")
    used, new_kids, log = set(), [], []
    for g in groups:
        members = [m - 1 for m in g["members"] if m - 1 not in used]
        if len(members) < 2:
            continue
        used.update(members)
        sub = [kids[m] for m in members]
        new_kids.append({"root_id": f"split:{len(new_kids) + 1}", "heading": g["heading"], "children": sub,
                         "statements": [it for k in sub for it in k["statements"]]})
        log.append({"heading": g["heading"], "members": len(sub),
                    "statements": sum(len(k["statements"]) for k in sub)})
    rest = [k for i, k in enumerate(kids) if i not in used]
    child["children"] = new_kids + rest
    return {"child_groups_before": len(kids), "subgroups": len(new_kids), "left_direct": len(rest),
            "subgroup_list": sorted(log, key=lambda x: -x["statements"])}


# ------------------------------------------------------------------ step 3: dissolve
def dissolve(roots):
    out, freed, log = [], [], []
    for r in roots:
        if r["heading"] in CATCH_ALLS and not r.get("pool"):
            kids = r.get("children") or [r]
            freed += [{**k, "dissolved_from": r["heading"]} for k in kids]
            log.append({"heading": r["heading"], "freed": len(kids)})
        else:
            out.append(r)
    assert len(log) == len(CATCH_ALLS), log
    return out + [{**k, "pool": True} for k in freed], log


# ------------------------------------------------------------------ step 2: overlap
def group_vectors(roots):
    z = np.load(base.DATA / "node_embeddings_v2.npz")
    vec = {i: v for i, v in zip(z["ids"], z["vectors"].astype(np.float32))}
    out = []
    for r in roots:
        acc = np.zeros(vec[next(iter(vec))].shape, dtype=np.float32)
        for it in r["statements"]:
            for s in it["sources"]:
                acc += len(s["occurrences"]) * vec[s["map_node_id"]]
        out.append(acc / np.linalg.norm(acc))
    return np.array(out)


def candidate_pairs(pub, V):
    S = V @ V.T
    pairs = set()
    for a in range(len(pub)):
        for b in [b for b in np.argsort(-S[a]) if b != a][:K_NEAR]:
            if S[a, b] >= COS_FLOOR:
                pairs.add((min(a, b), max(a, b)))
    return sorted(pairs), S


def route(pub, pairs):
    instr = base.load_tasknet_prompt("overlap_labels")
    jobs, meta = [], {}
    for a, b in pairs:
        x, y = sorted([pub[a]["heading"], pub[b]["heading"]])
        prompt = f"{instr}\n\n- {x}\n- {y}"
        jid = "ovl:" + hashlib.sha256(prompt.encode()).hexdigest()[:16]
        jobs.append({"id": jid, "prompt": prompt})
        meta[(a, b)] = jid
    resp = base.call(OUT / "overlap_journal.jsonl", jobs, 1500)
    out = {}
    for p, jid in meta.items():
        text = (resp.get(jid, {}).get("content") or "").strip().lower()
        out[p] = "yes" if text.startswith(("y", "redundant", "partial")) else ("no" if text else "err")
    return out


def pair_votes(pub, pairs, prompt_file, labels, tag):
    """5 votes per pair, CHUNK pairs per call, A/B swapped on odd votes and swapped back on the record."""
    system = judge_prompt(prompt_file)
    flip = {"B_IN_A": "A_IN_B", "A_IN_B": "B_IN_A"}
    jobs, meta = [], {}
    for v in range(VOTES):
        order = list(pairs)
        random.Random(v + 1).shuffle(order)
        swap = v % 2 == 1
        for k in range(0, len(order), CHUNK):
            chunk = order[k:k + CHUNK]
            body = "\n".join(
                f"{n + 1}. A: {pub[b if swap else a]['heading']}\n   B: {pub[a if swap else b]['heading']}"
                for n, (a, b) in enumerate(chunk))
            prompt = f"{system}\n\nOCCUPATION: {OCC}\nPAIRS:\n{body}"
            jid = f"{tag}:v{v}:" + hashlib.sha256(prompt.encode()).hexdigest()[:16]
            jobs.append({"id": jid, "prompt": prompt})
            meta[jid] = (chunk, swap)
    resp = base.call(OUT / f"{tag}_journal.jsonl", jobs, 3000)
    votes = defaultdict(list)
    pat = re.compile(r"(\d+)\s+(" + "|".join(labels) + r")\b")
    for jid, (chunk, swap) in meta.items():
        seen = set()
        for m in pat.finditer(resp.get(jid, {}).get("content") or ""):
            n = int(m[1]) - 1
            if 0 <= n < len(chunk) and n not in seen:
                seen.add(n)
                votes[chunk[n]].append(flip.get(m[2], m[2]) if swap else m[2])
    return votes


def overlap_step(roots, dry=False):
    pub_idx = [i for i, r in enumerate(roots) if not r.get("pool")]
    pub = [roots[i] for i in pub_idx]
    V = group_vectors(pub)
    pairs, S = candidate_pairs(pub, V)
    if dry:
        return roots, {"published": len(pub), "candidate_pairs": len(pairs)}
    routed = route(pub, pairs)
    yes = [p for p in pairs if routed[p] == "yes"]
    same = pair_votes(pub, yes, "merge_rule_v21.txt", ["SAME", "RELATED", "DIFF"], "same")
    merge_pairs = sorted([p for p in yes if same[p].count("SAME") >= 3],
                         key=lambda p: (-same[p].count("SAME"), -S[p]))
    nest_in = [p for p in yes if p not in set(merge_pairs)]
    nest = pair_votes(pub, nest_in, "nest_judge_v2.txt", ["B_IN_A", "A_IN_B", "NO"], "nest")

    # merges: greedy, component size <= MERGE_CAP
    comp = {i: {i} for i in range(len(pub))}
    applied_merges = []
    for a, b in merge_pairs:
        if comp[a] is comp[b] or len(comp[a] | comp[b]) > MERGE_CAP:
            continue
        u = comp[a] | comp[b]
        for i in u:
            comp[i] = u
        applied_merges.append((a, b))
    groups = {id(c): c for c in comp.values()}.values()
    rep = {}
    merged_nodes = {}
    merge_log = []
    for g in groups:
        g = sorted(g, key=lambda i: (-base.postings(pub[i]), i))
        head = pub[g[0]]
        if len(g) == 1:
            merged_nodes[g[0]] = head
        else:
            kids = list(head.get("children") or [])
            for i in g[1:]:
                kids += pub[i].get("children") or [pub[i]]
            merged_nodes[g[0]] = {**head, "children": kids,
                                  "statements": [it for i in g for it in pub[i]["statements"]],
                                  "merged_from": [pub[i]["heading"] for i in g]}
            merge_log.append({"kept_heading": head["heading"], "merged": [pub[i]["heading"] for i in g[1:]]})
        for i in g:
            rep[i] = g[0]

    # nesting between merged representatives
    links = []
    for (a, b) in nest_in:
        c = Counter(nest[(a, b)])
        ra, rb = rep[a], rep[b]
        if ra == rb:
            continue
        if c["B_IN_A"] > max(c["A_IN_B"], c["NO"]):
            links.append((ra, rb, c["B_IN_A"], float(S[a, b])))       # rb under ra
        elif c["A_IN_B"] > max(c["B_IN_A"], c["NO"]):
            links.append((rb, ra, c["A_IN_B"], float(S[a, b])))
    parent = {}
    for p, ch, n, cos in sorted(links, key=lambda x: (-x[2], -x[3])):
        if ch in parent:
            continue
        # As in occ_runner/helpers/nest_v2_occ.py: the parent must be at least as common as the child.
        if base.postings(merged_nodes[p]) < base.postings(merged_nodes[ch]):
            continue
        x = p
        while x in parent and x != ch:
            x = parent[x]
        if x == ch:
            continue                                              # would close a cycle
        parent[ch] = p
    kids_of = defaultdict(list)
    for ch, p in parent.items():
        kids_of[p].append(ch)

    def build(i):
        node = merged_nodes[i]
        extra = [build(c) for c in sorted(kids_of[i], key=lambda c: -base.postings(merged_nodes[c]))]
        if not extra:
            return node
        return {**node, "children": list(node.get("children") or []) + extra,
                "statements": node["statements"] + [it for e in extra for it in e["statements"]]}

    tops = [build(i) for i in merged_nodes if i not in parent]
    nest_log = [{"parent": merged_nodes[p]["heading"], "child": merged_nodes[c]["heading"]}
                for c, p in parent.items()]
    new_roots = tops + [r for r in roots if r.get("pool")]
    pair_log = [{"a": pub[a]["heading"], "b": pub[b]["heading"], "cos": round(float(S[a, b]), 3),
                 "route": routed[(a, b)], "same_votes": same.get((a, b), []),
                 "nest_votes": nest.get((a, b), [])} for a, b in pairs]
    summary = {"published_before": len(pub), "candidate_pairs": len(pairs),
               "routed_yes": len(yes), "route_err": sum(v == "err" for v in routed.values()),
               "same_pairs_3of5": len(merge_pairs), "merges_applied": len(applied_merges),
               "merge_groups": len(merge_log), "nest_links": len(parent),
               "published_after": len(tops)}
    return new_roots, {"summary": summary, "merges": merge_log, "nests": nest_log, "pairs": pair_log}


# ------------------------------------------------------------------ floor + placement
def apply_floor(roots):
    out, log = [], []
    for r in roots:
        if not r.get("pool") and base.postings(r) < FLOOR:
            out.append({**r, "pool": True, "below_floor": True})
            log.append({"heading": r["heading"], "postings": base.postings(r)})
        else:
            out.append(r)
    return out, log


def place(roots):
    published = [i for i, r in enumerate(roots) if not r.get("pool")]
    pool = [i for i, r in enumerate(roots) if r.get("pool")]
    tasks = "\n".join(f"{n}. {roots[i]['heading']}" for n, i in enumerate(published, 1))
    template = Template(base.load_tasknet_prompt("dispose"))
    where = ("This activity is in the pile — it is filed under no task at all, so there is nothing "
             "to leave it in and FILE must earn its place on the statement's own words.")
    jobs, meta = [], {}
    for i in pool:
        r = roots[i]
        stmts = [it["statement"] for it in r["statements"][:5]]
        activity = stmts[0] if len(r["statements"]) == 1 else f"{r['heading']} (for example: {'; '.join(stmts)})"
        prompt = template.safe_substitute(occupation=OCC, tasks=tasks, atom=activity,
                                          home=where, home_members="(no other activities are filed there)")
        key = hashlib.sha256(prompt.encode()).hexdigest()[:16]
        for draw in (1, 2):
            jid = f"place:{key}:d{draw}"
            jobs.append({"id": jid, "prompt": prompt})
            meta[jid] = (i, draw)
    resp = base.call(OUT / "place_journal.jsonl", jobs, 1500)
    verdict = {}
    for jid, (i, draw) in meta.items():
        try:
            verdict[(i, draw)] = json.loads(re.search(r"\{.*\}", resp[jid]["content"], re.DOTALL).group(0))
        except (KeyError, TypeError, AttributeError, ValueError):
            verdict[(i, draw)] = {"fate": "ERR"}
    attach, log = defaultdict(list), []
    for i in pool:
        a, b = verdict[(i, 1)], verdict[(i, 2)]
        fa, fb = str(a.get("fate", "")).upper(), str(b.get("fate", "")).upper()
        agreed = fa == fb and a.get("task") == b.get("task")
        e = {"heading": roots[i]["heading"], "postings": base.postings(roots[i]),
             "statements": len(roots[i]["statements"]), "draws": [[fa, a.get("task")], [fb, b.get("task")]]}
        if agreed and fa == "FILE" and isinstance(a.get("task"), int) and 1 <= a["task"] <= len(published):
            t = published[a["task"] - 1]
            attach[t].append(i)
            e.update(outcome="filed", under=roots[t]["heading"])
        else:
            e["outcome"] = fa.lower() if agreed else "no_concurrence"
        log.append(e)
    filed = {i for v in attach.values() for i in v}
    out = []
    for i, r in enumerate(roots):
        if i in filed:
            continue
        if i in attach:
            extra = [{k: v for k, v in roots[j].items() if k not in ("pool", "below_floor")} for j in attach[i]]
            r = {**r, "children": list(r.get("children") or []) + extra,
                 "statements": r["statements"] + [it for x in extra for it in x["statements"]]}
        elif i in pool:
            r = {**r, "pool_verdict": next(x["outcome"] for x in log if x["heading"] == r["heading"])}
        out.append(r)
    return out, {"published": len(published), "pool_items": len(pool), "filed": len(filed),
                 "outcomes": dict(Counter(x["outcome"] for x in log)), "log": log}


# ------------------------------------------------------------------ report
def stats(roots):
    pub = [r for r in roots if not r.get("pool")]
    total = sum(len(r["statements"]) for r in roots)
    big = max(pub, key=lambda r: len(r["statements"]))
    depth = lambda n: 1 + max((depth(c) for c in n.get("children", [])), default=0)
    return {"published_top_level": len(pub), "pool_items": len(roots) - len(pub),
            "pool_statements": sum(len(r["statements"]) for r in roots if r.get("pool")),
            "min_postings_published": min(base.postings(r) for r in pub),
            "largest": big["heading"], "largest_share": round(len(big["statements"]) / total, 3),
            "max_depth": max(depth(r) for r in roots), "total_statements": total}


def report(info, roots):
    md = ["# Top-level clean-up of the attempt-4 tree", "",
          "Steps: split → dissolve catch-alls → overlap (route, merge, nest) → 10-posting floor → placement "
          "→ tidy. Coverage of all 3,864 occurrences checked after every step.", "",
          "## Result", "", "```", json.dumps(info["stats"], indent=1), "```", ""]
    s = info["split"]
    md += [f"## Split of \"{SPLIT_HEADING}\"", "",
           f"{s['child_groups_before']} child groups → {s['subgroups']} sub-groups + {s['left_direct']} left direct.", ""]
    md += [f"- {g['heading']} ({g['members']} groups, {g['statements']} statements)" for g in s["subgroup_list"]]
    md += ["", "## Dissolved catch-alls", ""] + [f"- {d['heading']} → {d['freed']} items to the pool"
                                                  for d in info["dissolve"]]
    o = info["overlap"]
    md += ["", "## Overlap", "", "```", json.dumps(o["summary"], indent=1), "```", "", "### Merges", ""]
    md += [f"- **{m['kept_heading']}** ← " + "; ".join(m["merged"]) for m in o["merges"]] or ["(none)"]
    md += ["", "### Nested", ""] + ([f"- {n['child']}  →  under **{n['parent']}**" for n in o["nests"]] or ["(none)"])
    md += ["", f"## Below the {FLOOR}-posting floor ({len(info['floor'])})", ""]
    md += [f"- {f['heading']} ({f['postings']} postings)" for f in info["floor"]]
    p = info["place"]
    md += ["", "## Placement", "", f"{p['pool_items']} pool items: {p['outcomes']}", ""]
    md += [f"- {x['heading']} → **{x['under']}**" for x in p["log"] if x["outcome"] == "filed"]
    md += ["", "## Published top-level tasks", ""]
    for r in sorted([r for r in roots if not r.get("pool")], key=lambda r: -len(r["statements"])):
        md.append(f"- **{r['heading']}** — {len(r['statements'])} statements, {base.postings(r)} postings")
        for c in sorted(r.get("children", []), key=lambda c: -len(c["statements"]))[:6]:
            md.append(f"  - {c['heading']} ({len(c['statements'])})")
    return "\n".join(md) + "\n"


def main():
    dry = "--dry" in sys.argv
    OUT.mkdir(exist_ok=True)
    _, _, expected = base.initial_rows()
    roots = json.loads(SRC.read_text())["tree"]["children"]
    check(roots, expected, "load")
    if dry:
        r2, d = dissolve(roots)
        print(json.dumps(overlap_step(r2, dry=True)[1]))
        return
    info = {"split": split_child(roots)}
    check(roots, expected, "split")
    roots, info["dissolve"] = dissolve(roots)
    check(roots, expected, "dissolve")
    roots, info["overlap"] = overlap_step(roots)
    check(roots, expected, "overlap")
    print(json.dumps(info["overlap"]["summary"]), f"ledger {base.ledger():.3f}", flush=True)
    roots, info["floor"] = apply_floor(roots)
    roots, info["place"] = place(roots)
    check(roots, expected, "placement")
    roots, removed = base.compact_tree(roots, expected)
    info["wrapper_layers_removed"] = removed
    info["stats"] = {**stats(roots), "ledger": round(base.ledger(), 4)}
    base.write(OUT / "tree_refined.json", {"summary": info, "tree": {"heading": OCC, "children": roots}})
    (OUT / "REFINE.md").write_text(report(info, roots))
    print(json.dumps(info["stats"]), flush=True)


if __name__ == "__main__":
    main()

"""Full-coverage rerun of the Software Developer TaskNet tree (2026-12-14).

Reads the existing pipeline directory (DATA, untracked in git) and writes only
to ``DATA/fullcov_1214/``; no earlier output is overwritten.

Fixes over the earlier run:

1. Coverage: the 1,442 tree nodes that sat in singleton embedding neighborhoods
   (and so never reached TaskNet) are carried forward as their own rows, next to
   the 470 stable representatives. Every stage validates the full multiset of
   3,864 source occurrence tuples from ``tree_root_prompt_confirmed_200.json``.
2. Flat stage: repeat the 0.84 complete-linkage neighborhood + live TaskNet
   template rounds (lineage rule kept) until a round makes zero merges.
3. Hierarchy stage: every round sends all current roots to TaskNet once, then
   sends each proposed group back alone (only its members) as a confirmation
   call. Only groupings the confirmation call repeats become parents; the rest
   stay roots. On the saved 114-root round 1, confirmation raised the share of
   merged pairs that recur in held-out repeat calls from 0.35-0.39 to 0.42-0.53
   (2-of-3 consensus: 0.47) at roughly 2x a single call's cost, not 3x.
4. Fold-in: when an accepted group is exactly one existing parent plus leaf
   roots (no children), the leaves join that parent, which keeps its heading.
   Two or more parents always get a new parent above them, side by side. (The
   earlier 80%-share rule let one root swallow whole parents; see attempt 2.)
5. Big-group check: an accepted group with more than 40 members is sent alone
   again (up to 3 levels) and only what that call regroups is kept, so one
   broad round-1 bucket cannot become a 300-child parent in a single step.
6. Stopping: the hierarchy stops at a zero-change round, or once a round removes
   fewer than 5 roots (late rounds only attach single stragglers), or at 20 rounds.
7. Wrapper tidy-up (no API calls): after the run, a parent whose child has the same
   heading or >=90% of its statements is collapsed into one node keeping the
   parent's heading. Written to tree_compact.json; tree.json keeps the raw tree.
   ``python run_fullcov_pipeline.py --compact-only`` redoes this on a saved tree.

API: live template ``tn_cluster_template_sdev.txt`` via the existing WORKER over
the skampere1 SSH control socket, 64 workers, every request journaled and fsynced
before sending, $5 cap across all journals in ``fullcov_1214/``. Re-running
resumes from the journals.
"""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import random

import numpy as np
import re
import shlex
import subprocess
import sys
import tempfile

DATA = Path(os.environ.get(
    "TN_FULLCOV_DATA",
    "/Users/jenniferwang/PhD/tasknet/tasknet-system/work/embed-cluster/rebuild/eval/task_pair_classifier"))
sys.path.insert(0, str(DATA))

# The hierarchy stage uses only the local copies below, so edits to the shared
# helper modules in DATA cannot change it. The flat stage imports shared helpers
# lazily and is skipped when fullcov_1214/flat_stable.json already exists.
TEMPLATE = DATA.parents[1] / "tn_cluster_template_sdev.txt"

# Copy of run_full_tasknet_neighborhoods.WORKER (2026-12-14).
WORKER = """
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import sys
from openai import OpenAI

config = json.load(sys.stdin)
client = OpenAI(api_key=config["key"], base_url=config["url"], max_retries=0, timeout=90)

def run(job):
    record = {"id": job["id"]}
    try:
        response = client.chat.completions.create(
            model="gpt-6-luna", messages=[{"role": "user", "content": job["prompt"]}],
            max_completion_tokens=config.get("max_completion_tokens", 2000), reasoning_effort="low",
        )
        record["content"] = response.choices[0].message.content
        record["finish_reason"] = response.choices[0].finish_reason
        if response.usage:
            record["usage"] = response.usage.model_dump()
    except Exception as exc:
        record["error"] = type(exc).__name__
    return record

with ThreadPoolExecutor(max_workers=config.get("workers", 12)) as pool:
    for future in as_completed([pool.submit(run, job) for job in config["jobs"]]):
        print(json.dumps(future.result(), ensure_ascii=False), flush=True)
"""


def source_signature(rows):
    """Copy of run_scaled_recursive_regroup.source_signature."""
    statements, occurrences = Counter(), Counter()
    for row in rows:
        for item in row["statements"]:
            statements[item["statement"]] += 1
            for source in item["sources"]:
                occurrences.update(tuple(value) for value in source["occurrences"])
    return statements, occurrences


def parse_global_response(content, rows):
    """Copy of run_global_tasknet_470.parse_global_response (first-listed-cluster priority)."""
    claimed, groups = set(), []
    overlap_occurrences = 0
    for line in (content or "").splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"(.+?)\s*::\s*(\d+(?:\s*,\s*\d+)*)", line.strip())
        if not match:
            raise ValueError("Unexpected TaskNet output line")
        heading = match.group(1).strip()
        raw_ids = [int(value.strip()) for value in match.group(2).split(",")]
        if any(value < 1 or value > len(rows) for value in raw_ids):
            raise ValueError("TaskNet output included an unknown input ID")
        available = []
        for value in raw_ids:
            if value in claimed or value in available:
                overlap_occurrences += 1
            else:
                available.append(value)
        if len(available) >= 2:
            groups.append({"heading": heading, "members": available})
            claimed.update(available)
        else:
            for value in available:
                groups.append({"heading": rows[value - 1]["heading"], "members": [value]})
                claimed.add(value)
    groups.extend({"heading": row["heading"], "members": [i]}
                  for i, row in enumerate(rows, 1) if i not in claimed)
    if sorted(value for group in groups for value in group["members"]) != list(range(1, len(rows) + 1)):
        raise ValueError("Unable to partition all global TaskNet input IDs")
    return groups, overlap_occurrences


OUT = DATA / "fullcov_1214"
CAP = 8.00  # raised from $5 on 2026-12-14 for fixes 1, 2 (owner: "try all of them now")
WORKERS = 64
BIG_GROUP = 40
BIG_GROUP_LEVELS = 3
MAX_FLAT_ROUNDS = 20
MAX_HIER_ROUNDS = 20
MIN_ROUND_CHANGE = 5  # stop once a round removes fewer than this many roots
WRAPPER_SHARE = 0.90
SOCKET = Path.home() / ".ssh/cm-jwang400@skampere1.stanford.edu:22"


def cost(usage):
    return usage["prompt_tokens"] * .25e-6 + usage["completion_tokens"] * 2e-6


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def norm(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


# ---------------------------------------------------------------- API layer
def read_events(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def ledger():
    """Recorded usage where present, else the full reservation, across all journals."""
    total = 0.0
    for path in OUT.rglob("*_journal.jsonl"):
        events = read_events(path)
        responses = {e["id"]: e for e in events if "reserve" not in e}
        reserves = {e["id"]: e["reserve"] for e in events if "reserve" in e}  # one charge per call ID
        for jid, reserve in reserves.items():
            r = responses.get(jid, {})
            total += cost(r["usage"]) if r.get("usage") else reserve
    return total


def credentials():
    env_file = next(p / "onet/.env" for p in DATA.parents if (p / "onet/.env").is_file())
    config = {}
    for line in env_file.read_text().splitlines():
        name, _, value = line.partition("=")
        if name.strip() == "NEW_API_KEY":
            config["key"] = value.strip().strip('"').strip("'")
        elif name.strip() == "CLAUDE_BASE_URL":
            config["url"] = value.strip().strip('"').strip("'")
    return config


def call(journal_path, jobs, max_completion):
    """Send jobs not already answered in the journal; return {job_id: response}."""
    events = read_events(journal_path)
    responses = {e["id"]: e for e in events if "reserve" not in e}
    todo = [j for j in jobs if j["id"] not in responses]
    if not todo:
        return responses
    reserves = [(len(j["prompt"].encode()) + 256) * .25e-6 + max_completion * 2e-6 for j in todo]
    spent = ledger()
    if spent + sum(reserves) > CAP:
        raise RuntimeError(f"Spend cap ${CAP} would be exceeded (ledger ${spent:.4f})")
    with journal_path.open("a") as journal:
        def append(event):
            journal.write(json.dumps(event, ensure_ascii=False) + "\n")
            journal.flush()
            os.fsync(journal.fileno())
        for job, reserve in zip(todo, reserves):
            append({"id": job["id"], "reserve": reserve})
        config = {"jobs": todo, "workers": WORKERS, "max_completion_tokens": max_completion,
                  **credentials()}
        command = ["ssh", "-S", str(SOCKET), "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
                   "skampere1", shlex.join(["python3", "-c", WORKER.replace("timeout=90", "timeout=600")])]
        with tempfile.TemporaryFile(mode="w+t") as payload:
            json.dump(config, payload)
            payload.seek(0)
            with subprocess.Popen(command, stdin=payload, stdout=subprocess.PIPE, text=True) as proc:
                for line in proc.stdout:
                    record = json.loads(line)
                    append(record)
                    responses[record["id"]] = record
                if proc.wait():
                    raise RuntimeError("SSH worker failed; journal retained for resume")
    return responses


# ---------------------------------------------------------------- stage 1
def initial_rows():
    src = json.loads((DATA / "tree_root_prompt_confirmed_200.json").read_text())["tree"]
    stable = json.loads((DATA / "scaled_recursive_stable.json").read_text())["representatives"]
    rows = [{**r, "lineage": [f"n{x}" for x in r["lineage"]]} for r in stable]
    covered = {s["node_id"] for r in stable for item in r["statements"] for s in item["sources"]}

    def walk(n):
        yield n
        for c in n["children"]:
            yield from walk(c)
    nodes = [n for r in src["children"] for n in walk(r)]
    added = 0
    for n in nodes:
        if not n["input_nodes"] or n["id"] in covered:
            continue
        by_text = {}
        for e in n["input_nodes"]:
            for t in e["tasks"]:
                by_text.setdefault(t["statement"], []).append(
                    {"node_id": n["id"], "map_node_id": e["id"], "occurrences": t["occurrences"]})
        rows.append({"row_id": f"t:{n['id']}", "heading": n["heading"], "lineage": [f"t:{n['id']}"],
                     "statements": [{"statement": k, "sources": v} for k, v in by_text.items()]})
        added += 1
    expected = Counter(tuple(o) for n in nodes for e in n["input_nodes"]
                       for t in e["tasks"] for o in t["occurrences"])
    check(rows, expected, "stage 1")
    return rows, added, expected


def check(rows, expected, where):
    got = source_signature(rows)[1]
    if got != expected:
        raise ValueError(f"{where}: occurrence coverage changed ({sum(got.values())} vs "
                         f"{sum(expected.values())})")


# ---------------------------------------------------------------- stage 2
def flat_stage(rows, expected):
    from run_scaled_recursive_regroup import apply_pass, build_cases, candidates_for
    from run_scaled_regroup_pass import parse_response
    log = []
    for rnd in range(1, MAX_FLAT_ROUNDS + 1):
        candidates = candidates_for(rows)
        if not candidates:
            log.append({"round": rnd, "candidates": 0, "merges": 0, "rows_after": len(rows)})
            print(json.dumps({"flat": log[-1]}), flush=True)
            break
        cases = build_cases(candidates)
        journal = OUT / f"flat{rnd}_journal.jsonl"
        results = {}
        for attempt in (1, 2):
            jobs = []
            for key, case in cases.items():
                if key in results:
                    continue
                prompt = case["prompt"]
                if attempt == 2:
                    prompt += "\nCheck the output: use only numbered input IDs, each at most once."
                jobs.append({"id": f"{key}:{attempt}", "prompt": prompt, "case": key})
            if not jobs:
                break
            responses = call(journal, [{"id": j["id"], "prompt": j["prompt"]} for j in jobs], 2000)
            for j in jobs:
                r = responses.get(j["id"], {})
                try:
                    if r.get("error") or r.get("content") is None:
                        raise ValueError("no content")
                    results[j["case"]] = parse_response(r["content"], cases[j["case"]]["statements"])
                except ValueError:
                    pass
        unresolved = [k for k in cases if k not in results]
        # An unresolved neighborhood keeps every member unchanged (explicit singletons).
        out = []
        for key, case in cases.items():
            groups = results.get(key) or [{"heading": m["heading"], "members": [i]}
                                          for i, m in enumerate(case["members"], 1)]
            out.append({"neighborhood": case["neighborhood"], "groups": groups})
        rows, merges = apply_pass(rows, candidates, out, 100 + rnd)
        check(rows, expected, f"flat round {rnd}")
        entry = {"round": rnd, "candidates": len(candidates), "merges": merges,
                 "unresolved_kept_unchanged": len(unresolved), "rows_after": len(rows)}
        log.append(entry)
        write(OUT / f"flat{rnd}.json", {"summary": entry, "rows": rows})
        print(json.dumps({"flat": entry, "ledger": round(ledger(), 4)}), flush=True)
        if merges == 0:
            break
    return rows, log


# ---------------------------------------------------------------- stage 2b: pair pass
MAX_PAIR_ROUNDS = 10
STAR_SIZE = 8


def pair_stage(rows, expected):
    """Offer every row to each cross-lineage neighbour >= THRESHOLD it has not yet been shown with.

    The complete-linkage stage puts each row in exactly one neighbourhood per round, so a row whose
    neighbourhood is always rejected never meets its other close matches (e.g. "Coach engineers", cosine 0.845
    to "Coach and mentor software engineering staff", was never shown with it). Here each round builds
    non-overlapping "star" neighbourhoods (a row plus up to STAR_SIZE-1 untried neighbours) and records every
    pair shown together; later rounds use the remaining untried pairs. Same live TaskNet prompt, same lineage
    rule. Stops when no untried pair is left or after MAX_PAIR_ROUNDS.
    """
    from run_scaled_recursive_regroup import THRESHOLD, apply_pass, build_cases, candidates_for, embed_rows
    from run_scaled_regroup_pass import parse_response
    tried = set()
    for c in candidates_for(rows):          # the last complete-linkage round already showed these together
        ids = [m["row_id"] for m in c["members"]]
        tried |= {frozenset((a, b)) for k, a in enumerate(ids) for b in ids[k + 1:]}
    log = []
    for rnd in range(1, MAX_PAIR_ROUNDS + 1):
        vectors = embed_rows(rows)
        sim = vectors @ vectors.T
        lineage = [set(r["lineage"]) for r in rows]
        nbrs = {i: [] for i in range(len(rows))}
        for i, j in zip(*np.where(np.triu(sim >= THRESHOLD, 1))):
            if lineage[i] & lineage[j] or frozenset((rows[i]["row_id"], rows[j]["row_id"])) in tried:
                continue
            nbrs[i].append(j)
            nbrs[j].append(i)
        untried = sum(len(v) for v in nbrs.values()) // 2
        if not untried:
            log.append({"round": rnd, "untried_pairs": 0, "stars": 0, "merges": 0, "rows_after": len(rows)})
            print(json.dumps({"pair": log[-1]}), flush=True)
            break
        used, stars = set(), []
        for i in sorted(nbrs, key=lambda k: -len(nbrs[k])):
            if i in used or not nbrs[i]:
                continue
            free = sorted((j for j in nbrs[i] if j not in used), key=lambda j: -sim[i, j])[:STAR_SIZE - 1]
            if not free:
                continue
            stars.append([i] + free)
            used |= {i, *free}
        candidates = [{"id": k, "members": [rows[x] for x in star]} for k, star in enumerate(stars, 1)]
        for star in stars:
            ids = [rows[x]["row_id"] for x in star]
            tried |= {frozenset((a, b)) for k, a in enumerate(ids) for b in ids[k + 1:]}
        cases = build_cases(candidates)
        journal = OUT / f"pair{rnd}_journal.jsonl"
        results = {}
        for attempt in (1, 2):
            jobs = [{"id": f"{key}:{attempt}", "case": key,
                     "prompt": case["prompt"] + ("" if attempt == 1 else
                               "\nCheck the output: use only numbered input IDs, each at most once.")}
                    for key, case in cases.items() if key not in results]
            if not jobs:
                break
            responses = call(journal, [{"id": j["id"], "prompt": j["prompt"]} for j in jobs], 2000)
            for j in jobs:
                r = responses.get(j["id"], {})
                try:
                    if r.get("error") or r.get("content") is None:
                        raise ValueError("no content")
                    results[j["case"]] = parse_response(r["content"], cases[j["case"]]["statements"])
                except ValueError:
                    pass
        out = [{"neighborhood": case["neighborhood"],
                "groups": results.get(key) or [{"heading": m["heading"], "members": [i]}
                                               for i, m in enumerate(case["members"], 1)]}
               for key, case in cases.items()]
        rows, merges = apply_pass(rows, candidates, out, 200 + rnd)
        check(rows, expected, f"pair round {rnd}")
        log.append({"round": rnd, "untried_pairs": untried, "stars": len(stars), "merges": merges,
                    "unresolved_kept_unchanged": len(cases) - len(results), "rows_after": len(rows)})
        write(OUT / f"pair{rnd}.json", {"summary": log[-1], "rows": rows})
        print(json.dumps({"pair": log[-1], "ledger": round(ledger(), 4)}), flush=True)
    return rows, log


# ---------------------------------------------------------------- stage 3
def postings(row):
    return len({tuple(o[:2]) for it in row["statements"] for s in it["sources"] for o in s["occurrences"]})


def hier_round(rnd, roots, expected):
    n = len(roots)
    template = TEMPLATE.read_text()
    max_completion = min(32000, 2000 + 12 * n)
    journal = OUT / f"hier{rnd}_journal.jsonl"
    def prompt_for(indexes):
        lines = [f"{i}. {roots[k]['heading']} (reported by {postings(roots[k])})"
                 for i, k in enumerate(indexes, 1)]
        return template.replace("$items", "\n".join(lines))

    def ask(tag, indexes, max_tokens, attempts):
        """Return groups over root indexes from the first valid attempt, else None."""
        prompt = prompt_for(indexes)
        key = hashlib.sha256(prompt.encode()).hexdigest()[:16]
        for attempt in range(1, attempts + 1):
            suffix = "" if attempt == 1 else "\nUse each numbered input ID at most once across all clusters."
            jid = f"r{rnd}{tag}:{key}:{attempt}"
            r = call(journal, [{"id": jid, "prompt": prompt + suffix}], max_tokens).get(jid, {})
            try:
                if r.get("error") or r.get("finish_reason") not in {None, "stop"}:
                    raise ValueError("incomplete")
                # Drop "Omit..." lines listing left-out IDs; omitted roots stay roots anyway.
                content = "\n".join(line for line in r["content"].splitlines()
                                     if not line.strip().lower().startswith("omit"))
                groups, overlaps = parse_global_response(content, [roots[k] for k in indexes])
                return [{"heading": g["heading"], "members": [indexes[i - 1] for i in g["members"]]}
                        for g in groups], overlaps
            except (ValueError, KeyError, TypeError):
                continue
        return None, None

    # 1) One call over all roots proposes groups.
    order = list(range(n))
    random.Random(f"{rnd}").shuffle(order)
    proposed, overlaps = ask("main", order, max_completion, 3)
    if proposed is None:
        raise RuntimeError(f"Hierarchy round {rnd}: no valid main response in 3 attempts")
    proposals = [g for g in proposed if len(g["members"]) > 1]

    # 2) One confirmation call per proposed group, shown only that group's members.
    #    A merge survives only where the confirmation call groups the roots again.
    #    Confirmation calls run in parallel through one journal batch.
    template_jobs = []
    for gi, g in enumerate(proposals, 1):
        prompt = prompt_for(g["members"])
        key = hashlib.sha256(prompt.encode()).hexdigest()[:16]
        template_jobs.append({"id": f"r{rnd}c{gi}:{key}:1", "prompt": prompt})
    # Output limit scales with group size (a 424-member group needs far more than 2,000 tokens).
    confirm_tokens = min(32000, 2000 + 12 * max((len(g["members"]) for g in proposals), default=0))
    if template_jobs:
        call(journal, template_jobs, confirm_tokens)
    confirm_log, accepted = [], []
    for gi, g in enumerate(proposals, 1):
        sub, _ = ask(f"c{gi}", g["members"], confirm_tokens, 2)
        if sub is None:
            confirm_log.append({"proposed": g["heading"], "outcome": "confirm_failed_dropped"})
            continue
        kept = [s for s in sub if len(s["members"]) > 1]
        if len(kept) == 1 and set(kept[0]["members"]) == set(g["members"]):
            accepted.append((g["members"], g["heading"]))
            confirm_log.append({"proposed": g["heading"], "outcome": "confirmed"})
        elif kept:
            accepted.extend((s["members"], s["heading"]) for s in kept)
            confirm_log.append({"proposed": g["heading"], "outcome": "split",
                                "kept": [s["heading"] for s in kept],
                                "released": len(g["members"]) - sum(len(s["members"]) for s in kept)})
        else:
            confirm_log.append({"proposed": g["heading"], "outcome": "rejected"})
    # Big-group check: a group over BIG_GROUP members is sent alone again and only
    # what that call regroups is kept (up to BIG_GROUP_LEVELS times).
    rechecks = []
    for level in range(1, BIG_GROUP_LEVELS + 1):
        big = [(m, h) for m, h in accepted if len(m) > BIG_GROUP]
        if not big:
            break
        accepted = [(m, h) for m, h in accepted if len(m) <= BIG_GROUP]
        tokens = min(32000, 2000 + 12 * max(len(m) for m, _ in big))
        batch = []
        for bi, (members, _) in enumerate(big, 1):
            prompt = prompt_for(members)
            batch.append({"id": f"r{rnd}big{level}.{bi}:{hashlib.sha256(prompt.encode()).hexdigest()[:16]}:1",
                          "prompt": prompt})
        call(journal, batch, tokens)  # all rechecks at this level in parallel
        for bi, (members, heading) in enumerate(big, 1):
            sub, _ = ask(f"big{level}.{bi}", members, tokens, 2)
            kept = [s for s in (sub or []) if len(s["members"]) > 1]
            if len(kept) == 1 and set(kept[0]["members"]) == set(members):
                accepted.append((members, heading))
                rechecks.append({"heading": heading, "size": len(members), "outcome": "kept_whole"})
                continue
            accepted.extend((s["members"], s["heading"]) for s in kept)
            rechecks.append({"heading": heading, "size": len(members),
                             "outcome": "failed_dropped" if sub is None else "split",
                             "kept_sizes": sorted((len(s["members"]) for s in kept), reverse=True)})
    grouped = {i for members, _ in accepted for i in members}
    clusters = accepted + [([i], None) for i in range(n) if i not in grouped]

    new_roots, events = [], []
    for gi, (members, heading) in enumerate(sorted(clusters, key=lambda c: min(c[0])), 1):
        if len(members) == 1:
            new_roots.append(roots[members[0]])
            continue
        group = [roots[i] for i in members]
        # Fold-in: exactly one member is a parent and every other member is a leaf.
        # The leaves join that parent, which keeps its own heading. Two or more
        # parents always get a new parent above them, side by side.
        parents = [r for r in group if r.get("children")]
        host = parents[0] if len(parents) == 1 else None
        if host is not None:
            others = [r for r in group if r is not host]
            heading = host["heading"]
            node = {**host, "children": host["children"] + others,
                    "statements": host["statements"] + [it for r in others for it in r["statements"]]}
            events.append({"type": "absorbed", "heading": heading, "host_was": host["heading"],
                           "added": [r["heading"] for r in others]})
        else:
            node = {"root_id": f"h{rnd}:g{gi}", "heading": heading, "children": group,
                    "statements": [it for r in group for it in r["statements"]]}
            events.append({"type": "new_parent", "heading": heading,
                           "children": [r["heading"] for r in group]})
        new_roots.append(node)
    check(new_roots, expected, f"hierarchy round {rnd}")
    summary = {"round": rnd, "input_roots": n, "output_roots": len(new_roots),
               "new_parents": sum(e["type"] == "new_parent" for e in events),
               "absorbed_into_existing": sum(e["type"] == "absorbed" for e in events),
               "main_overlaps_resolved": overlaps, "proposed_groups": len(proposals),
               "confirm_outcomes": dict(Counter(c["outcome"] for c in confirm_log)),
               "big_group_rechecks": rechecks}
    write(OUT / f"hier{rnd}.json", {"summary": summary, "events": events, "proposed": proposals,
                                     "confirmations": confirm_log, "roots": new_roots})
    return summary, events, new_roots


# ---------------------------------------------------------------- leftover placement
REPO = Path(__file__).resolve().parents[5]           # tasknet-system checkout holding aggregate/
MIN_WORKERS = 2                                      # TaskNet's publishing floor (aggregate/aggregation/cluster.py)


def load_tasknet_prompt(name):
    """TaskNet's load_prompt: expand {{include:x}} from aggregate/prompts recursively."""
    root = REPO / "aggregate" / "prompts"
    def find(nm):
        return next(root.rglob(f"{nm}.txt"))
    def expand(nm, seen=()):
        text = find(nm).read_text()
        return re.sub(r"\{\{include:([\w/]+)\}\}", lambda m: expand(m.group(1), seen + (nm,)), text)
    return expand(name)


def place_leftovers(roots, expected, tag):
    """TaskNet's disposer (aggregate/aggregation/coverage.py + dispose.txt) on the hierarchy's leftovers.

    Published tasks: top-level groups with sub-groups and >= MIN_WORKERS postings. Pool: top-level groups the
    hierarchy never grouped. Each pool item is judged alone against the numbered task list (pool wording:
    "filed under no task at all"); FILE needs two independent draws agreeing on the same task, as in the
    original. Filed items join that task as children; the rest stay in the tree, flagged pool=True with their
    verdict, and are not counted as published groups.
    """
    from string import Template
    published = [i for i, r in enumerate(roots) if r.get("children") and postings(r) >= MIN_WORKERS]
    pool = [i for i, r in enumerate(roots) if not r.get("children")]
    tasks = "\n".join(f"{n}. {roots[i]['heading']}" for n, i in enumerate(published, 1))
    template = Template(load_tasknet_prompt("dispose"))
    where = ("This activity is in the pile — it is filed under no task at all, so there is nothing "
             "to leave it in and FILE must earn its place on the statement's own words.")
    jobs, meta = [], {}
    for i in pool:
        activity = "; ".join(it["statement"] for it in roots[i]["statements"][:5])
        prompt = template.safe_substitute(occupation="Software Developers", tasks=tasks, atom=activity,
                                          home=where, home_members="(no other activities are filed there)")
        key = hashlib.sha256(prompt.encode()).hexdigest()[:16]
        for draw in (1, 2):
            jid = f"place{tag}:{key}:d{draw}"
            jobs.append({"id": jid, "prompt": prompt})
            meta[jid] = (i, draw)
    responses = call(OUT / f"place{tag}_journal.jsonl", jobs, 1500)
    verdicts = {}
    for jid, (i, draw) in meta.items():
        try:
            raw = responses[jid]["content"]
            verdicts[(i, draw)] = json.loads(re.search(r"\{.*\}", raw, re.DOTALL).group(0))
        except (KeyError, TypeError, AttributeError, ValueError):
            verdicts[(i, draw)] = {"fate": "ERR"}
    attach, log = {}, []
    for i in pool:
        a, b = verdicts[(i, 1)], verdicts[(i, 2)]
        fa, fb = str(a.get("fate", "")).upper(), str(b.get("fate", "")).upper()
        agreed = fa == fb and a.get("task") == b.get("task")
        entry = {"heading": roots[i]["heading"], "draw1": [fa, a.get("task")], "draw2": [fb, b.get("task")]}
        if agreed and fa == "FILE" and isinstance(a.get("task"), int) and 1 <= a["task"] <= len(published):
            target = published[a["task"] - 1]
            attach.setdefault(target, []).append(i)
            entry.update(outcome="filed", under=roots[target]["heading"])
        else:
            entry["outcome"] = (fa.lower() if agreed else "no_concurrence")
        log.append(entry)
    filed = {i for v in attach.values() for i in v}
    out = []
    for i, r in enumerate(roots):
        if i in filed:
            continue
        if i in attach:
            extra = [roots[j] for j in attach[i]]
            r = {**r, "children": r["children"] + extra,
                 "statements": r["statements"] + [it for x in extra for it in x["statements"]]}
        elif i in pool:
            e = next(x for x in log if x["heading"] == r["heading"])
            r = {**r, "pool": True, "pool_verdict": e["outcome"]}
        out.append(r)
    check(out, expected, "leftover placement")
    summary = {"published_tasks_offered": len(published), "pool_items": len(pool), "filed": len(filed),
               "outcomes": dict(Counter(e["outcome"] for e in log))}
    write(OUT / f"placement{tag}.json", {"summary": summary, "log": log})
    return out, summary


def compact_wrappers(node):
    """Remove redundant layers after the run; no API calls, groupings unchanged.

    A parent is redundant when one of its children is itself a parent and either
    has the same heading or holds >= WRAPPER_SHARE of the parent's statements.
    That child's children and the parent's other children are joined under one
    node, which keeps the parent's (broader, TaskNet-given) heading. Repeats until
    no redundant layer is left at that node; works bottom-up.
    """
    if not node.get("children"):
        return node, 0
    removed = 0
    kids = []
    for child in node["children"]:
        child, n = compact_wrappers(child)
        removed += n
        kids.append(child)
    node = {**node, "children": kids}
    while True:
        total = len(node["statements"])
        dominant = next((c for c in node["children"] if c.get("children") and (
            norm(c["heading"]) == norm(node["heading"]) or len(c["statements"]) >= WRAPPER_SHARE * total)), None)
        if dominant is None:
            return node, removed
        others = [c for c in node["children"] if c is not dominant]
        node = {**node, "children": dominant["children"] + others}
        removed += 1


def compact_tree(roots, expected):
    out, removed = [], 0
    for r in roots:
        r, n = compact_wrappers(r)
        out.append(r)
        removed += n
    check(out, expected, "wrapper compaction")
    return out, removed


def tree_stats(tree):
    def depth(n):
        return 1 + max((depth(c) for c in n.get("children", [])), default=0)
    internal = []

    def walk(n):
        if n.get("children"):
            internal.append(n)
            for c in n["children"]:
                walk(c)
    for r in tree:
        walk(r)
    same = sum(1 for n in internal for c in n["children"] if norm(c["heading"]) == norm(n["heading"]))
    dom = sum(1 for n in internal
              if max(len(c["statements"]) for c in n["children"]) >= .9 * len(n["statements"]))
    total = sum(len(r["statements"]) for r in tree)
    biggest = max(tree, key=lambda r: len(r["statements"]))
    return {"roots": len(tree), "published_roots": sum(1 for r in tree if not r.get("pool")),
            "pool_roots": sum(1 for r in tree if r.get("pool")), "max_depth": max(depth(r) for r in tree), "internal_nodes": len(internal),
            "parent_child_same_heading": same, "one_child_ge_90pct": dom,
            "largest_root": biggest["heading"],
            "largest_root_share": round(len(biggest["statements"]) / total, 3)}


def rounds_markdown(hier_log, all_events):
    md = ["# Full-coverage rerun: hierarchy rounds", "",
          "Each round sends all roots to TaskNet once; each proposed group is then sent back alone "
          "and kept only where that confirmation call groups the roots again. \"Absorbed\" means "
          "the roots joined an existing parent instead of adding a level.", ""]
    for s, events in zip(hier_log, all_events):
        md += [f"## Round {s['round']}: {s['input_roots']} roots → {s['output_roots']}", "",
               f"Proposed {s['proposed_groups']} groups; confirmation outcomes: "
               f"{s['confirm_outcomes']}.", ""]
        for rc in s.get("big_group_rechecks", []):
            md += [f"Big-group check: \"{rc['heading']}\" ({rc['size']} members) → {rc['outcome']}"
                   + (f", kept sizes {rc['kept_sizes']}" if rc.get("kept_sizes") else ""), ""]
        if not events:
            md += ["No consensus groups; stopped.", ""]
        for e in events:
            if e["type"] == "new_parent":
                md.append(f"**{e['heading']}** (new parent)")
                md += [f"- {c}" for c in e["children"]]
            else:
                md.append(f"**{e['heading']}** (absorbed into existing parent \"{e['host_was']}\")")
                md += [f"- + {c}" for c in e["added"]]
            md.append("")
    return "\n".join(md) + "\n"


def main():
    OUT.mkdir(exist_ok=True)
    rows, added, expected = initial_rows()
    postings_all = len({k[:2] for k in expected})
    start = {"stage1_rows": len(rows), "added_tree_nodes": added,
             "occurrences": sum(expected.values()), "postings": postings_all}
    print(json.dumps(start), flush=True)
    saved = OUT / "flat_stable.json"
    if saved.exists():
        flat = json.loads(saved.read_text())
        rows, flat_log = flat["rows"], flat["summary"]
        check(rows, expected, "saved flat_stable.json")
        print(json.dumps({"flat": "loaded saved flat_stable.json", "rows": len(rows)}), flush=True)
    else:
        rows, flat_log = flat_stage(rows, expected)
        write(saved, {"summary": flat_log, "rows": rows})
    paired = OUT / "flat_pairs_stable.json"
    if paired.exists():
        p = json.loads(paired.read_text())
        rows, pair_log = p["rows"], p["summary"]
        check(rows, expected, "saved flat_pairs_stable.json")
    else:
        rows, pair_log = pair_stage(rows, expected)
        write(paired, {"summary": pair_log, "rows": rows})
    flat_log = {"complete_linkage_rounds": flat_log, "pair_rounds": pair_log}
    roots = [{**r, "root_id": r["row_id"]} for r in rows]
    hier_log, all_events = [], []
    for rnd in range(1, MAX_HIER_ROUNDS + 1):
        summary, events, roots = hier_round(rnd, roots, expected)
        hier_log.append(summary)
        all_events.append(events)
        print(json.dumps({"hier": summary, "ledger": round(ledger(), 4)}), flush=True)
        (OUT / "ROUNDS.md").write_text(rounds_markdown(hier_log, all_events))
        if not events:
            stop = "zero_change_round"
            break
        if summary["input_roots"] - summary["output_roots"] < MIN_ROUND_CHANGE:
            stop = f"round_removed_fewer_than_{MIN_ROUND_CHANGE}_roots"
            break
    else:
        stop = "max_rounds"
    final = {"source": "tree_root_prompt_confirmed_200.json", **start,
             "occurrences_validated_every_round": True,
             "flat_rounds": flat_log, "hierarchy_rounds": hier_log,
             "stop_reason": stop,
             "tree_stats": tree_stats(roots), "ledger_cost": round(ledger(), 6)}
    write(OUT / "tree.json", {"summary": final, "tree": {"heading": "Software Developers", "children": roots}})
    print(json.dumps(final), flush=True)
    placed, placement = place_leftovers(roots, expected, "")
    print(json.dumps({"placement": placement, "ledger": round(ledger(), 4)}), flush=True)
    write_compact(placed, expected, {**final, "placement": placement})


def write_compact(roots, expected, final):
    compact, removed = compact_tree(roots, expected)
    summary = {**final, "wrapper_layers_removed": removed, "tree_stats_raw": final["tree_stats"],
               "tree_stats": tree_stats(compact)}
    write(OUT / "tree_compact.json", {"summary": summary,
                                      "tree": {"heading": "Software Developers", "children": compact}})
    print(json.dumps({"compact": summary["tree_stats"], "wrapper_layers_removed": removed}), flush=True)


def compact_only():
    """Compact an existing tree.json without any API calls."""
    _, _, expected = initial_rows()
    saved = json.loads((OUT / "tree.json").read_text())
    write_compact(saved["tree"]["children"], expected, saved["summary"])


def place_only():
    """Run leftover placement on an existing tree.json, then compact."""
    _, _, expected = initial_rows()
    saved = json.loads((OUT / "tree.json").read_text())
    placed, placement = place_leftovers(saved["tree"]["children"], expected, "_existing")
    print(json.dumps({"placement": placement}), flush=True)
    write_compact(placed, expected, {**saved["summary"], "placement": placement})


if __name__ == "__main__":
    if "--compact-only" in sys.argv:
        compact_only()
    elif "--place-only" in sys.argv:
        place_only()
    else:
        main()

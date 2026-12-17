"""Shape of one or more built task lists, side by side (no model): size, breadth of the largest task, tasks near the
posting floor, and, with a scope, written statements that left the topic.

    python list_report.py [--scope ai] [--near-floor 15] <pilot folder> [<pilot folder> ...]

Reads <pilot>/consolidate/overlap_qg/final_statements_folded.json and <pilot>/run/pool_qg/single_run/task_list_folded.json.
Works on any list; --scope only adds the out-of-scope count.
"""
import argparse
import collections
import json
import os

import scope as S


def task_postings(node) -> dict:
    """year -> set of posting ids with a member statement under this task."""
    acc = collections.defaultdict(set)

    def walk(n):
        for st in n.get("statements", []):
            for src in st["sources"]:
                for o in src["occurrences"]:
                    acc[o[0]].add(o[1])
        for ch in n.get("children", []):
            walk(ch)

    walk(node)
    return acc


def report(pilot: str, sc, near_floor: int) -> dict:
    fin = json.load(open(f"{pilot}/consolidate/overlap_qg/final_statements_folded.json"))
    tree = json.load(open(f"{pilot}/run/pool_qg/single_run/task_list_folded.json"))["tree"]["children"]
    by = {n["heading"]: task_postings(n) for n in tree}
    tasks, everyone = [], collections.defaultdict(set)
    for r in fin:
        acc = collections.defaultdict(set)
        for h in r["task_headings"]:
            for y, ids in by.get(h, {}).items():
                acc[y] |= ids
        for y, ids in acc.items():
            everyone[y] |= ids
        tasks.append({"statement": r["statement"], "by_year": {int(y): len(v) for y, v in sorted(acc.items())},
                      "postings": sum(len(v) for v in acc.values())})
    tasks.sort(key=lambda t: -t["postings"])
    total = sum(len(v) for v in everyone.values())
    return {
        "pilot": os.path.basename(pilot.rstrip("/")),
        "tasks": len(tasks),
        "postings_in_a_task": {int(y): len(v) for y, v in sorted(everyone.items())},
        "largest_task_share_of_postings": round(tasks[0]["postings"] / total, 3) if tasks else None,
        "largest_task": tasks[0]["statement"] if tasks else None,
        "tasks_near_floor": sum(t["postings"] < near_floor for t in tasks),
        "out_of_scope_statements": None if sc is None else [t["statement"] for t in tasks if not sc.match(t["statement"])],
        "list": tasks,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pilots", nargs="+")
    ap.add_argument("--scope")
    ap.add_argument("--near-floor", type=int, default=15)
    ap.add_argument("--json")
    a = ap.parse_args()
    sc = S.load(a.scope) if a.scope else None
    reps = [report(p, sc, a.near_floor) for p in a.pilots]
    for r in reps:
        oos = "" if sc is None else f" | out of scope {len(r['out_of_scope_statements'])}"
        print(f"\n## {r['pilot']}: {r['tasks']} tasks | postings in a task {r['postings_in_a_task']} | largest task "
              f"{100 * r['largest_task_share_of_postings']:.0f}% of postings | under {a.near_floor} postings: {r['tasks_near_floor']}{oos}")
        for t in r["list"]:
            print("  " + " | ".join(f"{t['by_year'].get(y, 0):4d}" for y in sorted(r["postings_in_a_task"])) + f" | {t['statement'][:120]}")
    if a.json:
        json.dump(reps, open(a.json, "w"), indent=1, ensure_ascii=False)


if __name__ == "__main__":
    main()

"""Keep only the task statements that are in a scope (rule, no model), before a scoped list build.

    python scope_filter.py <scope name or file> <tasks_all.jsonl in> <tasks_all.jsonl out> [--report report.json]

Each input row is {"id": [year, posting_id, sentence_index], "tasks": [statement, ...]}. A row is kept with only its
in-scope statements and dropped when it has none. See scope.py.
"""

import argparse
import collections
import json

import scope as S


def filter_rows(rows, sc: S.Scope):
    """Yields (row with only in-scope statements, matched terms) for rows that keep at least one statement."""
    for r in rows:
        hits = [(t, sc.match(t)) for t in r["tasks"]]
        keep = [(t, m) for t, m in hits if m]
        if keep:
            yield {"id": r["id"], "tasks": [t for t, _ in keep]}, [m.lower() for _, m in keep]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scope")
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--report")
    a = ap.parse_args()
    sc = S.load(a.scope)
    rows = [json.loads(line) for line in open(a.src)]
    all_posts, kept_posts, terms = collections.defaultdict(set), collections.defaultdict(set), collections.Counter()
    n_out = 0
    for r in rows:
        all_posts[r["id"][0]].add(r["id"][1])
    with open(a.out, "w") as fh:
        for r, matched in filter_rows(rows, sc):
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
            kept_posts[r["id"][0]].add(r["id"][1])
            terms.update(matched)
            n_out += len(r["tasks"])
    rep = {
        "scope": sc.name,
        "statements_in": sum(len(r["tasks"]) for r in rows),
        "statements_kept": n_out,
        "postings_in": {str(y): len(v) for y, v in sorted(all_posts.items())},
        "postings_with_scope_statement": {str(y): len(v) for y, v in sorted(kept_posts.items())},
        "top_terms": terms.most_common(30),
    }
    if a.report:
        json.dump(rep, open(a.report, "w"), indent=1)
    print(json.dumps({k: v for k, v in rep.items() if k != "top_terms"}))


if __name__ == "__main__":
    main()

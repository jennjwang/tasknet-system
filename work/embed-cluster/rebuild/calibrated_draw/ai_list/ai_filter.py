"""Keep only AI-worded task statements (rule, no model): tasks_all.jsonl -> tasks_all.jsonl for the AI list build.

    python ai_filter.py <tasks_all.jsonl in> <tasks_all.jsonl out> [--report report.json]
Each input row is {"id": [year, posting_id, sentence_index], "tasks": [statement, ...]}; a row is kept with only its AI statements, and
dropped when it has none. The rule is the statement-level definition of an AI task for the separate AI task list (owner 2026-12-16).
Spot check on sdev_pilot_8000: 1,164 statements in 511 postings matched, 49 of 50 read were about AI ("fine-tune" now needs a model).
"""
import argparse, collections, json, re

AI = re.compile(
    r"(?i)\bAI\b|\bA\.I\.|artificial intelligence|machine[- ]learning|\bML\b|\bMLOps\b|\bLLMs?\b|language models?|generative|gen ?ai\b"
    r"|\bprompts?\b|prompt engineering|copilot|chatgpt|\bGPT\b|\bagentic\b|ai agents?|neural|deep learning|\bNLP\b|computer vision|\bRAG\b"
    r"|retrieval[- ]augmented|fine[- ]tun\w*(?: \w+){0,3} (?:models?|llms?)|(?:models?|llms?) fine[- ]tun|embeddings?\b|vector (?:database|store|search)"
    r"|predictive models?|train(?:ing)? (?:\w+ ){0,2}models?|model (?:training|inference|serving|deployment)|inference")


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("src"); ap.add_argument("out"); ap.add_argument("--report")
    a = ap.parse_args(); n_in = n_out = 0; post = collections.defaultdict(set); allp = collections.defaultdict(set); terms = collections.Counter()
    with open(a.out, "w") as fh:
        for l in open(a.src):
            r = json.loads(l); y, pid = r["id"][0], r["id"][1]; allp[y].add(pid); n_in += len(r["tasks"])
            keep = [t for t in r["tasks"] if AI.search(t)]
            if keep:
                for t in keep: terms[AI.search(t).group(0).lower()] += 1
                n_out += len(keep); post[y].add(pid); fh.write(json.dumps({"id": r["id"], "tasks": keep}, ensure_ascii=False) + "\n")
    rep = {"statements_in": n_in, "statements_kept": n_out, "postings_in": {str(y): len(v) for y, v in sorted(allp.items())},
           "postings_with_ai_statement": {str(y): len(v) for y, v in sorted(post.items())}, "top_terms": terms.most_common(30)}
    if a.report: json.dump(rep, open(a.report, "w"), indent=1)
    print(json.dumps({k: v for k, v in rep.items() if k != "top_terms"}))


if __name__ == "__main__":
    main()

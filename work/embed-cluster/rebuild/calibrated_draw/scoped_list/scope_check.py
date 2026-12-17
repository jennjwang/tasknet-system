"""After a scoped list build: every written task statement must be in scope (rule), else it is rewritten.

    python scope_check.py <scope> <final_statements.json> --task-list <task_list.json> [--rewrite] [--model claude-haiku-5-5]
                          [--occupation "Software Developers"] [--out <file>] [--cap-usd 2]

A statement fails when the scope's pattern does not match it (for the AI list: a task statement that never names AI).
Without --rewrite the failures are only reported. With --rewrite the writer model is given the statement, the scope's
requirement and up to 30 member statements, and asked for the same task with the scoped thing named; a rewrite is kept
only if it then passes the rule (3 tries), otherwise the statement is left as it was and marked. No task is added,
removed or merged here.

Writes <out> (default: <input name>_scoped.json; rows gain "scope": ok | rewritten | failed, and "statement_before"
when rewritten) and scope_check.json next to it (counts, each failure, share of each task's member statements that
are in scope, spend). Key: $NEW_API_KEY and $CLAUDE_BASE_URL, else the .env file named by $TL_ENV_FILE; never printed.
"""

import argparse
import json
import os
import random

import scope as S

PRICE = {"claude-haiku-5-5": (1e-6, 5e-6)}  # $ per input / output token, for the spend estimate only
PROMPT = """Occupation: {occ}
This task list covers only: {label}.

Task statement (written from the member statements below):
{statement}

Member statements from job postings ({n} of {total}):
{members}

The task statement does not meet this requirement: {requirement}
Rewrite it so that it does, and still states the task the members describe. One sentence, imperative, the same breadth
as the members; add nothing the members do not say. Reply with the statement only."""


def members_by_heading(task_list: dict) -> dict:
    """heading -> every member statement under that task (any depth)."""

    def walk(n):
        out = [s["statement"] for s in n.get("statements", [])]
        for ch in n.get("children", []):
            out += walk(ch)
        return out

    return {n["heading"]: walk(n) for n in task_list["tree"]["children"]}


def gateway():
    from openai import OpenAI

    key, url = os.environ.get("NEW_API_KEY"), os.environ.get("CLAUDE_BASE_URL")
    if not (key and url):
        from dotenv import dotenv_values

        v = dotenv_values(os.environ.get("TL_ENV_FILE", ".env"))
        key, url = v.get("NEW_API_KEY"), v.get("CLAUDE_BASE_URL")
    if not (key and url):
        raise SystemExit("STOP: no gateway key: set NEW_API_KEY and CLAUDE_BASE_URL, or TL_ENV_FILE")
    return OpenAI(api_key=key, base_url=url, timeout=120, max_retries=2)


def rewrite(client, model, prompt, sc: S.Scope, tries=3):
    """(rewritten statement or None, spend in $)."""
    spend = 0.0
    for _ in range(tries):
        r = client.chat.completions.create(model=model, messages=[{"role": "user", "content": prompt}], max_tokens=300)
        p_in, p_out = PRICE.get(model, (3e-6, 15e-6))
        spend += r.usage.prompt_tokens * p_in + r.usage.completion_tokens * p_out
        text = (r.choices[0].message.content or "").strip().strip('"').split("\n")[0].strip()
        if text and sc.match(text):
            return text, spend
    return None, spend


def check(rows, members, sc: S.Scope):
    """Marks each row ok / failed by the rule and adds the share of its member statements that are in scope."""
    for r in rows:
        mem = [m for h in r.get("task_headings", []) for m in members.get(h, [])]
        r["scope"] = "ok" if sc.match(r["statement"]) else "failed"
        r["members_in_scope"] = round(sum(bool(sc.match(m)) for m in mem) / len(mem), 3) if mem else None
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("scope")
    ap.add_argument("statements")
    ap.add_argument("--task-list", required=True)
    ap.add_argument("--rewrite", action="store_true")
    ap.add_argument("--model", default="claude-haiku-5-5")
    ap.add_argument("--occupation", default=None)
    ap.add_argument("--out")
    ap.add_argument("--cap-usd", type=float, default=2.0)
    a = ap.parse_args()
    sc = S.load(a.scope)
    rows = json.load(open(a.statements))
    tl = json.load(open(a.task_list))
    members = members_by_heading(tl)
    occ = a.occupation or tl["tree"].get("heading", "")
    check(rows, members, sc)
    failed = [r for r in rows if r["scope"] == "failed"]
    spend, client = 0.0, None
    for r in failed if a.rewrite else []:
        if spend >= a.cap_usd:
            print(f"STOPPED at the cap (${a.cap_usd}); remaining failures left as they are")
            break
        client = client or gateway()
        mem = [m for h in r.get("task_headings", []) for m in members.get(h, [])]
        show = random.Random(0).sample(mem, min(30, len(mem)))
        prompt = PROMPT.format(
            occ=occ,
            label=sc.label,
            statement=r["statement"],
            n=len(show),
            total=len(mem),
            members="\n".join(f"- {m}" for m in show),
            requirement=sc.requirement,
        )
        new, cost = rewrite(client, a.model, prompt, sc)
        spend += cost
        if new:
            r["statement_before"], r["statement"], r["scope"] = r["statement"], new, "rewritten"
    out = a.out or a.statements.replace(".json", "_scoped.json")
    json.dump(rows, open(out, "w"), indent=1, ensure_ascii=False)
    rep = {
        "scope": sc.name,
        "statements": len(rows),
        "failed_the_rule": len(failed),
        "rewritten": sum(r["scope"] == "rewritten" for r in rows),
        "still_failing": sum(r["scope"] == "failed" for r in rows),
        "spend_usd": round(spend, 4),
        "failures": [
            {
                "before": r.get("statement_before", r["statement"]),
                "after": r["statement"] if r["scope"] == "rewritten" else None,
                "postings": r.get("n_postings_full_task"),
                "members_in_scope": r["members_in_scope"],
            }
            for r in failed
        ],
    }
    json.dump(rep, open(os.path.join(os.path.dirname(out), "scope_check.json"), "w"), indent=1, ensure_ascii=False)
    print(json.dumps(rep, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()

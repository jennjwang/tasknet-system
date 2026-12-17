"""Redivis side of the calibrated draw. MAC STEP (queries run on Redivis; the Mac only receives metadata and the drawn texts).
Run in this order (calib_occ.py does all of it):

  frame     <out> <O*NET code>   every distinct posting text of the occupation in each window (US, Jan 1 - May 8, description > 200 chars),
                                 METADATA ONLY, with the company's NAICS (individual_company_ref: posting company, else its ultimate parent)
                                 and salary_posted (some copy has an employer-posted salary: salary_predicted false/0, salary $20k-$500k).
                                 Deterministic (lowest job_id copy per text). -> <out>/frame_<y>.parquet. Software Developers: ~1 min/year.
  headcount <out> <O*NET code>   the occupation's employment stock from Revelio profiles (individual_position, US, active on Jan 1, Revelio
                                 sampling weight): per ultimate parent -> headcount_<y>.parquet; per state x seniority x NAICS-2 ->
                                 headcount_cells_<y>.parquet. ~20 s/year.
  (calib_draw.py runs here)
  bodies    <out> --name <draw>  texts (sha1-checked against id), mapped role and salaries of the drawn postings, plus rule-based seniority and
                                 required years (seniority_rule.py). Writes occ_pull.py's layout into <out>/<draw>/ so occ_launch / occ_run use
                                 it unchanged: <y>_emp.parquet, <y>_meta.parquet, covariates.parquet, salaries.parquet; plus calib_<y>.json
                                 and headcount_<y>.parquet for calib_refine.py. A redraw reuses texts already fetched.

Common flags: --years 2021,2026, --force (redo; nothing is overwritten otherwise). The Redivis token is read from CALIB_REDIVIS_ENV
(a .env file with REDIVIS_API_TOKEN) and never printed. Run through ./calib.sh pull ... (supplies the uv dependencies).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time

import pandas as pd

FULL = "stanfordgsblibrary.revelio_labs_workforce_data:44c2:v7_0.postings_cosmos_individual:19y0"
POS = "stanfordgsblibrary.revelio_labs_workforce_data:44c2:v7_0.individual_position:8xgp"
CREF = "stanfordgsblibrary.revelio_labs_workforce_data:44c2:v7_0.individual_company_ref:grsx"
ENV = os.environ.get("CALIB_REDIVIS_ENV", "/Users/jenniferwang/PhD/tasknet/onet/.env")
SR_DIR = os.environ.get("CALIB_SENIORITY_RULE_DIR", "/Users/jenniferwang/PhD/tasknet/tasknet-system/work/embed-cluster/recover")   # seniority_rule.py, as occ_pull.py
BATCH = 2000
SAL_MIN, SAL_MAX = 20_000, 500_000   # employer-posted salary = salary_predicted false/0 and salary in this range (as salpull/salaried_pull.py)
POSTED_SALARY = (f"(CAST(salary_predicted AS STRING) IN ('false', '0', '0.0') AND SAFE_CAST(salary AS FLOAT64) BETWEEN {SAL_MIN} AND {SAL_MAX})")
# AI screen for sampling only (which postings to draw for the AI task list); the statement-level rule decides what counts as an AI task.
AI_GEN = (r"(?i)generative ai|gen ?ai\b|\bllms?\b|large language model|chatgpt|\bgpt[- ]?\d|copilot|prompt engineering|openai|anthropic|\bclaude\b|langchain"
          r"|\brag\b|retrieval[- ]augmented|agentic|ai agents?|ai[- ]assisted|ai[- ]powered|ai tools|ai coding")
AI_ANY = AI_GEN + r"|machine learning|artificial intelligence|\bai\b|\bml\b|deep learning|\bnlp\b|neural network"
FRAME_MAX = 1_500_000   # raw postings in a window above which the frame is a uniform random subsample of distinct texts (Mac memory; sdev 2026 = 562k raw, 318k texts, is fine)


def redivis_client():
    from dotenv import dotenv_values
    v = dotenv_values(ENV); os.environ["REDIVIS_API_TOKEN"] = v.get("REDIVIS_API_TOKEN") or v.get("REDIVIS_TOKEN") or ""
    import redivis
    return redivis


def window(soc: str, y: int, alias: str = "") -> str:
    a = f"{alias}." if alias else ""
    return (f"{a}onet_code='{soc}' AND {a}country='United States' AND {a}post_date>='{y}-01-01' AND {a}post_date<'{y}-05-09' "
            f"AND {a}description IS NOT NULL AND LENGTH({a}description) > 200")


def sql_frame(soc: str, y: int, keep: float = 1.0) -> str:
    """Deterministic: every per-text field comes from the text's copy with the lowest job_id (ANY_VALUE picks an arbitrary copy, so two pulls
    could label a text differently and the draw would not reproduce); one NAICS per company = MIN over its reference rows."""
    return f"""WITH g AS (
  SELECT TO_HEX(SHA1(description)) id, MIN(post_date) post_date, MIN(job_id) job_id, COUNT(*) n_dupes,
    COALESCE(LOGICAL_OR({POSTED_SALARY}), FALSE) salary_posted,
    ARRAY_AGG(STRUCT(onet_code, title_raw, state, metro_area, rcid, company, ultimate_parent_company_name, ultimate_parent_rcid, rics_k50,
                     remote_type, source_staffingfirms, seniority) ORDER BY job_id LIMIT 1)[OFFSET(0)] r
  FROM `{FULL}` WHERE {window(soc, y)} GROUP BY id),
c AS (SELECT rcid, MIN(naics_code) naics FROM `{CREF}` WHERE naics_code IS NOT NULL AND naics_code != '' GROUP BY rcid)
SELECT g.id, g.r.onet_code onet_code, g.post_date, g.job_id, g.r.title_raw title_raw, g.r.state state, g.r.metro_area metro, g.r.rcid rcid,
  g.r.company company, g.r.ultimate_parent_company_name parent, g.r.ultimate_parent_rcid parent_rcid, g.r.rics_k50 industry, g.r.remote_type remote,
  g.r.source_staffingfirms staffing, g.r.seniority seniority, g.n_dupes, g.salary_posted,
  COALESCE(g.r.ultimate_parent_company_name, g.r.company, CAST(g.r.rcid AS STRING)) employer, TO_HEX(SHA1(CONCAT('us{y}cal', g.id))) h,
  COALESCE(c1.naics, c2.naics) naics, IF(c1.naics IS NOT NULL, 'company', IF(c2.naics IS NOT NULL, 'parent', NULL)) naics_from
FROM g LEFT JOIN c c1 ON c1.rcid = g.r.rcid LEFT JOIN c c2 ON c2.rcid = g.r.ultimate_parent_rcid""" + (
        f"\nWHERE MOD(ABS(FARM_FINGERPRINT(g.id)), 1000000) < {int(keep * 1_000_000)}" if keep < 1 else "")


def do_frame(a):
    R = redivis_client()
    for y in a.years:
        o = f"{a.out}/frame_{y}.parquet"
        if os.path.exists(o) and not a.force: print(f"{y}: frame exists"); continue
        t0 = time.time()
        raw = int(R.query(f"SELECT COUNT(*) n FROM `{FULL}` WHERE {window(a.soc, y)}").to_pandas_dataframe(progress=False).n.iloc[0])
        if raw == 0: sys.exit(f"STOP: no {a.soc} postings in {y}'s window (check the O*NET code: Revelio uses the 8-character code, e.g. 15-1252.00)")
        keep = min(1.0, FRAME_MAX / raw)
        f = R.query(sql_frame(a.soc, y, keep)).to_pandas_dataframe(progress=False); f["frame_keep"] = keep
        for c in ("job_id", "rcid", "parent_rcid", "naics"):
            f[c] = f[c].map(lambda v: None if pd.isna(v) else str(int(v)) if isinstance(v, float) else str(v))
        f.to_parquet(o, index=False)
        print(f"{a.soc} {y}: {raw:,} raw postings, kept {keep:.0%} of distinct texts: {len(f):,} texts, {f.employer.nunique():,} employers, naics missing {f.naics.isna().mean():.2%} "
              f"(from parent {(f.naics_from == 'parent').mean():.2%}), employer-posted salary {f.salary_posted.astype(bool).mean():.1%} in {time.time() - t0:.0f}s", flush=True)


def do_aiflag(a):
    """<out>/aiflag_<y>.parquet: id, ai_gen, ai_any for every distinct text of the frame (some copy's description matches the keyword screen)."""
    R = redivis_client()
    for y in a.years:
        o = f"{a.out}/aiflag_{y}.parquet"
        if os.path.exists(o) and not a.force: print(f"{y}: aiflag exists"); continue
        q = f"""SELECT TO_HEX(SHA1(description)) id, LOGICAL_OR(REGEXP_CONTAINS(description, r'''{AI_GEN}''')) ai_gen,
          LOGICAL_OR(REGEXP_CONTAINS(description, r'''{AI_ANY}''')) ai_any FROM `{FULL}` WHERE {window(a.soc, y)} GROUP BY id"""
        d = R.query(q).to_pandas_dataframe(progress=False); d = d[d.ai_any.astype(bool)]
        d.assign(ai_gen=d.ai_gen.astype(bool), ai_any=True).to_parquet(o, index=False)
        print(f"{a.soc} {y}: {len(d):,} texts with an AI/ML term, {int(d.ai_gen.astype(bool).sum()):,} with a generative-AI term", flush=True)


def do_headcount(a):
    R = redivis_client()
    for y in a.years:
        o, oc = f"{a.out}/headcount_{y}.parquet", f"{a.out}/headcount_cells_{y}.parquet"
        if os.path.exists(o) and os.path.exists(oc) and not a.force: print(f"{y}: headcount exists"); continue
        act = (f"onet_code='{a.soc}' AND country='United States' AND startdate <= '{y}-01-01' AND (enddate IS NULL OR enddate > '{y}-01-01')")
        t0 = time.time()
        E = R.query(f"""SELECT CAST(COALESCE(ultimate_parent_rcid, rcid) AS STRING) parent_rcid, MIN(ultimate_parent_company_name) parent_name,
              COUNT(*) n, SUM(weight) w, COUNT(DISTINCT user_id) users FROM `{POS}` WHERE {act} GROUP BY parent_rcid""").to_pandas_dataframe(progress=False)
        C = R.query(f"""SELECT state, seniority, SUBSTR(naics_code, 1, 2) naics2, COUNT(*) n, SUM(weight) w FROM `{POS}` WHERE {act}
              GROUP BY state, seniority, naics2""").to_pandas_dataframe(progress=False)
        E.to_parquet(o, index=False); C.to_parquet(oc, index=False)
        print(f"{a.soc} {y}: {len(E):,} employers, {E.n.sum():,.0f} positions ({E.users.sum():,.0f} users), weighted {E.w.sum():,.0f} in {time.time() - t0:.0f}s", flush=True)


def do_bodies(a):
    """--name <n>: reads draw_<n>_<year>.parquet and writes the occ_pull files into <out>/<n>/ (frames stay in <out>)."""
    R = redivis_client(); src = a.out; dst = a.out + (f"/{a.name}" if a.name else "") + ("_reps" if a.reps else ""); os.makedirs(dst, exist_ok=True)
    sfx = f"{a.name}_" if a.name else ""; prior = [src + (f"/{a.name}" if a.name else "")] if a.reps else []   # --reps: reuse the main draw's texts too
    sys.path.insert(0, SR_DIR); import seniority_rule as SR
    cov, sal = [], []
    for y in a.years:
        e, m = f"{dst}/{y}_emp.parquet", f"{dst}/{y}_meta.parquet"
        if a.reps:   # the union of calib_draw.py --reps samples: every posting drawn in any sample (w, pi are the same in every sample)
            d = pd.read_parquet(f"{src}/reps_pool_{sfx}{y}.parquet")
            d["pool_rank"] = d.id.map(lambda i: hashlib.sha1(f"poolrank:{y}:{i}".encode()).hexdigest()).rank(method="first").astype(int) - 1
        else:
            d = pd.read_parquet(f"{src}/draw_{sfx}{y}.parquet")
        if os.path.exists(e) and os.path.exists(m) and not a.force:
            print(f"{y}: bodies exist"); B = pd.read_parquet(e).set_index("id").body; X = pd.read_parquet(f"{dst}/{y}_x.parquet")
        else:
            soc = str(d.onet_code.dropna().iloc[0]); got = []
            reuse = pd.DataFrame(columns=["id", "job_id", "body"])
            for rd in [dst] + prior:   # a redraw (or the reps union): keep texts already fetched (and verified) for postings still drawn
                if os.path.exists(f"{rd}/{y}_emp.parquet") and os.path.exists(f"{rd}/{y}_x.parquet"):
                    r_ = pd.read_parquet(f"{rd}/{y}_x.parquet").merge(pd.read_parquet(f"{rd}/{y}_emp.parquet", columns=["id", "body"]), on="id")
                    reuse = pd.concat([x for x in (reuse, r_[r_.id.isin(d.id) & ~r_.id.isin(reuse.id)].astype({"job_id": str})) if len(x)], ignore_index=True)
            todo = d[~d.id.isin(reuse.id)]; ids = todo.job_id.dropna().astype(str).tolist()
            if len(reuse): print(f"  {y}: reusing {len(reuse):,} fetched texts, fetching {len(ids):,}", flush=True)
            for k in range(0, len(ids), BATCH):
                q = f"""SELECT CAST(job_id AS STRING) job_id, MIN(description) body, MIN(mapped_role) mapped_role, MIN(salary) salary,
                  MIN(salary_min) salary_min, MIN(salary_max) salary_max, MIN(salary_predicted) salary_predicted
                  FROM `{FULL}` WHERE {window(soc, y)} AND CAST(job_id AS STRING) IN ({",".join(f"'{i}'" for i in ids[k:k + BATCH])}) GROUP BY job_id"""
                got.append(R.query(q).to_pandas_dataframe(progress=False)); print(f"  {y}: {min(k + BATCH, len(ids))}/{len(ids)}", flush=True)
            new = (pd.concat(got).merge(todo[["id", "job_id"]].astype({"job_id": str}), on="job_id", how="right") if got
                   else pd.DataFrame(columns=list(reuse.columns)))
            X = pd.concat([x for x in (reuse, new) if len(x)], ignore_index=True)
            ok = X.body.map(lambda b: isinstance(b, str)) & (X.body.map(lambda b: hashlib.sha1(b.encode()).hexdigest() if isinstance(b, str) else "") == X.id)
            if ok.mean() < 0.99: sys.exit(f"STOP: {y}: only {ok.mean():.1%} of drawn texts came back with a matching sha1")
            X = X[ok]; B = X.set_index("id").body
            d[d.id.isin(B.index)][["id", "onet_code", "post_date"]].assign(body=lambda z: z.id.map(B)).to_parquet(e, index=False)
            fr = pd.read_parquet(f"{src}/frame_{y}.parquet", columns=["employer"]); et = fr.employer.value_counts()
            d.assign(emp_texts=d.employer.map(et))[["id", "title_raw", "job_id", "state", "rcid", "company", "parent", "employer", "pool_rank",
                                                   "n_dupes", "emp_texts"]][d.id.isin(B.index)].to_parquet(m, index=False)
            X.drop(columns="body").to_parquet(f"{dst}/{y}_x.parquet", index=False)
            print(f"{y}: {len(B):,} of {len(d):,} drawn texts in hand and verified", flush=True)
        d = d[d.id.isin(B.index)].merge(X.drop(columns=["body"], errors="ignore").drop(columns="job_id"), on="id", how="left")
        L = [SR.level(t if isinstance(t, str) else "", B.get(i)) for i, t in zip(d.id, d.title_raw)]
        d["rule_level"] = [l[0] for l in L]; d["rule_years"] = [l[1] for l in L]
        sal.append(d[["id", "job_id", "year", "salary", "salary_min", "salary_max", "salary_predicted"]])
        cov.append(d[["id", "title_raw", "job_id", "state", "rcid", "company", "parent", "employer", "pool_rank", "n_dupes", "year", "industry",
                      "metro", "remote", "staffing", "seniority", "mapped_role", "rule_level", "rule_years", "naics", "sector", "tier", "w", "pi"]
                     + [c for c in ("emp_h", "emp_size", "salary_posted") if c in d.columns]])
        # phase-2 inputs (calib_refine.py runs from this folder alone): the targets actually raked to and the draw settings, + the headcount table
        bal = json.load(open(f"{src}/balance_{sfx}{y}.json")); rk = bal["rake"]
        json.dump({"year": y, "name": a.name, "targets": rk["effective_targets"], "n": rk.get("n"), "cap": rk.get("cap"), "base": rk.get("base"),
                   "sector_target": rk.get("sector_target"), "salaried": bal.get("salaried"), "state_targets_from": "OEWS", "rules": rk.get("rules", [])},
                  open(f"{dst}/calib_{y}.json", "w"), indent=1)
        if os.path.exists(f"{src}/headcount_{y}.parquet"): shutil.copy(f"{src}/headcount_{y}.parquet", f"{dst}/headcount_{y}.parquet")
    if os.path.exists(f"{dst}/covariates.parquet") and not a.force: print("covariates exist"); return
    pd.concat(cov).to_parquet(f"{dst}/covariates.parquet", index=False); pd.concat(sal).to_parquet(f"{dst}/salaries.parquet", index=False)
    print(f"covariates {sum(len(c) for c in cov):,} rows written")


def main():
    ap = argparse.ArgumentParser(); sp = ap.add_subparsers(dest="cmd", required=True)
    f = sp.add_parser("frame"); f.add_argument("out"); f.add_argument("soc")
    h = sp.add_parser("headcount"); h.add_argument("out"); h.add_argument("soc")
    g = sp.add_parser("aiflag"); g.add_argument("out"); g.add_argument("soc")
    b = sp.add_parser("bodies"); b.add_argument("out"); b.add_argument("--name", default="hc_full", help="draw name from calib_draw.py (default hc_full)")
    b.add_argument("--reps", action="store_true", help="fetch the union of calib_draw.py --reps samples into <out>/<name>_reps/ (one copy of each text)")
    for p in (f, h, g, b): p.add_argument("--years", default="2021,2026"); p.add_argument("--force", action="store_true")
    a = ap.parse_args(); a.out = a.out.rstrip("/"); a.years = [int(v) for v in a.years.split(",")]; os.makedirs(a.out, exist_ok=True)
    {"frame": do_frame, "headcount": do_headcount, "aiflag": do_aiflag, "bodies": do_bodies}[a.cmd](a)


if __name__ == "__main__":
    main()

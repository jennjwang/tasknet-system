"""Redivis side of the calibrated draw (2026-12-15). MAC STEP, like occ_pull.py (Redivis is reached from the Mac with uv; the queries run on
Redivis, free). Two subcommands, run in this order around calib_draw.py:

  frame  <out> <O*NET code> [--years 2021,2026]
         Every posting of the occupation in the window, METADATA ONLY: Revelio postings table, the O*NET code, United States, description
         > 200 characters, window Jan 1 - May 8 of each year (as occ_pull.py), one row per distinct text (id = sha1 of the text), joined to
         individual_company_ref for the company's NAICS (posting company, else its ultimate parent). Writes <out>/frame_<year>.parquet.
         Software Developers: ~185k texts (2021), ~318k (2026); about a minute per year.
  bodies <out> [--years 2021,2026]
         After calib_draw.py: the texts, mapped role and salaries of the drawn postings (by job_id; the text's sha1 must equal id), plus the
         rule-based seniority. Writes occ_pull.py's layout so occ_launch / occ_run use it unchanged: <out>/<year>_emp.parquet,
         <out>/<year>_meta.parquet, <out>/covariates.parquet (with naics, sector, tier, w, pi added), <out>/salaries.parquet.

Nothing existing is overwritten (--force to redo a step). The Redivis token is read with dotenv_values and never printed.
uv run --no-project --with redivis --with python-dotenv --with pandas --with pyarrow python calib_pull.py frame <out> 15-1252.00
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys
import time

import pandas as pd

FULL = "stanfordgsblibrary.revelio_labs_workforce_data:44c2:v7_0.postings_cosmos_individual:19y0"
CREF = "stanfordgsblibrary.revelio_labs_workforce_data:44c2:v7_0.individual_company_ref:grsx"
ENV = "/Users/jenniferwang/PhD/tasknet/onet/.env"
SR_DIR = "/Users/jenniferwang/PhD/tasknet/tasknet-system/work/embed-cluster/recover"   # seniority_rule.py, as occ_pull.py
BATCH = 2000


def redivis_client():
    from dotenv import dotenv_values
    v = dotenv_values(ENV); os.environ["REDIVIS_API_TOKEN"] = v.get("REDIVIS_API_TOKEN") or v.get("REDIVIS_TOKEN") or ""
    import redivis
    return redivis


def window(soc: str, y: int, alias: str = "") -> str:
    a = f"{alias}." if alias else ""
    return (f"{a}onet_code='{soc}' AND {a}country='United States' AND {a}post_date>='{y}-01-01' AND {a}post_date<'{y}-05-09' "
            f"AND {a}description IS NOT NULL AND LENGTH({a}description) > 200")


def sql_frame(soc: str, y: int) -> str:
    return f"""WITH g AS (
  SELECT TO_HEX(SHA1(description)) id, ANY_VALUE(onet_code) onet_code, MIN(post_date) post_date, MIN(job_id) job_id, ANY_VALUE(title_raw) title_raw,
    ANY_VALUE(state) state, ANY_VALUE(metro_area) metro, MIN(rcid) rcid, ANY_VALUE(company) company, ANY_VALUE(ultimate_parent_company_name) parent,
    ANY_VALUE(ultimate_parent_rcid) parent_rcid, ANY_VALUE(rics_k50) industry, ANY_VALUE(remote_type) remote,
    ANY_VALUE(source_staffingfirms) staffing, ANY_VALUE(seniority) seniority, COUNT(*) n_dupes
  FROM `{FULL}` WHERE {window(soc, y)} GROUP BY id),
c AS (SELECT rcid, ANY_VALUE(naics_code) naics FROM `{CREF}` WHERE naics_code IS NOT NULL AND naics_code != '' GROUP BY rcid)
SELECT g.*, COALESCE(g.parent, g.company, CAST(g.rcid AS STRING)) employer, TO_HEX(SHA1(CONCAT('us{y}cal', g.id))) h,
  COALESCE(c1.naics, c2.naics) naics, IF(c1.naics IS NOT NULL, 'company', IF(c2.naics IS NOT NULL, 'parent', NULL)) naics_from
FROM g LEFT JOIN c c1 ON c1.rcid = g.rcid LEFT JOIN c c2 ON c2.rcid = g.parent_rcid"""


def do_frame(a):
    R = redivis_client()
    for y in a.years:
        o = f"{a.out}/frame_{y}.parquet"
        if os.path.exists(o) and not a.force: print(f"{y}: frame exists"); continue
        t0 = time.time(); f = R.query(sql_frame(a.soc, y)).to_pandas_dataframe(progress=False)
        for c in ("job_id", "rcid", "parent_rcid", "naics"):
            f[c] = f[c].map(lambda v: None if pd.isna(v) else str(int(v)) if isinstance(v, float) else str(v))
        f.to_parquet(o, index=False)
        print(f"{a.soc} {y}: {len(f):,} texts, {f.employer.nunique():,} employers, naics missing {f.naics.isna().mean():.2%} "
              f"(from parent {(f.naics_from == 'parent').mean():.2%}) in {time.time() - t0:.0f}s", flush=True)


def do_bodies(a):
    R = redivis_client()
    sys.path.insert(0, SR_DIR); import seniority_rule as SR
    cov, sal = [], []
    for y in a.years:
        e, m = f"{a.out}/{y}_emp.parquet", f"{a.out}/{y}_meta.parquet"
        d = pd.read_parquet(f"{a.out}/draw_{y}.parquet")
        if os.path.exists(e) and os.path.exists(m) and not a.force:
            print(f"{y}: bodies exist"); B = pd.read_parquet(e).set_index("id").body; X = pd.read_parquet(f"{a.out}/{y}_x.parquet")
        else:
            soc = str(d.onet_code.dropna().iloc[0]); ids = d.job_id.dropna().astype(str).tolist(); got = []
            for k in range(0, len(ids), BATCH):
                q = f"""SELECT CAST(job_id AS STRING) job_id, ANY_VALUE(description) body, ANY_VALUE(mapped_role) mapped_role, ANY_VALUE(salary) salary,
                  ANY_VALUE(salary_min) salary_min, ANY_VALUE(salary_max) salary_max, ANY_VALUE(salary_predicted) salary_predicted
                  FROM `{FULL}` WHERE {window(soc, y)} AND CAST(job_id AS STRING) IN ({",".join(f"'{i}'" for i in ids[k:k + BATCH])}) GROUP BY job_id"""
                got.append(R.query(q).to_pandas_dataframe(progress=False)); print(f"  {y}: {min(k + BATCH, len(ids))}/{len(ids)}", flush=True)
            X = pd.concat(got).merge(d[["id", "job_id"]].astype({"job_id": str}), on="job_id", how="right")
            ok = X.body.map(lambda b: isinstance(b, str)) & (X.body.map(lambda b: hashlib.sha1(b.encode()).hexdigest() if isinstance(b, str) else "") == X.id)
            if ok.mean() < 0.99: sys.exit(f"STOP: {y}: only {ok.mean():.1%} of drawn texts came back with a matching sha1")
            X = X[ok]; B = X.set_index("id").body
            d[d.id.isin(B.index)][["id", "onet_code", "post_date"]].assign(body=lambda z: z.id.map(B)).to_parquet(e, index=False)
            fr = pd.read_parquet(f"{a.out}/frame_{y}.parquet", columns=["employer"]); et = fr.employer.value_counts()
            d.assign(emp_texts=d.employer.map(et))[["id", "title_raw", "job_id", "state", "rcid", "company", "parent", "employer", "pool_rank",
                                                   "n_dupes", "emp_texts"]][d.id.isin(B.index)].to_parquet(m, index=False)
            X.drop(columns="body").to_parquet(f"{a.out}/{y}_x.parquet", index=False)
            print(f"{y}: {len(B):,} of {len(d):,} drawn texts fetched and verified", flush=True)
        d = d[d.id.isin(B.index)].merge(X.drop(columns=["body"], errors="ignore").drop(columns="job_id"), on="id", how="left")
        L = [SR.level(t if isinstance(t, str) else "", B.get(i)) for i, t in zip(d.id, d.title_raw)]
        d["rule_level"] = [l[0] for l in L]; d["rule_years"] = [l[1] for l in L]
        sal.append(d[["id", "job_id", "year", "salary", "salary_min", "salary_max", "salary_predicted"]])
        cov.append(d[["id", "title_raw", "job_id", "state", "rcid", "company", "parent", "employer", "pool_rank", "n_dupes", "year", "industry",
                      "metro", "remote", "staffing", "seniority", "mapped_role", "rule_level", "rule_years", "naics", "sector", "tier", "w", "pi"]])
    if os.path.exists(f"{a.out}/covariates.parquet") and not a.force: print("covariates exist"); return
    pd.concat(cov).to_parquet(f"{a.out}/covariates.parquet", index=False); pd.concat(sal).to_parquet(f"{a.out}/salaries.parquet", index=False)
    print(f"covariates {sum(len(c) for c in cov):,} rows written")


def main():
    ap = argparse.ArgumentParser(); sp = ap.add_subparsers(dest="cmd", required=True)
    f = sp.add_parser("frame"); f.add_argument("out"); f.add_argument("soc")
    b = sp.add_parser("bodies"); b.add_argument("out")
    for p in (f, b): p.add_argument("--years", default="2021,2026"); p.add_argument("--force", action="store_true")
    a = ap.parse_args(); a.out = a.out.rstrip("/"); a.years = [int(v) for v in a.years.split(",")]; os.makedirs(a.out, exist_ok=True)
    do_frame(a) if a.cmd == "frame" else do_bodies(a)


if __name__ == "__main__":
    main()

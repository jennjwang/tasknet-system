"""Replicate draws: how much does the calibrated draw differ from simpler samples, beyond sampling noise? LOCAL, light (metadata only).

From the same near-deduped frame, R replicates each of:
  uniform           simple random sample of n distinct postings
  one_per_employer  occ_pull.py's rule (one random posting per employer, n random employers), re-randomised per replicate
  hc_full           the calibrated draw (calib_draw.py's default design), implicit-stratification order re-hashed per replicate
For each replicate: max pp gap to the workforce targets on sector (profile stock), state (OEWS), employer size (profile stock) and,
for reference, seniority (profile stock; not targeted); sector-56 (staffing, job boards) share; largest employer share; employers drawn.
Also: overlap between replicates and distinct postings touched across R draws.

    ./calib.sh replicates <out dir> [--reps 100] [--n 12000] [--years 2021,2026] [--salaried]
needs frame_<y>, headcount_<y>, headcount_cells_<y> in <out> (calib_pull.py frame / headcount). Writes <out>/replicates_<y>.parquet
(one row per method x replicate) and <out>/REPLICATES.md; with --salaried (frame = postings with an employer-posted salary, as
calib_draw.py --salaried): replicates_sal_<y>.parquet and REPLICATES_sal.md.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from calib_draw import (FREE, OEWS_DIR, employer_headcount, metro_tier, near_dedupe, oews_targets, plain, profile_targets,  # noqa: E402
                        rake, sector_of, size_bin, systematic_pps)

METHODS = ("uniform", "one_per_employer", "hc_full")
MARGS = ("sector", "state_c", "emp_size", "sen")


def gap(col: pd.Series, tgt: dict) -> float:
    """Max pp gap over the target's categories, shares taken among rows in those categories (free categories excluded, as raked)."""
    s = col[col.isin(tgt)].value_counts(normalize=True)
    t = pd.Series(tgt); t = t[t.index.isin(set(col))]; t = t / t.sum()
    return float(100 * (s.reindex(t.index, fill_value=0.0) - t).abs().max())


def stats(d: pd.DataFrame, T: dict) -> dict:
    vc = d.employer.value_counts(normalize=True)
    return {f"gap_{k}": gap(d[k], T[k]) for k in MARGS} | {"top_employer_share": 100 * float(vc.iloc[0]), "top_employer": str(vc.index[0]),
            "employers": int(d.employer.nunique()), "staffing56_share": 100 * float((d.sector == "56").mean())}


def setup(out: str, y: int, salaried: bool = False):
    """The frame cells and targets exactly as calib_draw.py's hc_full path builds them."""
    f = plain(pd.read_parquet(f"{out}/frame_{y}.parquet"))
    if salaried: f = f[f.salary_posted.map(lambda v: v is True)].reset_index(drop=True)
    T = oews_targets(str(f.onet_code.dropna().iloc[0])[:7], y, OEWS_DIR, 1_000_000)
    f = near_dedupe(f).reset_index(drop=True)
    hc = plain(pd.read_parquet(f"{out}/headcount_{y}.parquet"))
    P = profile_targets(hc, plain(pd.read_parquet(f"{out}/headcount_cells_{y}.parquet")))
    f["emp_h"] = f.employer.map(employer_headcount(f, hc)).fillna(0.0); f["emp_size"] = f.emp_h.map(size_bin)
    f["sector"] = f.naics.map(sector_of).map(lambda s: s if s in P["sector"] else ("unknown" if s is None else s) + FREE)
    f["state_c"] = f.state.where(f.state.isin(T["state"]), "other" + FREE)
    f["sen"] = pd.to_numeric(f.seniority, errors="coerce").map(lambda v: f"s{int(v)}" if v == v else "missing" + FREE)
    f["tier"] = metro_tier(f, None)
    w0 = (np.maximum(f.emp_h, 1.0) / f.groupby("employer").id.transform("size")).values
    return f, {"sector": P["sector"], "state_c": T["state"], "emp_size": P["emp_size"], "sen": P["sen"]}, w0


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("out"); ap.add_argument("--years", default="2021,2026")
    ap.add_argument("--n", type=int, default=12000); ap.add_argument("--reps", type=int, default=100); ap.add_argument("--cap", type=float, default=0.02)
    ap.add_argument("--salaried", action="store_true"); a = ap.parse_args(); out = a.out.rstrip("/"); sx = "_sal" if a.salaried else ""
    md = [f"# Replicate draws ({a.reps} each, n = {a.n:,}{', salaried postings only' if a.salaried else ''})\n\nGaps: max pp to the workforce targets among postings with a known category "
          "(sector, employer size, seniority: Revelio profile stock; state: OEWS). Seniority is not targeted by any method. "
          "Cells: mean [5th–95th percentile] over replicates.\n"]
    for y in [int(v) for v in a.years.split(",")]:
        f, T, w0 = setup(out, y, a.salaried); n = min(a.n, len(f) // 2); rows, sels = [], {m: [] for m in METHODS}
        w, diag = rake(f, {k: T[k] for k in ("sector", "state_c", "emp_size")}, f.employer, n, a.cap, w0=w0); pi = n * w / w.sum()
        emp = f.employer.astype(str).values
        for r in range(a.reps):
            rng = np.random.default_rng(1000 + r)
            pick = {"uniform": rng.choice(len(f), n, replace=False)}
            perm = rng.permutation(len(f)); one = pd.Series(perm).groupby(emp[perm]).first().values   # one random posting per employer
            pick["one_per_employer"] = rng.choice(one, min(n, len(one)), replace=False)
            h = f.id.map(lambda i: hashlib.sha1(f"rep:{r}:{y}:{i}".encode()).hexdigest()).values
            order = np.lexsort((h, f.tier.values, f.state_c.values, emp, f.sector.values))
            pick["hc_full"] = systematic_pps(pi, order, f"rep:hc_full:{r}:{y}")
            for m, idx in pick.items():
                rows.append({"method": m, "rep": r} | stats(f.iloc[idx], T)); sels[m].append(idx)
        R = pd.DataFrame(rows); R["year"] = y; R.to_parquet(f"{out}/replicates{sx}_{y}.parquet", index=False)
        ov = {m: (100 * np.mean([len(np.intersect1d(L[i], L[(i + 1) % len(L)])) / len(L[i]) for i in range(len(L))]),
                  len(np.unique(np.concatenate(L)))) for m, L in sels.items()}
        md.append(f"\n## {y}: frame {len(f):,} postings after near-dedupe, {f.employer.nunique():,} employers, n = {n:,}\n\n"
                  f"hc_full raking converged {diag['converged']}, Kish deff {diag['kish_deff']:.2f}\n\n| | " + " | ".join(METHODS) + " |\n|---|---|---|---|\n")
        def cell(m, c, p):
            s = R[R.method == m][c]; return f"{s.mean():.{p}f} [{s.quantile(.05):.{p}f}–{s.quantile(.95):.{p}f}]"
        for c, lab, p in (("gap_sector", "sector gap, pp", 2), ("gap_state_c", "state gap, pp", 2), ("gap_emp_size", "employer-size gap, pp", 2),
                          ("gap_sen", "seniority gap, pp (not targeted)", 2), ("staffing56_share", "sector 56 (staffing, job boards), %", 1),
                          ("top_employer_share", "largest employer, %", 2), ("employers", "employers drawn", 0)):
            md.append(f"| {lab} | " + " | ".join(cell(m, c, p) for m in METHODS) + " |\n")
        md.append("| most common largest employer | " + " | ".join(R[R.method == m].top_employer.mode().iloc[0] for m in METHODS) + " |\n")
        md.append("| overlap of two replicates, % | " + " | ".join(f"{ov[m][0]:.1f}" for m in METHODS) + " |\n")
        md.append(f"| distinct postings over {a.reps} draws | " + " | ".join(f"{ov[m][1]:,}" for m in METHODS) + " |\n")
        print(f"{y} done", flush=True)
    open(f"{out}/REPLICATES{sx}.md", "w").write("".join(md)); print("".join(md))


if __name__ == "__main__":
    main()

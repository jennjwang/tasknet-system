"""Phase 2 of the calibrated draw (2026-12-15): re-calibrate after the occupation check (+ English filter, template dedupe, task-sentence gate)
and, optionally, the employer check. Free and light (pandas). Drop-in replacement for postings/steps/prepare/draw.py and
occ_runner/gen/draw_occ.py: same environment, same outputs.

    python calib_refine.py <out dir> [N=4000] --pull <pull dir> --phasea <prefix> [--tag T] [--years 2021,2026]
                           [--employer-check <employer_check.parquet>] [--seed 0]
    --phasea/--tag/--years default to env OCC_PHASEA (prefix; + year = phase A folder), OCC_TAG, OCC_YEARS, as draw.py
    Runs in the runner's python (pandas, numpy); needs calib_draw.py next to it.

Why: phase 1 (calib_draw.py + calib_pull.py bodies) is calibrated to the occupation's employment, but the checks drop postings that are not
missing at random (the occupation check drops miscoded postings, the gate drops postings with no task sentence) and the employer check moves
postings to another employer. Drawing N at random from the survivors (draw.py) would undo the calibration; this is the second phase of a
two-phase design instead.

Per year:
  1 survivors = phase-1 postings (<pull>/covariates.parquet) with >= 1 task sentence (gate T) in phase A's sentences.jsonl, i.e. English, a
    template representative, kept by the occupation check and gated (draw.py's candidate rule); texts drawn in an earlier year are left out
    (one text cannot be two postings).
  2 base weight b = w / pi (phase-1 target weight over phase-1 inclusion probability: equal for every posting except certainty draws).
  3 employer check (optional; run it on the phase-1 sample first): a 'swap' moves the posting to employer_checked (employer cap), and its
    headcount weight is rescaled by H(checked) / H(listed) when the checked name matches a Revelio parent name in <pull>/headcount_<y>.parquet
    (same normalised name); 'staffing', 'ok' and 'unresolved' keep the listed employer.
  4 re-rake the survivors to phase 1's targets (<pull>/calib_<y>.json: sector, state, employer size, ... as raked in phase 1), employer
    cap = phase 1's cap share of N (raised if infeasible, as phase 1), then a systematic PPS draw of N (all survivors when fewer); the
    draw rank is a fresh random order.
Writes <out>/sentences.jsonl and <out>/cand.json (as draw.py), <out>/refine_<y>.json and <out>/REFINE.md: survival by category (who the
checks removed), survivors' and final gaps to the targets.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import calib_draw as C   # noqa: E402  (rake, cap_rows, systematic_pps, size_bin, FREE)


def norm_name(s) -> str:
    s = re.sub(r"[^a-z0-9 ]+", " ", str(s or "").lower())
    s = re.sub(r"\b(inc|llc|ltd|corp|corporation|co|company|plc|lp|llp|group|holdings|the)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def cells(d: pd.DataFrame, T: dict) -> pd.DataFrame:
    d = d.copy()
    st = T.get("state_c", {})
    d["state_c"] = d.state.where(d.state.isin(st), "other" + C.FREE)
    if "sen" in T:
        d["sen"] = pd.to_numeric(d.seniority, errors="coerce").map(lambda v: f"s{int(v)}" if v == v else "missing" + C.FREE)
    for col in ("sector", "emp_size", "tier"):
        if col in d and col in T:
            d[col] = d[col].astype(object).where(d[col].isin(T[col]), d[col].astype(str).str.replace(C.FREE, "", regex=False) + C.FREE)
    return d


def gaps(d: pd.DataFrame, T: dict, w=None) -> dict:
    out = {}
    for col, tgt in T.items():
        if col not in d: continue
        s = C.shares(d[col], w); m = sum(s.get(c, 0.0) for c in tgt)
        out[col] = round(100 * max(abs(s.get(c, 0.0) / m - v) for c, v in tgt.items()), 2) if m > 0 else None
    return out


def survival(ph1: pd.DataFrame, surv: set, T: dict) -> dict:
    out = {}
    for col in T:
        if col in ph1:
            g = ph1.assign(s=ph1.id.isin(surv)).groupby(col).s.agg(["mean", "size"])
            out[col] = {str(k): [round(float(r["mean"]), 3), int(r["size"])] for k, r in g.iterrows()}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out"); ap.add_argument("N", nargs="?", type=int, default=4000)
    ap.add_argument("--pull", required=True); ap.add_argument("--employer-check"); ap.add_argument("--seed", default="0")
    ap.add_argument("--phasea", default=os.environ.get("OCC_PHASEA"), help="phase A prefix; <prefix><year>/sentences.jsonl (env OCC_PHASEA)")
    ap.add_argument("--tag", default=os.environ.get("OCC_TAG", "calib")); ap.add_argument("--years", default=os.environ.get("OCC_YEARS", "2021,2026"))
    a = ap.parse_args(); out = a.out.rstrip("/"); pull = a.pull.rstrip("/")
    if not a.phasea: ap.error("give --phasea <prefix> (or set OCC_PHASEA)")
    if os.path.exists(out + "/sentences.jsonl"): sys.exit(f"STOP: {out}/sentences.jsonl exists (already drawn): move it aside to redraw")
    os.makedirs(out, exist_ok=True)
    years = [int(x) for x in a.years.split(",")]; tag = a.tag
    cov = C.plain(pd.read_parquet(f"{pull}/covariates.parquet"))
    E = C.plain(pd.read_parquet(a.employer_check)) if a.employer_check else None
    S, cand, seen, md = [], {}, set(), [f"# Phase 2: re-calibration after the checks\n\nN = {a.N} per year, employer check = {bool(a.employer_check)}\n"]
    for y in years:
        cal = json.load(open(f"{pull}/calib_{y}.json")); T = cal["targets"]
        ph1 = cells(cov[cov.year == y].reset_index(drop=True), T)
        A = pd.read_json(f"{a.phasea}{y}/sentences.jsonl", lines=True)
        Tg = A[A.gate == "T"].drop_duplicates(["posting_id", "sentence_index"])
        O = pd.read_json(f"{a.phasea}{y}/occupation.jsonl", lines=True)
        surv_ids = set(Tg.posting_id) & set(ph1.id)
        surv_ids -= seen
        d = ph1[ph1.id.isin(surv_ids)].reset_index(drop=True)
        d["b"] = (d.w / d.pi).astype(float)
        notes = []
        if E is not None:
            e = E[E.id.isin(d.id)].set_index("id")
            sw = e[(e.verdict == "swap") & e.employer_checked.notna()].employer_checked
            d["employer_listed"] = d.employer
            d.loc[d.id.isin(sw.index), "employer"] = d.id.map(sw)
            if "emp_h" in d and os.path.exists(f"{pull}/headcount_{y}.parquet"):
                hc = C.plain(pd.read_parquet(f"{pull}/headcount_{y}.parquet")); hc = hc[hc.parent_name.notna()]
                H = hc.assign(k=hc.parent_name.map(norm_name)).groupby("k").w.sum()
                newh = d.id.map(sw).map(lambda nm: H.get(norm_name(nm)) if isinstance(nm, str) else None)
                m = newh.notna()
                d.loc[m, "b"] *= np.maximum(newh[m].astype(float), 1.0) / np.maximum(d.loc[m, "emp_h"].astype(float), 1.0)
                notes.append(f"employer check: {len(sw)} swaps among survivors, {int(m.sum())} rescaled by the checked employer's headcount")
            vc = e.verdict.value_counts().to_dict(); notes.append(f"employer check verdicts among survivors: {vc}")
        n = min(a.N, len(d))
        cap = float(cal.get("cap") or 0.02)
        rows_e = d.employer.value_counts().values
        while np.minimum(rows_e, max(cap * n, 1.0)).sum() < n / 0.9 and cap < 1: cap = min(1.0, cap * 1.25)
        margins = {k: v for k, v in T.items() if k in d and k not in ("sector_oews", "sector_profiles")}
        if n < len(d):
            w, diag = C.rake(d, margins, d.employer, n, cap, w0=d.b.values)
            while not diag["converged"] and cap < 1:
                cap = min(1.0, cap * 1.5); w, diag = C.rake(d, margins, d.employer, n, cap, w0=d.b.values)
                notes.append(f"raking did not converge: employer cap raised to {cap:.1%} of N")
            for col, fr in diag.get("freed_for_capacity", {}).items():
                for x in fr: notes.append(f"{col} {x['cat']}: too few survivors to restore ({x['frame_capacity']} postings can give, {x['draws_asked']:.0f} needed): "
                                          "kept at the survivors' share, so it stays under-represented (a larger phase 1 would fix it)")
            pi = n * w / w.sum()
            order = np.lexsort((d.id.values, d.state_c.values, d.employer.astype(str).values, d.sector.astype(str).values))
            sel = C.systematic_pps(pi, order, f"refine:{a.seed}:{y}"); fin = d.iloc[sel].copy()
        else:
            diag = {"converged": None, "note": "fewer survivors than N: all taken, no re-raking"}; fin = d.copy(); w = d.b.values
            notes.append(f"only {len(d)} survivors: all taken (weights in refine_{y}.json)")
        fin["rank"] = fin.id.map(lambda i: hashlib.sha1(f"refinerank:{a.seed}:{y}:{i}".encode()).hexdigest()).rank(method="first").astype(int) - 1
        fin = fin.sort_values("rank"); seen |= set(fin.id)
        s = Tg[Tg.posting_id.isin(set(fin.id))][["posting_id", "sentence_index", "sentence"]].assign(gate="T", year=y, batch=f"{tag}{y}") \
            .sort_values(["posting_id", "sentence_index"])
        S.append(s); cand[str(y)] = dict(zip(fin.id, fin["rank"].astype(int)))
        rep = {"year": y, "phase1": len(ph1), "occupation_checked": int(O.id.isin(ph1.id).sum()), "occupation_kept": int(O[O.keep].id.isin(ph1.id).sum()),
               "survivors": len(d), "drawn": len(fin), "cap": cap, "rake": {k: v for k, v in diag.items() if k != "effective_targets"},
               "gaps_pp": {"phase1": gaps(ph1, margins), "survivors_unweighted": gaps(d, margins), "survivors_b_weighted": gaps(d, margins, d.b.values),
                           "final": gaps(fin, margins)},
               "survival_by_category": survival(ph1, set(d.id), margins), "notes": notes}
        json.dump(rep, open(f"{out}/refine_{y}.json", "w"), indent=1, default=str)
        G = rep["gaps_pp"]
        md.append(f"\n## {y}\n\nphase 1 {len(ph1):,} → occupation check kept {rep['occupation_kept']:,} of {rep['occupation_checked']:,} checked → survivors "
                  f"(≥1 task sentence, not drawn earlier) {len(d):,} → drawn {len(fin):,}; employer cap {cap:.1%}; raking converged {diag.get('converged')}\n\n")
        for nt in notes: md.append(f"- {nt}\n")
        md.append("\n| margin | phase 1 | survivors (unweighted) | final |\n|---|---|---|---|\n")
        for k in margins: md.append(f"| {k} | {G['phase1'].get(k)} | {G['survivors_unweighted'].get(k)} | {G['final'].get(k)} |\n")
        md.append("\nmax |share − target| in pp. Survival rate by category (who the checks removed):\n\n")
        for k, v in rep["survival_by_category"].items():
            top = sorted(v.items(), key=lambda kv: -kv[1][1])[:8]
            md.append(f"- {k}: " + ", ".join(f"{c} {100 * r:.0f}% of {n_}" for c, (r, n_) in top) + "\n")
        print(f"{y}: phase 1 {len(ph1)} | occupation kept {rep['occupation_kept']} of {rep['occupation_checked']} | survivors {len(d)} | drawn {len(fin)} | "
              f"gaps survivors {G['survivors_unweighted']} -> final {G['final']}")
    S = pd.concat(S); S.to_json(out + "/sentences.jsonl", orient="records", lines=True); json.dump(cand, open(out + "/cand.json", "w"))
    open(out + "/REFINE.md", "w").write("".join(md))
    print(f"all: {S.posting_id.nunique()} postings, {len(S)} task sentences, {S.sentence.nunique()} distinct texts")


if __name__ == "__main__":
    main()

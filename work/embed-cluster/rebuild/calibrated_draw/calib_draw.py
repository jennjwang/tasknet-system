"""Calibrated draw of one occupation's postings. LOCAL, light: pandas on the metadata frame, no models, no Redivis.

Reads <out>/frame_<y>.parquet and <out>/headcount{,_cells}_<y>.parquet (from calib_pull.py frame / headcount) and writes, per draw name
(default hc_full): <out>/draw_<name>_<y>.parquet, targets_<name>_<y>.json, balance_<name>_<y>.json and BALANCE_<name>.md. Then
`calib_pull.py bodies --name <name>` fetches the drawn texts.

Default design (--preset hc_full, the owner's choice 2026-12-15; README "What is calibrated"), per year:
  1 near-dedupe: same employer + normalised title + state + metro within NEAR_DAYS of the previous posting = one posting (Burning Glass rule).
  2 base weight: each employer's Revelio profile headcount in the occupation (floor --hc-floor), spread evenly over its postings.
  3 capped raking to: sector (2-digit NAICS) = the profile stock's firm-NAICS mix; state (50 + DC) = OEWS employment shares; employer-size
    bins = the profile stock's. Employers are capped at --cap x n expected draws (2%), rows at inclusion probability 1. Categories with no
    target (missing NAICS / state, suppressed OEWS cells) are FREE: kept at their frame share. Categories the frame cannot supply are freed.
  4 systematic PPS draw of exactly n (pi = n*w/sum w), ordered by sector, employer, state, tier, hash (implicit stratification, so the
    employer cap also holds in the realised draw). The sample is self-weighting; w and pi are kept. pool_rank = a fresh random order, so any
    prefix is a random subsample of a calibrated sample.
  5 report: target vs frame vs draw vs occ_pull's one-per-employer rule replayed on the same frame; seniority, remote, staffing, employer
    concentration and the Kish design effect described (not targeted).
Fallbacks (written into BALANCE_<name>.md): profile coverage < MIN_PROFILE_COVER -> postings base + OEWS sector, no size target; frame
< 2n -> n = half the frame; too few employers -> cap raised; no convergence -> cap relaxed (margins never are).

    python calib_draw.py <out dir> [--salaried] [--n 12000] [--years 2021,2026] [--force]
    python calib_draw.py <out dir> --preset none [--base postings|headcount] [--sector-target oews|profiles] [--size-target] [--seniority] [--cap 0.01] --name X
--seniority exists but is off by owner decision (2026-12-16): Revelio relabelled posting seniority in 2026 (README).
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import re
import sys

import numpy as np
import pandas as pd

OEWS_DIR = os.environ.get("CALIB_OEWS_DIR", "/Users/jenniferwang/PhD/tasknet/onet/cache/population")   # oesm<yy>{nat,st,in4[,ma]}/
NEAR_DAYS = 60
MIN_PROFILE_COVER = 0.25    # raw profile positions per OEWS job below which profile headcount is too thin to weight by (declared 2026-12-15, before testing other occupations)
MAX_FRAME_FRACTION = 0.5    # n per year is at most this share of the (near-deduped) frame
TOL = 1e-4          # max |weighted share - target| on every margin at convergence
MAX_ITER = 1000
FREE = "_free"      # suffix of categories with no OEWS target

STATE_ABBR = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA", "Colorado": "CO", "Connecticut": "CT",
    "Delaware": "DE", "District of Columbia": "DC", "Florida": "FL", "Georgia": "GA", "Hawaii": "HI", "Idaho": "ID", "Illinois": "IL",
    "Indiana": "IN", "Iowa": "IA", "Kansas": "KS", "Kentucky": "KY", "Louisiana": "LA", "Maine": "ME", "Maryland": "MD",
    "Massachusetts": "MA", "Michigan": "MI", "Minnesota": "MN", "Mississippi": "MS", "Missouri": "MO", "Montana": "MT", "Nebraska": "NE",
    "Nevada": "NV", "New Hampshire": "NH", "New Jersey": "NJ", "New Mexico": "NM", "New York": "NY", "North Carolina": "NC",
    "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK", "Oregon": "OR", "Pennsylvania": "PA", "Rhode Island": "RI",
    "South Carolina": "SC", "South Dakota": "SD", "Tennessee": "TN", "Texas": "TX", "Utah": "UT", "Vermont": "VT", "Virginia": "VA",
    "Washington": "WA", "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY"}
STATE_ALIAS = {"Washington, D.C.": "District of Columbia"}   # Revelio spelling -> OEWS AREA_TITLE
SECTOR_OF_2D = {"31": "31-33", "32": "31-33", "33": "31-33", "44": "44-45", "45": "44-45", "48": "48-49", "49": "48-49",
                "92": "99"}   # OEWS puts public administration (NAICS 92) in its government sector 99


# ---------------------------------------------------------------- OEWS targets
def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.astype(str).str.replace(",", ""), errors="coerce")   # '**' / '#' (suppressed) -> NaN


def release_for(year: int, root: str) -> int:
    """The OEWS May release matched to a posting year: that year's if cached, else the latest earlier one, else the earliest cached."""
    have = sorted(int(m.group(1)) for d in os.listdir(root) if (m := re.fullmatch(r"oesm(\d\d)nat", d)))
    if not have: sys.exit(f"STOP: no oesm??nat in {root}")
    yy = year % 100
    return yy if yy in have else max([h for h in have if h < yy], default=have[0])


def _xlsx(root: str, yy: int, sub: str, pattern: str) -> str | None:
    f = sorted(glob.glob(f"{root}/oesm{yy:02d}{sub}/{pattern}"))
    return f[0] if f else None


def oews_targets(soc: str, year: int, root: str, large_metro: int) -> dict:
    yy = release_for(year, root); out = {"release": f"May 20{yy:02d}", "soc": soc, "notes": []}
    if yy != year % 100: out["notes"].append(f"no May {year} OEWS in the cache; using May 20{yy:02d}")
    nat = pd.read_excel(_xlsx(root, yy, "nat", "national_M*_dl.xlsx"), dtype=str)
    # O*NET-only or merged codes: detailed SOC -> broad group (XX-XXX0) -> minor group (XX-XX00), the first OEWS publishes with an employment
    for code in dict.fromkeys([soc, soc[:6] + "0", soc[:5] + "00"]):
        occ = nat[(nat.OCC_CODE == code) & _num(nat.TOT_EMP).notna()]
        if not occ.empty: break
    if occ.empty: sys.exit(f"STOP: neither {soc} nor its broad/minor group is in the national OEWS file")
    if code != soc: out["notes"].append(f"{soc} not published by OEWS: targets use {code} ({occ.OCC_TITLE.iloc[0]}, {occ.O_GROUP.iloc[0]})")
    soc = code; out["soc_used"] = code
    national = float(_num(occ.TOT_EMP).iloc[0]); out["national_emp"] = national
    # sector (national industry-specific, NAICS sector level)
    f = _xlsx(root, yy, "in4", "natsector_M*_dl.xlsx")
    s = pd.read_excel(f, dtype=str); s = s[(s.OCC_CODE == soc) & (s.I_GROUP == "sector")].copy(); s["emp"] = _num(s.TOT_EMP)
    sup = s[s.emp.isna()].NAICS.tolist(); s = s.dropna(subset=["emp"])
    out["sector"] = (s.groupby("NAICS").emp.sum() / s.emp.sum()).round(6).to_dict()
    out["sector_titles"] = dict(zip(s.NAICS, s.NAICS_TITLE))
    if sup: out["notes"].append(f"sector suppressed in OEWS (kept at frame share): {sup}")
    # state (50 + DC)
    st = pd.read_excel(_xlsx(root, yy, "st", "state_M*_dl.xlsx"), dtype=str)
    st = st[(st.OCC_CODE == soc) & (st.AREA_TITLE.isin(STATE_ABBR))].copy(); st["emp"] = _num(st.TOT_EMP)
    sup = st[st.emp.isna()].AREA_TITLE.tolist(); st = st.dropna(subset=["emp"])
    out["state"] = (st.set_index("AREA_TITLE").emp / st.emp.sum()).round(6).to_dict()
    if sup: out["notes"].append(f"state suppressed in OEWS (kept at frame share): {sup}")
    # metro-size tier, only if the metro file is cached (BLS refuses scripted downloads: get oesm??ma.zip in a browser, unzip into the cache)
    mf = _xlsx(root, yy, "ma", "MSA_M*_dl.xlsx")
    if mf is None:
        out["notes"].append(f"no OEWS metro file (oesm{yy:02d}ma/MSA_M20{yy:02d}_dl.xlsx): metro tier not calibrated, reported only")
        return out
    m = pd.concat([pd.read_excel(f, dtype=str) for f in sorted(glob.glob(f"{root}/oesm{yy:02d}ma/*_M*_dl.xlsx"))
                   if os.path.basename(f).split("_")[0] in ("MSA", "BOS")])
    tot = m[m.OCC_CODE == "00-0000"].assign(all_emp=lambda d: _num(d.TOT_EMP)).set_index("AREA").all_emp
    o = m[m.OCC_CODE == soc].assign(emp=lambda d: _num(d.TOT_EMP)).drop_duplicates("AREA").set_index("AREA")
    msa = m[(m.AREA_TYPE == "4") & (m.OCC_CODE == "00-0000")].drop_duplicates("AREA")
    large = set(msa.AREA[msa.AREA.map(tot) >= large_metro])
    o["tier"] = np.where(o.AREA_TYPE == "6", "nonmetro", np.where(o.index.isin(large), "large_metro", "other_metro"))
    obs = o.groupby("tier").emp.sum()
    if o.loc[o.tier == "large_metro", "emp"].isna().any(): out["notes"].append("a large metro is suppressed for this occupation: tier shares are approximate")
    rest = national - obs.get("large_metro", 0.0)   # suppressed small areas: split the remainder by the observed other/nonmetro ratio
    om, nm = obs.get("other_metro", 0.0), obs.get("nonmetro", 0.0)
    tiers = {"large_metro": obs.get("large_metro", 0.0), "other_metro": rest * om / (om + nm), "nonmetro": rest * nm / (om + nm)}
    out["tier"] = {k: round(v / national, 6) for k, v in tiers.items()}
    out["msa_index"] = [{"area": a, "title": t, "tier": "large_metro" if a in large else "other_metro"} for a, t in zip(msa.AREA, msa.AREA_TITLE)]
    out["notes"].append(f"metro tiers: large = MSA with >= {large_metro:,} total employment ({len(large)} MSAs)")
    return out


# ---------------------------------------------------------------- frame cells
def plain(df: pd.DataFrame) -> pd.DataFrame:
    """Redivis frames carry pyarrow-backed dtypes (no cumsum on bool, odd NA handling): numbers -> float, everything else -> object."""
    out = df.copy()
    for c in out.columns:
        if "pyarrow" in str(out[c].dtype) or str(out[c].dtype) in ("string", "boolean", "Int64"):
            num = pd.api.types.is_numeric_dtype(out[c].dtype) and not pd.api.types.is_bool_dtype(out[c].dtype)
            out[c] = out[c].astype(float) if num else out[c].astype(object).where(out[c].notna(), None)
    if "state" in out: out["state"] = out.state.replace(STATE_ALIAS)
    if "staffing" in out: out["staffing"] = out.staffing.map(lambda v: None if v is None else str(v).lower() == "true")
    return out


def sector_of(naics) -> str | None:
    if naics is None or (isinstance(naics, float) and np.isnan(naics)): return None
    d = re.sub(r"\D", "", str(naics).split(".")[0])[:2]
    return SECTOR_OF_2D.get(d, d) if len(d) == 2 else None


def metro_tier(df: pd.DataFrame, msa_index: list[dict] | None) -> pd.Series:
    """Revelio metro_area ('hartford metropolitan area', 'indiana nonmetropolitan area', 'empty') -> OEWS tier, by principal-city name + state."""
    m = df.metro.fillna("empty").astype(str).str.strip().str.lower()
    tier = pd.Series("unknown" + FREE, index=df.index)
    tier[m.str.contains("nonmetropolitan")] = "nonmetro"
    if msa_index is None:
        tier[m.str.contains(" metropolitan area") & ~m.str.contains("nonmetropolitan")] = "metro_unsized" + FREE
        return tier
    idx: dict[str, list[tuple[set, str]]] = {}
    for a in msa_index:
        cities, _, sts = a["title"].rpartition(", ")
        for c in cities.split("-"):
            idx.setdefault(c.strip().lower().replace(".", ""), []).append((set(sts.split("-")), a["tier"]))
    abbr = df.state.map(STATE_ABBR)
    looked: dict[tuple, str] = {}
    for i in df.index[m.str.endswith(" metropolitan area") & ~m.str.contains("nonmetropolitan")]:
        name = m[i][: -len(" metropolitan area")].replace(".", "").strip(); key = (name, abbr[i])
        if key not in looked:
            hit = "metro_unmatched" + FREE
            for v in (name, name.removesuffix(" city"), name.removesuffix(" dc").removesuffix(" d c")):
                c = idx.get(v.strip())
                if c:
                    same = [t for s, t in c if key[1] in s]; hit = (same or [c[0][1]])[0]; break
            looked[key] = hit
        tier[i] = looked[key]
    return tier


def near_dedupe(f: pd.DataFrame) -> pd.DataFrame:
    t = f.title_raw.fillna("").str.lower().str.replace(r"[^a-z0-9]+", " ", regex=True).str.strip()
    f = f.assign(_k=f.employer.astype(str) + "|" + t + "|" + f.state.fillna("") + "|" + f.metro.fillna(""),
                 _d=pd.to_datetime(f.post_date)).sort_values(["_k", "_d", "h"])
    new = (f._k != f._k.shift()) | ((f._d - f._d.shift()).dt.days > NEAR_DAYS)
    f["near_group"] = new.cumsum()
    f["n_near"] = f.groupby("near_group").id.transform("size")
    return f.sort_values(["near_group", "h"]).drop_duplicates("near_group").drop(columns=["_k", "_d"])


# ---------------------------------------------------------------- raking + draw
def rake(cells: pd.DataFrame, margins: dict[str, dict[str, float]], employer: pd.Series, n: int, cap: float,
         tol: float = TOL, max_iter: int = MAX_ITER, w0: np.ndarray | None = None) -> tuple[np.ndarray, dict]:
    """Capped raking. margins: column -> {category: target share}; categories not in a margin's dict are free (kept at their current mass).
    Returns weights w (sum = number of rows) and diagnostics. Inclusion probability is n*w/sum(w)."""
    N = len(cells); w = np.ones(N) if w0 is None else np.asarray(w0, float) * N / np.sum(w0); cap_n = max(cap * n, 1.0)
    margins, freed = feasible(cells, margins, employer, n, cap_n)
    fac = {}
    for col, tgt in margins.items():
        codes, cats = pd.factorize(cells[col], sort=True)
        present = np.array([c in tgt for c in cats])
        share = np.array([tgt.get(c, 0.0) for c in cats]); dropped = sum(v for k, v in tgt.items() if k not in set(cats))
        if present.any(): share = np.where(present, share / share[present].sum(), 0.0)
        fac[col] = (codes, cats, present, share, dropped)
    emp, _ = pd.factorize(employer)
    hist = []
    for it in range(1, max_iter + 1):
        for col, (codes, cats, present, share, _) in fac.items():
            tot = np.bincount(codes, w, minlength=len(cats)); free = tot[~present].sum()
            ratio = np.where(present & (tot > 0), share * (w.sum() - free) / np.where(tot > 0, tot, 1), 1.0)
            w *= ratio[codes]
        pi = n * w / w.sum(); e = np.bincount(emp, pi)
        w *= np.where(e > cap_n, cap_n / np.maximum(e, 1e-12), 1.0)[emp]
        w = cap_rows(w, n)
        dev = margin_dev(fac, w); pi = n * w / w.sum()
        emax = np.bincount(emp, pi).max(); hist.append(dev)
        if dev < tol and emax <= cap_n * (1 + 1e-3) and pi.max() <= 1 + 1e-9: break
    w = cap_rows(w, n); w *= N / w.sum(); pi = n * w / w.sum()
    diag = {"iterations": it, "converged": bool(dev < tol and emax <= cap_n * (1 + 1e-3)), "max_margin_dev": float(dev),
            "max_employer_expected": float(np.bincount(emp, pi).max()), "employer_cap": cap_n, "max_pi": float(pi.max()),
            "kish_deff": float(N * (w ** 2).sum() / w.sum() ** 2),
            "target_mass_without_frame_rows": {c: round(v[4], 6) for c, v in fac.items() if v[4] > 0}, "freed_for_capacity": freed, "effective_targets": margins}
    if not np.isfinite(w).all(): sys.exit(f"STOP: raking produced non-finite weights: {diag}")
    return w, diag


def cap_rows(w: np.ndarray, n: int) -> np.ndarray:
    """Inclusion probabilities n*w/sum(w) capped at 1 the standard way: rows that reach 1 become certainty draws and the remaining n - k
    draws are spread over the other rows in proportion to w; repeat until no row exceeds 1. Returns weights with n*w/sum(w) = that pi."""
    cert = np.zeros(len(w), bool)
    for _ in range(len(w) + 1):
        pi = np.where(cert, 1.0, (n - cert.sum()) * w / max(w[~cert].sum(), 1e-300))
        new = ~cert & (pi > 1)
        if not new.any(): break
        cert |= new
    return pi * w.sum() / n


def feasible(cells, margins, employer, n, cap_n, safety=0.9):
    """A category whose OEWS target asks for more draws than the frame can give (sum over employers of min(rows, cap)) cannot be met; raking
    toward it blows the weights up. Such categories are made free (kept at frame share) and the rest renormalised; repeat until all fit.
    Typical case: OEWS sector 55 (corporate HQ establishments) vs Revelio's firm-level NAICS, which almost never says 55."""
    margins = {k: dict(v) for k, v in margins.items()}; freed = {}
    for col, tgt in margins.items():
        g = pd.DataFrame({"c": cells[col].values, "e": employer.values}).groupby(["c", "e"]).size().clip(upper=cap_n).groupby(level=0).sum()
        while True:
            free_frac = cells[col].map(lambda c: c not in tgt).mean(); tot = sum(tgt.values())
            bad = {c: v for c, v in tgt.items() if v / tot * n * (1 - free_frac) > safety * g.get(c, 0)}
            if not bad: break
            for c, v in bad.items():
                freed.setdefault(col, []).append({"cat": c, "oews_share": round(v / tot, 5), "frame_capacity": int(g.get(c, 0)),
                                                  "draws_asked": round(v / tot * n * (1 - free_frac), 1)})
                del tgt[c]
        margins[col] = {c: v / sum(tgt.values()) for c, v in tgt.items()}
    return margins, freed


def margin_dev(fac, w) -> float:
    d = 0.0
    for codes, cats, present, share, _ in fac.values():
        tot = np.bincount(codes, w, minlength=len(cats)); t = tot[present].sum()
        if t > 0: d = max(d, float(np.abs(tot[present] / t - share[present]).max()))
    return d


def unit(seed: str) -> float:
    return int(hashlib.sha1(seed.encode()).hexdigest()[:13], 16) / 16 ** 13


def systematic_pps(pi: np.ndarray, order: np.ndarray, seed: str) -> np.ndarray:
    """Exactly round(sum(pi)) distinct rows (pi <= 1), probability pi each, in the given order (implicit stratification)."""
    cum = np.cumsum(pi[order]); n = int(round(cum[-1]))
    pts = unit(seed) + np.arange(n)
    pos = np.searchsorted(cum, np.minimum(pts, cum[-1] - 1e-12), side="right")
    sel = order[pos]
    assert len(np.unique(sel)) == n, "systematic draw repeated a row (pi > 1?)"
    return sel


def old_rule(frame: pd.DataFrame, year: int, n: int) -> pd.DataFrame:
    """occ_pull.py's draw replayed on the frame: rank texts by sha1('us<y>emp'||id), first text per employer, first n employers."""
    h = frame.id.map(lambda i: hashlib.sha1(f"us{year}emp{i}".encode()).hexdigest())
    f = frame.assign(_h=h).sort_values("_h")
    return f.drop_duplicates("employer").head(n).drop(columns="_h")


# ---------------------------------------------------------------- report
def shares(s: pd.Series, w=None) -> pd.Series:
    w = np.ones(len(s)) if w is None else np.asarray(w)
    return pd.Series(w, index=s.index).groupby(s.values).sum() / w.sum()


def balance(margins, effective, frame, draw, old, w) -> dict:
    """margins: raw OEWS shares; effective: the targets actually raked to (capacity-freed categories removed, rest renormalised)."""
    out = {}
    for col, raw in margins.items():
        tgt = effective.get(col, {})
        cats = sorted(set(raw) | set(frame[col]))
        fr, fw, dr, ol = (shares(frame[col]), shares(frame[col], w), shares(draw[col]), shares(old[col]))
        rows = []
        for c in cats:
            t = tgt.get(c)
            def sd(p): return None if t is None or t <= 0 or t >= 1 else round((p - t) / np.sqrt(t * (1 - t)), 3)
            rows.append({"cat": c, "oews_raw": raw.get(c), "freed": c in raw and c not in tgt, "oews": t, "frame": round(fr.get(c, 0.0), 5), "frame_weighted": round(fw.get(c, 0.0), 5),
                         "draw": round(dr.get(c, 0.0), 5), "one_per_employer": round(ol.get(c, 0.0), 5),
                         "sd_draw": sd(dr.get(c, 0.0)), "sd_one_per_employer": sd(ol.get(c, 0.0))})
        def worst(k):
            # compare on targeted categories, renormalised to the non-free mass (free categories are not calibrated by design)
            tc = [r for r in rows if r["oews"] is not None]; m = sum(r[k] for r in tc)
            return round(100 * max(abs(r[k] / m - r["oews"]) for r in tc), 2) if tc and m > 0 else None
        out[col] = {"rows": rows, "max_pp_frame": worst("frame"), "max_pp_draw": worst("draw"), "max_pp_one_per_employer": worst("one_per_employer"),
                    "free_share_frame": round(sum(r["frame"] for r in rows if r["oews"] is None), 4)}
    return out


def described(df: pd.DataFrame) -> dict:
    e = df.employer.value_counts(normalize=True)
    sen = pd.to_numeric(df.seniority, errors="coerce")
    return {"n": int(len(df)), "employers": int(df.employer.nunique()), "top_employer_share": round(float(e.iloc[0]), 4),
            "top_employer": str(e.index[0]), "top10": {str(k): round(float(v), 4) for k, v in e.head(10).items()}, "hhi": round(float((e ** 2).sum()), 5),
            "seniority": {str(int(k)): round(v, 4) for k, v in sen.value_counts(normalize=True).sort_index().items()},
            "remote": {str(k): round(v, 4) for k, v in df.remote.fillna("missing").value_counts(normalize=True).items()},
            "staffing_share": round(float(df.staffing.map(lambda v: v is True).mean()), 4),
            "naics_missing": round(float(df.naics.isna().mean()), 4), "state_missing": round(float((~df.state.isin(STATE_ABBR)).mean()), 4)}


def md_table(col, b, titles=None, top=25) -> str:
    rows = sorted(b["rows"], key=lambda r: -(r.get("oews_raw") or 0))[:top]
    h = (f"\n#### {col}: max |share − target| frame {b['max_pp_frame']}pp → calibrated draw {b['max_pp_draw']}pp (one-per-employer rule "
         f"{b['max_pp_one_per_employer']}pp); uncalibrated (free) share of frame {b['free_share_frame']}\n\n"
         "target = OEWS share renormalised over the categories the frame can supply; *freed* = OEWS asks for more postings than the frame has "
         "(kept at frame share)\n\n")
    h += "| category | OEWS | target | frame | calibrated draw | one per employer | sd draw | sd one-per-employer |\n|---|---|---|---|---|---|---|---|\n"
    for r in rows:
        name = r["cat"] + (f" {titles[r['cat']][:40]}" if titles and r["cat"] in titles else "") + (" *freed*" if r.get("freed") else "")
        f = lambda v: "—" if v is None else f"{100 * v:.1f}%"
        h += (f"| {name} | {f(r.get('oews_raw'))} | {f(r['oews'])} | {f(r['frame'])} | {f(r['draw'])} | {f(r['one_per_employer'])} | "
              f"{r['sd_draw']} | {r['sd_one_per_employer']} |\n")
    return h


# ---------------------------------------------------------------- headcount (Revelio profiles: the occupation's employment stock)
SIZE_BINS = [(0, "0 no profiles"), (1, "1-9"), (10, "10-99"), (100, "100-999"), (1000, "1k-9.9k"), (10000, "10k+")]


def size_bin(h: float) -> str:
    lab = SIZE_BINS[0][1]
    for lo, name in SIZE_BINS[1:]:
        if h >= lo: lab = name
    return lab if h >= 1 else SIZE_BINS[0][1]


def employer_headcount(frame: pd.DataFrame, hc: pd.DataFrame) -> pd.Series:
    """employer (frame key) -> weighted profile headcount, summed over the distinct parent rcids (else rcids) the employer's postings carry."""
    hc = hc[hc.parent_rcid.notna()]   # positions with no company match: unassignable, never mapped onto frame rows
    H = hc.assign(parent_rcid=hc.parent_rcid.astype(str)).set_index("parent_rcid").w.astype(float)
    k = frame.parent_rcid.where(frame.parent_rcid.notna(), frame.rcid)
    pairs = pd.DataFrame({"employer": frame.employer.values, "key": k.values}).dropna().astype({"key": str}).drop_duplicates()
    pairs["h"] = pairs.key.map(H).fillna(0.0)
    return pairs.groupby("employer").h.sum()


def profile_targets(hc: pd.DataFrame, cells: pd.DataFrame) -> dict:
    w = cells.w.astype(float); sen = pd.to_numeric(cells.seniority, errors="coerce")
    s = w[sen.notna()].groupby(sen[sen.notna()].astype(int).map(lambda v: f"s{v}")).sum()
    hw = hc[hc.parent_rcid.notna()].w.astype(float); b = hw.groupby(hw.map(size_bin)).sum()
    sec = cells.naics2.map(sector_of) if "naics2" in cells else pd.Series(None, index=cells.index)
    z = w[sec.notna()].groupby(sec[sec.notna()]).sum()
    return {"sen": (s / s.sum()).round(6).to_dict(), "sector": (z / z.sum()).round(6).to_dict() if len(z) else None, "emp_size": (b / b.sum()).round(6).to_dict(), "total_w": float(hc.w.astype(float).sum()),
            "assigned_w": float(hw.sum())}


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out"); ap.add_argument("--n", type=int, default=12000); ap.add_argument("--cap", type=float, default=None, help="employer cap, share of n (hc_full 0.02, else 0.01)")
    ap.add_argument("--years", default="2021,2026"); ap.add_argument("--oews", default=OEWS_DIR)
    ap.add_argument("--large-metro", type=int, default=1_000_000); ap.add_argument("--seed", default="0")
    ap.add_argument("--no-near-dedupe", action="store_true"); ap.add_argument("--force", action="store_true")
    ap.add_argument("--base", choices=["postings", "headcount"], default="postings",
                    help="within-cell size measure: postings (each posting 1) or headcount (employer's profile headcount spread over its postings)")
    ap.add_argument("--seniority", action="store_true", help="also rake postings' seniority to the profile stock's seniority shares")
    ap.add_argument("--sector-target", choices=["oews", "profiles"], default="oews",
                    help="oews: OEWS establishment-NAICS sector shares; profiles: the profile stock's firm-NAICS sector shares (same coding as the frame)")
    ap.add_argument("--size-target", action="store_true", help="also rake to the profile stock's employer-size bins (software-developer headcount)")
    ap.add_argument("--hc-floor", type=float, default=1.0, help="headcount given to employers with no profiles (one worker)")
    ap.add_argument("--name", default="", help="output name: draw_<name>_<year>.parquet, balance_<name>_<year>.json, BALANCE_<name>.md")
    ap.add_argument("--preset", choices=["hc_full", "none"], default="hc_full",
                    help="hc_full (default; owner's choice 2026-12-15) = --base headcount --cap 0.02 --sector-target profiles --size-target --name hc_full, "
                    "falling back per year to postings base + OEWS sector when profile coverage < MIN_PROFILE_COVER; none = use the flags as given")
    ap.add_argument("--reps", type=int, default=1, help="R > 1: also draw R independent samples of the same design (rep 0 = the main draw; "
                    "reps 1.. re-hash the stratification order) -> reps_<name>_<y>.parquet (rep, id, pool_rank) + reps_pool_<name>_<y>.parquet "
                    "(frame rows drawn in any rep, with cells, w, pi)")
    ap.add_argument("--ai", action="store_true", help="frame = only postings whose text has an AI/ML term (aiflag_<y>.parquet from calib_pull.py aiflag); "
                    "outputs get the suffix _ai. For building the AI task list, not for prevalence")
    ap.add_argument("--salaried", action="store_true", help="frame = only postings with an employer-posted salary (frame column salary_posted); "
                    "outputs get the suffix _sal")
    a = ap.parse_args(); out = a.out.rstrip("/")
    if a.preset == "hc_full":
        a.base, a.sector_target, a.size_target = "headcount", "profiles", True
        a.cap = 0.02 if a.cap is None else a.cap; a.name = a.name or "hc_full"
    if a.cap is None: a.cap = 0.01
    if a.salaried: a.name = (a.name + "_sal") if a.name else "sal"
    if a.ai: a.name = (a.name + "_ai") if a.name else "ai"
    sfx = f"{a.name}_" if a.name else ""
    md = [f"# Calibrated draw — balance report{' (' + a.name + ')' if a.name else ''}\n\nn = {a.n} per year, employer cap {a.cap:.1%} of n, salaried only = {a.salaried}, "
          f"base = {a.base}, sector target = {a.sector_target}, size targeted = {a.size_target}, seniority targeted = {a.seniority}, seed {a.seed}\n"]
    for y in [int(v) for v in a.years.split(",")]:
        if os.path.exists(f"{out}/draw_{sfx}{y}.parquet") and not a.force: print(f"{y}: draw exists (use --force)"); continue
        frame = plain(pd.read_parquet(f"{out}/frame_{y}.parquet")); all_n = len(frame); sal_share = None
        if "salary_posted" in frame: sal_share = float(frame.salary_posted.map(lambda v: v is True).mean())
        if a.salaried:
            if sal_share is None: sys.exit(f"STOP: frame_{y} has no salary_posted column: rerun calib_pull.py frame --force")
            frame = frame[frame.salary_posted.map(lambda v: v is True)].reset_index(drop=True)
        if a.ai:
            flagged = set(pd.read_parquet(f"{out}/aiflag_{y}.parquet").id); frame = frame[frame.id.isin(flagged)].reset_index(drop=True)
            print(f"{y}: AI-flagged frame {len(frame):,} of {all_n:,} texts ({100 * len(frame) / all_n:.1f}%)", flush=True)
        soc = str(frame.onet_code.dropna().iloc[0])[:7]
        T = oews_targets(soc, y, a.oews, a.large_metro); n0 = len(frame)
        f = frame if a.no_near_dedupe else near_dedupe(frame)
        f = f.reset_index(drop=True)
        f["sector_oews"] = f.naics.map(sector_of).map(lambda s: s if s in T["sector"] else ("unknown" if s is None else s) + FREE)
        f["state_c"] = f.state.where(f.state.isin(T["state"]), "other" + FREE)
        f["tier"] = metro_tier(f, T.get("msa_index"))
        margins = {"state_c": T["state"]}
        if "tier" in T: margins["tier"] = T["tier"]
        f["sen"] = pd.to_numeric(f.seniority, errors="coerce").map(lambda v: f"s{int(v)}" if v == v else "missing" + FREE)
        hcf = f"{out}/headcount_{y}.parquet"; P = None; w0 = None; cover = None; rules = []
        base, sector_target, size_target, seniority = a.base, a.sector_target, a.size_target, a.seniority
        if os.path.exists(hcf):
            hc = plain(pd.read_parquet(hcf)); P = profile_targets(hc, plain(pd.read_parquet(f"{out}/headcount_cells_{y}.parquet")))
            P["profile_cover"] = float(hc.n.astype(float).sum() / T["national_emp"])   # raw profile positions per OEWS job
            He = employer_headcount(f, hc); f["emp_h"] = f.employer.map(He).fillna(0.0); f["emp_size"] = f.emp_h.map(size_bin)
            keys = set(f.parent_rcid.where(f.parent_rcid.notna(), f.rcid).dropna().astype(str))
            cover = float(hc[hc.parent_rcid.notna() & hc.parent_rcid.astype(str).isin(keys)].w.sum() / max(P["assigned_w"], 1e-9))
            if P["profile_cover"] < MIN_PROFILE_COVER and (base == "headcount" or sector_target == "profiles" or size_target or seniority):
                rules.append(f"profile coverage {P['profile_cover']:.2f} raw positions per OEWS job < {MIN_PROFILE_COVER}: profiles too thin, "
                             "fell back to postings base + OEWS sector, no size/seniority target")
                base, sector_target, size_target, seniority = "postings", "oews", False, False
            if base == "headcount":
                w0 = (np.maximum(f.emp_h, a.hc_floor) / f.groupby("employer").id.transform("size")).values
            if seniority: margins["sen"] = P["sen"]
            if size_target: margins["emp_size"] = P["emp_size"]
            if sector_target == "profiles" and not P.get("sector"): sys.exit("STOP: headcount_cells has no naics2: rerun calib_pull.py headcount --force")
        elif base == "headcount" or seniority or size_target or sector_target == "profiles":
            sys.exit(f"STOP: {hcf} missing: run calib_pull.py headcount first")
        sect = P["sector"] if sector_target == "profiles" else T["sector"]
        f["sector"] = f.naics.map(sector_of).map(lambda s: s if s in sect else ("unknown" if s is None else s) + FREE)
        margins = {"sector": sect} | margins
        # sample size and employer cap must be feasible for this frame (small occupations, dominant employers)
        n = min(a.n, int(MAX_FRAME_FRACTION * len(f))); cap = a.cap
        if n < a.n: rules.append(f"frame has {len(f):,} postings: n cut from {a.n:,} to {n:,} (at most {MAX_FRAME_FRACTION:.0%} of the frame)")
        rows_e = f.employer.value_counts().values
        while np.minimum(rows_e, max(cap * n, 1.0)).sum() < n / 0.9 and cap < 1:
            cap = min(1.0, cap * 1.25)
        if cap > a.cap: rules.append(f"employer cap raised from {a.cap:.1%} to {cap:.1%} of n: too few employers for the cap "
                                     f"(largest employer {rows_e[0]:,} of {len(f):,} postings)")
        w, diag = rake(f, margins, f.employer, n, cap, w0=w0)
        while not diag["converged"] and cap < 1:   # margins + caps jointly infeasible (small frames): relax the employer cap, never the margins
            cap = min(1.0, cap * 1.5); w, diag = rake(f, margins, f.employer, n, cap, w0=w0)
            rules.append(f"raking did not converge: employer cap raised to {cap:.1%} of n")
        if not diag["converged"]: rules.append(f"raking did not converge even without an employer cap: max margin deviation {diag['max_margin_dev']:.3f} (frame too small for every margin)")
        diag.update({"n": n, "cap": cap, "base": base, "sector_target": sector_target, "size_target": size_target, "seniority": seniority, "rules": rules})
        f["w"] = w; f["pi"] = n * w / w.sum()
        order = np.lexsort((f.h.values, f.tier.values, f.state_c.values, f.employer.astype(str).values, f.sector.values))
        sel = systematic_pps(f.pi.values, order, f"calib:{a.seed}:{y}")
        d = f.iloc[sel].copy()
        d["pool_rank"] = d.id.map(lambda i: hashlib.sha1(f"calibrank:{a.seed}:{y}:{i}".encode()).hexdigest()).rank(method="first").astype(int) - 1
        d = d.sort_values("pool_rank"); d["year"] = y
        d.to_parquet(f"{out}/draw_{sfx}{y}.parquet", index=False)
        if a.reps > 1:   # independent replicate samples of the same calibrated design (same weights, fresh systematic order + start)
            Rp = [pd.DataFrame({"rep": 0, "id": d.id.values, "pool_rank": d.pool_rank.values})]
            emp_s = f.employer.astype(str).values
            for r in range(1, a.reps):
                hr = f.id.map(lambda i: hashlib.sha1(f"rep:{a.seed}:{r}:{y}:{i}".encode()).hexdigest()).values
                sr = systematic_pps(f.pi.values, np.lexsort((hr, f.tier.values, f.state_c.values, emp_s, f.sector.values)), f"calib:{a.seed}:{y}:rep{r}")
                ids = f.id.values[sr]
                pr = pd.Series(ids).map(lambda i: hashlib.sha1(f"calibrank:{a.seed}:{y}:rep{r}:{i}".encode()).hexdigest()).rank(method="first").astype(int) - 1
                Rp.append(pd.DataFrame({"rep": r, "id": ids, "pool_rank": pr.values}))
            Rp = pd.concat(Rp, ignore_index=True); Rp.to_parquet(f"{out}/reps_{sfx}{y}.parquet", index=False)
            f[f.id.isin(set(Rp.id))].drop(columns=["pool_rank"], errors="ignore").to_parquet(f"{out}/reps_pool_{sfx}{y}.parquet", index=False)
            print(f"{y}: {a.reps} samples of {n:,}: {Rp.id.nunique():,} distinct postings ({100 * Rp.id.nunique() / len(f):.0f}% of the deduped frame)", flush=True)
        old = old_rule(frame.reset_index(drop=True), y, n)
        old = old.assign(sector=old.naics.map(sector_of).map(lambda s: s if s in sect else ("unknown" if s is None else s) + FREE),
                         state_c=old.state.where(old.state.isin(T["state"]), "other" + FREE))
        old["tier"] = metro_tier(old, T.get("msa_index"))
        old["sector_oews"] = old.naics.map(sector_of).map(lambda s: s if s in T["sector"] else ("unknown" if s is None else s) + FREE)
        old["sen"] = pd.to_numeric(old.seniority, errors="coerce").map(lambda v: f"s{int(v)}" if v == v else "missing" + FREE)
        shown = margins | ({} if "tier" in T else {"tier": {}}); eff = dict(diag["effective_targets"])
        if P is not None:   # profile benchmarks, shown whether targeted or not
            old["emp_size"] = old.employer.map(employer_headcount(frame, hc)).fillna(0.0).map(size_bin)
            for k in ("sen", "emp_size"): shown[k] = P[k]; eff.setdefault(k, P[k])
            if P.get("sector") and sector_target == "oews": shown["sector_profiles"] = P["sector"]; eff["sector_profiles"] = P["sector"]
        if sector_target == "profiles": shown["sector_oews"] = T["sector"]; eff["sector_oews"] = T["sector"]
        for k in ("sector_profiles",):
            if k in shown: f[k] = f["sector"]; d[k] = d["sector"]; old[k] = old["sector"]
        report = {"year": y, "soc": soc, "name": a.name, "base": base, "salaried": a.salaried, "frame_all_texts": all_n, "salaried_share": sal_share, "targeted": list(margins), "headcount_coverage": cover,
                  "oews": {k: v for k, v in T.items() if k != "msa_index"}, "frame_texts": n0, "after_near_dedupe": len(f),
                  "rake": diag, "balance": balance(shown, eff, f, d, old, w),
                  "described": {"frame": described(f), "draw": described(d), "one_per_employer": described(old)}}
        json.dump({k: v for k, v in T.items()} | ({"profiles": P} if P else {}), open(f"{out}/targets_{sfx}{y}.json", "w"), indent=1)
        json.dump(report, open(f"{out}/balance_{sfx}{y}.json", "w"), indent=1, default=str)
        print(f"{y}: frame {n0} → {len(f)} after near-dedupe; drew {len(d)} from {d.employer.nunique()} employers; rake {diag['iterations']} it, "
              f"max margin dev {diag['max_margin_dev']:.2e}, deff {diag['kish_deff']:.2f}, converged {diag['converged']}")
    for fn in sorted(f for f in glob.glob(f"{out}/balance_{sfx}*.json") if re.fullmatch(rf"balance_{re.escape(sfx)}\d{{4}}\.json", os.path.basename(f))):
        R = json.load(open(fn)); T = R["oews"]; diag = R["rake"]; D = R["described"]
        sal = (f"**salaried postings only**: {R['frame_texts']:,} of {R['frame_all_texts']:,} distinct texts ({100 * R['salaried_share']:.1f}%) have an "
               f"employer-posted salary; " if R.get("salaried") else "")
        md.append(f"\n## {R['year']} (OEWS {T['release']}, SOC {R['soc']})\n\n{sal}frame {R['frame_texts']:,} texts → {R['after_near_dedupe']:,} after near-dedupe; "
                  f"drawn {D['draw']['n']:,} from {D['draw']['employers']:,} employers; raking {diag['iterations']} iterations, converged {diag['converged']}, "
                  f"max margin deviation {diag['max_margin_dev']:.1e}, Kish deff {diag['kish_deff']:.2f}, largest employer expected "
                  f"{diag['max_employer_expected']:.0f} (cap {diag['employer_cap']:.0f})\n\n")
        for nt in T["notes"] + diag.get("rules", []): md.append(f"- {nt}\n")
        md.append(f"- this year: base = {diag.get('base')}, sector target = {diag.get('sector_target')}, size target = {diag.get('size_target')}, "
                  f"seniority target = {diag.get('seniority')}, n = {diag.get('n')}, cap = {diag.get('cap', 0):.1%}\n")
        if R.get("headcount_coverage") is not None:
            md.append(f"- employers posting in the window hold {100 * R['headcount_coverage']:.1f}% of the occupation's employer-matched profile headcount (Revelio positions, Jan 1)\n")
        md.append(f"- calibrated margins: {', '.join(R.get('targeted', ['sector', 'state_c']))}; sen and emp_size targets are the profile stock (benchmark only unless listed)\n")
        for col, fr in diag.get("freed_for_capacity", {}).items():
            for x in fr: md.append(f"- freed for capacity: {col} {x['cat']} (OEWS {100 * x['oews_share']:.1f}%, needs {x['draws_asked']:.0f} draws, frame can give {x['frame_capacity']})\n")
        for col, b in R["balance"].items():
            md.append(md_table(col, b, T["sector_titles"] if col.startswith("sector") else None))
        md.append("\n#### described (no official benchmark)\n\n| | frame | calibrated draw | one per employer |\n|---|---|---|---|\n")
        for k in ("n", "employers", "top_employer", "top_employer_share", "hhi", "staffing_share", "naics_missing", "state_missing", "seniority", "remote", "top10"):
            md.append(f"| {k} | {D['frame'][k]} | {D['draw'][k]} | {D['one_per_employer'][k]} |\n")
    if len(md) > 1: open(f"{out}/BALANCE{'_' + a.name if a.name else ''}.md", "w").write("".join(md))


if __name__ == "__main__":
    main()

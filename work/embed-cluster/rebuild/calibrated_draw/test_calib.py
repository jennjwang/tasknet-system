"""Synthetic checks for calib_draw.py (seconds, no data): python -m pytest -q test_calib.py"""
import numpy as np
import pandas as pd

import calib_draw as C


def synth(N=6000, seed=1):
    r = np.random.default_rng(seed)
    sector = r.choice(["51", "52", "54", "unknown_free"], N, p=[0.6, 0.1, 0.25, 0.05])
    state = r.choice(["California", "Texas", "Ohio", "other_free"], N, p=[0.5, 0.2, 0.2, 0.1])
    employer = np.where(r.random(N) < 0.3, "BigCo", np.array([f"e{i}" for i in r.integers(0, 800, N)]))
    return pd.DataFrame({"sector": sector, "state_c": state, "employer": employer})


MARG = {"sector": {"51": 0.25, "52": 0.25, "54": 0.5}, "state_c": {"California": 0.3, "Texas": 0.3, "Ohio": 0.4}}


def test_rake_hits_margins_and_caps():
    f = synth(); n, cap = 500, 0.02
    w, diag = C.rake(f, MARG, f.employer, n, cap)
    assert diag["converged"], diag
    for col, tgt in MARG.items():
        s = pd.Series(w).groupby(f[col].values).sum(); s = s[list(tgt)] / s[list(tgt)].sum()
        assert np.allclose(s.values, list(tgt.values()), atol=1e-3), (col, s)
    pi = n * w / w.sum()
    assert pd.Series(pi).groupby(f.employer.values).sum().max() <= cap * n * 1.001
    assert pi.max() <= 1 + 1e-9


def test_free_categories_keep_frame_share():
    f = synth(); w, _ = C.rake(f, MARG, f.employer, 500, 0.02)
    for col, free in (("sector", "unknown_free"), ("state_c", "other_free")):
        frame_share = (f[col] == free).mean(); weighted = w[(f[col] == free).values].sum() / w.sum()
        assert abs(weighted - frame_share) < 0.03, (col, frame_share, weighted)   # caps move mass a little; raking itself does not


def test_systematic_draw_exact_n_and_composition():
    f = synth(); n = 500; w, _ = C.rake(f, MARG, f.employer, n, 0.02); pi = n * w / w.sum()
    order = np.lexsort((np.arange(len(f)), f.state_c.values, f.employer.values, f.sector.values))   # as calib_draw.main
    acc = []
    for s in range(200):
        sel = C.systematic_pps(pi, order, f"t{s}")
        assert len(sel) == n and len(np.unique(sel)) == n
        d = f.iloc[sel]; t = d[d.sector != "unknown_free"].sector.value_counts(normalize=True)
        acc.append(t.reindex(["51", "52", "54"]).values)
    assert np.allclose(np.mean(acc, axis=0), [0.25, 0.25, 0.5], atol=0.01)
    for s in range(50):   # realised employer count: within +1 of the cap per sector the employer spans (BigCo spans 4 here)
        assert (f.iloc[C.systematic_pps(pi, order, f"t{s}")].employer == "BigCo").sum() <= 0.02 * n + f[f.employer == "BigCo"].sector.nunique()


def test_sector_and_near_dedupe():
    assert [C.sector_of(x) for x in ("541511", "334111", 452311.0, "921110", None, "")] == ["54", "31-33", "44-45", "99", None, None]
    f = pd.DataFrame({"id": list("abcd"), "h": ["2", "1", "3", "4"], "employer": ["E"] * 4, "title_raw": ["SWE II", "swe ii", "SWE II", "Data Eng"],
                      "state": ["Ohio"] * 4, "metro": ["x"] * 4, "post_date": ["2026-01-01", "2026-01-20", "2026-04-30", "2026-01-01"]})
    d = C.near_dedupe(f)
    assert sorted(d.id) == ["b", "c", "d"]   # a,b same title within 60 days -> keep smaller hash b; c is 100 days later; d other title


def test_rake_with_base_weights_keeps_within_cell_ratios():
    f = synth(); r = np.random.default_rng(3); w0 = r.lognormal(0, 1, len(f)); n = 20   # small n, cap 1: no row or employer cap binds
    w, diag = C.rake(f, MARG, f.employer, n, 1.0, w0=w0)
    assert diag["converged"]
    for col, tgt in MARG.items():
        s = pd.Series(w).groupby(f[col].values).sum(); s = s[list(tgt)] / s[list(tgt)].sum()
        assert np.allclose(s.values, list(tgt.values()), atol=1e-3)
    cell = (f.sector + "|" + f.state_c).values; ratio = w / w0   # raking multiplies every row of a cell by the same factor
    assert all(np.ptp(ratio[cell == c]) < 1e-6 * ratio[cell == c].mean() for c in np.unique(cell))


def test_size_bins():
    assert [C.size_bin(h) for h in (0, 0.5, 1, 9.9, 10, 999, 1000, 10000, 5e4)] == ["0 no profiles", "0 no profiles", "1-9", "1-9", "10-99", "100-999", "1k-9.9k", "10k+", "10k+"]


def test_cap_rows_iterates_to_pi_le_1():
    w = np.array([100.0, 50, 1, 1, 1, 1, 1, 1]); n = 4
    pi = 4 * C.cap_rows(w, n) / C.cap_rows(w, n).sum()
    assert np.isclose(pi.sum(), 4) and pi.max() <= 1 + 1e-12 and np.allclose(pi[:2], 1) and np.allclose(pi[2:], 2 / 6)


def test_refine_cells_mark_untargeted_categories_free():
    import calib_refine as Rf
    d = pd.DataFrame({"state": ["Ohio", "Puerto Rico"], "sector": ["51", "11"], "emp_size": ["1-9", "0 no profiles"], "seniority": [2.0, None]})
    T = {"state_c": {"Ohio": 1.0}, "sector": {"51": 1.0}, "emp_size": {"1-9": 1.0}}
    c = Rf.cells(d, T)
    assert list(c.state_c) == ["Ohio", "other_free"] and list(c.sector) == ["51", "11_free"] and list(c.emp_size) == ["1-9", "0 no profiles_free"]

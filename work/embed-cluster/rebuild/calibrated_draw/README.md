# Calibrated draw of an occupation's postings

A postings sample for one occupation, calibrated to that occupation's **OEWS employment**, as a drop-in replacement for `occ_runner/occ_pull.py`.

## Why

`occ_pull.py` takes one posting per employer, so a firm with 5,000 software developers counts the same as a firm with 2. That sample represents
*employers*, not the occupation's *workers*. The postings-representativeness literature benchmarks against official employment (OEWS) and
vacancy (JOLTS) statistics on the dimensions those statistics publish: industry, geography, establishment size, plus education and wages as
checks (Hershbein & Kahn 2018; Carnevale, Jayasundera & Repnikov 2014; Cammeraat & Squicciarini, OECD 2021; OECD LEED 2024/01;
Turrell et al., NBER w25837; NBER w35697; Atalay et al. 2020/2022). This pipeline matches the margins that OEWS publishes for one occupation.

## Design

| step | what | where |
|---|---|---|
| frame | every distinct posting text of the O*NET code, US, Jan 1 – May 8, description > 200 chars; metadata only; company NAICS from `individual_company_ref` (company, else ultimate parent) | `calib_pull.py frame` (Mac, Redivis) |
| near-dedupe | same employer + normalised title + state + metro within 60 days of the previous one = one posting (Burning Glass rule) | `calib_draw.py` |
| targets | OEWS (the posting year's May release if cached, else the latest earlier one) for the SOC: NAICS sector shares, state shares (50 + DC), metro-size tier shares (large metro ≥ 1M total employment / other metro / non-metro) if the metro file is cached | `calib_draw.py` |
| capped raking | weights raked to every margin; employers capped at `--cap` × n expected draws, rows at π ≤ 1; repeat to convergence. Categories with no OEWS target (missing NAICS, missing state, unmatched metro, suppressed cells) are *free*: kept at their frame share | `calib_draw.py` |
| draw | systematic PPS, exactly n per year, π = n·w/Σw, ordered by sector, employer, state, tier, hash; `pool_rank` is a fresh random order so any prefix is a random subsample of a calibrated sample | `calib_draw.py` |
| report | `BALANCE.md`: OEWS vs frame vs calibrated draw vs `occ_pull`'s one-per-employer rule replayed on the same frame, per margin (max pp gap, standardised differences); seniority, remote, staffing, employer concentration, Kish deff | `calib_draw.py` |
| bodies | texts, mapped role, salaries of the drawn postings (sha1 checked), rule-based seniority; written in `occ_pull`'s layout (`<y>_emp.parquet`, `<y>_meta.parquet`, `covariates.parquet` + `naics, sector, tier, w, pi`, `salaries.parquet`) | `calib_pull.py bodies` (Mac, Redivis) |

The draw is **self-weighting**: downstream counts (posting floors, coverage) need no weights. `w` and `pi` are kept in `covariates.parquet`.

What is *not* calibrated: establishment size (OEWS does not publish occupation × size), seniority (no official benchmark), education and wages
(checks only; posted wages are sparse and selected). These are reported, not targeted.

## Run

```bash
cd work/embed-cluster/rebuild/calibrated_draw
OUT=/Users/jenniferwang/PhD/tasknet/calibrated_draw_runs/sdev_15-1252
UV="uv run --no-project --with redivis --with python-dotenv --with pandas --with pyarrow --with openpyxl --with numpy"
$UV python calib_pull.py frame $OUT 15-1252.00          # ~1 min per year on Redivis
$UV python calib_draw.py $OUT --n 12000 --cap 0.01      # seconds; writes BALANCE.md
$UV python calib_pull.py bodies $OUT                    # ~12 Redivis queries per year
uv run --no-project --with pandas --with numpy --with pytest --with openpyxl --with pyarrow python -m pytest -q test_calib.py
```

Then point the occupation's `pull/` at `$OUT` (the four `occ_pull` files are there).

## OEWS files

Read from `/Users/jenniferwang/PhD/tasknet/onet/cache/population/oesm<yy>{nat,st,in4,ma}/`. BLS refuses scripted downloads (403), so get
`https://www.bls.gov/oes/special-requests/oesm25ma.zip` (metro tier) and, for a year-matched 2021 benchmark, `oesm21nat.zip`, `oesm21st.zip`,
`oesm21in4.zip`, `oesm21ma.zip` in a browser and unzip each into a folder of the same name in that cache. Without them, the metro tier is
reported but not calibrated and 2021 uses May 2025 targets (both noted in `BALANCE.md`).

`bodies` also leaves `<y>_x.parquet` (job_id → mapped role, salary fields) so a rerun of the covariates does not refetch.

## First run: Software Developers (15-1252), 2026-12-15

Output: `/Users/jenniferwang/PhD/tasknet/calibrated_draw_runs/sdev_15-1252/` (frames, draws, `BALANCE.md`; bodies not fetched yet).
OEWS May 2025 for both years (no 2021 or metro files cached), n = 12,000 per year, cap 1% (120 per employer).

| | 2021 | 2026 |
|---|---|---|
| frame texts → after near-dedupe | 184,716 → 162,798 | 317,985 → 271,240 |
| employers in draw (one-per-employer rule: 12,000) | 6,044 | 6,091 |
| sector, max gap to target: frame / one-per-employer / calibrated | 19.5 / 18.1 / 0.01 pp | 19.0 / 15.5 / 0.01 pp |
| state, max gap to target: frame / one-per-employer / calibrated | 5.0 / 7.6 / 0.19 pp | 11.4 / 17.9 / 0.55 pp |
| Kish deff of the calibration weights | 1.63 | 1.74 |

What the frame looks like against OEWS:
- **Sector 56 (admin & support, incl. staffing) is 23% of postings vs 3.7% of employment**; sector 54 is 25–28% vs 41%. The one-per-employer
  rule keeps 12–13% in 56. Calibration fixes both.
- **Texas is 19% of 2026 postings vs 9.7% of employment** (25% under one-per-employer); Washington and California are under-posted.
- **Sector 55 (management of companies, 6.1% of OEWS) cannot be targeted**: OEWS codes HQ *establishments* as 55, Revelio codes *firms* by
  their main business, so only 135–239 postings say 55. It is freed (kept at frame share) and the other sectors are renormalised.
- **Job boards and aggregators appear as employers** (DHI Group, "Jobs via Dice", Lensa; staffing firms Net2Source, Synergistic IT): ~10% of the
  2026 frame; each hits the 1% cap in the draw. Open decision: keep (capped) or drop from the frame.

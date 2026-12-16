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

## Headcount base (recommended): calibrate to who employs the workers, not who posts

Raking to OEWS fixes the margins, but inside each cell an employer's share still follows its posting volume, which tracks turnover and
recruiting style (job boards and staffing firms post far more than they employ). `calib_pull.py headcount` counts the occupation's US
employment stock from Revelio profile positions (`individual_position`, active on Jan 1, Revelio sampling weight) per ultimate parent, and
per state x seniority x NAICS-2. `calib_draw.py` options:

| option | effect |
|---|---|
| `--base headcount` | each employer's total base weight = its profile headcount (floor `--hc-floor`, 1 worker), spread over its postings; then raking + caps |
| `--size-target` | rake to the stock's employer-size bins (1-9, 10-99, 100-999, 1k-9.9k, 10k+ software developers): posting employers stand in for the ~27-29% of headcount at employers that did not post in the window (mostly small ones) |
| `--sector-target profiles` | sector target = the stock's **firm**-NAICS mix, the same coding as the frame. OEWS codes **establishments** (HQ offices are 55, Amazon's tech offices are not retail), so firm-NAICS postings cannot match OEWS sector shares without distorting employers (Amazon squeezed into retail's 0.5%). The OEWS gap is still reported (`sector_oews`) |
| `--seniority` | rake postings' seniority (Revelio 1-7, same scale as profiles) to the stock. Use when the claim is "tasks of the occupation's workers"; leave off for "what employers ask for" |
| `--name` | separate outputs (`draw_<name>_<y>.parquet`, `BALANCE_<name>.md`; `bodies --name` writes into `<out>/<name>/`) |

Recommended: `--base headcount --cap 0.02 --sector-target profiles --size-target` (+ `--seniority` for the worker-stock claim). The cap is 2%
because the largest employers hold ~2-3% of the stock each (Amazon 3.3% in 2026).

## Run

```bash
cd work/embed-cluster/rebuild/calibrated_draw
OUT=/Users/jenniferwang/PhD/tasknet/calibrated_draw_runs/sdev_15-1252
UV="uv run --no-project --with redivis --with python-dotenv --with pandas --with pyarrow --with openpyxl --with numpy"
$UV python calib_pull.py frame $OUT 15-1252.00          # ~1 min per year on Redivis
$UV python calib_pull.py headcount $OUT 15-1252.00      # ~20 s per year on Redivis
$UV python calib_draw.py $OUT --base headcount --cap 0.02 --sector-target profiles --size-target --name hc_full   # seconds; BALANCE_hc_full.md
$UV python calib_pull.py bodies $OUT --name hc_full     # ~6 Redivis queries per year; occ_pull files in $OUT/hc_full/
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

## Second run: headcount base (15-1252, 2026-12-15)

Profile stock: 1.85M (2021) / 2.37M (2026) weighted US positions at 173k / 222k parent employers; ~10% have no employer match. Employers that
posted in the window hold 74% (2021) / 71% (2026) of the employer-matched headcount. Gaps of the calibrated draw (2021 / 2026; targeted
margins in bold):

| draw | sector | sector vs OEWS | state | employer size | seniority | employers | Kish deff |
|---|---|---|---|---|---|---|---|
| postings base (`BALANCE.md`) | **0.01** (OEWS) | — | **0.19 / 0.55** | 9.8 / 10.3 | 2.5 / 24.0 | 6,044 / 6,091 | 1.6 / 1.7 |
| headcount, OEWS sector (`hc`) | **0.01** (OEWS) | — | **0.30 / 0.31** | 16.5 / 16.6 | 4.5 / 27.6 | 4,025 / 4,196 | 4.7 / 7.0 |
| headcount + profile sector + size (`hc_full`) | **0.01** (profiles) | 23.5 / 24.5 | **0.26 / 0.33** | **0.13 / 0.32** | 2.8 / 25.9 | 6,140 / 6,274 | 3.6 / 5.2 |
| `hc_full` + seniority (`hc_full_sen`) | **0.01** (profiles) | 23.5 / 24.5 | **0.25 / 0.23** | **0.24 / 0.20** | **0.9 / 0.3** | 6,127 / 6,122 | 3.6 / 6.9 |

- The postings base under-represents big employers (10k+ developers: 3-4% of the draw vs 14-15% of the stock) and gives 15-19% of the draw to
  employers with no profiles at all (job boards, staffing). Headcount base: ~1%. Top employers of `hc_full`: Microsoft/Alphabet, Amazon, Meta,
  IBM, Oracle, Apple, JPMorgan, US government, Capital One.
- Headcount base without the size target over-samples 1k-9.9k employers (35% vs 24%) and under-samples 1-9 (5% vs 21%): small employers
  rarely post in a 4-month window. The size target fixes it.
- Firm vs establishment NAICS: the stock is 35% sector 51 and 17-18% sector 54 by firm NAICS; OEWS (establishments) says 21% and 41%. No draw
  can match both; `hc_full` matches the firm coding and reports the OEWS gap.
- 2026 posting seniority is much more senior than the stock (level 3: 48% of postings vs 27% of workers; level 2: 26% vs 48%); in 2021 the two
  agree within 3pp. Either junior hiring fell or the posting classifier shifted; `--seniority` closes it at a deff cost (6.9 in 2026).

## Any occupation: `calib_occ.py` and the fallback rules

```bash
uv run --no-project --with redivis --with python-dotenv --with pandas --with pyarrow --with openpyxl --with numpy \
  python calib_occ.py /Users/jenniferwang/PhD/tasknet/calibrated_draw_runs/<name> <O*NET code> [--years 2021,2026] [--no-bodies] [--pull-dir DIR]
# or: python calib_occ.py --tag <occ_runs tag>     (soc + years from eval/occ_runs/<tag>/config.json)
```

frame → headcount → `calib_draw.py --preset hc_full` → bodies, each step skipped when its output exists. `--pull-dir` copies the four
`occ_pull` files into an `occ_runs/<tag>/pull/` folder and refuses to overwrite. Rules applied per year (declared 2026-12-15 before the
cross-occupation tests) and written into `BALANCE_hc_full.md`:

| situation | rule |
|---|---|
| O*NET code OEWS does not publish | targets from the detailed SOC, else its broad group (XX-XXX0), else its minor group (XX-XX00) |
| no postings under the code | STOP with a message (e.g. 43-5052.00 Postal Service Mail Carriers has none in Revelio) |
| > 1.5M raw postings in a window | frame = uniform hash subsample of distinct texts (`frame_keep` column) |
| profile coverage < 0.25 raw profile positions per OEWS job | profiles too thin: postings base + OEWS sector, no size/seniority target |
| frame smaller than 2n | n = half the (near-deduped) frame |
| too few employers for the cap | cap raised ×1.25 until employer capacity ≥ n/0.9 |
| raking does not converge (margins + caps jointly infeasible) | cap raised ×1.5 and re-raked, up to no cap; margins are never relaxed |
| a margin category the frame cannot supply | freed (kept at frame share), others renormalised |
| any row with π > 1 | standard certainty-unit capping (iterated) |

Cross-occupation tests (`calibrated_draw_runs/gen_test/`, no bodies):

| occupation | frame 2021 / 2026 | path taken | max gap after draw (sector / state) |
|---|---|---|---|
| 35-9021.00 Dishwashers | 26k / 25k | profile coverage 0.03 → postings base + OEWS sector | 0.01 / 0.2 pp |
| 15-2021.00 Mathematicians | 160 / 407 | n = 80 / 203 (half the frame); many thin sectors and states freed | 0.5–1.3 / 2.5–3.1 pp |
| 15-1243.01 Data Warehousing Specialists | 31k / 74k | O*NET-only code → SOC 15-1243 targets; headcount base | 0.01 / 0.1–0.2 pp |
| 33-9093.00 Transportation Security Screeners | 205 / 574 | coverage 0.02 → postings base; cap raised to 5.9% / 9.2% (few employers) | 0.0 / 0.9–2.8 pp |
| 43-5052.00 Postal Service Mail Carriers | 0 | STOP: no postings under the code | — |
| 13-1071.00 HR Specialists (full run, bodies) | 90k / 100k | headcount base (coverage ~1.0) | 0.01 / 0.3 pp (one-per-employer: 9.5–9.8 / 3.1–10.4) |

Notes: for small occupations the draw is half the frame, so calibration is nominal (sampling noise dominates). Revelio's code can be noisy
for some occupations (33-9093 postings are mostly private security firms, not TSA): that is a coding problem, not a sampling one; see
`eval/SOC_CODING_REVIEW.md` (task check only as a light filter). Systematic PPS is sensitive to tiny weight changes, so any code change to the
raking changes which postings are drawn (not their distribution); redraws reuse already-fetched texts (`bodies --force`).

## Final samples (deterministic queries, 2026-12-16)

Frame queries are deterministic (no `ANY_VALUE`; two pulls of HR 2021 were identical), so these replace the numbers above, which came from
earlier non-deterministic pulls. All draws: n = 12,000 per year, texts sha1-verified, files match the draw, raking converged. Gaps are max pp
to the effective target (sector = profile stock).

| sample | frame after near-dedupe 2021 / 2026 | employers | sector | state | employer size | Kish deff | freed |
|---|---|---|---|---|---|---|---|
| sdev `hc_full` | 162,787 / 270,978 | 6,112 / 6,300 | 0.01 / 0.01 | 0.32 / 0.18 | 0.09 / 0.12 | 3.6 / 5.2 | — |
| sdev `hc_full_sal` (salaried 18.3% / 30.3% of texts) | 31,787 / 84,692 | 5,439 / 5,621 | 0.01 / 0.00 | 0.26 / 0.15 | 0.02 / 0.19 | 2.0 / 3.4 | 2021 size 10k+ |
| HR `hc_full` | 90,174 / 99,988 | 8,121 / 8,514 | 0.01 / 0.01 | 0.17 / 0.51 | 0.29 / 0.19 | 2.4 / 2.7 | — |
| HR `hc_full_sal` (salaried 40.2% / 41.8%) | 37,403 / 43,722 | 7,354 / 7,493 | 0.01 / 0.01 | 0.22 / 0.18 | 0.07 / 0.14 | 1.9 / 2.1 | — |

Outputs: `/Users/jenniferwang/PhD/tasknet/calibrated_draw_runs/{sdev_15-1252,hr_13-1071}/{hc_full,hc_full_sal}/` (occ_pull layout + `calib_<y>.json`).

## Seniority: reported, not targeted (owner decision 2026-12-16)

Revelio's posting seniority is not stable across years. In Software Developers, the same titles moved up a level between 2021 and 2026:
"senior software engineer" was 53% level 2 / 41% level 3 in 2021 and 0% / 100% in 2026 (same for sr / lead / staff / senior developer),
while its median required experience (`rule_years`, from the text) stayed at 5 years. Holding each title's 2021 labels, 2026 would be
63% level 2 / 22% level 3 (2021 actual 66% / 20%; 2026 actual 37% / 48%). Targeting it to the profile stock would push senior postings
to "junior", so `hc_full` has no seniority target. Required years show modest real upskilling (Software Developers mean 5.2 → 5.8, 8+ years
19% → 27%; HR 3.1 → 3.6) and stay a reported covariate: they exist only for fetched texts and have no worker-side counterpart.

## Salaried postings only (`--salaried`)

The frame flags each distinct text with `salary_posted`: some copy has an employer-posted salary (`salary_predicted` false/0 and `salary`
$20k–$500k, the definition of `occ_runner/salpull/salaried_pull.py`). `calib_draw.py --salaried` (or `calib_occ.py --salaried`) restricts
the frame to those postings *before* near-dedupe and raking, so the salaried sample is calibrated to the same targets (name `hc_full_sal`).
Pay-transparency laws concentrate salaried postings in a few states (CO from 2021; CA, WA, NY from 2023): raking restores the state mix
where salaried postings exist, and states with too few are freed and reported in `BALANCE_hc_full_sal.md`.

## Phase 2: after the occupation check and the employer check (`calib_refine.py`)

The checks run on the drawn postings (GPU, skampere3) and are not missing at random: the occupation check (filed O*NET code scored ≥ 0.5),
the English filter, template dedupe and the task-sentence gate *drop* postings; the employer check *moves* postings to another employer.
Taking N at random from the survivors (`draw.py`) would undo the calibration, so the draw is two-phase:

1. phase 1 = the calibrated draw above (12,000 per year, enough for the filter losses), fetched with `bodies` (which also writes
   `calib_<y>.json` and `headcount_<y>.parquet` into the pull folder);
2. phase A (and, optionally, the employer check) run on the phase-1 postings as now;
3. `calib_refine.py` replaces the draw step: survivors = postings with ≥ 1 task sentence (draw.py's rule), base weight = phase-1 target
   weight / phase-1 inclusion probability, employer swaps applied (cap + headcount rescale when the checked name matches a Revelio parent),
   re-raked to phase 1's targets, systematic PPS of N. Same outputs as draw.py (`sentences.jsonl`, `cand.json`) plus `REFINE.md`
   (survival by category = who the checks removed; gaps before and after).

```bash
# where phase A ran (env as draw.py): replaces  python draw.py <run dir> 4000
OCC_PHASEA=<occ>/phaseA/ OCC_TAG=<tag> OCC_YEARS=2021,2026 python calib_refine.py <run dir> 4000 --pull <occ>/pull [--employer-check <run>/employer_check.parquet]
```

Without `--employer-check` the employer check can still run after the draw as it does now (it then only relabels, for firm joins). To
let it shape the draw, run it on the phase-1 postings first (a `cand.json` listing all of them) and pass its parquet. A category that loses
too many postings to the checks cannot be restored (fewer survivors than its target needs): it is freed and named in `REFINE.md`; a larger
phase 1 fixes it.

Simulated test (Software Developers phase 1, a filter keeping staffing at 40%, Texas at 50%, no-profile employers at 30%, sector 51 at 90%,
the rest at 75%): survivors were 4.5–5.0 pp off on sector and 3.0–3.9 pp on state; the refined 4,000 were 0.1 / 1.3 pp (sector; 2026's
gap is staffing, too few survivors) and 0.5 pp (state).

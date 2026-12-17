# Calibrated draw of an occupation's postings

A postings sample for one occupation that stands in for the occupation's **workers**: employers weighted by how many of the occupation's
workers they employ, matched to the workforce on sector, state and employer size. Drop-in replacement for `occ_runner/occ_pull.py`
(same output files), plus a phase-2 draw (`calib_refine.py`) that keeps the sample calibrated after the occupation and employer checks.

## Quickstart

```bash
cd work/embed-cluster/rebuild/calibrated_draw
./calib.sh occ /Users/jenniferwang/PhD/tasknet/calibrated_draw_runs/hr_13-1071 13-1071.00              # all postings  -> hc_full/
./calib.sh occ /Users/jenniferwang/PhD/tasknet/calibrated_draw_runs/hr_13-1071 13-1071.00 --salaried   # salaried only -> hc_full_sal/
```

Runs on the Mac (the Redivis queries run on Redivis; the draw is pandas on metadata, seconds). Each step is skipped when its output exists,
so rerunning is safe; `--force-draw` redraws and refetches only texts not already in hand. About 5–15 minutes per occupation, mostly the
text fetch. Prints the head of the balance report when the draw is done.

| you want | command |
|---|---|
| the draw, no texts yet | `./calib.sh occ <out> <code> --no-bodies` |
| copy the sample into a runner tag's `pull/` | `./calib.sh occ <out> <code> --pull-dir <occ_runs>/<tag>/pull` (refuses to overwrite) |
| take soc + years from an `occ_runs` tag | `./calib.sh occ --tag <tag>` |
| phase 2 after phase A (skampere3) | see [Phase 2](#phase-2-after-the-occupation-and-employer-checks) |
| AI-mentioning postings only (for a separate AI task list) | `./calib.sh pull aiflag <out> <code>` then `./calib.sh draw <out> --ai --n 5000` and `./calib.sh pull bodies <out> --name hc_full_ai` → `hc_full_ai/` |
| R independent samples of the same design | `./calib.sh draw <out> --reps 100 --force` → `reps_hc_full_<y>.parquet` (sample 0 = the main draw) |
| uniform vs one-per-employer vs calibrated, R replicates | `./calib.sh replicates <out> --reps 100` → `REPLICATES.md` |
| unit tests | `./calib.sh test` |

`<code>` is the 8-character O*NET code Revelio uses (`15-1252.00`).

### Outputs (`<out>/`)

| file | what |
|---|---|
| `frame_<y>.parquet` | every distinct posting text in the window, metadata only (`salary_posted` flag, company NAICS) |
| `headcount_<y>.parquet`, `headcount_cells_<y>.parquet` | the occupation's worker stock from Revelio profiles, per parent employer / per state × seniority × NAICS-2 |
| `draw_<name>_<y>.parquet` | the 12,000 drawn postings per year, with `w`, `pi`, `pool_rank` |
| `BALANCE_<name>.md`, `balance_<name>_<y>.json`, `targets_<name>_<y>.json` | targets vs frame vs draw vs the one-per-employer rule, per margin; fallbacks applied |
| `<name>/` | `occ_pull` layout for the runner: `<y>_emp.parquet` (texts), `<y>_meta.parquet`, `covariates.parquet`, `salaries.parquet`; plus `calib_<y>.json` + `headcount_<y>.parquet` for phase 2 |

`<name>` is `hc_full`, or `hc_full_sal` with `--salaried`. The sample is self-weighting: downstream counts need no weights. Any prefix
of `pool_rank` is a random subsample of a calibrated sample.

## What is calibrated

| | target | source |
|---|---|---|
| base weight | each employer = its number of workers in the occupation, spread evenly over its postings | Revelio profiles active Jan 1 of the posting year (Revelio sampling weights), per ultimate parent |
| **sector** (2-digit NAICS) | the workforce's sector mix | same profiles, **firm** NAICS (the coding the postings carry) |
| **state** (50 + DC) | state shares of the occupation's employment | OEWS (May release of the posting year if cached, else the latest earlier) |
| **employer size** (1–9, 10–99, 100–999, 1k–9.9k, 10k+ workers in the occupation) | share of the workforce at each size | same profiles |
| cap | no employer above 2% of the sample; no posting above inclusion probability 1 | — |

Each year is drawn separately (Jan 1 – May 8 window, 12,000 postings). Before raking, exact and near duplicates are removed (same employer +
normalised title + state + metro within 60 days = one posting).

**Reported, not targeted:** sector by OEWS (establishment-coded, can't be matched by firm-coded postings: gap 23–25pp for Software
Developers), seniority (see [Decisions](#decisions)), required years of experience, remote share, staffing share, employer concentration,
salary. Metro size is supported but needs the OEWS metro file (see [Configuration](#configuration)).

**Fallback rules**, applied per year and written into `BALANCE_<name>.md` (declared before the cross-occupation tests):

| situation | rule |
|---|---|
| O*NET code OEWS doesn't publish | targets from the detailed SOC, else its broad group (XX-XXX0), else its minor group (XX-XX00) |
| no postings under the code | STOP with a message (e.g. 43-5052.00 Postal Service Mail Carriers) |
| > 1.5M raw postings in a window | frame = uniform hash subsample of distinct texts (`frame_keep`) |
| profiles too thin (< 0.25 profile positions per OEWS job) | postings base + OEWS sector, no size target |
| frame smaller than 2n | n = half the near-deduped frame |
| too few employers for the cap | cap raised ×1.25 until feasible |
| raking doesn't converge | cap raised ×1.5, up to no cap; targets are never relaxed |
| a target category the frame can't supply | freed (kept at frame share), the rest renormalised |

## Pipeline

| step | script | where |
|---|---|---|
| frame: metadata of every distinct posting text; company NAICS from `individual_company_ref`; deterministic | `calib_pull.py frame` | Mac → Redivis, ~1 min/year |
| headcount: worker stock from `individual_position` | `calib_pull.py headcount` | Mac → Redivis, ~20 s/year |
| draw: near-dedupe, targets, capped raking, systematic PPS, balance report | `calib_draw.py` | Mac, seconds |
| bodies: drawn texts (sha1-checked), mapped role, salaries, rule-based seniority + required years; `occ_pull` layout | `calib_pull.py bodies` | Mac → Redivis, minutes |
| phase 2: re-calibrate the survivors of the checks and draw N | `calib_refine.py` | wherever phase A ran |

`calib_occ.py` runs the first four. `calib_draw.py --preset none` exposes the individual choices (`--base postings|headcount`,
`--sector-target oews|profiles`, `--size-target`, `--seniority`, `--cap`, `--name`) for experiments.

## Phase 2: after the occupation and employer checks

The checks drop or move postings non-randomly (the occupation check drops miscoded ones, the gate drops those without task sentences, the
employer check moves postings to another employer), so drawing N at random from the survivors (`draw.py`) would undo the calibration.
`calib_refine.py` replaces the draw step: survivors = phase-1 postings with ≥ 1 task sentence, base weight = phase-1 `w / pi`, employer-check
swaps applied (with a headcount rescale when the checked name matches a Revelio parent), re-raked to phase 1's targets, systematic PPS of N.
Same outputs as `draw.py` (`sentences.jsonl`, `cand.json`) plus `REFINE.md` (survival by category; gaps before and after).

```bash
# where phase A ran, in place of:  python draw.py <run dir> 4000
python calib_refine.py <run dir> 4000 --pull <occ>/pull --phasea <occ>/phaseA/ --tag <tag> [--employer-check <run>/employer_check.parquet]
# (--phasea/--tag/--years also read OCC_PHASEA / OCC_TAG / OCC_YEARS, as draw.py)
```

To let the employer check shape the draw, run it on the phase-1 postings first and pass its parquet; without it, the check can still run
after the draw (relabelling only). A category the checks drain below its target is freed and named in `REFINE.md`; a larger phase 1 fixes it.
Simulated test (a filter biased against staffing, Texas, no-profile employers): survivors 4.5–5pp off on sector and 3–3.9pp on state → the
refined 4,000 were 0.1pp (sector) and 0.5pp (state).

## Topic-scoped task lists (`scoped_list/`)

A scoped list is a task list about one topic, built from postings that mention the topic. AI is the first scope; nothing
in the code is specific to AI or to one occupation.

1. **Flag and draw.** `calib_pull.py aiflag <out> <soc>` flags posting texts that mention an AI or ML term.
   `calib_draw.py --ai` draws from the flagged postings with the same calibration (files get the suffix `_ai`).
2. **Scope file.** `scoped_list/scopes/<name>.json` holds one statement rule (`statement_pattern`) and the wording
   requirement used when a statement is rewritten. Adding a topic means adding a file.
3. **Prepare (skampere3).** `scoped_prep.sh <pilot> <tag> <soc> "<title>" <pull> [N=2000] [scope=ai]` runs phase A,
   `calib_refine.py` to N per year and the statement step, then `scope_filter.py` keeps the in-scope statements.
4. **Build (skampere3).** `scoped_build.sh <pilot> "<occupation>" [limit=0.10]` runs the map step, reduction and Qwen
   grouping, then applies the depth rule.
5. **Cluster and write (Mac).** `qwen_groups_to_pool.py <pilot> pool_xg qwen_groups_pick_f1 pool_qg`, then
   `TN_DEFER_FLOOR=1 MIN_WORKERS=1 run_scaled_tasknet.sh <pilot> cluster fold`.
6. **Check.** `scope_check.py <scope> <final statements> --task-list <tree> --rewrite` runs the same rule on every
   written task statement. A failing statement is rewritten and kept only if the rewrite passes.
7. **Report.** `list_report.py [--scope <name>] <pilot folder>...` prints tasks, postings by year, the largest task's
   share, tasks near the floor and out-of-scope statements, for any list.

**Depth rule (declared 2026-12-16).** The grouping is read from the deepest reduction round whose largest grouping holds
at most 10% of task mentions. Eight general builds sit at 2.9-7.4% at round 4, so the rule changes nothing for them. A
one-topic list lumps at round 4 (Software Developers AI list: 18.8%) and is read from an earlier round.
If no round meets the limit, depth is not the cause and the deepest round is kept (HR Specialists AI list: one grouping
holds 33-36% of mentions at every round, because the work itself is concentrated in sourcing).

**Small sets.** The reduction and grouping steps ask for 120 neighbours per row and return nothing when a round has
fewer rows than that. `scoped_build.sh` runs the missing rounds and the grouping with the neighbour count capped at
rows - 1 (HR Specialists AI list: 246 map rows, 98 by round 3). Sets with more than 120 rows per round are unaffected.

**Floor (owner, 2026-12-16).** Every grouping goes into the clustering call; the 10-posting floor is applied once, at
the end of the fold stage. Against dropping small groupings first, on the Software Developers AI list (4,000 cleaned
postings per year) this gave 27 tasks instead of 24, the largest task at 39% of postings instead of 50%, and 1,750
postings in a task instead of 1,592. On HR Specialists it changed little (10 tasks at 10+ postings, 14 under).
`FLOOR=10 scoped_build.sh ...` without `TN_DEFER_FLOOR` reproduces the floor-first build.

A list built with no scope skips steps 2 and 6 and is unaffected. `ai_filter.py` is a shim for `scope_filter.py ai`.
Tests: `python -m pytest -q scoped_list/test_scope.py` (11).

## Configuration

| env var | default | what |
|---|---|---|
| `CALIB_REDIVIS_ENV` | `~/PhD/tasknet/onet/.env` | `.env` holding `REDIVIS_API_TOKEN` (never printed) |
| `CALIB_OEWS_DIR` | `~/PhD/tasknet/onet/cache/population` | OEWS files: `oesm<yy>{nat,st,in4}/` (+ `ma/` for metro size) |
| `CALIB_SENIORITY_RULE_DIR` | main checkout `work/embed-cluster/recover` | `seniority_rule.py` (rule-based seniority, required years) |
| `CALIB_ROOT` | `~/PhD/tasknet/calibrated_draw_runs` | output root for `occ --tag` |
| `CALIB_OCC_RUNS` | main checkout `rebuild/eval/occ_runs` | runner tags for `occ --tag` |

BLS refuses scripted downloads (403). For metro size and a year-matched 2021 benchmark, download in a browser and unzip into folders of
the same name in `CALIB_OEWS_DIR`: `oesm25ma.zip`, and `oesm21nat.zip`, `oesm21st.zip`, `oesm21in4.zip`, `oesm21ma.zip`
(`https://www.bls.gov/oes/special-requests/`). Without them, metro size is reported but not targeted and 2021 uses May 2025 targets.

## Results

Final samples (deterministic queries, 2026-12-16; n = 12,000 per year, texts sha1-verified, all converged). Gaps: max pp to the target
(sector and size: profile stock; state: OEWS among postings with a known state).

| sample | frame after near-dedupe 2021 / 2026 | employers | sector | state | employer size | Kish deff |
|---|---|---|---|---|---|---|
| Software Developers `hc_full` | 162,787 / 270,978 | 6,112 / 6,300 | 0.01 / 0.01 | 0.32 / 0.18 | 0.09 / 0.12 | 3.6 / 5.2 |
| Software Developers `hc_full_sal` (18% / 30% of texts salaried) | 31,787 / 84,692 | 5,439 / 5,621 | 0.01 / 0.00 | 0.26 / 0.15 | 0.02 / 0.19¹ | 2.0 / 3.4 |
| HR Specialists `hc_full` | 90,174 / 99,988 | 8,121 / 8,514 | 0.01 / 0.01 | 0.17 / 0.51 | 0.29 / 0.19 | 2.4 / 2.7 |
| HR Specialists `hc_full_sal` (40% / 42% salaried) | 37,403 / 43,722 | 7,354 / 7,493 | 0.01 / 0.01 | 0.22 / 0.18 | 0.07 / 0.14 | 1.9 / 2.1 |

¹ 2021: too few salaried postings from 10k+ employers; that bin is freed.

Compared with a uniform random sample of the same frame (its expected shares), the calibrated draw closes the largest gaps to the workforce:

| max gap, pp (2021 / 2026) | uniform | `hc_full` |
|---|---|---|
| Software Developers sector | 20.7 / 20.6 (staffing + job boards 23% of postings vs 2.3% of jobs) | 0.01 / 0.01 |
| Software Developers state | 4.5 / 9.7 (Texas 19% of 2026 postings vs 9.7% of jobs) | 0.3 / 0.2 |
| Software Developers employer size | 10.8 / 11.7 (10k+ employers 3.5% vs 13–15%) | 0.25 / 0.28 |
| Software Developers largest employer | Dice/DHI 9.0% / 6.9% | 2.0% (cap) |
| HR sector / state / size | 4.4 / 2.9, 2.7 / 7.5, 7.7 / 9.0 | ≤ 0.03, ≤ 0.5, ≤ 0.8 |

The one-per-employer rule (`occ_pull.py`) is 15–18pp off on sector and 8–18pp on state for Software Developers (in every
`BALANCE_*.md`). Cross-occupation tests (no texts): Dishwashers took the thin-profile fallback (0.03 profiles per job; gaps 0.01 / 0.2pp);
Mathematicians (160 / 407 postings) drew half the frame (gaps up to 1.3 / 3.1pp: noise dominates); Data Warehousing Specialists
(O*NET-only code → SOC 15-1243 targets) 0.01 / 0.2pp; TSA screeners raised the cap to 5.9% / 9.2% (few employers); Postal mail carriers
have no Revelio postings (STOP). Also built with `hc_full`: Editors, Office Clerks, Registered Nurses, Market Research Analysts, Cashiers,
Personal Financial Advisors (`calibrated_draw_runs/<name>/`).

## Decisions

- **Headcount base (2026-12-15).** Weighting by posting volume over-weights job boards, staffing firms and high-turnover employers;
  the base weight follows each employer's workers instead. Employers that posted in the window hold 71–74% of the Software Developers
  workforce; the employer-size target stands in for the small employers that didn't post.
- **Sector from profiles, not OEWS (2026-12-15).** OEWS codes establishments (HQ offices are sector 55; Amazon's tech offices aren't
  retail); Revelio codes whole firms. No draw can match both; `hc_full` matches the firm coding and reports the OEWS gap.
- **No seniority target (2026-12-16).** Revelio relabelled posting seniority in 2026: "senior software engineer" was 53% level 2 / 41%
  level 3 in 2021 and 0% / 100% in 2026 (same for sr / lead / staff / senior developer), while its median required experience stayed at
  5 years. Holding each title's 2021 labels, 2026 would be 63% level 2 / 22% level 3 (2021: 66% / 20%; 2026 actual: 37% / 48%), so
  targeting it would push senior postings to "junior". Required years (from the text) show modest real upskilling (Software Developers
  mean 5.2 → 5.8, 8+ years 19% → 27%; HR 3.1 → 3.6) and are reported in `covariates.parquet` (`rule_years`).
- **Salaried samples (2026-12-16).** `--salaried` restricts the frame to postings with an employer-posted salary (`salary_predicted`
  false/0, salary $20k–$500k, as `occ_runner/salpull/salaried_pull.py`) before deduplication and raking, so the same targets apply.
  Pay-transparency laws (CO 2021; CA, WA, NY 2023) concentrate them in a few states; raking restores the state mix where they exist.
- **Reproducibility.** Frame queries are deterministic (two pulls of HR 2021 identical). Systematic PPS is sensitive to tiny weight
  changes, so any change to the raking changes which postings are drawn (not their distribution); redraws reuse fetched texts.

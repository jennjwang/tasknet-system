# Full-coverage Software Developer task tree (pilot rerun, 2026-12-14)

`run_fullcov_pipeline.py` rebuilds the Software Developer TaskNet tree so that every source task is
kept, and fixes the structural problems of the earlier run (`global_tasknet_hierarchy_stable.json`).
Current result: **attempt 4**, `fullcov_1214/tree_compact.json`.

## Why a rerun

The earlier tree kept only tree nodes that had an embedding neighbour at cosine 0.84. The 1,442 nodes
in singleton neighbourhoods never reached TaskNet and were not carried forward, so the tree held 1,794 of
the source's 3,864 task mentions (46%). Common tasks such as "Conduct code reviews" and "Coach and
mentor peers" were missing. Its coverage check compared against the TaskNet input, not the source, so the
loss went unnoticed. It also had one root holding 36% of statements and 17 redundant wrapper levels.

**Scope:** this is a **499-posting pilot** (250 postings from 2021, 249 from 2026). The source,
`tree_root_prompt_confirmed_200.json`, has 2,180 tree nodes, 2,631 map nodes and 3,864 task mentions.
The full corpus (~4,000 postings per year, `sdevEV` on skampere3) has not been run.

## Pipeline (attempt 4)

1. **Rows:** the 470 representatives from `scaled_recursive_stable.json` plus every tree node that never
   reached TaskNet, one row each — 1,912 rows.
2. **Flat merging (complete linkage):** 0.84 complete-linkage neighbourhoods sent to the live
   `tn_cluster_template_sdev.txt` prompt, repeated until a round makes no merges. The handoff's lineage
   rule is kept (rows from the same earlier TaskNet call are never re-compared). 1,739 rows after 7 rounds.
3. **Pair pass (new):** complete linkage puts each row in exactly one neighbourhood per round, so a row
   whose neighbourhood keeps being rejected never meets its other close matches. The pair pass offers
   each row to every cross-lineage neighbour ≥ 0.84 it has not yet been shown with ("star" neighbourhoods
   of up to 8, every pair shown together recorded). It found 332 such pairs and merged 162 rows in 10
   rounds: 1,739 → **1,577**. It stopped at its 10-round limit with 169 untried pairs left (3–7 merges per
   round by then). Example: "Coach engineers" (cosine 0.845 to "Coach and mentor software engineering
   staff") had never been shown with it; it is now merged.
4. **Hierarchy rounds:** all roots go to TaskNet once; each proposed group is sent back alone as a
   **confirmation call**, and only groupings it repeats become parents. Groups over 40 members are
   rechecked alone (up to 3 levels).
5. **Fold-in:** one existing parent plus leaves → the leaves join that parent, which keeps its heading.
   Two or more parents → a new parent above them, side by side.
6. **Stop:** a zero-change round, a round removing fewer than 5 roots, or 20 rounds. Attempt 4 stopped
   after round 11 (129 → 128 roots).
7. **Leftover placement (new)** — TaskNet's own disposer (`aggregate/aggregation/coverage.py` +
   `aggregate/prompts/aggregation/dispose.txt`). Each top-level group the hierarchy never grouped is judged
   alone against the published groups (those with sub-groups and ≥ 2 postings): FILE / UNFILED / LEAVE.
   As in the original, FILE needs two independent draws agreeing on the same group. Unfiled items stay in
   the tree for coverage but are flagged `pool: true` with their verdict and are not published.
8. **Tidy-up (no API calls):** a parent whose child has the same heading or ≥ 90% of its statements is
   collapsed into one node keeping the parent's heading. `tree_compact.json`; `tree.json` is the raw tree.

Every stage and round checks the full multiset of 3,864 source occurrence tuples. Every API request is
journaled and fsynced before sending; reruns resume from the journals. Spend cap: $8 across all journals
in `fullcov_1214/` (raised from $5 on 2026-12-14).

## Results

| | Earlier tree | Attempt 3 | **Attempt 4** |
|---|---|---|---|
| Task mentions covered | 1,794 | 3,864 | **3,864** |
| Bottom groups | 470 | 1,739 | **1,577** |
| Published top-level groups | 21 | 115 (no placement) | **63** (54 with ≥ 5 statements) |
| Unpublished leftovers (pool) | — | — | 47 |
| Largest group | 36% | 28% | **32%** |
| Max depth | 7 | 6 | 7 |
| Parent with same heading as a child | 9 | 9 | 6 |
| Parent where one child holds ≥ 90% | 17 | 1 | 2 |
| Hierarchy rounds | 9 | 19 | 11 (early stop) |

Leftover placement in attempt 4: 65 never-grouped items → 18 filed, 20 UNFILED, 9 LEAVE, 18 where the
two draws disagreed (kept in the pool).

Largest published groups: develop software and software tools (32%), support deployed software and its
users (8%), design and evaluate software architecture (5%), conduct tests and report defects (5%), create
documentation (4%), elicit and assess requirements (4%), review software work and quality (3%), develop
software professionals through instruction and mentoring (3%), plan development and integration work,
improve development processes, submit and deploy releases, integrate systems, optimize performance,
maintain systems and infrastructure, develop data pipelines.

The largest group moved from 28% (attempt 3) to 32% (attempt 4). Rounds are single samples, so this is
within the variation the noise test predicts; the pair pass also merged more development near-duplicates
before the hierarchy started.

## Tests behind the design

All on the saved 114-root round-1 input of the earlier run unless noted. Scripts and outputs in
`fullcov_1214/`.

- **Single calls are noisy** (`noise_test.py`): four repeat calls vs the saved one — 301 of 573 merged
  pairs appeared in only 1 of 5 runs; exact group repeats were rare (0–3 of ~20). Recursion re-tries
  missed merges but never undoes a wrong one.
- **Confirmation calls** (`confirm_test.py`, `compare.py`): the share of merged pairs that recur in
  held-out repeat calls rose from 0.35–0.39 (single call) to 0.42–0.53 (call + confirmation); 2-of-3
  consensus scored 0.47 and kept more merges. This measures consistency, not correctness.
- **"(reported by N)" counts** (`counts_test.py`): removing them did not shrink the largest group (mean
  largest share 0.228 without vs 0.230 with). The live prompt is unchanged.
- **Tree variant of the TaskNet prompt** (`tree_prompt_test.py`,
  `rebuild/tn_cluster_template_sdev_tree.txt`): a copy of the live prompt whose output can mark narrower
  members as nested (`Heading :: 3, 12 | 7, 41`). **Not adopted.** On 47 nesting gold pairs (38 marked +
  9 agreed disputed; `eval/nest_v3dev/`) it nested 11 of 31 gold-nested pairs and merged 13; 19–25/47
  correct, vs 33/44 for `nest_judge_v2.txt`. On the 114-root list it nested nothing in 3 runs. The rest of
  the prompt tells it narrower versions belong inside one entry (the flat-list rule), which outweighs
  the added nesting paragraph.

Earlier attempts are kept: `attempt1_hier/` (two parser/limit bugs), `attempt2_hier/` (an 80%-share
fold-in rule let one root absorb whole families and renamed it each round; largest root 42%),
`attempt3_hier/` (leaf-only fold-in; 115 roots, largest 28%).

## Known issues

1. **No nesting of narrower tasks.** Parents above the bottom level are umbrellas with members side by
   side. The owner's tree ruling (2026-12-13) is that a narrower task (same act on a narrower thing) nests
   under its general task, and an umbrella grouping is a separate optional "work areas" view. Proposed
   fix: treat TaskNet groups as merges and run `nest_judge_v2.txt` on close pairs of different groups.
2. **Largest group size varies between runs** (28% vs 32%); the development family itself is judged real.
3. **No 2-posting floor.** The original TaskNet dissolves groups from fewer than 2 postings; here they are
   still published (e.g. "Manage and prepare test data": 14 statements, 1 posting).
4. **Repeatability not measured.** Each hierarchy round is one main call plus confirmations.
5. **Hierarchy round 1 acts as bucketing.** With ~1,600 headings the main call proposes broad buckets and
   double-assigns hundreds of IDs (resolved first-listed); confirmation calls do the real grouping there.
6. **Flat stage has no confirmation** (one call per neighbourhood).
7. **Leftover pool is not re-clustered.** The original sends its pool back to the next clustering round.
   A few filings look stretched (e.g. "Coordinate subcontractor installations." → "Lead software
   implementation work"). The disposer runs on gpt-6-luna here, not the original's gpt-5.4-mini.
8. **Pair pass incomplete** (169 untried pairs at its 10-round limit).
9. **Not scored with the established evaluators** (check 7, area evaluator).
10. **Scale:** one prompt per hierarchy round and an all-pairs lineage check will not scale to the full
    corpus as written.

## Run

```bash
python run_fullcov_pipeline.py                 # resume or run everything
python run_fullcov_pipeline.py --place-only    # leftover placement + tidy-up on fullcov_1214/tree.json
python run_fullcov_pipeline.py --compact-only  # tidy-up only on fullcov_1214/tree.json
```

Saved stage outputs are reused when present: `flat_stable.json` (complete-linkage stage) and
`flat_pairs_stable.json` (pair pass); delete them to rerun those stages. The script reads data from the
untracked `task_pair_classifier/` directory (override with `TN_FULLCOV_DATA`) and writes only to
`fullcov_1214/`. The hierarchy and placement stages use local copies of the shared worker, parser and
coverage check; the flat stages import shared helpers from the data directory. API calls go through the
skampere1 SSH control socket using `NEW_API_KEY` / `CLAUDE_BASE_URL` from `onet/.env`; the disposer
prompt is loaded from this repo's `aggregate/prompts/`.

**Spend:** $5.23 recorded across all `fullcov_1214/` journals (four attempts and all tests). This counts
$0.92 reserved for calls cut off when the first run was stopped, which probably were not billed. Not
reconciled against gateway usage records.

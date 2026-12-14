# Full-coverage Software Developer task tree (rerun, 2026-12-14)

`run_fullcov_pipeline.py` rebuilds the Software Developer TaskNet tree so that every
source task is kept, and fixes the structural problems of the earlier run
(`global_tasknet_hierarchy_stable.json`).

## Why a rerun

The earlier tree kept only tree nodes that had an embedding neighbour at cosine 0.84.
The 1,442 nodes in singleton neighbourhoods never reached TaskNet and were not carried
forward, so the tree held 1,794 of the source's 3,864 task mentions (46%). Common
tasks such as "Conduct code reviews" and "Coach and mentor peers" were missing. Its
coverage check compared against the TaskNet input, not the source, so the loss was
not caught. The earlier tree also had one root holding 36% of statements and 17
redundant wrapper levels.

Data scope: the source (`tree_root_prompt_confirmed_200.json`) covers **499 postings**
(250 from 2021, 249 from 2026), 2,180 tree nodes, 2,631 map nodes and 3,864 task
mentions. It is not a 4,000-posting tree.

## Pipeline

1. **Rows:** the 470 representatives from `scaled_recursive_stable.json` plus every
   tree node that never reached TaskNet, one row each (1,912 rows).
2. **Flat merging:** 0.84 complete-linkage neighbourhoods, sent to the live
   `tn_cluster_template_sdev.txt` prompt, repeated until a round makes no merges.
   The handoff's lineage rule is kept: rows from the same earlier TaskNet call are
   never re-compared. Result: 1,739 rows after 7 rounds.
3. **Hierarchy rounds:** all roots go to TaskNet once; each proposed group is sent
   back alone as a confirmation call, and only groupings it repeats become parents.
   Groups over 40 members are rechecked alone (up to 3 levels).
4. **Fold-in:** one existing parent plus leaves → the leaves join that parent, which
   keeps its heading. Two or more parents → a new parent above them, side by side.
5. **Stop:** a zero-change round, a round removing fewer than 5 roots, or 20 rounds.
6. **Tidy-up (no API calls):** redundant wrapper levels are collapsed in
   `tree_compact.json`; `tree.json` keeps the raw tree.

Every stage and round checks the full multiset of 3,864 source occurrence tuples.
Every API request is journaled and fsynced before sending; reruns resume from the
journals. Spend cap $5 across all journals in `fullcov_1214/`.

## Why confirmation calls

On the saved 114-root round-1 prompt, four repeat calls showed single calls are
noisy: 301 of 573 merged pairs appeared in only 1 of 5 runs. Recursion re-tries
missed merges but never undoes a wrong merge. Measured against held-out repeat
calls, the share of merged pairs that recur rose from 0.35–0.39 (single call) to
0.42–0.53 (call plus confirmation); 2-of-3 consensus scored 0.47 and kept more
merges. This measures consistency, not correctness. Test scripts are in
`fullcov_1214/` (`noise_test.py`, `confirm_test.py`, `compare.py`).

## Results (attempt 3, `fullcov_1214/tree_compact.json`)

| | Earlier tree | Attempt 2 | Attempt 3 (compacted) |
|---|---|---|---|
| Task mentions covered | 1,794 | 3,864 | **3,864** |
| Largest root share | 36% | 42% | **28%** |
| Top-level groups | 21 | 109 | 115 (36 with ≥5 statements; 59 single statements) |
| Max depth | 7 | 7 | 6 |
| Parent with same heading as a child | 9 | 9 | 9 (all over a leaf statement group) |
| Parent where one child holds ≥90% | 17 | 1 | 1 |

Largest top-level groups: develop software applications (28%), testing (8%),
incident handling (6%), documentation and issue records (5%), maintenance (5%),
design and user interfaces (4%), requirements (4%), code review (3%), integration (3%).

Attempt 2 (`fullcov_1214/attempt2_hier/`) used an 80%-share fold-in rule that let one
root absorb whole families (architecture, requirements) and renamed it each round;
its largest root reached 42%. Attempt 1 (`attempt1_hier/`) hit two parser/limit bugs.

## Known limitations

- The TaskNet prompt is unchanged. Its "(reported by N)" counts and "common activities
  anchor clusters" instruction favour large groups.
- The flat stage uses one call per neighbourhood, with no confirmation.
- Round 1 sends ~1,700 headings in one prompt; the main call there acts as coarse
  bucketing (479 duplicate assignments resolved first-listed), and confirmation
  calls do the real grouping within buckets.
- 59 top-level groups are single statements that TaskNet never grouped.
- The early-stop rule and parallel rechecks were added after attempt 3 ran; attempt 3
  itself stopped at a zero-change round (19 rounds).

## Run

```bash
python run_fullcov_pipeline.py                 # resume or run everything
python run_fullcov_pipeline.py --compact-only  # redo the tidy-up on fullcov_1214/tree.json
```

The script reads data from the untracked `task_pair_classifier/` directory
(override with `TN_FULLCOV_DATA`) and writes only to `fullcov_1214/`. API calls go
through the skampere1 SSH control socket using `NEW_API_KEY` / `CLAUDE_BASE_URL`
from `onet/.env`. Cost of the full run: $3.38 recorded/reserved, including two
earlier attempts and the noise tests.

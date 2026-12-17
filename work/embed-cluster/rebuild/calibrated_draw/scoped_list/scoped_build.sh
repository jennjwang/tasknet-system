#!/bin/bash
# scoped_build.sh <pilot> "<occupation>" [largest-share limit, default 0.10]      (skampere3; TN_KEY / TN_URL in the environment)
# After scoped_prep.sh: map step through the gateway (map_api.py), then the GPU half (tn_reduction/tp/run_gpu_prep.sh:
# embeddings, cross-encoder reduction rounds 1-4, Qwen grouping of the round-4 rows), then the DEPTH RULE below.
# Each part is skipped when its output exists. Nothing in tn_reduction/ is edited.
#
# Depth rule (general; declared 2026-12-16): the grouping is read from the deepest reduction round whose largest grouping
# holds at most LIMIT of all task mentions. The reduction cutoffs were tuned on general occupation lists, where the
# largest grouping holds 3-7% of mentions at round 4 (eight builds: 2.9-7.4%), so the rule changes nothing there. On a
# list about one topic, statements are alike and later rounds merge distinct work (AI list, Software Developers:
# 18.8% at round 4, 8.9% at round 3). If no round meets the limit, depth is not the cause (HR Specialists AI list: one
# grouping holds 33-36% at every round) and the deepest round is kept, as in the standard pipeline.
# The choice is written to <tp>/<pilot>/run/pool_xg/depth_rule.json; qwen_groups_pick/ is a copy of the chosen grouping.
set -uo pipefail
S3=/lfs/skampere3/0/jwang400; TP=$S3/tn_reduction/tp; PILOT=$1; OCC=$2; LIMIT=${3:-0.10}; FLOOR=${FLOOR:-1}
# FLOOR (environment, default 1): a grouping with fewer postings is dropped before clustering. Owner, 2026-12-16:
# cluster on all groupings and keep the 10-posting floor at the end, so the default keeps every grouping and the
# floor is applied by the fold stage (TN_DEFER_FLOOR=1 on the Mac side). FLOOR=10 is the earlier floor-first build.
# Outputs get the suffix _f<FLOOR> unless FLOOR=10.
SFX=; [ "$FLOOR" = 10 ] || SFX=_f$FLOOR
S3=/lfs/skampere3/0/jwang400; P=$S3/$PILOT; X=$TP/$PILOT/run/pool_xg
log(){ echo "[$(date '+%F %T')] $PILOT: $*"; }
cd $P || exit 1
if [ ! -s map_api/maps.json ]; then
  log "map step (gateway)"
  TN_OCCUPATION="$OCC" $S3/miniconda/bin/python map_api.py tasks_all.jsonl map_api > map_api.log 2>&1 || { log "map step failed"; tail -5 map_api.log; exit 1; }
fi
if [ ! -s $X/pool1.json ]; then
  log "GPU prep (embeddings, reduction, Qwen grouping at round 4)"
  (cd $TP && bash run_gpu_prep.sh $PILOT "$OCC" > $P/gpu_prep.log 2>&1) || log "GPU prep stopped early (see gpu_prep.log and $TP/$PILOT/reduce_xg.log)"
fi
# Small inputs (general: any list, any scope). The neighbour graph asks for K=120 neighbours per row; with fewer rows
# than that, every row is paired with itself and the step returns no rows. run_gpu_prep.sh fixes K at 120, so a small
# set stops before round 4. The missing rounds are run here with the same settings and K = min(120, rows - 1); the
# grouping uses the same cap. On a set with more than 120 rows at every round nothing changes.
nrows(){ python3 -c "import json; print(len(json.load(open('$X/pool$1.json'))['rows']))"; }
kcap(){ python3 -c "print(max(1, min(120, $1 - 1)))"; }
reduce_round(){   # reduction round $1 of run_gpu_prep.sh, from pool$(($1-1)).json, with the capped K
  local k; k=$(kcap $(nrows $(($1 - 1))))
  ( cd "$TP"; . ./env.sh
    export HF_HOME=$S3/.cache/huggingface HF_HUB_OFFLINE=1 TN_PILOT_DIR=$PILOT TN_OCCUPATION="$OCC" TN_XENC_PAIRCACHE=$PILOT/xenc_test/paircache.npz
    TN_XENC_RUN=xg TN_XENC_METHOD=graph TN_XENC_K=$k TN_XENC_LEVELS=0,1,2,3 TN_XENC_MAXR=$1 \
      TN_XENC_CUTS=0.21496713161468506,0.2,0.21842368404070536,0.25227248668670654 XENC_MODEL=ft_levels/model TN_XENC_NGPU=4 \
      $PY -u reduce_xenc.py rounds $1 > "$PILOT/reduce_xg_r$1.log" 2>&1 )
}
DEEP=0
for r in 4 3 2 1; do [ -s $X/pool$r.json ] && { DEEP=$r; break; }; done
[ $DEEP -gt 0 ] || { log "no reduction round finished"; tail -8 $P/gpu_prep.log; exit 1; }
while [ $DEEP -lt 4 ]; do
  n=$((DEEP + 1)); log "reduction round $n on $(nrows $DEEP) rows (K capped at $(kcap $(nrows $DEEP)))"
  reduce_round $n && [ -s $X/pool$n.json ] || { log "reduction round $n failed: grouping from rounds $DEEP..1"; break; }
  DEEP=$n
done
share(){ python3 -c "import json; print(json.load(open('$X/qwen_groups_r$1$SFX/task_list.json'))['summary']['largest_share_of_mentions'])"; }
group_round(){   # the Qwen grouping of run_gpu_prep.sh, read from reduction round $1; own output folder and score tag
  ( cd "$TP"; . ./env.sh
    export HF_HOME=$S3/.cache/huggingface HF_HUB_OFFLINE=1 TN_PILOT_DIR=$PILOT TN_OCCUPATION="$OCC" TN_XENC_PAIRCACHE=$PILOT/xenc_test/paircache.npz
    XENC_SCORER=score_pairs_qwen.py XENC_MODEL=$S3/task_embed/runs/v21-3way/adapter TN_XENC_NGPU=8 MINFREE=28000 TN_POOL_DIR=pool_xg \
      TN_XT_LEVEL=1 TN_XENC_K=$(kcap $(nrows $1)) TN_XT_FLOOR=$FLOOR TN_XT_ROUND=$1 TN_XT_TAG=_qwen_r$1 TN_XT_OUT=qwen_groups_r$1$SFX \
      $PY -u xenc_tasks.py group > "$PILOT/qwen_groups_r$1$SFX.log" 2>&1 )
}
PICK=$DEEP
for r in $(seq $DEEP -1 1); do
  [ -s $X/qwen_groups_r$r$SFX/task_list.json ] || { log "grouping at round $r"; group_round $r || { log "grouping at round $r failed"; exit 1; }; }
  s=$(share $r); log "round $r: largest grouping holds $s of mentions"
  PICK=$r
  python3 -c "import sys; sys.exit(0 if $s <= $LIMIT else 1)" && break
done
python3 - "$X" "$PICK" "$LIMIT" "$DEEP" "$SFX" "$FLOOR" <<'PY'
import json, os, shutil, sys
X, pick, limit, deep, sfx, floor = sys.argv[1], int(sys.argv[2]), float(sys.argv[3]), int(sys.argv[4]), sys.argv[5], int(sys.argv[6])
seen = {}
for r in (4, 3, 2, 1):
    f = f"{X}/qwen_groups_r{r}{sfx}/task_list.json"
    if os.path.exists(f):
        s = json.load(open(f))["summary"]
        seen[r] = {k: s[k] for k in ("rows", "tasks", "share_of_mentions_in_tasks", "largest", "largest_share_of_mentions")}
met = seen[pick]["largest_share_of_mentions"] <= limit
if not met:   # no round met the limit: depth is not the cause, keep the deepest round (the standard pipeline's choice)
    pick = deep
shutil.rmtree(f"{X}/qwen_groups_pick{sfx}", ignore_errors=True)
shutil.copytree(f"{X}/qwen_groups_r{pick}{sfx}", f"{X}/qwen_groups_pick{sfx}")
json.dump({"floor": floor, "limit": limit, "picked_round": pick, "deepest_round_available": deep, "limit_met": met, "rule_changed_the_round": pick != deep, "rounds": seen}, open(f"{X}/depth_rule{sfx}.json", "w"), indent=1)
print(json.dumps({"picked_round": pick, "rounds": seen}))
PY
log "LIST PREP DONE: $X/qwen_groups_pick$SFX/task_list.json"

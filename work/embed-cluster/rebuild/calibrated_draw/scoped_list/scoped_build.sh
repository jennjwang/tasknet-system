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
# 18.8% at round 4, 8.9% at round 3). If no round meets the limit, the round with the smallest largest share is used.
# The choice is written to <tp>/<pilot>/run/pool_xg/depth_rule.json; qwen_groups_pick/ is a copy of the chosen grouping.
set -uo pipefail
S3=/lfs/skampere3/0/jwang400; TP=$S3/tn_reduction/tp; PILOT=$1; OCC=$2; LIMIT=${3:-0.10}; P=$S3/$PILOT; X=$TP/$PILOT/run/pool_xg
log(){ echo "[$(date '+%F %T')] $PILOT: $*"; }
cd $P || exit 1
if [ ! -s map_api/maps.json ]; then
  log "map step (gateway)"
  TN_OCCUPATION="$OCC" $S3/miniconda/bin/python map_api.py tasks_all.jsonl map_api > map_api.log 2>&1 || { log "map step failed"; tail -5 map_api.log; exit 1; }
fi
if [ ! -s $X/qwen_groups_r4/task_list.json ]; then
  log "GPU prep (embeddings, reduction, Qwen grouping at round 4)"
  (cd $TP && bash run_gpu_prep.sh $PILOT "$OCC" > $P/gpu_prep.log 2>&1) || { log "GPU prep failed"; tail -8 $P/gpu_prep.log; exit 1; }
fi
share(){ python3 -c "import json; print(json.load(open('$X/qwen_groups_r$1/task_list.json'))['summary']['largest_share_of_mentions'])"; }
group_round(){   # the Qwen grouping of run_gpu_prep.sh, read from reduction round $1; own output folder and score tag
  ( cd "$TP"; . ./env.sh
    export HF_HOME=$S3/.cache/huggingface HF_HUB_OFFLINE=1 TN_PILOT_DIR=$PILOT TN_OCCUPATION="$OCC" TN_XENC_PAIRCACHE=$PILOT/xenc_test/paircache.npz
    XENC_SCORER=score_pairs_qwen.py XENC_MODEL=$S3/task_embed/runs/v21-3way/adapter TN_XENC_NGPU=8 MINFREE=28000 TN_POOL_DIR=pool_xg \
      TN_XT_LEVEL=1 TN_XENC_K=120 TN_XT_FLOOR=10 TN_XT_ROUND=$1 TN_XT_TAG=_qwen_r$1 TN_XT_OUT=qwen_groups_r$1 \
      $PY -u xenc_tasks.py group > "$PILOT/qwen_groups_r$1.log" 2>&1 )
}
PICK=4
for r in 4 3 2 1; do
  [ -s $X/qwen_groups_r$r/task_list.json ] || { log "grouping at round $r"; group_round $r || { log "grouping at round $r failed"; exit 1; }; }
  s=$(share $r); log "round $r: largest grouping holds $s of mentions"
  PICK=$r
  python3 -c "import sys; sys.exit(0 if $s <= $LIMIT else 1)" && break
done
python3 - "$X" "$PICK" "$LIMIT" <<'PY'
import json, os, shutil, sys
X, pick, limit = sys.argv[1], int(sys.argv[2]), float(sys.argv[3])
seen = {}
for r in (4, 3, 2, 1):
    f = f"{X}/qwen_groups_r{r}/task_list.json"
    if os.path.exists(f):
        s = json.load(open(f))["summary"]
        seen[r] = {k: s[k] for k in ("rows", "tasks", "share_of_mentions_in_tasks", "largest", "largest_share_of_mentions")}
if seen[pick]["largest_share_of_mentions"] > limit:   # no round met the limit: the smallest largest share
    pick = min(seen, key=lambda r: (seen[r]["largest_share_of_mentions"], -r))
shutil.rmtree(f"{X}/qwen_groups_pick", ignore_errors=True)
shutil.copytree(f"{X}/qwen_groups_r{pick}", f"{X}/qwen_groups_pick")
json.dump({"limit": limit, "picked_round": pick, "rule_changed_the_round": pick != 4, "rounds": seen}, open(f"{X}/depth_rule.json", "w"), indent=1)
print(json.dumps({"picked_round": pick, "rounds": seen}))
PY
log "LIST PREP DONE: $X/qwen_groups_pick/task_list.json"

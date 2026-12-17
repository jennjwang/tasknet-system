#!/bin/bash
# scoped_prep.sh <pilot> <tag> <soc> "<title>" <pull dir> [N per year, default 2000] [scope, default ai]      (skampere3)
# Scoped task list (e.g. the AI list), GPU-machine half up to the statements: a calibrated draw of postings that mention the topic
# (calib_draw.py --ai) -> phase A gate (occ runner, cap 1.0:
# free steps only, incl. the occupation check) -> calib_refine to N/yr -> statement step (vLLM Qwen3-14B) -> scope_filter.py (in-scope statements only).
# Steps 1-3 are calib_tools/build_prep.sh's, unchanged; nothing paid runs here. Every step is skipped when its output exists.
set -uo pipefail
S3=/lfs/skampere3/0/jwang400; RB=$S3/task_embed/paperpipe/rebuild; O=$RB/occ_runner; HERE=$(cd "$(dirname "$0")" && pwd)
PY=$S3/task_embed/.venv/bin/python; MPY=$S3/miniconda/bin/python
PILOT=$1; TAG=$2; SOC=$3; TITLE=$4; PULL=$5; N=${6:-2000}; SCOPE=${7:-ai}; B=$O/occ/$TAG; P=$S3/$PILOT
log(){ echo "[$(date '+%F %T')] $PILOT: $*"; }
mkdir -p $HERE/locks; exec 9>$HERE/locks/$PILOT.lock; flock 9
if [ ! -s $P/sentences.jsonl ]; then
  if [ ! -e $B ]; then printf '\n\n' | PREP=1 bash $RB/tasknet_occ.sh $TAG $SOC "$TITLE" $PULL 1.0 || { log "PREP failed"; exit 1; }; fi
  if ! grep -q "STOPPED_CAP\|STOP.*cap" $B/LOG.txt 2>/dev/null; then
    log "phase A (free runner steps, cap 1.0)"; (cd $O/code && $PY occ_run.py $B < /dev/null >> $B/runner.out 2>&1)
  fi
  tail -n 2 $B/LOG.txt
  ls $B/phaseA/2021 $B/phaseA/2026 >/dev/null 2>&1 || { log "phase A output missing; see $B/LOG.txt"; exit 1; }
  log "calib_refine to $N/yr"; mkdir -p $B/refine
  (cd $S3/calib_tools && OCC_PHASEA=$B/phaseA/ OCC_TAG=$TAG OCC_YEARS=2021,2026 $MPY calib_refine.py $B/refine $N --pull $PULL) || { log "calib_refine failed"; exit 1; }
  mkdir -p $P; cp $B/refine/sentences.jsonl $B/refine/cand.json $B/refine/REFINE.md $P/
fi
cd $P
for f in compress_vllm.py compress_task_sentences.py compressed_task_pilot_tree.py map_api.py pilot_judge.py embed_map_nodes.py; do [ -e $f ] || cp $S3/hrspec_pilot_8000/$f .; done
if [ ! -s tasks_unfiltered.jsonl ]; then
  for try in $(seq 1 180); do   # wait (up to ~6 h) for a GPU with >= 40 GB free
    read G FREE TOTAL < <(nvidia-smi --query-gpu=index,memory.free,memory.total --format=csv,noheader,nounits | sort -t, -k2 -nr | head -1 | tr -d ,)
    [ "$FREE" -ge 40000 ] && break; sleep 120; done
  FRAC=$(python3 -c "print(min(0.3, round(($FREE-4000)/$TOTAL, 3)))")
  log "statement step on GPU $G (free ${FREE} MiB, gpu-mem $FRAC)"
  TN_OCCUPATION="$TITLE" HF_HOME=$S3/.cache/huggingface HF_HUB_OFFLINE=1 CUDA_VISIBLE_DEVICES=$G PYTHONPATH="" \
    $MPY compress_vllm.py sentences.jsonl tasks_unfiltered.tmp.jsonl --gpu-mem $FRAC > statements.log 2>&1 || { log "statement step failed"; tail -5 statements.log; exit 1; }
  mv tasks_unfiltered.tmp.jsonl tasks_unfiltered.jsonl
fi
if [ ! -s tasks_all.jsonl ]; then
  log "scope filter ($SCOPE)"; $MPY $HERE/scope_filter.py $SCOPE tasks_unfiltered.jsonl tasks_all.jsonl --report scope_filter.json || { log "filter failed"; exit 1; }
fi
log "PREP DONE (in-scope statements): $P/tasks_all.jsonl"

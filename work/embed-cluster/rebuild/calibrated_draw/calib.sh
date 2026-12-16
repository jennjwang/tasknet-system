#!/usr/bin/env bash
# Calibrated postings draw: one entry point that supplies the uv dependencies.
#   ./calib.sh occ <out dir> <O*NET code> [--salaried] [--no-bodies] [--pull-dir DIR] ...   end to end (frame, headcount, draw, bodies)
#   ./calib.sh pull {frame|headcount|bodies} <out dir> ...                                  Redivis steps
#   ./calib.sh draw <out dir> [--salaried] ...                                              the calibrated draw (hc_full)
#   ./calib.sh refine <run dir> [N] --pull <pull dir> --phasea <prefix> ...                 phase 2 after the checks
#   ./calib.sh replicates <out dir> [--reps 100]                                            uniform vs one-per-employer vs hc_full
#   ./calib.sh test                                                                         synthetic unit tests (seconds)
# Each script's --help and docstring has the details; README.md has the design.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cmd="${1:-}"; [ $# -gt 0 ] && shift
deps=(--with pandas --with numpy --with pyarrow --with openpyxl)
case "$cmd" in
  occ)        script=calib_occ.py;        deps+=(--with redivis --with python-dotenv) ;;
  pull)       script=calib_pull.py;       deps+=(--with redivis --with python-dotenv) ;;
  draw)       script=calib_draw.py ;;
  refine)     script=calib_refine.py ;;
  replicates) script=calib_replicates.py ;;
  test)       cd "$HERE" && exec uv run --no-project "${deps[@]}" --with pytest python -m pytest -q test_calib.py "$@" ;;
  *)          sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
exec uv run --no-project "${deps[@]}" python "$HERE/$script" "$@"

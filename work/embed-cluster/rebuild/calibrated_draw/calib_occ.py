"""One occupation, end to end (2026-12-15). MAC STEP (Redivis queries run on Redivis; the draw is pandas on metadata).

  python calib_occ.py <out dir> <O*NET code> [--years 2021,2026] [--n 12000] [--salaried] [--no-bodies] [--pull-dir DIR] [--force-draw]
  python calib_occ.py --tag <occ_runs tag> [--root DIR]      # soc + years from eval/occ_runs/<tag>/config.json, out = <root>/<tag>

Steps (each skipped when its output exists): calib_pull.py frame -> calib_pull.py headcount -> calib_draw.py --preset hc_full (the owner's
choice: headcount base, profile-stock sector + employer-size targets, state to OEWS, 2% cap; per-year fallbacks for thin profiles, small
frames and dominant employers are applied and written to BALANCE_hc_full.md) -> calib_pull.py bodies --name hc_full.
--pull-dir copies <out>/hc_full/{<y>_emp,<y>_meta}.parquet, covariates.parquet, salaries.parquet there (occ_launch's pull/ layout); it
refuses to overwrite existing files.

Run with the same uv environment as the steps:
uv run --no-project --with redivis --with python-dotenv --with pandas --with pyarrow --with openpyxl --with numpy python calib_occ.py ...
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OCC_RUNS = "/Users/jenniferwang/PhD/tasknet/tasknet-system/work/embed-cluster/rebuild/eval/occ_runs"
ROOT = "/Users/jenniferwang/PhD/tasknet/calibrated_draw_runs"


def step(args: list[str]):
    print("→", " ".join(args[1:]), flush=True)
    subprocess.run([sys.executable, *args], check=True, cwd=HERE)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="?"); ap.add_argument("soc", nargs="?")
    ap.add_argument("--tag"); ap.add_argument("--root", default=ROOT)
    ap.add_argument("--years", default=None); ap.add_argument("--n", type=int, default=12000)
    ap.add_argument("--no-bodies", action="store_true"); ap.add_argument("--pull-dir"); ap.add_argument("--force-draw", action="store_true")
    ap.add_argument("--salaried", action="store_true", help="only postings with an employer-posted salary (draw name hc_full_sal)")
    a = ap.parse_args()
    if a.tag:
        c = json.load(open(f"{OCC_RUNS}/{a.tag}/config.json")); a.soc = c["soc"]; a.out = a.out or f"{a.root}/{a.tag}"
        a.years = a.years or ",".join(str(y) for y in c.get("years", [2021, 2026]))
    if not (a.out and a.soc): ap.error("give <out dir> <O*NET code>, or --tag")
    years = a.years or "2021,2026"; out = a.out.rstrip("/"); os.makedirs(out, exist_ok=True)
    ys = [int(y) for y in years.split(",")]
    name = "hc_full_sal" if a.salaried else "hc_full"
    def has_flag(y):
        import pyarrow.parquet as pq
        return "salary_posted" in pq.read_schema(f"{out}/frame_{y}.parquet").names
    if any(not os.path.exists(f"{out}/frame_{y}.parquet") for y in ys):
        step(["calib_pull.py", "frame", out, a.soc, "--years", years])
    elif a.salaried and not all(has_flag(y) for y in ys):   # frames pulled before the salary flag existed
        step(["calib_pull.py", "frame", out, a.soc, "--years", years, "--force"])
    if any(not os.path.exists(f"{out}/headcount_{y}.parquet") for y in ys):
        step(["calib_pull.py", "headcount", out, a.soc, "--years", years])
    if a.force_draw or any(not os.path.exists(f"{out}/draw_{name}_{y}.parquet") for y in ys):
        step(["calib_draw.py", out, "--preset", "hc_full", "--n", str(a.n), "--years", years] + (["--salaried"] if a.salaried else [])
             + (["--force"] if a.force_draw else []))
    print(open(f"{out}/BALANCE_{name}.md").read().split("\n## ")[0])
    if a.no_bodies: return
    if not os.path.exists(f"{out}/{name}/covariates.parquet"):
        step(["calib_pull.py", "bodies", out, "--name", name, "--years", years])
    if a.pull_dir:
        files = [f"{y}_{k}.parquet" for y in ys for k in ("emp", "meta")] + ["covariates.parquet", "salaries.parquet"]
        clash = [f for f in files if os.path.exists(f"{a.pull_dir}/{f}")]
        if clash: sys.exit(f"STOP: {a.pull_dir} already has {clash}: move them aside first (nothing copied)")
        os.makedirs(a.pull_dir, exist_ok=True)
        for f in files: shutil.copy(f"{out}/{name}/{f}", f"{a.pull_dir}/{f}")
        print(f"copied {len(files)} files to {a.pull_dir}")


if __name__ == "__main__":
    main()

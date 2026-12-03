"""Run every pending live (Gemini free-tier) job in priority order; safe to re-run once a day until everything is done.

  python scripts/run_pending_live.py            # runs until the daily quota is exhausted, then stops cleanly
  python scripts/run_pending_live.py --list     # show the queue and what is already done

Every job resumes (finished trials / episodes are skipped; cached model responses replay for free), so re-running never repeats work
or double-counts. The free tier resets at 08:00 UTC. Order (most important evidence first, biggest job last):
  1. held-out set 2, trial 1 (the pre-registered primary endpoint) - from a worktree pinned at the freeze commit
  2. IT-incident held-out set (20, frozen), 1 trial, baseline vs full
  3. IT-incident design set (22), 1 trial
  4. held-out set 2, trials 2-3 (pass^3, tighter intervals) - same pinned worktree
  5. sampling / consistency study (temperature 0 vs 0.7, 3 seeds)
  6. tau-bench retail, resume the 115-task run (largest job: about 7,000 requests)
Every job's command line, git commit and outcome are appended to evals/results/live/pending_runs.log.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FREEZE = "e104588"                                     # held-out set 2 freeze commit (evals/scenarios_heldout2/PREREGISTRATION.md)
WT = ROOT.parent / "support-agent-h2run"
LIVE = ROOT / "evals" / "results" / "live"
LOG = LIVE / "pending_runs.log"
PY = sys.executable
TAU_PY = ROOT / "benchmarks" / "taubench" / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
QUOTA = re.compile(r"quota exhausted|QuotaExhausted|daily quota", re.I)


def count(path: Path, pred=lambda line: True) -> int:
    return sum(1 for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip() and pred(ln)) if path.exists() else 0


H2 = ["-m", "evals.live", "--backend", "gemini", "--set", "heldout2", "--config", "baseline", "full", "--rpm", "12", "--workers", "2",
      "--fast-model", "gemini-3.5-flash-lite", "--strong-model", "gemini-3.5-flash-lite", "--run-dir", str(LIVE / "gemini_heldout2")]
JOBS = [  # (name, cwd, argv, env_pythonpath, planned, done_fn)
    ("heldout2-trial1", WT, [PY, *H2, "--trials", "1"], "src;." if os.name == "nt" else "src:.", 138,
     lambda: count(LIVE / "gemini_heldout2" / "trials.jsonl", lambda ln: '"seed": 0' in ln)),
    ("itsm-heldout-live", ROOT, [PY, "-m", "evals.itsm_eval", "--live", "--set", "heldout", "--trials", "1", "--rpm", "12",
                                 "--run-dir", str(LIVE / "itsm_heldout")], None, 40, lambda: count(LIVE / "itsm_heldout" / "trials.jsonl")),
    ("itsm-dev-live", ROOT, [PY, "-m", "evals.itsm_eval", "--live", "--set", "dev", "--trials", "1", "--rpm", "12",
                             "--run-dir", str(LIVE / "itsm_dev")], None, 44, lambda: count(LIVE / "itsm_dev" / "trials.jsonl")),
    ("heldout2-trials2-3", WT, [PY, *H2, "--trials", "3"], "src;." if os.name == "nt" else "src:.", 414,
     lambda: count(LIVE / "gemini_heldout2" / "trials.jsonl")),
    ("sampling-study", ROOT, [PY, "-m", "evals.sampling_study", "run", "--rpm", "12"], None, 120, lambda: count(LIVE / "sampling" / "trials.jsonl")),
    ("taubench-retail", ROOT / "benchmarks" / "taubench",
     [str(TAU_PY), "-m", "taubench_sa.run", "--agents", "supportagent", "baseline", "--tasks", "0-114", "--shuffle-seed", "10", "--trials", "1",
      "--fast-model", "gemini-3.5-flash-lite", "--strong-model", "gemini-3.5-flash-lite", "--baseline-model", "gemini-3.5-flash-lite",
      "--user-model", "gemini-3.5-flash-lite", "--workers", "4", "--rpm", "14", "--max-requests", "1000", "--out", "retail_test"],
     "../../src;." if os.name == "nt" else "../../src:.", 230, lambda: count(ROOT / "benchmarks/taubench/results/retail_test/results.jsonl")),
]


def ensure_worktree() -> None:
    if not WT.exists():
        subprocess.run(["git", "worktree", "add", str(WT), FREEZE], cwd=ROOT, check=True)
    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=WT, capture_output=True, text=True).stdout.strip()
    if not FREEZE.startswith(head) and not head.startswith(FREEZE):
        raise SystemExit(f"{WT} is at {head}, not the freeze commit {FREEZE}; refusing to run the held-out eval on other code")


def key_env() -> dict:
    env = dict(os.environ, PYTHONUTF8="1")
    if not env.get("GEMINI_API_KEY"):
        f = ROOT / ".env"
        for line in (f.read_text(encoding="utf-8").splitlines() if f.exists() else []):
            m = re.match(r"\s*GEMINI_API_KEY\s*=\s*(.*)\s*$", line)
            if m:
                env["GEMINI_API_KEY"] = m.group(1).strip().strip("\"'")
    return env


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--only", nargs="*", help="job names to run (default: all, in order)")
    a = ap.parse_args()
    for name, _cwd, _argv, _pp, planned, done in JOBS:
        print(f"{name:<20} {done():>4} / {planned} done")
    if a.list:
        return
    ensure_worktree()
    env = key_env()
    if not env.get("GEMINI_API_KEY"):
        raise SystemExit("GEMINI_API_KEY is not set (environment or .env)")
    LIVE.mkdir(parents=True, exist_ok=True)
    for name, cwd, argv, pp, planned, done in JOBS:
        if (a.only and name not in a.only) or done() >= planned:
            continue
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=cwd, capture_output=True, text=True).stdout.strip()
        e = dict(env, PYTHONPATH=pp or ("src;." if os.name == "nt" else "src:."))
        t0 = time.time()
        p = subprocess.run(argv, cwd=cwd, env=e, capture_output=True, text=True, encoding="utf-8", errors="replace")
        out = (p.stdout or "") + (p.stderr or "")
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} job={name} commit={commit} exit={p.returncode} "
                    f"done={done()}/{planned} wall_s={round(time.time() - t0)} cmd={' '.join(map(str, argv[1:]))}\n{out[-1500:]}\n\n")
        print(f"{name}: {done()}/{planned} (exit {p.returncode})")
        if QUOTA.search(out):
            print("daily quota exhausted: stopping. Re-run after 08:00 UTC.")
            return
        if done() < planned:
            print(f"{name} did not finish (see {LOG.name}); stopping so the order is kept.")
            return
    print("all live jobs complete. Next: make results; python -m evals.ops_report; tau-bench report.")


if __name__ == "__main__":
    main()

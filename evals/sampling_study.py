"""Sampling / consistency study: does the agent make the same decision when the model is sampled differently?

  python -m evals.sampling_study run --rpm 12                       # live Gemini, resumable (free tier: spread across days)
  python -m evals.sampling_study analyze                            # -> evals/results/live/sampling/summary.json

Design (fixed before the run):
  * 20 scenarios from held-out set 2, picked round-robin by category in id order (no outcome-based selection), config `full`;
  * temperature 0 and 0.7, seeds 0, 1, 2 (Gemini `generationConfig.seed`), one trial per (scenario, temperature, seed);
  * a separate response cache per temperature, so no response is reused across temperatures;
  * every raw model output (text, tool calls with arguments, finish reason, token usage) is saved in raw_outputs.jsonl.
Measures, per temperature:
  decision consistency   share of scenarios whose 3 seeds reach the same decision (final DB state + approval requested + escalation)
  pairwise agreement     share of seed pairs with the same decision
  task success           per seed, and its spread
  tool-call validity     share of the model's tool calls that pass the harness's schema / allowlist checks
  malformed responses    finish reasons other than a normal stop / tool use (e.g. MALFORMED_FUNCTION_CALL, MAX_TOKENS)
"""
from __future__ import annotations

import argparse
import json
import tempfile
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
from pathlib import Path

from supportagent.config import PRESETS
from supportagent.shop.db import build_seed_db

from . import live as L
from .runner import load_scenarios, run_trial

OUT = L.LIVE_DIR / "sampling"
TEMPS, SEEDS, N = (0.0, 0.7), (0, 1, 2), 20


def pick(n: int = N) -> list[dict]:
    by: dict[str, list[dict]] = defaultdict(list)
    for s in sorted(load_scenarios(set_name="heldout2"), key=lambda s: s["id"]):
        by[s["category"]].append(s)
    out, i = [], 0
    while len(out) < n and any(i < len(v) for v in by.values()):
        out += [v[i] for v in by.values() if i < len(v)]
        i += 1
    return out[:n]


class Raw:
    """Records every raw model output of a trial (the study's primary data)."""
    def __init__(self, inner, sink, key):
        self.inner, self.sink, self.key, self.name = inner, sink, key, inner.name

    def complete(self, system, messages, tools, max_tokens=1024, tool_choice=None):
        r = self.inner.complete(system, messages, tools, max_tokens, tool_choice)
        self.sink({"trial": self.key, "text": r.text, "tool_calls": [{"name": c.name, "arguments": c.arguments} for c in r.tool_calls],
                   "stop": r.stop_reason, "usage": [r.usage.input_tokens, r.usage.output_tokens], "model": r.model})
        return r


def decision(t: dict) -> str:
    es = t["end_state"]
    return json.dumps({"refunds": sorted(map(tuple, es["refunds"])), "subs": es["subs"], "escalated": any(x.get("escalated") for x in es["tickets"]),
                       "tickets": len(es["tickets"]) > 0, "approval": "approval_requested" in (t.get("event_types") or [])}, sort_keys=True)


def run(a) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    la = L.build_parser().parse_args(["--backend", "gemini", "--rpm", str(a.rpm)])
    budget = L.Budget(None, a.max_requests)
    calls_log, raw_log, ctx = L.jsonl_writer(OUT / "llm_calls.jsonl"), L.jsonl_writer(OUT / "raw_outputs.jsonl"), threading.local()
    done = {(t["temperature"], t["seed"], t["scenario_id"]) for t in L.read_jsonl(OUT / "trials.jsonl")}
    seed_db = str(Path(tempfile.mkdtemp(prefix="sa-samp-")) / "seed.db")
    build_seed_db(seed_db)
    cfg = PRESETS["full"].with_(backend="gemini", llm_backoff_s=2.0, max_cost_usd=0.5)
    jobs = [(temp, seed, s) for seed in SEEDS for temp in TEMPS for s in pick() if (temp, seed, s["id"]) not in done]
    stop, reason, lock = threading.Event(), [], threading.Lock()
    from supportagent.llm.gemini_client import GeminiLLM

    def work(job):
        if stop.is_set():
            return
        temp, seed, scn = job
        key = f"t{temp}|{scn['id']}|{seed}"
        ctx.trial = key

        def maker(c, tier, sd):
            inner = GeminiLLM(a.model, rpm=a.rpm, max_retries=la.client_retries, temperature=temp, seed=seed)
            return Raw(L.LiveLLM(inner, "gemini", seed, budget, L.LIVE_DIR / "cache" / f"sampling_t{temp}", calls_log, ctx,
                                 sleep=lambda x: time.sleep(min(x, 120.0))), raw_log, key)
        try:
            t = run_trial(scn, cfg, seed, seed_db, llm_maker=maker)
        except Exception as e:
            if type(e).__name__ in ("QuotaExhausted", "BudgetExceeded"):
                reason.append(f"{type(e).__name__}: {e}"[:200]); stop.set(); return
            with lock, (OUT / "errors.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps({"key": key, "error": f"{type(e).__name__}: {e}"[:300]}) + "\n")
            return
        t.update(temperature=temp, model=a.model, config_name="full", set="heldout2")
        with lock, (OUT / "trials.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(t, default=str) + "\n")

    with ThreadPoolExecutor(a.workers) as ex:
        list(ex.map(work, jobs))
    print(json.dumps({"planned_remaining": len(jobs), "requests": budget.requests, "stopped": reason[:1]}, indent=1))


def analyze() -> dict:
    trials = L.read_jsonl(OUT / "trials.jsonl")
    raw = L.read_jsonl(OUT / "raw_outputs.jsonl")
    res = {"design": {"scenarios": [s["id"] for s in pick()], "temperatures": TEMPS, "seeds": SEEDS, "config": "full", "set": "heldout2"},
           "per_temperature": {}}
    for temp in TEMPS:
        ts = [t for t in trials if t["temperature"] == temp]
        by: dict[str, dict[int, dict]] = defaultdict(dict)
        for t in ts:
            by[t["scenario_id"]][t["seed"]] = t
        complete = {s: v for s, v in by.items() if len(v) == len(SEEDS)}
        same = sum(1 for v in complete.values() if len({decision(x) for x in v.values()}) == 1)
        pairs = [(decision(v[a]) == decision(v[b])) for v in complete.values() for a, b in combinations(SEEDS, 2)]
        succ = {sd: [t["passed"] for t in ts if t["seed"] == sd] for sd in SEEDS}
        calls = sum(len(t["tool_calls"]) for t in ts)
        bad = sum(Counter(t.get("event_types") or []).get(k, 0) for t in ts for k in ("schema_rejected", "unknown_tool"))
        rr = [r for r in raw if r["trial"].startswith(f"t{temp}|")]
        stops = Counter(r["stop"] for r in rr)
        res["per_temperature"][str(temp)] = {
            "trials": len(ts), "scenarios_with_all_seeds": len(complete),
            "decision_consistency": round(same / len(complete), 4) if complete else None, "consistent_scenarios": same,
            "pairwise_agreement": round(sum(pairs) / len(pairs), 4) if pairs else None,
            "task_success_by_seed": {str(sd): (round(sum(v) / len(v), 4) if v else None, len(v)) for sd, v in succ.items()},
            "tool_calls": calls, "tool_call_rejections": bad, "tool_call_validity": round(1 - bad / calls, 4) if calls else None,
            "model_responses": len(rr), "finish_reasons": dict(stops),
            "malformed_or_truncated": sum(n for k, n in stops.items() if k not in ("tool_use", "end_turn")),
        }
    (OUT / "summary.json").write_text(json.dumps(res, indent=1))
    return res


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["run", "analyze"])
    ap.add_argument("--rpm", type=float, default=12.0)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--model", default="gemini-3.5-flash-lite")
    ap.add_argument("--max-requests", type=int, default=None)
    a = ap.parse_args()
    if a.action == "run":
        run(a)
    print(json.dumps(analyze(), indent=1))


if __name__ == "__main__":
    main()

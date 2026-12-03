"""Ops / adoption KPIs from the saved runs -> docs/ops_metrics.json and docs/ops_dashboard.html (static, data embedded).

  python -m evals.ops_report

Every number comes from a saved results file listed in the output's `sources` (path, live or simulated, model, scenario set). Sources
that do not exist yet are skipped and listed under `missing`, never filled in. Live production / pilot KPIs are served by the API at
/api/ops from runs/traces.jsonl and the approvals table (see src/supportagent/ops/kpis.py).
"""
from __future__ import annotations

import json
from pathlib import Path

from supportagent.ops import kpis

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "evals" / "results"
UI = ROOT / "src" / "supportagent" / "api" / "ui" / "ops.html"

SOURCES = [  # (label, kind, domain, path, model, set_note)
    ("Retail, live Gemini, held-out set 2 (frozen 2026-12-03)", "live", "retail", RES / "live" / "gemini_heldout2", "gemini-3.5-flash-lite", "held-out (69, frozen)"),
    ("Retail, live Gemini, post-fix run (84 scenarios)", "live", "retail", RES / "live" / "gemini_postfix", "gemini-3.5-flash-lite", "designed-on + earlier held-out"),
    ("IT incidents, live Gemini, held-out (20, frozen)", "live", "itsm", RES / "live" / "itsm_heldout", "gemini-3.5-flash-lite", "held-out (frozen)"),
    ("IT incidents, live Gemini, design set (22)", "live", "itsm", RES / "live" / "itsm_dev", "gemini-3.5-flash-lite", "design set"),
    ("IT incidents, simulated model, held-out (20)", "simulated", "itsm", RES / "itsm_sim" / "heldout", None, "held-out (frozen)"),
    ("IT incidents, simulated model, design set (22)", "simulated", "itsm", RES / "itsm_sim" / "dev", None, "design set"),
    ("Retail, simulated model, main suite (55 x 8)", "simulated", "retail-sim", RES, None, "designed-on"),
]


def _jsonl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    out = []
    for ln in p.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(ln))
        except json.JSONDecodeError:
            pass
    return out


def _dedupe(trials: list[dict], set_key: bool) -> list[dict]:
    seen = {}
    for t in trials:
        seen[(t.get("config_name"), t.get("set") if set_key else "", t.get("scenario_id"), t.get("seed"))] = t
    return list(seen.values())


def build() -> dict:
    rows, missing = [], []
    for label, kind, domain, path, model, set_note in SOURCES:
        if domain == "retail-sim":
            per = {}
            for cfg, fn in (("baseline", "baseline.json"), ("full", "full.json")):
                f = path / fn
                if f.exists():
                    per[cfg] = kpis.tickets_from_retail_trials([dict(t, config_name=cfg) for t in json.loads(f.read_text())["trials"]])
        else:
            trials = _dedupe(_jsonl(path / "trials.jsonl"), domain == "retail")
            calls = path / "llm_calls.jsonl"
            conv = kpis.tickets_from_retail_trials if domain == "retail" else kpis.tickets_from_itsm_trials
            per = {cfg: conv([t for t in trials if t.get("config_name") == cfg], calls) for cfg in ("baseline", "full")}
        per = {k: v for k, v in per.items() if v}
        if not per:
            missing.append({"label": label, "path": str(path.relative_to(ROOT))})
            continue
        for cfg, tickets in per.items():
            s = kpis.summarize(tickets, None, model if kind == "live" else None)
            s["human_approval_latency_median_s"] = None
            s["human_approval_latency_note"] = "not measured: evals use an instant auto-reviewer"
            rows.append({"source": label, "kind": kind, "domain": "retail" if domain.startswith("retail") else "itsm", "set": set_note,
                         "config": cfg, "model": model or "simulated", "path": str(path.relative_to(ROOT)), **s})
    return {"generated_by": "python -m evals.ops_report", "price_source": kpis.PRICE_SOURCE, "rows": rows, "missing": missing,
            "notes": ["Deflection = closed with no escalation and no approval request; correct deflection also requires the scenario to be scored correct.",
                      "Time to resolution in evals is agent + model wall-clock (the simulated user answers instantly), INCLUDING the free-tier request pacing (--rpm 12, about 5 s between requests); it is an upper bound, not production latency. Tickets with any cached (replayed) model call are not timed (ttr_n). Simulated-model times are compute time only.",
                      "Free-tier runs were billed $0; list_price_usd is what the same tokens would cost at the stated list price.",
                      "Human-approval latency needs real reviewers: it is measured by the running service (/api/ops) and in the pilot, not in evals."]}


def main() -> None:
    data = build()
    (ROOT / "docs" / "ops_metrics.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    html = UI.read_text(encoding="utf-8").replace("/*__OPS_DATA__*/null", json.dumps(data))
    (ROOT / "docs" / "ops_dashboard.html").write_text(html, encoding="utf-8")
    print(f"{len(data['rows'])} rows; missing sources: {[m['label'] for m in data['missing']]}")


if __name__ == "__main__":
    main()

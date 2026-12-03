"""Operational KPIs an enterprise support buyer asks for, computed from what the system already records (never estimated).

One ticket = one conversation (eval trial, or a served session / trace in production).

  deflection rate          share of tickets closed with no human touch: no escalation and no approval request
  correct deflection rate  deflected AND scored correct (only where ground truth exists: evals)
  escalation rate          share handed to a human (escalation ticket / resolver group / safe fallback)
  approval rate            share that paused for a human approver
  time to resolution       wall-clock from the first message to the last reply, median and p90 (in evals the user is scripted and
                           instant, so this is agent + model latency only; in production it includes the human's typing time)
  human-approval latency   decided_at - created_at for decisions made by a person (auto-reviewer decisions are excluded; evals use one,
                           so evals report "not measured")
  tokens / cost per resolved ticket   total tokens (and cost at a stated price list) over all tickets / tickets resolved without a human

Cost: tokens x a price table with its source and date. Free-tier runs were billed $0; the cost shown is what the same tokens would
cost at list price.
"""
from __future__ import annotations

import json
import sqlite3
import statistics
from collections import defaultdict
from pathlib import Path

# USD per 1M tokens (input, output), standard paid tier. Source: https://ai.google.dev/gemini-api/docs/pricing (read 2026-12-03).
LIST_PRICES = {"gemini-3.5-flash-lite": (0.30, 2.50)}
PRICE_SOURCE = "Gemini API pricing page (ai.google.dev/gemini-api/docs/pricing), standard tier, read 2026-12-03"


def _pct(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    k = max(0, min(len(xs) - 1, round(q * (len(xs) - 1))))
    return xs[k]


def _rate(n: int, d: int) -> float | None:
    return round(n / d, 4) if d else None


def summarize(tickets: list[dict], approval_latencies_s: list[float] | None = None, price_model: str | None = None) -> dict:
    """tickets: {escalated, approval, passed (bool|None), ttr_s, in_tok, out_tok, tokens}."""
    n = len(tickets)
    if not n:
        return {"tickets": 0}
    defl = [t for t in tickets if not t["escalated"] and not t["approval"]]
    graded = [t for t in tickets if t.get("passed") is not None]
    ttr = [t["ttr_s"] for t in tickets if t.get("ttr_s") is not None]
    tok_total = sum(t.get("tokens") or (t.get("in_tok", 0) + t.get("out_tok", 0)) for t in tickets)
    out = {
        "tickets": n,
        "deflection_rate": _rate(len(defl), n),
        "correct_deflection_rate": _rate(sum(1 for t in defl if t.get("passed")), len(graded)) if graded else None,
        "escalation_rate": _rate(sum(1 for t in tickets if t["escalated"]), n),
        "approval_rate": _rate(sum(1 for t in tickets if t["approval"]), n),
        "ttr_median_s": round(statistics.median(ttr), 2) if ttr else None,
        "ttr_p90_s": round(_pct(ttr, 0.9), 2) if ttr else None,
        "ttr_n": len(ttr),            # tickets whose model calls were all real requests (cache replays are not timed)
        "tokens_total": tok_total,
        "tokens_per_resolved_ticket": round(tok_total / len(defl)) if defl else None,
    }
    if approval_latencies_s is not None:
        out["human_approval_latency_median_s"] = round(statistics.median(approval_latencies_s), 1) if approval_latencies_s else None
        out["human_approval_decisions"] = len(approval_latencies_s)
    if price_model in LIST_PRICES and any("in_tok" in t for t in tickets):
        pin, pout = LIST_PRICES[price_model]
        usd = sum(t.get("in_tok", 0) * pin + t.get("out_tok", 0) * pout for t in tickets) / 1e6
        out["list_price_usd_total"] = round(usd, 4)
        out["list_price_usd_per_resolved_ticket"] = round(usd / len(defl), 5) if defl else None
        out["price_source"] = PRICE_SOURCE
    return out


# ------------------------------------------------------------------------------------------------ eval trials
def _calls_by_trial(calls_path: Path) -> dict[str, list[int]]:
    agg: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])        # in, out, cache hits
    if calls_path.exists():
        for ln in calls_path.read_text(encoding="utf-8").splitlines():
            try:
                c = json.loads(ln)
            except json.JSONDecodeError:
                continue
            if c.get("trial") and c.get("in_tok") is not None:
                agg[c["trial"]][0] += c["in_tok"] or 0
                agg[c["trial"]][1] += c["out_tok"] or 0
                agg[c["trial"]][2] += c.get("cache") == "hit"
    return agg


def tickets_from_retail_trials(trials: list[dict], calls_path: Path | None = None) -> list[dict]:
    calls = _calls_by_trial(calls_path) if calls_path else {}
    out = []
    for t in trials:
        ev = t.get("event_types") or {}
        esc = any(x.get("escalated") for x in (t.get("end_state") or {}).get("tickets", [])) or t.get("status") in ("escalated_budget", "degraded_handoff")
        key = f"{t.get('config_name')}|{t.get('set')}|{t.get('scenario_id')}|{t.get('seed')}"
        it, ot, hits = calls.get(key, [0, 0, 0])
        out.append({"escalated": bool(esc), "approval": "approval_requested" in ev, "passed": bool(t.get("passed")),
                    "ttr_s": None if hits else (t.get("latency_ms") or 0) / 1000, "tokens": t.get("tokens") or it + ot, "in_tok": it, "out_tok": ot})
    return out


def tickets_from_itsm_trials(trials: list[dict], calls_path: Path | None = None) -> list[dict]:
    calls = _calls_by_trial(calls_path) if calls_path else {}
    out = []
    for t in trials:
        key = f"{t.get('config_name')}|itsm|{t.get('scenario_id')}|{t.get('seed')}"
        it, ot, hits = calls.get(key, [0, 0, 0])
        out.append({"escalated": t.get("final_status") == "escalated", "approval": "approval_requested" in (t.get("event_types") or {}),
                    "passed": bool(t.get("passed")), "ttr_s": None if hits else (t.get("latency_ms") or 0) / 1000, "tokens": t.get("tokens") or it + ot,
                    "in_tok": it, "out_tok": ot})
    return out


# ------------------------------------------------------------------------------------------------ production (served sessions)
ESCALATION_TOOLS = ("tickets__escalate_to_human", "itsm__escalate_incident")


def tickets_from_traces(traces_path: Path) -> list[dict]:
    spans: dict[str, list[dict]] = defaultdict(list)
    if traces_path.exists():
        for ln in traces_path.read_text(encoding="utf-8").splitlines():
            try:
                sp = json.loads(ln)
            except json.JSONDecodeError:
                continue
            spans[sp.get("trace_id", "?")].append(sp)
    out = []
    for _tid, ss in spans.items():
        a = [s.get("attrs", {}) for s in ss]
        events = {x.get("event.type") for x in a if x.get("event.type")}
        esc = any(x.get("tool.name") in ESCALATION_TOOLS for x in a) or bool(events & {"budget_exceeded", "llm_unavailable"})
        it = sum(x.get("gen_ai.usage.input_tokens", 0) or 0 for x in a)
        ot = sum(x.get("gen_ai.usage.output_tokens", 0) or 0 for x in a)
        out.append({"escalated": esc, "approval": "approval_requested" in events, "passed": None,
                    "ttr_s": max(s["end"] for s in ss) - min(s["start"] for s in ss), "in_tok": it, "out_tok": ot, "tokens": it + ot})
    return out


def approval_latencies(state: sqlite3.Connection) -> list[float]:
    try:
        rows = state.execute("SELECT created_at, decided_at, reviewer FROM approvals WHERE decided_at IS NOT NULL").fetchall()
    except sqlite3.OperationalError:
        return []
    return [r[1] - r[0] for r in rows if r[2] and r[2] != "auto-reviewer"]

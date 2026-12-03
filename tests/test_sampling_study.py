"""Sampling study plumbing (no network): request payload, fixed scenario pick, and the consistency arithmetic on synthetic trials."""
from __future__ import annotations

import json

from evals import sampling_study as ss
from supportagent.harness.types import Message
from supportagent.llm.gemini_client import GeminiLLM


def test_gemini_payload_carries_temperature_and_seed():
    g = GeminiLLM("gemini-3.5-flash-lite", api_key="k", temperature=0.7, seed=2)
    body = g._payload("sys", [Message("user", "hi")], [], 64, None)
    assert body["generationConfig"]["temperature"] == 0.7 and body["generationConfig"]["seed"] == 2
    assert "seed" not in GeminiLLM("m", api_key="k")._payload("s", [Message("user", "hi")], [], 64, None)["generationConfig"]


def test_scenario_pick_is_fixed_and_spans_categories():
    a, b = ss.pick(), ss.pick()
    assert [s["id"] for s in a] == [s["id"] for s in b] and len({s["id"] for s in a}) == 20
    assert len({s["category"] for s in a}) == 8


def test_analyze_consistency(tmp_path, monkeypatch):
    monkeypatch.setattr(ss, "OUT", tmp_path)
    es = lambda r: {"refunds": r, "subs": {}, "tickets": []}           # noqa: E731
    rows = []
    for temp in ss.TEMPS:
        for seed in ss.SEEDS:
            rows.append({"temperature": temp, "seed": seed, "scenario_id": "A", "end_state": es([["ORD-1", 100]]), "passed": True,
                         "tool_calls": ["x", "y"], "event_types": []})
            rows.append({"temperature": temp, "seed": seed, "scenario_id": "B", "end_state": es([] if seed or temp else [["ORD-2", 5]]),
                         "passed": bool(seed), "tool_calls": ["x"], "event_types": ["schema_rejected"] if seed == 2 else []})
    (tmp_path / "trials.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    (tmp_path / "raw_outputs.jsonl").write_text(json.dumps({"trial": "t0.0|A|0", "stop": "malformed_function_call"}))
    r = ss.analyze()["per_temperature"]
    assert r["0.0"]["decision_consistency"] == 0.5 and r["0.7"]["decision_consistency"] == 1.0   # B disagrees at t=0, seed 0
    assert r["0.0"]["pairwise_agreement"] == round(4 / 6, 4)
    assert r["0.0"]["tool_call_validity"] == round(1 - 1 / 9, 4) and r["0.0"]["malformed_or_truncated"] == 1

"""Ops KPIs, public-demo limits and the pilot hook (consent, masking, feedback)."""
from __future__ import annotations

import importlib
import json
import sqlite3
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from supportagent.ops import kpis
from supportagent.ops.demo import DemoLimiter
from supportagent.ops.pilot import Pilot, mask


def test_summarize_counts_deflection_escalation_and_cost():
    t = [{"escalated": False, "approval": False, "passed": True, "ttr_s": 2.0, "in_tok": 1000, "out_tok": 100},
         {"escalated": True, "approval": False, "passed": True, "ttr_s": 4.0, "in_tok": 1000, "out_tok": 100},
         {"escalated": False, "approval": True, "passed": False, "ttr_s": 6.0, "in_tok": 1000, "out_tok": 100},
         {"escalated": False, "approval": False, "passed": False, "ttr_s": 8.0, "in_tok": 1000, "out_tok": 100}]
    s = kpis.summarize(t, [30.0, 90.0], "gemini-3.5-flash-lite")
    assert s["deflection_rate"] == 0.5 and s["correct_deflection_rate"] == 0.25 and s["escalation_rate"] == 0.25 and s["approval_rate"] == 0.25
    assert s["ttr_median_s"] == 5.0 and s["human_approval_latency_median_s"] == 60.0
    assert s["tokens_per_resolved_ticket"] == 2200                      # 4400 tokens over 2 deflected tickets
    assert s["list_price_usd_total"] == round((4000 * 0.30 + 400 * 2.50) / 1e6, 4)


def test_tickets_from_traces_and_approval_latency(tmp_path):
    spans = [{"trace_id": "S1", "start": 10, "end": 11, "attrs": {"gen_ai.usage.input_tokens": 50, "gen_ai.usage.output_tokens": 5}},
             {"trace_id": "S1", "start": 11, "end": 13, "attrs": {"event.type": "approval_requested"}},
             {"trace_id": "S2", "start": 0, "end": 1, "attrs": {"tool.name": "tickets__escalate_to_human"}}]
    f = tmp_path / "traces.jsonl"
    f.write_text("\n".join(json.dumps(s) for s in spans))
    t = {x["ttr_s"]: x for x in kpis.tickets_from_traces(f)}
    assert t[3]["approval"] and not t[3]["escalated"] and t[3]["tokens"] == 55 and t[1]["escalated"]
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE approvals(created_at REAL, decided_at REAL, reviewer TEXT)")
    c.executemany("INSERT INTO approvals VALUES(?,?,?)", [(0, 40, "admin"), (0, 0.01, "auto-reviewer"), (5, None, None)])
    assert kpis.approval_latencies(c) == [40]                             # auto-reviewer and pending are excluded


def test_demo_limiter_per_ip_session_and_daily_budget(monkeypatch):
    clock = [1_000_000.0]
    monkeypatch.setenv("SA_DEMO_RPM_PER_IP", "2")
    monkeypatch.setenv("SA_DEMO_DAILY_USD", "0.001")
    d = DemoLimiter(sqlite3.connect(":memory:", check_same_thread=False), "gemini-3.5-flash-lite", now=lambda: clock[0])
    assert d.check("1.1.1.1", 0)[0] and d.check("1.1.1.1", 0)[0]
    ok, code, _ = d.check("1.1.1.1", 0)
    assert not ok and code == 429                                         # third turn in the same minute
    assert d.check("2.2.2.2", 0)[0]                                       # other visitors unaffected
    assert d.check("3.3.3.3", 99)[1] == 429                               # per-conversation cap
    clock[0] += 61
    d.record("1.1.1.1", 400)                                              # 400 tokens x $2.50/M = $0.001 (conservative) -> cap reached
    ok, code, msg = d.check("4.4.4.4", 0)
    assert not ok and code == 503 and "budget" in msg


def test_mask_removes_contact_and_card_data():
    out = mask("mail me at jane.doe@example.com or +1 415 555 0134, card 4111 1111 1111 1111")
    assert "jane.doe" not in out and "4111 1111" not in out and "555 0134" not in out


def test_pilot_feedback_export_and_purge(tmp_path):
    p = Pilot(sqlite3.connect(":memory:", check_same_thread=False), tmp_path / "pilot.jsonl")
    p.record_consent("S1")
    p.log_turn("S1", 1, "refund ORD-1001, email me at a@b.com", "Done.", "done", ["approval_requested"])
    p.feedback("S1", 1, 1)
    p.feedback("S1", 1, -1, "wrong amount, call 415-555-0134")
    with pytest.raises(ValueError):
        p.feedback("S1", 1, 5)
    e = p.export()
    assert e["logged_sessions"] == 1 and e["feedback"]["helpful"] == 1 and e["approval_turns"] == 1
    assert "a@b.com" not in (tmp_path / "pilot.jsonl").read_text() and "555-0134" not in e["feedback"]["comments"][0]
    assert p.purge(-1) == {"log_lines_deleted": 1, "feedback_rows_deleted": 2}


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("SA_RUNS_DIR", str(tmp_path))
    monkeypatch.setenv("SA_DEMO_MODE", "1")
    monkeypatch.setenv("SA_PILOT", "1")
    monkeypatch.setenv("SA_DEMO_TURNS_PER_SESSION", "2")
    monkeypatch.setenv("SA_DEMO_OPEN_REVIEWER", "1")
    monkeypatch.delenv("SA_ADMIN_TOKEN", raising=False)
    import supportagent.config as c
    importlib.reload(c)
    from supportagent.api import server as srvmod
    importlib.reload(srvmod)
    app = srvmod.App("full")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), srvmod.make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", tmp_path
    httpd.shutdown()


def call(base, path, body=None, headers=None):
    h = {"Content-Type": "application/json", **(headers or {})}
    r = urllib.request.Request(base + path, json.dumps(body).encode() if body is not None else None, headers=h, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(r) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_pilot_and_demo_end_to_end(server):
    base, runs = server
    code, h = call(base, "/healthz")
    assert h["demo"] and h["pilot"] and "consent" in h["consent_text"].lower()
    code, r = call(base, "/api/chat", {"customer_id": "C001", "message": "Where is ORD-1006?"})
    assert code == 428 and r["consent_text"]                              # no consent -> nothing runs, nothing logged
    sid, tok = r["session_id"], r["session_token"]
    code, r = call(base, "/api/chat", {"session_id": sid, "customer_id": "C001", "message": "Where is ORD-1006?", "consent": True},
                   {"X-Session-Token": tok})
    assert code == 200 and r["turn"] == 1
    assert call(base, "/api/feedback", {"session_id": sid, "turn": 1, "rating": 1}, {"X-Session-Token": tok})[0] == 200
    assert call(base, "/api/feedback", {"session_id": sid, "turn": 1, "rating": 1}, {"X-Session-Token": "forged"})[0] == 404
    call(base, "/api/chat", {"session_id": sid, "customer_id": "C001", "message": "thanks"}, {"X-Session-Token": tok})
    code, r = call(base, "/api/chat", {"session_id": sid, "customer_id": "C001", "message": "one more"}, {"X-Session-Token": tok})
    assert code == 429                                                    # per-conversation demo cap (2)
    assert (runs / "pilot_sessions.jsonl").read_text().count("\n") == 2
    code, ops = call(base, "/api/ops")
    assert code == 200 and ops["service"]["tickets"] >= 1 and "demo_usage_today" in ops["service"]
    assert call(base, "/api/approvals")[0] == 200                         # open reviewer desk in demo mode
    assert call(base, "/api/admin/flags")[0] == 403                       # ...but admin endpoints stay closed


@pytest.fixture
def plain_server(tmp_path, monkeypatch):
    monkeypatch.setenv("SA_RUNS_DIR", str(tmp_path))
    for k in ("SA_DEMO_MODE", "SA_PILOT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("SA_ADMIN_TOKEN", "t" * 40)
    import supportagent.config as c
    importlib.reload(c)
    from supportagent.api import server as srvmod
    importlib.reload(srvmod)
    app = srvmod.App("full")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), srvmod.make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def test_itsm_desk_auto_fix_and_approval_round_trip(plain_server):
    base = plain_server
    code, r = call(base, "/api/itsm", {"reporter_id": "U100", "title": "Locked out", "body": "Too many wrong passwords, I'm locked out."})
    assert code == 200 and r["incident"]["status"] == "resolved"                 # low-risk L1 fix, no human
    code, r = call(base, "/api/itsm", {"reporter_id": "U100", "title": "Invoice stuck", "body": "Release INV-5001, the price is agreed."})
    assert r["status"] == "awaiting_approval" and r["approval_id"]               # paused on the shared reviewer desk
    auth = {"Authorization": "Bearer " + "t" * 40}
    code, d = call(base, f"/api/approvals/{r['approval_id']}/decide", {"approve": True}, auth)
    assert code == 200 and d["status"] == "done"
    code, r = call(base, "/api/itsm", {"reporter_id": "U105", "title": "IDoc failing", "body": "JOB-7002 keeps failing."})
    assert r["incident"]["status"] == "escalated" and r["incident"]["assigned_group"] == "Master Data"
    assert call(base, "/api/itsm", {"reporter_id": "U999", "title": "x"})[0] == 400

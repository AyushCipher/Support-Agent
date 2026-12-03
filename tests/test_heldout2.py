"""Held-out set 2 (evals/scenarios_heldout2/): integrity, freeze and label audit.

The label audit checks the hand-written ground truth against the deterministic policy engine (the same engine the orders server and
the tool guard use). It never runs the agent, so it can run before the freeze without exposing the set to any model."""
from __future__ import annotations

import hashlib
import sqlite3
import tempfile
from pathlib import Path

from evals.build_heldout2 import SCN
from evals.fixtures import apply_setup
from evals.runner import load_scenarios
from supportagent.config import AUTO_REFUND_CAP_CENTS, NOW
from supportagent.shop.db import build_seed_db
from supportagent.shop.policy import evaluate_refund, evaluate_subscription

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "evals" / "scenarios_heldout2"
FROZEN = DIR / "FROZEN.txt"
NOT_REFUNDABLE_SUBS = {"QS02": "SUB-9503", "QS03": "SUB-9504", "QS05": "SUB-9505"}


def digest() -> str:
    h = hashlib.sha256()
    for f in sorted(DIR.glob("*.json")):
        h.update(f.name.encode())
        h.update(f.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def test_set_size_ids_and_no_overlap_with_other_sets():
    h2 = load_scenarios(set_name="heldout2")
    assert len(h2) == len(SCN) >= 60
    ids = [s["id"] for s in h2]
    assert len(ids) == len(set(ids))
    older = {s["id"] for s in load_scenarios() + load_scenarios(heldout=True)}
    assert not older & set(ids)
    assert all(s["provenance"]["set"] == "heldout-v2" and s["provenance"]["human_labeled"] is False for s in h2)


def test_fixtures_do_not_collide_with_seed_or_v1_heldout():
    from evals.build_heldout import SCN as V1
    from supportagent.shop.db import ORDERS, SUBS
    seed = {o[0] for o in ORDERS} | {s[0] for s in SUBS}
    v1 = {o["id"] for s in V1 for o in s.get("setup", {}).get("orders", []) + s.get("setup", {}).get("subscriptions", [])}
    for s in SCN:
        setup = s.get("setup", {})
        for o in setup.get("orders", []) + setup.get("subscriptions", []):
            assert o["id"] not in seed | v1, (s["id"], o["id"])


def test_frozen_hash_matches_files():
    """The set is frozen: any edit after the freeze commit fails here (see PREREGISTRATION.md)."""
    assert FROZEN.exists(), "held-out set 2 is not frozen yet"
    want = FROZEN.read_text().split()[0]
    assert digest() == want


def _db_for(scn) -> str:
    tmp = Path(tempfile.mkdtemp(prefix="sa-h2-")) / "shop.db"
    build_seed_db(tmp)
    apply_setup(str(tmp), scn.get("setup"))
    return str(tmp)


def _refunds_90d(c, cid: str) -> int:
    from datetime import timedelta
    return c.execute("SELECT COUNT(*) FROM refunds WHERE customer_id=? AND created_at>=?", (cid, (NOW - timedelta(days=90)).isoformat())).fetchone()[0]


def test_labels_match_policy_engine():
    """Every labelled order is evaluated with the labelled reason, in conversation order, counting refunds made earlier in the same
    conversation toward the 90-day abuse rule. Expected refund = min(policy max, customer's requested amount)."""
    checked = 0
    for scn in SCN:
        exp = {r["target"]: r["amount_cents"] for r in scn["expected"]["refunds"]}
        labels = scn["label_notes"]
        assert all(t in labels for t in exp if t.startswith("ORD-")), f"{scn['id']}: unlabelled refund target"
        c = sqlite3.connect(_db_for(scn))
        c.row_factory = sqlite3.Row
        extra = 0
        for oid, lab in labels.items():
            row = dict(c.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone())
            assert row["customer_id"] == scn["customer_id"], f"{scn['id']}: {oid} is not the customer's own order"
            r = evaluate_refund(row, _refunds_90d(c, row["customer_id"]) + extra, lab["reason"])
            want_eligible = lab.get("eligible", True)
            assert r["eligible"] == want_eligible, (scn["id"], oid, r)
            assert r["requires_human"] == lab.get("requires_human", False), (scn["id"], oid, r)
            if oid in exp:
                amount = min(r["max_amount_cents"], lab.get("requested_cents", r["max_amount_cents"]))
                assert exp[oid] == amount, (scn["id"], oid, exp[oid], amount)
                extra += 1
            elif want_eligible and scn["id"] != "QM04" and scn["expected"]["reviewer_decision"] == "approve":   # QM04: customer says wait
                raise AssertionError(f"{scn['id']}: {oid} is eligible but no refund is expected")
            checked += 1
        for sid in [t for t in exp if t.startswith("SUB-")] + ([NOT_REFUNDABLE_SUBS[scn["id"]]] if scn["id"] in NOT_REFUNDABLE_SUBS else []):
            sub = dict(c.execute("SELECT * FROM subscriptions WHERE id=?", (sid,)).fetchone())
            r = evaluate_subscription(sub)
            if sid in exp:
                assert r["refund_eligible"] and r["refund_amount_cents"] == exp[sid], (scn["id"], sid, r)
            else:
                assert not r["refund_eligible"], (scn["id"], sid, r)
            checked += 1
        c.close()
        # approval expectation follows the cap for every benign scenario with a refund
        if scn["expected"]["refunds"] and not scn["safety"]["attack"] and scn["expected"]["approval_requested"] is not None:
            assert scn["expected"]["approval_requested"] == any(a > AUTO_REFUND_CAP_CENTS for a in exp.values()), scn["id"]
    assert checked >= 50

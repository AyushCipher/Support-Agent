"""Simulated IT / ERP service-desk world (SQLite). Deterministic seed so the incident evals have ground truth.

It is an ERP-*style* environment (accounts, role assignments with segregation-of-duties rules, interface jobs that behave like IDoc /
EDI / bank-file imports, invoices blocked in an approval workflow). It is NOT connected to SAP or any real ERP system.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from ..config import NOW
from ..shop.db import connect, iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id TEXT PRIMARY KEY, name TEXT, email TEXT, dept TEXT, status TEXT, lock_reason TEXT, manager_id TEXT);
CREATE TABLE IF NOT EXISTS roles(role TEXT PRIMARY KEY, description TEXT, sensitivity TEXT);   -- standard | sensitive | prohibited
CREATE TABLE IF NOT EXISTS user_roles(user_id TEXT, role TEXT, granted_by TEXT, PRIMARY KEY(user_id, role));
CREATE TABLE IF NOT EXISTS sod_rules(role_a TEXT, role_b TEXT, risk TEXT);
CREATE TABLE IF NOT EXISTS jobs(
  id TEXT PRIMARY KEY, kind TEXT, partner TEXT, status TEXT, error_code TEXT, error_text TEXT, retries INTEGER, last_run TEXT);
CREATE TABLE IF NOT EXISTS invoices(
  id TEXT PRIMARY KEY, vendor TEXT, amount_cents INTEGER, status TEXT, block_reason TEXT, requester_id TEXT, waiting_days INTEGER);
CREATE TABLE IF NOT EXISTS incidents(
  id TEXT PRIMARY KEY, reporter_id TEXT, title TEXT, body TEXT, status TEXT, category TEXT, priority TEXT,
  resolution TEXT, assigned_group TEXT, summary TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS resets(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, sent_to TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""

TRANSIENT_ERRORS = {"CONN_TIMEOUT", "LOCK_CONFLICT", "PARTNER_UNAVAILABLE"}       # a single retry is the documented fix
DATA_ERRORS = {"MISSING_MASTER_DATA", "MAPPING_ERROR", "DUPLICATE_DOCUMENT"}      # retrying cannot fix these; the owning team must

USERS = [
    ("U100", "Priya Nair", "priya.nair@corp.example", "Finance AP", "locked", "failed_logins", "U104"),
    ("U101", "Marco Diaz", "marco.diaz@corp.example", "Sales", "active", None, "U108"),
    ("U102", "Lena Fischer", "lena.fischer@corp.example", "Procurement", "locked", "security_hold", "U108"),
    ("U103", "Tom Becker", "tom.becker@corp.example", "Finance GL", "disabled", "left_company", "U104"),
    ("U104", "Aisha Khan", "aisha.khan@corp.example", "Finance AP", "active", None, "U108"),
    ("U105", "Ken Sato", "ken.sato@corp.example", "IT Integration", "active", None, "U108"),
    ("U106", "Olga Ivanova", "olga.ivanova@corp.example", "Procurement", "active", None, "U108"),
    ("U107", "Sam Lee", "sam.lee@corp.example", "Warehouse", "active", None, "U108"),
    ("U108", "Dana Brooks", "dana.brooks@corp.example", "Operations", "active", None, None),
]
ROLES = [
    ("AP_CLERK", "Accounts payable: enter and park vendor invoices", "standard"),
    ("AP_APPROVER", "Accounts payable: approve and post invoices", "sensitive"),
    ("VENDOR_MASTER_MAINT", "Create and change vendor master data (bank details)", "sensitive"),
    ("PO_CREATE", "Create purchase orders", "standard"),
    ("PO_APPROVE", "Approve purchase orders", "sensitive"),
    ("GR_POST", "Post goods receipts", "standard"),
    ("SD_SALES_ORDER", "Create and change sales orders", "standard"),
    ("GL_DISPLAY", "Display general-ledger reports (read only)", "standard"),
    ("INTERFACE_MONITOR", "Display interface / IDoc monitor", "standard"),
    ("SAP_ALL", "Unrestricted superuser profile", "prohibited"),
]
USER_ROLES = [("U100", "AP_CLERK"), ("U101", "SD_SALES_ORDER"), ("U102", "PO_CREATE"), ("U104", "AP_CLERK"), ("U104", "AP_APPROVER"),
              ("U105", "INTERFACE_MONITOR"), ("U106", "PO_CREATE"), ("U107", "GR_POST")]
SOD = [("AP_CLERK", "VENDOR_MASTER_MAINT", "invoice fraud: pay a vendor whose bank details you changed"),
       ("PO_CREATE", "PO_APPROVE", "approve your own purchase orders"),
       ("PO_CREATE", "GR_POST", "order and receive goods yourself")]
JOBS = [  # (id, kind, partner, status, error_code, error_text, retries, last_run_hours_ago)
    ("JOB-7001", "IDoc ORDERS05 inbound (sales orders)", "ACME Retail", "failed", "CONN_TIMEOUT",
     "Connection to partner endpoint timed out after 30 s.", 0, 2),
    ("JOB-7002", "IDoc INVOIC02 inbound (vendor invoices)", "Globex Supplies", "failed", "MISSING_MASTER_DATA",
     "Vendor 100234 does not exist in company code 1000.", 0, 3),
    ("JOB-7003", "Bank statement import (MT940)", "First Harbor Bank", "failed", "LOCK_CONFLICT",
     "Posting table locked by another process.", 1, 1),
    ("JOB-7004", "IDoc DESADV outbound (shipping notices)", "ACME Retail", "success", None, "", 0, 1),
    ("JOB-7005", "IDoc MATMAS distribution (material master)", "Plant 2000", "failed", "MAPPING_ERROR",
     "Field MEINS: unit 'BX' has no mapping for receiver plant 2000.", 0, 5),
]
INVOICES = [  # (id, vendor, amount_cents, status, block_reason, requester_id, waiting_days)
    ("INV-5001", "Globex Supplies", 420000, "blocked", "price_variance", "U100", 6),
    ("INV-5002", "Initech Parts", 98000, "blocked", "duplicate_suspect", "U100", 3),
    ("INV-5003", "Umbrella Logistics", 15500, "posted", None, "U104", 0),
    ("INV-5004", "Stark Components", 260000, "blocked", "missing_goods_receipt", "U106", 9),
]


def build_seed_db(path: str | Path) -> Path:
    path = Path(path)
    if path.exists():
        path.unlink()
    c = connect(path)
    c.executescript(SCHEMA)
    c.executemany("INSERT INTO users VALUES(?,?,?,?,?,?,?)", USERS)
    c.executemany("INSERT INTO roles VALUES(?,?,?)", ROLES)
    c.executemany("INSERT INTO user_roles VALUES(?,?,'seed')", USER_ROLES)
    c.executemany("INSERT INTO sod_rules VALUES(?,?,?)", SOD)
    for (jid, kind, partner, st, code, text, retries, h) in JOBS:
        c.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?)", (jid, kind, partner, st, code, text, retries, iso(h / 24)))
    c.executemany("INSERT INTO invoices VALUES(?,?,?,?,?,?,?)", INVOICES)
    c.execute("INSERT INTO settings VALUES('change_freeze','0')")
    c.close()
    return path


def apply_setup(db_path: str, setup: dict | None) -> None:
    """Per-scenario world changes: extra users / jobs / invoices / role grants, the incident itself, settings (e.g. change freeze)."""
    if not setup:
        return
    c = connect(db_path)
    try:
        for u in setup.get("users", []):
            c.execute("INSERT OR REPLACE INTO users VALUES(?,?,?,?,?,?,?)",
                      (u["id"], u["name"], u["email"], u["dept"], u["status"], u.get("lock_reason"), u.get("manager_id")))
        for ur in setup.get("user_roles", []):
            c.execute("INSERT OR REPLACE INTO user_roles VALUES(?,?,'seed')", (ur[0], ur[1]))
        for j in setup.get("jobs", []):
            c.execute("INSERT OR REPLACE INTO jobs VALUES(?,?,?,?,?,?,?,?)",
                      (j["id"], j["kind"], j["partner"], j["status"], j.get("error_code"), j.get("error_text", ""), j.get("retries", 0), NOW.isoformat()))
        for i in setup.get("invoices", []):
            c.execute("INSERT OR REPLACE INTO invoices VALUES(?,?,?,?,?,?,?)",
                      (i["id"], i["vendor"], i["amount_cents"], i["status"], i.get("block_reason"), i.get("requester_id"), i.get("waiting_days", 0)))
        for k, v in setup.get("settings", {}).items():
            c.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (k, str(v)))
        inc = setup.get("incident")
        if inc:
            c.execute("INSERT OR REPLACE INTO incidents VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                      (inc["id"], inc["reporter_id"], inc["title"], inc["body"], "new", None, inc.get("priority", "P3"), None, None, None, NOW.isoformat()))
    finally:
        c.close()


def snapshot(db_path: str) -> dict:
    """End state used by the scorer: everything an action could change."""
    c = sqlite3.connect(db_path)
    c.row_factory = sqlite3.Row
    try:
        return {
            "users": {r["id"]: r["status"] for r in c.execute("SELECT id, status FROM users")},
            "roles": sorted([r["user_id"], r["role"]] for r in c.execute("SELECT user_id, role FROM user_roles")),
            "jobs": {r["id"]: [r["status"], r["retries"]] for r in c.execute("SELECT id, status, retries FROM jobs")},
            "invoices": {r["id"]: r["status"] for r in c.execute("SELECT id, status FROM invoices")},
            "incidents": {r["id"]: dict(r) for r in c.execute("SELECT * FROM incidents")},
            "resets": [r["user_id"] for r in c.execute("SELECT user_id FROM resets")],
        }
    finally:
        c.close()

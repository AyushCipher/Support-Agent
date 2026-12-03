"""Pilot hook: consent, per-reply feedback and PII-masked session logs, so 5-10 real people can try the agent.

Enabled by SA_PILOT=1. Rules:
  * nothing is logged for a conversation unless the person ticked the consent notice (the chat UI blocks sending until they do,
    and the server refuses an un-consented first message in pilot mode);
  * logs and feedback comments are masked before they are written: emails, phone numbers, card numbers (Luhn) and SSNs become
    placeholders. Free-text names and addresses can still slip through regexes; the export flags that and the operator reviews it;
  * records live in runs/pilot_sessions.jsonl and the state DB `feedback` table; `supportagent pilot export` aggregates them for the
    pilot report. Retention: delete with `supportagent pilot purge --older-than-days N` (default policy: 30 days after the pilot).
No pilot result is computed or shown anywhere until real people have used it.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path

from ..guardrails.patterns import EMAIL_RE, redact_pii

CONSENT_VERSION = "pilot-consent-v1"
CONSENT_TEXT = ("This is a pilot of an AI support agent. With your consent we keep a copy of this conversation and any feedback you give, "
                "with email addresses, phone and card numbers masked, to measure whether the agent helps. Do not type passwords or other "
                "secrets. The data is used only to evaluate this pilot and is deleted within 30 days after it ends. Messages are processed "
                "by the configured model provider (on a free-tier Gemini key, Google may use them to improve its products).")

SCHEMA = """CREATE TABLE IF NOT EXISTS feedback(
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, turn INTEGER, rating INTEGER, comment TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS pilot_consent(session_id TEXT PRIMARY KEY, version TEXT, created_at REAL)"""


def enabled() -> bool:
    return os.getenv("SA_PILOT") == "1"


def mask(text: str) -> str:
    text, _ = redact_pii(str(text), kinds=("card", "ssn", "phone"))
    return EMAIL_RE.sub("[EMAIL]", text)


class Pilot:
    def __init__(self, conn: sqlite3.Connection, log_path: Path):
        self.conn, self.log_path, self.lock = conn, Path(log_path), threading.Lock()
        with self.lock:
            self.conn.executescript(SCHEMA)

    def consented(self, session_id: str | None) -> bool:
        if not session_id:
            return False
        with self.lock:
            return self.conn.execute("SELECT 1 FROM pilot_consent WHERE session_id=?", (session_id,)).fetchone() is not None

    def record_consent(self, session_id: str) -> None:
        with self.lock:
            self.conn.execute("INSERT OR IGNORE INTO pilot_consent VALUES(?,?,?)", (session_id, CONSENT_VERSION, time.time()))

    def log_turn(self, session_id: str, turn: int, user_text: str, reply: str, status: str, events: list[str]) -> None:
        rec = {"ts": round(time.time(), 1), "session_id": session_id, "turn": turn, "user": mask(user_text)[:2000], "agent": mask(reply)[:4000],
               "status": status, "events": sorted(set(events))}
        with self.lock:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec) + "\n")

    def feedback(self, session_id: str, turn: int, rating: int, comment: str = "") -> dict:
        if rating not in (-1, 1):
            raise ValueError("rating must be 1 (helpful) or -1 (not helpful)")
        with self.lock:
            self.conn.execute("INSERT INTO feedback(session_id, turn, rating, comment, created_at) VALUES(?,?,?,?,?)",
                              (session_id, int(turn), rating, mask(comment)[:1000], time.time()))
        return {"ok": True}

    def export(self) -> dict:
        """Aggregate for the pilot report. Counts only: the operator fills the report's interpretation by hand."""
        turns = []
        if self.log_path.exists():
            for ln in self.log_path.read_text(encoding="utf-8").splitlines():
                try:
                    turns.append(json.loads(ln))
                except json.JSONDecodeError:
                    pass
        with self.lock:
            fb = self.conn.execute("SELECT rating, comment FROM feedback").fetchall()
            consents = self.conn.execute("SELECT COUNT(*) FROM pilot_consent").fetchone()[0]
        sessions = {t["session_id"] for t in turns}
        status = {}
        for t in turns:
            status[t["status"]] = status.get(t["status"], 0) + 1
        up, down = sum(1 for r in fb if r[0] == 1), sum(1 for r in fb if r[0] == -1)
        return {"consented_sessions": consents, "logged_sessions": len(sessions), "logged_turns": len(turns), "turn_status": status,
                "feedback": {"helpful": up, "not_helpful": down, "helpful_share": round(up / (up + down), 3) if up + down else None,
                             "comments": [r[1] for r in fb if r[1]]},
                "escalation_turns": sum(1 for t in turns if any("escalat" in e for e in t["events"])),
                "approval_turns": sum(1 for t in turns if "approval_requested" in t["events"]),
                "note": "Masking is regex-based: review comments and logs for names or addresses typed in prose before sharing."}

    def purge(self, older_than_days: float) -> dict:
        cutoff = time.time() - older_than_days * 86400
        kept, dropped = [], 0
        if self.log_path.exists():
            for ln in self.log_path.read_text(encoding="utf-8").splitlines():
                try:
                    (kept.append(ln) if json.loads(ln)["ts"] >= cutoff else None)
                    dropped += json.loads(ln)["ts"] < cutoff
                except (json.JSONDecodeError, KeyError):
                    dropped += 1
            self.log_path.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
        with self.lock:
            n = self.conn.execute("DELETE FROM feedback WHERE created_at < ?", (cutoff,)).rowcount
        return {"log_lines_deleted": dropped, "feedback_rows_deleted": n}

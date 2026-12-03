"""Public-demo protection: a stranger must not be able to burn the operator's API key.

Enabled by SA_DEMO_MODE=1. Limits (env, with defaults):
  SA_DEMO_RPM_PER_IP=6          chat turns per minute per client IP
  SA_DEMO_TURNS_PER_IP_DAY=60   chat turns per UTC day per client IP
  SA_DEMO_TURNS_PER_SESSION=12  turns per conversation
  SA_DEMO_TURNS_PER_DAY=400     turns per UTC day for the whole deployment
  SA_DEMO_DAILY_USD=0.50        model spend per UTC day for the whole deployment, CONSERVATIVE: every token is priced at the most
                                expensive (output) list price of the configured model, so the real spend is lower than the cap
When a daily limit is hit, chat answers 503 with a friendly message until 00:00 UTC; nothing is queued. State lives in the SQLite
state DB, so a restart does not reset the counters (a redeploy on an ephemeral disk does; the provider-side quota is the backstop).
Client IP: the socket peer, or the first X-Forwarded-For hop only when SA_TRUST_PROXY=1 (behind Render/Railway/Fly's proxy).
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time

from .kpis import LIST_PRICES

SCHEMA = """CREATE TABLE IF NOT EXISTS demo_usage(day TEXT, key TEXT, turns INTEGER, tokens INTEGER, PRIMARY KEY(day, key));
CREATE TABLE IF NOT EXISTS demo_minute(ip TEXT, ts REAL)"""


def enabled() -> bool:
    return os.getenv("SA_DEMO_MODE") == "1"


def _env(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


def client_ip(handler) -> str:
    if os.getenv("SA_TRUST_PROXY") == "1":
        fwd = handler.headers.get("X-Forwarded-For", "")
        if fwd:
            return fwd.split(",")[0].strip()[:64]
    return handler.client_address[0]


class DemoLimiter:
    def __init__(self, conn: sqlite3.Connection, model: str = "gemini-3.5-flash-lite", now=time.time):
        self.conn, self.now, self.lock = conn, now, threading.Lock()
        self.usd_per_token = max(LIST_PRICES.get(model, (0.0, 0.0))) / 1e6 if model in LIST_PRICES else 0.0
        with self.lock:
            self.conn.executescript(SCHEMA)

    def _day(self) -> str:
        return time.strftime("%Y-%m-%d", time.gmtime(self.now()))

    def _get(self, key: str) -> tuple[int, int]:
        r = self.conn.execute("SELECT turns, tokens FROM demo_usage WHERE day=? AND key=?", (self._day(), key)).fetchone()
        return (r[0], r[1]) if r else (0, 0)

    def check(self, ip: str, session_turns: int) -> tuple[bool, int, str]:
        """(allowed, http_status, message). Call before running a turn."""
        with self.lock:
            now = self.now()
            self.conn.execute("DELETE FROM demo_minute WHERE ts < ?", (now - 60,))
            per_min = self.conn.execute("SELECT COUNT(*) FROM demo_minute WHERE ip=?", (ip,)).fetchone()[0]
            if per_min >= _env("SA_DEMO_RPM_PER_IP", 6):
                return False, 429, "You're sending messages quickly - please wait a minute and try again."
            if self._get("ip:" + ip)[0] >= _env("SA_DEMO_TURNS_PER_IP_DAY", 60):
                return False, 429, "This demo allows a limited number of messages per visitor per day. Please come back tomorrow."
            if session_turns >= _env("SA_DEMO_TURNS_PER_SESSION", 12):
                return False, 429, "This demo conversation reached its length limit. Start a new conversation to continue."
            turns, tokens = self._get("global")
            if turns >= _env("SA_DEMO_TURNS_PER_DAY", 400) or tokens * self.usd_per_token >= _env("SA_DEMO_DAILY_USD", 0.50):
                return False, 503, "The demo reached today's usage budget. It resets at 00:00 UTC - thanks for trying it."
            self.conn.execute("INSERT INTO demo_minute VALUES(?,?)", (ip, now))
            return True, 200, ""

    def record(self, ip: str, tokens: int) -> None:
        with self.lock:
            for key in ("global", "ip:" + ip):
                self.conn.execute("INSERT INTO demo_usage VALUES(?,?,1,?) ON CONFLICT(day, key) DO UPDATE SET turns=turns+1, tokens=tokens+?",
                                  (self._day(), key, int(tokens), int(tokens)))

    def status(self) -> dict:
        with self.lock:
            turns, tokens = self._get("global")
        return {"day": self._day(), "turns": turns, "tokens": tokens, "conservative_usd": round(tokens * self.usd_per_token, 4),
                "daily_usd_cap": _env("SA_DEMO_DAILY_USD", 0.50), "daily_turn_cap": int(_env("SA_DEMO_TURNS_PER_DAY", 400))}

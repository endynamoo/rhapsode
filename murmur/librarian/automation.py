"""The automation token for /api/librarian/run (docs/LIBRARIAN.md section 10: n8n).

A workflow tool on this computer (n8n, a script, a scheduler) asks the Librarian with
a bearer token. The token is the reader's explicit, revocable opt-in: it is created in
Settings, shown once, and only its SHA-256 is kept (in librarian.db, not in the
settings, which other devices can read). It also carries one decision: whether runs
it starts may use a cloud model that bills the reader. Off unless chosen.

Runs it starts never write: no notes, cards or exports (there is nobody to approve).

What it is not: a boundary against other programs on this computer. Rhapsode's own API
answers any local caller without a token (the app's page is one), including
/api/librarian/ask and /approve, and a program running as the reader can read the data
folder directly anyway. The token makes the automation path explicit and revocable and
carries its cloud decision; the cross-site guard keeps web pages out; local programs are
trusted, as everywhere in Rhapsode.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from .. import config

DB_NAME = "librarian.db"
PREFIX = "rla_"   # recognisable in a workflow's credentials, and in a leak scan

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None
_home: Path | None = None


def _db() -> sqlite3.Connection:
    global _conn, _home
    if _conn is None or _home != config.HOME:
        if _conn is not None:
            _conn.close()
        config.HOME.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(config.HOME / DB_NAME, check_same_thread=False, timeout=15)
        _home = config.HOME
        with _conn:
            _conn.execute("CREATE TABLE IF NOT EXISTS librarian_automation ("
                          "id INTEGER PRIMARY KEY CHECK (id = 1), hash TEXT NOT NULL, "
                          "allow_cloud INTEGER NOT NULL, created REAL NOT NULL)")
    return _conn


def close() -> None:
    global _conn, _home
    with _lock:
        if _conn is not None:
            _conn.close()
        _conn, _home = None, None


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create(allow_cloud: bool) -> str:
    """A new token (replacing any old one). The only time the token itself exists."""
    token = PREFIX + secrets.token_urlsafe(32)
    with _lock:
        conn = _db()
        with conn:
            conn.execute("INSERT OR REPLACE INTO librarian_automation VALUES (1, ?, ?, ?)",
                         (_digest(token), int(bool(allow_cloud)), time.time()))
    return token


def revoke() -> bool:
    with _lock:
        conn = _db()
        with conn:
            return conn.execute("DELETE FROM librarian_automation").rowcount > 0


def status() -> dict:
    with _lock:
        row = _db().execute("SELECT allow_cloud, created FROM librarian_automation").fetchone()
    if row is None:
        return {"enabled": False, "allowCloud": False, "created": None}
    return {"enabled": True, "allowCloud": bool(row[0]), "created": row[1]}


def check(authorization: str | None) -> dict | None:
    """The token's settings when `Authorization: Bearer <token>` matches, else None.
    Compared in constant time, as digests (never the token against the stored text)."""
    scheme, _, token = (authorization or "").strip().partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    with _lock:
        row = _db().execute("SELECT hash, allow_cloud FROM librarian_automation").fetchone()
    if row is None or not hmac.compare_digest(row[0], _digest(token.strip())):
        return None
    return {"allowCloud": bool(row[1])}

"""Traces of Librarian runs (docs/LIBRARIAN.md section 9).

One row per question in librarian.db: when it ran, on which model, how it ended, how
long it took, the tokens it used and, on a model that bills the reader, an estimated
cost, plus each step's tool, duration and whether it failed or was approved.

What is never recorded here: the question, book text, tool arguments, answers, error
messages or keys. (A question still waiting for approval is stored, by necessity, in
the same file's checkpoint tables until it is answered or dropped; then it is deleted
with secure_delete and the write-ahead log is emptied, so nothing of it remains.) Only ids, names, counts and timings, the same rule as Rhapsode's
logs. A question that paused for approval and was resumed is one row, updated, so
cost totals never count it twice.

Spans: the same runs are reported through the OpenTelemetry API (`span`), which does
nothing until an OpenTelemetry SDK and exporter are configured in the process (for
example an OTLP exporter pointed at Langfuse or a local collector). Their attributes
follow the same rule.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .. import config

DB_NAME = "librarian.db"
KEEP = 500          # newest runs kept; older rows are dropped as new ones arrive
_TOKEN_KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens",
               "cache_creation_input_tokens")

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None
_home: Path | None = None

try:  # the API alone: spans are no-ops until an SDK is configured
    from opentelemetry import trace as _otel
except ImportError:  # pragma: no cover - anthropic and fastapi both require it
    _otel = None


def _db() -> sqlite3.Connection:
    global _conn, _home
    if _conn is None or _home != config.HOME:
        if _conn is not None:
            _conn.close()
        config.HOME.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(config.HOME / DB_NAME, check_same_thread=False, timeout=15)
        _home = config.HOME
        with _conn:
            _conn.execute("CREATE TABLE IF NOT EXISTS librarian_runs ("
                          "id TEXT PRIMARY KEY, started REAL NOT NULL, updated REAL NOT NULL, "
                          "provider TEXT NOT NULL, model TEXT NOT NULL, status TEXT NOT NULL, "
                          "seconds REAL NOT NULL, usage TEXT NOT NULL, cost_usd REAL, "
                          "steps TEXT NOT NULL, counts TEXT NOT NULL)")
            _conn.execute("CREATE INDEX IF NOT EXISTS librarian_runs_started "
                          "ON librarian_runs (started)")
    return _conn


def close() -> None:
    global _conn, _home
    with _lock:
        if _conn is not None:
            _conn.close()
        _conn, _home = None, None


def _steps(steps: list[dict]) -> list[dict]:
    """Each step reduced to what may be kept: the tool, its time, failed or not, and the
    reader's decision when it was a proposal. Summaries and arguments hold book text."""
    kept = []
    for step in steps or []:
        item: dict[str, Any] = {"tool": tool_name(step.get("tool")),
                                "ms": float(step.get("ms") or 0.0),
                                "failed": bool(step.get("error"))}
        if step.get("approval"):
            item["approval"] = "approve" if step["approval"] == "approve" else "decline"
        kept.append(item)
    return kept


def tool_name(name: Any) -> str:
    """A tool's name when it is one of ours; "unknown" for a name the model made up (which
    is text the model chose, and may carry anything)."""
    from . import handoff, tools

    known = ({spec["name"] for spec in tools.SPECS + tools.WRITE_SPECS}
             | {handoff.NAME, "translator", "reviewer"})
    return name if name in known else "unknown"


def cost_usd(provider, usage: dict) -> float | None:
    """An estimate for a model that bills the reader; None for a free (local) one."""
    if not getattr(provider, "cloud", True):
        return None
    from ..llm import claude

    estimate = claude.estimate_usd(usage, getattr(provider, "model", ""))
    return round(estimate, 5) if estimate is not None else None


def record(run_id: str, provider, status: str, seconds: float, usage: dict,
           steps: list[dict], counts: dict | None = None) -> dict:
    """Write (or update) the trace of one question. Never raises: a trace must not
    break an answer. Returns the row as stored."""
    usage = {key: int((usage or {}).get(key, 0) or 0) for key in _TOKEN_KEYS}
    row = {
        "id": str(run_id), "provider": str(getattr(provider, "name", "?")),
        "model": str(getattr(provider, "model", "") or ""), "status": str(status),
        "seconds": round(float(seconds), 2), "usage": usage,
        "costUsd": cost_usd(provider, usage), "steps": _steps(steps),
        "counts": {k: int(v) for k, v in (counts or {}).items()},
    }
    now = time.time()
    try:
        with _lock:
            conn = _db()
            with conn:
                before = conn.execute("SELECT started, seconds, status FROM librarian_runs "
                                      "WHERE id = ?", (row["id"],)).fetchone()
                if before is not None and before[2] == "needs_approval":
                    # A resumed question: its time is both parts, not only the last.
                    row["seconds"] = round(row["seconds"] + float(before[1]), 2)
                conn.execute(
                    "INSERT OR REPLACE INTO librarian_runs VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (row["id"], before[0] if before else now, now, row["provider"],
                     row["model"], row["status"], row["seconds"], json.dumps(usage),
                     row["costUsd"], json.dumps(row["steps"]), json.dumps(row["counts"])))
                conn.execute("DELETE FROM librarian_runs WHERE id NOT IN (SELECT id FROM "
                             "librarian_runs ORDER BY started DESC LIMIT ?)", (KEEP,))
    except sqlite3.Error:
        pass
    return row


def recent(limit: int = 50) -> list[dict]:
    with _lock:
        rows = _db().execute(
            "SELECT id, started, updated, provider, model, status, seconds, usage, cost_usd, "
            "steps, counts FROM librarian_runs ORDER BY started DESC LIMIT ?",
            (max(1, min(int(limit), KEEP)),)).fetchall()
    return [{"id": r[0], "started": r[1], "updated": r[2], "provider": r[3], "model": r[4],
             "status": r[5], "seconds": r[6], "usage": json.loads(r[7]), "costUsd": r[8],
             "steps": json.loads(r[9]), "counts": json.loads(r[10])} for r in rows]


def totals(since: float) -> dict:
    """Questions and estimated spend since a time (epoch seconds)."""
    with _lock:
        count, spend, unpriced = _db().execute(
            "SELECT COUNT(*), COALESCE(SUM(cost_usd), 0), "
            "SUM(CASE WHEN cost_usd IS NULL AND provider != 'local' THEN 1 ELSE 0 END) "
            "FROM librarian_runs WHERE started >= ?", (since,)).fetchone()
    # `unpriced`: cloud runs on a model with no price in claude.PRICES, left out of the sum
    # rather than counted as free.
    return {"questions": int(count), "costUsd": round(float(spend), 4),
            "unpriced": int(unpriced or 0)}


@contextmanager
def span(name: str, **attributes: Any) -> Iterator[Any]:
    """An OpenTelemetry span (a no-op without a configured SDK). Attributes must be ids,
    names, counts or timings: never text from a book, a question or an answer."""
    if _otel is None:
        yield None
        return
    # The API's defaults record an exception's message (and an SDK its stack trace) on
    # the span; a message can quote a tool argument, a question or book text. So the
    # span gets the exception's class name only.
    with _otel.get_tracer("rhapsode.librarian").start_as_current_span(
            name, record_exception=False, set_status_on_exception=False) as current:
        for key, value in attributes.items():
            if isinstance(value, (str, bool, int, float)):
                current.set_attribute(f"librarian.{key}", value)
        try:
            yield current
        except BaseException as exc:
            current.set_attribute("librarian.error", type(exc).__name__)
            current.set_status(_otel.Status(_otel.StatusCode.ERROR, type(exc).__name__))
            raise

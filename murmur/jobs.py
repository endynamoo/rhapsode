"""Housekeeping for the in-memory job tables (film chapters, audio exports).

Jobs were never removed, so each table grew for the whole session and the sidecar's
"films" count reported every job ever started. A finished job is kept for a while
(its result is still being downloaded or shown), then dropped.
"""
from __future__ import annotations

import time

FINISHED = frozenset({"done", "cancelled", "error"})
#: How long a finished job stays visible.
KEEP_SECONDS = 6 * 3600


def prune(table: dict[str, dict], *, now: float | None = None,
          keep: float = KEEP_SECONDS) -> int:
    """Drop finished jobs older than `keep`. Returns how many were dropped."""
    now = time.time() if now is None else now
    stale = [job_id for job_id, job in list(table.items())
             if job.get("state") in FINISHED and now - float(job.get("created") or 0) > keep]
    for job_id in stale:
        table.pop(job_id, None)
    return len(stale)


def active(table: dict[str, dict]) -> int:
    return sum(1 for job in list(table.values()) if job.get("state") not in FINISHED)

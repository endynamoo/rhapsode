"""Per-route access rules, for routes stricter than the global guard in server.py.

The guard lets this machine through and asks other devices for the remote token.
Some routes must not be reachable with the token at all: they download gigabytes,
install engines or reconfigure the server, which is a decision for the person at
this computer, not for a phone that was given the reading link.
"""
from __future__ import annotations

from fastapi import HTTPException, Request

from . import access

_SAFE = frozenset({"GET", "HEAD", "OPTIONS"})


def require_local(request: Request) -> None:
    if not access.is_local(request):
        raise HTTPException(status_code=403,
                            detail="This can only be done on this computer.")


def require_local_for_changes(request: Request) -> None:
    """Reading status is fine from anywhere; changing anything is local only."""
    if request.method not in _SAFE:
        require_local(request)

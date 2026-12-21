"""Resolve how the server should bind (loopback or the local network)."""
from __future__ import annotations

import os
import sys

from . import config, store


def resolve_host(explicit: str | None = None) -> str:
    if explicit:
        return explicit
    env = os.environ.get("MURMUR_HOST", "").strip()
    if env:
        return env
    try:
        store.init()
        if store.get_settings().get("remoteAccess"):
            return "0.0.0.0"
    except Exception as exc:  # noqa: BLE001 - loopback is the safe answer
        # Remote access stays off when the setting cannot be read, which is safe; say
        # why, so a reader who turned it on can see it did not take effect.
        print(f"Could not read the remote-access setting ({exc}); staying on this "
              "computer only.", file=sys.stderr)
    return "127.0.0.1"


def apply(host: str, port: int) -> None:
    config.HOST = host
    config.PORT = port
    config.PUBLIC = host not in config.LOOPBACK

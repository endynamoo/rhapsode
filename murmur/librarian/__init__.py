"""The Librarian: agents that answer questions about the reader's own books.

Off by default (Settings > Librarian). The agent code imports LangGraph, an
optional install (requirements-agents.txt), so nothing here is imported until the
switch is on and the package is present. Design: docs/LIBRARIAN.md.
"""
from __future__ import annotations

import importlib.util


def installed() -> bool:
    return importlib.util.find_spec("langgraph") is not None


def enabled() -> bool:
    # Imported here, not at module level: `python -m murmur.librarian.evals` imports
    # this package before the eval points MURMUR_HOME at its throwaway folder, and a
    # top-level `store` import fixed config.HOME to the reader's real library first.
    from .. import store

    try:
        return bool(store.get_settings().get("librarianEnabled")) and installed()
    except Exception:  # noqa: BLE001 - a store that is not open yet: off
        return False

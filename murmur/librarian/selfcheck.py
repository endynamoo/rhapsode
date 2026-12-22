"""Prove the Librarian works where it is installed, including inside a packaged build.

The Librarian's packages are an optional install, and the app turns the panel off
quietly when they are missing. A packaged build that left one out would therefore
look fine and only fail for the reader who turns the Librarian on. The build runs
`Rhapsode.exe --check-librarian <file>` instead, which runs one question through the real
graph with a canned model (no network, no key) in a throwaway data folder and writes
what it found as JSON.

    python -m murmur.librarian.selfcheck out.json
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import traceback

MODULES = (
    "langgraph.graph",
    "langgraph.types",
    "langgraph.checkpoint.sqlite",
    "langgraph.checkpoint.serde.jsonplus",
    "anthropic",
    "keyring",
)


class _Canned:
    """A model that answers at once, so a run needs no network and no key."""

    name = "selfcheck"
    cloud = False

    def available(self) -> bool:
        return True

    def chat(self, messages, tools=None, *, max_tokens=2048, temperature=0.0):
        from ..llm.provider import ChatResult

        return ChatResult(text="The self-check needs no passages.", stop_reason="end_turn")


def _check(results: dict, name: str, fn) -> None:
    try:
        value = fn()
        results[name] = {"ok": True, **({"value": value} if value is not None else {})}
    except BaseException as exc:  # noqa: BLE001 - every failure is the finding
        results[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}


def _imports() -> None:
    import importlib

    for name in MODULES:
        importlib.import_module(name)


def _installed() -> bool:
    from . import installed

    if not installed():
        raise RuntimeError("librarian.installed() is False: the panel would stay off")
    return True


def _serializer() -> str:
    from .agent import _serde

    serde = _serde()
    sample = {"messages": [{"role": "user", "content": "x"}], "rounds": 1}
    if serde.loads_typed(serde.dumps_typed(sample)) != sample:
        raise RuntimeError("the strict serializer did not round-trip plain data")
    return type(serde).__name__


def _ask() -> str:
    from . import agent

    saver = type(agent.checkpointer()).__name__
    if saver != "SqliteSaver":
        raise RuntimeError(f"checkpoints would live in memory ({saver}): "
                           "approvals would not survive a restart")
    out = agent.ask("Self-check: is the Librarian packaged?", _Canned())
    if out.get("status") != "answered" or "self-check" not in str(out.get("answer", "")):
        raise RuntimeError(f"unexpected result: {str(out)[:200]}")
    return saver


def _claude_client() -> str:
    import anthropic

    # Built, never called: proves the SDK and its HTTP stack load in this build.
    client = anthropic.Anthropic(api_key="selfcheck-not-a-key", max_retries=0)
    client.close()
    return anthropic.__version__


def _keyring_backend() -> str:
    import keyring

    backend = keyring.get_keyring()
    name = f"{type(backend).__module__}.{type(backend).__name__}"
    if "fail" in name.lower() or "null" in name.lower():
        raise RuntimeError(f"no usable keychain backend ({name}): a key could not be saved")
    return name


def run() -> dict:
    """Run every check. Call with MURMUR_HOME already pointing at a throwaway folder."""
    from pathlib import Path

    from .. import __version__, config

    wanted = os.environ.get("MURMUR_HOME")
    if not wanted or config.HOME != Path(wanted).expanduser().resolve():
        raise RuntimeError(f"refusing to run outside a throwaway MURMUR_HOME ({config.HOME})")
    results: dict = {}
    for name, fn in (("imports", _imports), ("installed", _installed),
                     ("serializer", _serializer), ("ask", _ask),
                     ("claude_client", _claude_client), ("keyring", _keyring_backend)):
        _check(results, name, fn)
    try:
        from . import agent

        agent.close()
    except Exception:  # noqa: BLE001 - closing is best effort
        pass
    return {"ok": all(r["ok"] for r in results.values()), "version": __version__,
            "frozen": bool(getattr(sys, "frozen", False)), "home": str(config.HOME),
            "checks": results}


def main(argv: list[str]) -> int:
    """`--check-librarian <out.json>`: run in a fresh throwaway data folder, write the report."""
    out = argv[0] if argv else None
    home = tempfile.mkdtemp(prefix="rhapsode-selfcheck-")
    # Before anything imports murmur.config: the reader's own library is never touched.
    os.environ["MURMUR_HOME"] = home
    try:
        report = run()
    except BaseException:  # noqa: BLE001
        report = {"ok": False, "error": traceback.format_exc()[-1500:]}
    text = json.dumps(report, indent=2)
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        print(text)
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

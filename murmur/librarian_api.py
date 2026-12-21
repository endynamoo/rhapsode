"""Librarian routes (docs/LIBRARIAN.md). Phase 1: ask a question, get a cited answer.

`GET /api/librarian` says whether the panel is on and ready. `POST /api/librarian/ask`
runs the agent with the local model. Both answer 404 while the Settings switch is
off, so a reader who never turned it on has no new surface at all.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import librarian

router = APIRouter()


class AskIn(BaseModel):
    question: str = Field(..., max_length=2000)


def _provider():
    """The local model; Claude instead when a developer sets MURMUR_DEV_CLAUDE=1."""
    from .llm import claude
    from .llm.provider import LocalProvider

    if claude.enabled():
        return claude.ClaudeProvider()
    return LocalProvider()


def _require_enabled() -> None:
    if not librarian.enabled():
        raise HTTPException(status_code=404, detail="The Librarian is turned off in Settings.")


@router.get("/api/librarian")
def librarian_status() -> dict:
    on = librarian.enabled()
    ready = bool(on and _provider().available())
    return {
        "enabled": on,
        "installed": librarian.installed(),
        "ready": ready,
        "reason": "" if ready or not on else
        "No model server is running on this computer. Start one, or set up translation's "
        "on-device model in Settings.",
    }


@router.post("/api/librarian/ask")
def librarian_ask(payload: AskIn) -> dict:
    """A plain `def`: the agent makes several model calls, so it runs in the thread pool."""
    _require_enabled()
    provider = _provider()
    if not provider.available():
        raise HTTPException(status_code=503, detail=(
            "No model server is running on this computer. Start one, or set up "
            "translation's on-device model in Settings."))
    from .librarian import agent
    from .llm.openai_compat import TransportError

    try:
        return agent.ask(payload.question, provider)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except TransportError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

"""Librarian routes (docs/LIBRARIAN.md).

* `GET /api/librarian`: whether the panel is on, which model answers (local or a cloud
  provider), and per provider whether a key is saved and the notice was accepted. Never
  the key.
* `POST /api/librarian/ask`: run the agent.
* `POST /api/librarian/key`, `DELETE /api/librarian/key`, `POST /api/librarian/consent`:
  only from this computer. A key goes to the OS keychain after the provider accepts it.

Asking answers 404 while Settings > Librarian is off. The key and consent routes work
while it is off, so the reader can set a provider up before turning the panel on. Local or cloud is the reader's choice (decision 5): the
default is local, and nothing is sent to a cloud provider until the reader has saved a
key for it and accepted the notice.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import apikeys, deps, librarian, store

router = APIRouter()

NOTICE = ("With {name}, your question and the passages the Librarian reads from your books "
          "are sent to {name} to write the answer. Reading, translation and search stay on "
          "this computer. Choose \u201cOn this computer\u201d to keep everything local.")


class AskIn(BaseModel):
    question: str = Field(..., max_length=2000)


class KeyIn(BaseModel):
    provider: str = Field(..., max_length=32)
    key: str = Field(..., max_length=400)


class ConsentIn(BaseModel):
    provider: str = Field(..., max_length=32)


def _settings() -> dict:
    return store.get_settings()


def _cloud_ready(provider: str, settings: dict) -> bool:
    return (provider in apikeys.PROVIDERS
            and provider in (settings.get("librarianCloudConsent") or [])
            and apikeys.has(provider))


def _provider():
    """The model that answers: the reader's cloud choice when it is fully set up, a
    developer's MURMUR_DEV_CLAUDE=1, or the model server on this computer."""
    from .llm import claude
    from .llm.provider import LocalProvider

    settings = _settings()
    choice = settings.get("librarianProvider") or "local"
    if choice == "claude" and _cloud_ready("claude", settings):
        return claude.ClaudeProvider(api_key=apikeys.get("claude"))
    if claude.enabled():
        return claude.ClaudeProvider()
    return LocalProvider()


def _require_enabled() -> None:
    if not librarian.enabled():
        raise HTTPException(status_code=404, detail="The Librarian is turned off in Settings.")


def _known(provider: str) -> dict:
    spec = apikeys.PROVIDERS.get(provider)
    if spec is None:
        raise HTTPException(status_code=400, detail="Unknown provider.")
    return spec


@router.get("/api/librarian")
def librarian_status() -> dict:
    on = librarian.enabled()
    settings = _settings()
    choice = settings.get("librarianProvider") or "local"
    consented = settings.get("librarianCloudConsent") or []
    providers = [{"id": "local", "name": "On this computer", "cloud": False}]
    for key, spec in apikeys.PROVIDERS.items():
        providers.append({"id": key, "name": spec["name"], "cloud": True,
                          "hasKey": apikeys.has(key), "consented": key in consented,
                          "where": spec["where"],
                          "notice": NOTICE.format(name=spec["name"])})
    ready = bool(on and _provider().available())
    reason = ""
    if on and not ready:
        reason = ("Finish setting up the cloud provider in Settings, or choose \u201cOn this "
                  "computer\u201d." if choice != "local" else
                  "No model server is running on this computer. Start one, or choose a cloud "
                  "provider in Settings.")
    return {"enabled": on, "installed": librarian.installed(), "ready": ready,
            "reason": reason, "provider": choice, "providers": providers}


@router.post("/api/librarian/ask")
def librarian_ask(payload: AskIn) -> dict:
    """A plain `def`: the agent makes several model calls, so it runs in the thread pool."""
    _require_enabled()
    provider = _provider()
    if not provider.available():
        raise HTTPException(status_code=503, detail=(
            "No model is ready. Start a model server on this computer, or finish setting up "
            "a cloud provider in Settings."))
    from .librarian import agent
    from .llm.openai_compat import TransportError

    try:
        result = agent.ask(payload.question, provider)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except TransportError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    result["provider"] = provider.name
    return result


@router.post("/api/librarian/key", dependencies=[Depends(deps.require_local)])
def save_key(payload: KeyIn) -> dict:
    """Check the key with the provider (a free call), then keep it in the OS keychain."""
    spec = _known(payload.provider)
    key = payload.key.strip()
    if not apikeys.looks_valid(payload.provider, key):
        raise HTTPException(status_code=400,
                            detail=f"That does not look like a {spec['name']} API key.")
    from .llm import claude

    problem = claude.check_key(key)
    if problem:
        raise HTTPException(status_code=400, detail=problem)
    try:
        apikeys.save(payload.provider, key)
    except apikeys.KeyStoreError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from None
    return {"provider": payload.provider, "hasKey": True}


@router.delete("/api/librarian/key", dependencies=[Depends(deps.require_local)])
def delete_key(provider: str) -> dict:
    _known(provider)
    apikeys.delete(provider)
    settings = _settings()
    patch: dict = {"librarianCloudConsent":
                   [p for p in settings.get("librarianCloudConsent") or [] if p != provider]}
    if settings.get("librarianProvider") == provider:
        patch["librarianProvider"] = "local"  # never left pointing at a provider with no key
    store.set_settings(patch)
    return {"provider": provider, "hasKey": False}


@router.post("/api/librarian/consent", dependencies=[Depends(deps.require_local)])
def give_consent(payload: ConsentIn) -> dict:
    _known(payload.provider)
    consented = list(_settings().get("librarianCloudConsent") or [])
    if payload.provider not in consented:
        consented.append(payload.provider)
    store.set_settings({"librarianCloudConsent": consented})
    return {"provider": payload.provider, "consented": True}

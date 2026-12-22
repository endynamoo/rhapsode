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

import json
import threading
from contextlib import contextmanager
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import access, apikeys, deps, librarian, store

router = APIRouter()

NOTICE = ("With {name}, your question and the passages the Librarian reads from your books "
          "are sent to {name} to write the answer. Reading, translation and search stay on "
          "this computer. Choose \u201cOn this computer\u201d to keep everything local.")


class AskIn(BaseModel):
    question: str = Field(..., max_length=2000)


class DecisionIn(BaseModel):
    thread: str = Field(..., max_length=64)
    decision: Literal["approve", "decline"]
    # The reader's edit of the proposal; checked like the model's own arguments.
    arguments: dict | None = None


class ConsentIn(BaseModel):
    provider: str = Field(..., max_length=32)


def _settings() -> dict:
    return store.get_settings()


def _cloud_ready(provider: str, settings: dict) -> bool:
    return (provider in apikeys.PROVIDERS
            and provider in (settings.get("librarianCloudConsent") or [])
            and apikeys.has(provider))


def _provider(local_caller: bool = True):
    """The model that answers: the reader's cloud choice when it is fully set up, a
    developer's MURMUR_DEV_CLAUDE=1, or the model server on this computer.

    Another device (the remote-access link) always gets the local model: the cloud key
    and its bill belong to this computer's owner, and the link only grants reading.
    """
    from .llm import claude
    from .llm.provider import LocalProvider

    if not local_caller:
        return LocalProvider()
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
def librarian_status(request: Request) -> dict:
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
    answering = _provider(access.is_local(request))
    ready = bool(on and answering.available())
    reason = ""
    if on and not ready:
        reason = ("Finish setting up the cloud provider in Settings, or choose \u201cOn this "
                  "computer\u201d." if choice != "local" else
                  "No model server is running on this computer. Start one, or choose a cloud "
                  "provider in Settings.")
    # Which model really answers. Differs from `provider` only in developer mode
    # (MURMUR_DEV_CLAUDE=1), which the panel then says plainly.
    developer = answering.name == "claude" and choice != "claude"
    return {"enabled": on, "installed": librarian.installed(), "ready": ready,
            "reason": reason, "provider": choice, "providers": providers,
            "answering": answering.name, "developerMode": developer}


_paid = threading.Lock()


@contextmanager
def _paid_slot(provider):
    """One question at a time on a model that bills the reader. A page or script on
    this computer that repeats requests (a stuck retry, a loop) gets a 429, not many
    paid runs at once. The local model is free and keeps its own pace."""
    if not getattr(provider, "cloud", True):
        yield
        return
    if not _paid.acquire(blocking=False):
        raise HTTPException(status_code=429, detail=(
            "The Librarian is already answering a question with the cloud model; "
            "wait for that answer first."))
    try:
        yield
    finally:
        _paid.release()


@router.post("/api/librarian/ask")
def librarian_ask(payload: AskIn, request: Request) -> dict:
    """A plain `def`: the agent makes several model calls, so it runs in the thread pool."""
    _require_enabled()
    provider = _provider(access.is_local(request))
    if not provider.available():
        raise HTTPException(status_code=503, detail=(
            "No model is ready. Start a model server on this computer, or finish setting up "
            "a cloud provider in Settings."))
    from .librarian import agent
    from .llm.openai_compat import TransportError

    # Only the person at this computer may be offered writes: approving one is a local
    # action, and a question from another device must never wait on it.
    local = access.is_local(request)
    try:
        with _paid_slot(provider):
            result = agent.ask(payload.question, provider, writes=local)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except TransportError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    result["provider"] = provider.name
    return result


class AutomationIn(BaseModel):
    allowCloud: bool = False


@router.get("/api/librarian/automation", dependencies=[Depends(deps.require_local)])
def automation_status() -> dict:
    from .librarian import automation

    return automation.status()


@router.post("/api/librarian/automation", dependencies=[Depends(deps.require_local)])
def automation_create(payload: AutomationIn) -> dict:
    """A new automation token, shown this once (only its hash is kept)."""
    from .librarian import automation

    return {"token": automation.create(payload.allowCloud), **automation.status()}


@router.delete("/api/librarian/automation", dependencies=[Depends(deps.require_local)])
def automation_revoke() -> dict:
    from .librarian import automation

    automation.revoke()
    return automation.status()


class RunIn(AskIn):
    # A workflow that has just imported a book can wait for it to be searchable first
    # (indexing starts at once); 0 answers straight away and names unindexed books.
    waitForIndexSeconds: int = Field(0, ge=0, le=300)


_waiters = threading.BoundedSemaphore(2)


def _wait_for_index(seconds: int) -> None:
    """Start indexing and wait until it is done, at most `seconds`. A waiting run holds a
    server thread, so only two may wait at once (a third gets 429), and the wait ends as
    soon as the index worker stops: a book that cannot be indexed stays pending forever,
    and waiting on it would only hold the thread."""
    import time

    from . import search

    if not _waiters.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="Two automations are already waiting "
                            "for indexing; try again shortly.")
    try:
        deadline = time.monotonic() + seconds
        search.start_background()
        time.sleep(0.2)   # let the worker take its queue before the first look
        while time.monotonic() < deadline:
            status = search.status()
            if not status.get("indexing", {}).get("running"):
                return     # done, or done with books that failed: no point waiting on
            time.sleep(1.0)
    finally:
        _waiters.release()


@router.post("/api/librarian/run", dependencies=[Depends(deps.require_local)])
def librarian_run(payload: RunIn, request: Request) -> dict:
    """For workflow tools on this computer (n8n): ask with the automation token.

    Never writes (nobody is there to approve), and uses a cloud model only when the
    token was created with that allowed; otherwise the local model answers. The reply
    is the answer with its sources, without the panel's step-by-step detail.
    """
    from .librarian import agent, automation
    from .llm.openai_compat import TransportError
    from .llm.provider import LocalProvider

    grant = automation.check(request.headers.get("authorization"))
    if grant is None:
        raise HTTPException(status_code=401, detail="A valid automation token is required "
                            "(Settings > Librarian > Automations).")
    _require_enabled()
    provider = _provider(True)
    if getattr(provider, "cloud", True) and not grant["allowCloud"]:
        provider = LocalProvider()
    if not provider.available():
        raise HTTPException(status_code=503, detail="No model is ready for automations.")
    if payload.waitForIndexSeconds:
        _wait_for_index(payload.waitForIndexSeconds)
    try:
        with _paid_slot(provider):
            result = agent.ask(payload.question, provider, writes=False)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except TransportError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"answer": result.get("answer", ""), "grounded": result.get("grounded", False),
            "citations": [{"cite": c.get("cite"), "title": c.get("title"), "text": c.get("text")}
                          for c in result.get("citations") or []],
            "stillIndexing": result.get("stillIndexing", []), "seconds": result.get("seconds"),
            "costUsd": result.get("costUsd"), "provider": provider.name}


@router.get("/api/librarian/runs", dependencies=[Depends(deps.require_local)])
def librarian_runs(limit: int = 50) -> dict:
    """Recent runs (ids, timings, tokens, estimated cost; never text) and spend totals."""
    import time

    from .librarian import trace

    now = time.time()
    midnight = time.mktime(time.localtime(now)[:3] + (0, 0, 0, 0, 0, -1))
    return {"runs": trace.recent(limit), "today": trace.totals(midnight),
            "week": trace.totals(now - 7 * 86400)}


@router.get("/api/librarian/pending", dependencies=[Depends(deps.require_local)])
def librarian_pending() -> dict:
    """Questions paused on a proposal (a note, flashcards, an export) the reader has not
    answered yet, so the panel can show them again after it was closed."""
    _require_enabled()
    from .librarian import agent

    return {"pending": agent.pending()}


@router.post("/api/librarian/approve", dependencies=[Depends(deps.require_local)])
def librarian_approve(payload: DecisionIn) -> dict:
    """The reader's decision on a proposal. The paused run continues from where it
    stopped: the write happens (or not), then the Librarian finishes its answer."""
    _require_enabled()
    from .librarian import agent
    from .llm.openai_compat import TransportError

    provider = _provider(True)
    decision = {"decision": payload.decision}
    if payload.arguments is not None:
        decision["arguments"] = payload.arguments
    try:
        with _paid_slot(provider):
            result = agent.resume(payload.thread, decision, provider)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=exc.args[0]) from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except TransportError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    result["provider"] = provider.name
    return result


MAX_KEY_BODY = 4096
_BAD_KEY_REQUEST = "Send the provider and the key."


async def _key_body(request: Request) -> tuple[str, str]:
    """(provider, key) from the request, parsed here rather than by a pydantic model:
    a validation error would echo the submitted key back in the 422 response."""
    raw = await request.body()
    if len(raw) > MAX_KEY_BODY:
        raise HTTPException(status_code=400, detail=_BAD_KEY_REQUEST)
    try:
        data = json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail=_BAD_KEY_REQUEST) from None
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail=_BAD_KEY_REQUEST)
    provider, key = data.get("provider"), data.get("key")
    if not isinstance(provider, str) or not isinstance(key, str):
        raise HTTPException(status_code=400, detail=_BAD_KEY_REQUEST)
    return provider, key


@router.post("/api/librarian/key", dependencies=[Depends(deps.require_local)])
def save_key(body: tuple[str, str] = Depends(_key_body)) -> dict:
    """Check the key with the provider (a free call), then keep it in the OS keychain."""
    provider_id, raw_key = body
    spec = _known(provider_id)
    key = raw_key.strip()
    if not apikeys.looks_valid(provider_id, key):
        raise HTTPException(status_code=400,
                            detail=f"That does not look like a {spec['name']} API key.")
    from .llm import claude

    problem = claude.check_key(key)
    if problem:
        raise HTTPException(status_code=400, detail=problem)
    try:
        apikeys.save(provider_id, key)
    except apikeys.KeyStoreError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from None
    return {"provider": provider_id, "hasKey": True}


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
    try:
        from .librarian import agent
    except ImportError:   # the Librarian's optional requirements are not installed
        pass
    else:
        agent.decline_all()   # nothing proposed under that key is approved after it is gone
    return {"provider": provider, "hasKey": False}


@router.post("/api/librarian/consent", dependencies=[Depends(deps.require_local)])
def give_consent(payload: ConsentIn) -> dict:
    _known(payload.provider)
    consented = list(_settings().get("librarianCloudConsent") or [])
    if payload.provider not in consented:
        consented.append(payload.provider)
    store.set_settings({"librarianCloudConsent": consented})
    return {"provider": payload.provider, "consented": True}

"""The OpenAI-compatible HTTP transport for model servers on this machine.

Pure transport: it lists models and posts chat requests. Choosing *which* server
(saved setting, environment, port scan) and refusing anything off this machine is
the resolver's job (`translate.resolve_endpoint`), not this module's.

httpx is imported at call time and a client is opened per call, the way the
translation code always did it: tests patch `httpx.Client`, and calls are few.
"""
from __future__ import annotations

from typing import NamedTuple


class Endpoint(NamedTuple):
    """A resolved model server. `base` is the `.../v1` URL."""

    base: str
    model: str
    #: True for the llama-server this app starts itself (it accepts llama.cpp's
    #: sampling extras, and it is the backend that needs the sentence cap).
    local: bool = False


class TransportError(Exception):
    """The server could not be reached or did not answer with a usable reply."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


_SUFFIXES = ("/chat/completions", "/completions", "/models", "/v1")


def base_url(url: str) -> str:
    """Whatever a person pasted (a base, `.../v1`, or a full endpoint) as `.../v1`."""
    cleaned = (url or "").strip().rstrip("/")
    for _ in range(3):
        for suffix in _SUFFIXES:
            if cleaned.endswith(suffix):
                cleaned = cleaned[: -len(suffix)]
                break
        else:
            break
    return f"{cleaned}/v1" if cleaned else ""


def chat_url(url: str) -> str:
    base = base_url(url)
    return f"{base}/chat/completions" if base else ""


def _models_from(response) -> list[str] | None:
    if response.status_code != 200:
        return None
    try:
        data = response.json().get("data") or []
    except Exception:  # noqa: BLE001 - a server that is not a model server
        return None
    return [str(item.get("id", "")) for item in data if isinstance(item, dict)]


def scan(bases: list[str], timeout: float = 0.6) -> dict[str, list[str] | None]:
    """`list_models` for several servers at once: one client, every port in parallel.

    Asking the usual ports one after another, each with its own client, made the
    "is a server running?" check take seconds on Windows (a refused local connect is
    slow there), long enough for the setup card to open after a page had loaded.
    """
    if not bases:
        return {}
    try:
        import httpx
        from concurrent.futures import ThreadPoolExecutor

        with httpx.Client(timeout=timeout) as client:
            def one(base: str) -> list[str] | None:
                try:
                    return _models_from(client.get(f"{base_url(base)}/models"))
                except Exception:  # noqa: BLE001 - nothing listening is an answer
                    return None

            with ThreadPoolExecutor(max_workers=min(8, len(bases))) as pool:
                return dict(zip(bases, pool.map(one, bases)))
    except Exception:  # noqa: BLE001 - httpx missing: nothing can be reached
        return {base: None for base in bases}


def list_models(base: str, timeout: float = 3.0) -> list[str] | None:
    """Model ids the server offers, `[]` for an empty list, or None if nothing answered."""
    return scan([base], timeout).get(base)


def chat(url: str, payload: dict, *, timeout: float = 90.0) -> dict:
    """POST a chat-completions request and return the decoded JSON reply."""
    try:
        import httpx

        with httpx.Client(timeout=timeout) as client:
            response = client.post(chat_url(url), json=payload)
    except Exception as exc:  # noqa: BLE001 - every transport failure is one kind here
        raise TransportError(f"The model server could not be reached: {exc}") from exc
    if response.status_code >= 400:
        detail = str(getattr(response, "text", "") or "").strip()[:200]
        raise TransportError(f"The model server said {response.status_code}: {detail}",
                             status=response.status_code)
    try:
        return response.json()
    except Exception as exc:  # noqa: BLE001
        raise TransportError("The model server answered with something that is not JSON.") from exc

"""Translate sentences for a voice in another language.

Three backends, tried in order by `TranslatorChain`: Apple Translation through the
bundled Swift worker (macOS), the on-device llama.cpp server this app can install
(`localmt`), and any OpenAI-compatible server on this machine. Every backend is local;
nothing is sent off the machine.
"""
from __future__ import annotations

import json
import os
import platform
import select
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import config, language, localmt, proc, store
from .llm import openai_compat


class TranslateUnavailable(Exception):
    pass


class TranslateError(Exception):
    pass


# Names for the languages the voice catalogue offers, for prompt writing.
# One table of language names for the whole app (it was duplicated here).
LANGUAGE_NAMES = language.NAMES

# Ports where a local OpenAI-compatible server usually listens on this kind of
# machine: llama-server, vLLM, LM Studio, Ollama.
LOCAL_PORTS = (8091, 8080, 8000, 1234, 11434)
_DISCOVERY_TTL = 30.0
_discovery: tuple[float, tuple[str, str] | None] | None = None


def is_loopback_url(url: str) -> bool:
    """An http URL whose host is exactly this machine, with no credentials in it."""
    try:
        parts = urlsplit((url or "").strip())
    except ValueError:
        return False
    return (
        parts.scheme == "http"
        and not parts.username
        and not parts.password
        and (parts.hostname or "").lower() in config.LOOPBACK
    )


def _saved_url() -> str:
    """The endpoint the reader connected in Settings or the first-run screen.

    Only a loopback one. `check_url` refuses anything else at connect time, but the
    setting can also be written straight through PUT /api/settings; a value that
    points off the machine would have every sentence of the book POSTed there.
    """
    try:
        saved = str(store.get_settings().get("translateUrl") or "").strip()
    except Exception:  # pragma: no cover - a store that is not open yet
        return ""
    return saved if saved and is_loopback_url(saved) else ""


def _saved_model(url: str) -> str:
    """The model saved with the connected server, or the first one it offers now."""
    try:
        saved = str(store.get_settings().get("translateModel") or "").strip()
    except Exception:  # pragma: no cover - a store that is not open yet
        saved = ""
    if saved:
        return saved
    # Saved before the model was stored with the URL: ask the server, once per URL,
    # not once per sentence.
    if url not in _asked_models:
        models = openai_compat.list_models(url, timeout=1.0)
        if models is None:
            return ""  # nothing answered; ask again next time
        _asked_models[url] = models[0] if models else ""
    return _asked_models[url]


_asked_models: dict[str, str] = {}


def resolve_endpoint() -> openai_compat.Endpoint | None:
    """The model server this app should talk to now (loopback only).

    Order: the bundled server when it is running, then whatever translation resolves
    (saved setting, environment, port scan). The Librarian's LocalProvider uses this,
    so the reader configures one server for both.
    """
    try:
        local_url = localmt.endpoint() if localmt.running() else ""
    except Exception:  # noqa: BLE001 - a supervisor that is not up is "no server"
        local_url = ""
    if local_url:
        return openai_compat.Endpoint(openai_compat.base_url(local_url),
                                      config.TRANSLATE_MODEL, True)
    return translator.http.resolve()


def reset_discovery() -> None:
    """Forget what the port scan found (a server was just started, stopped or chosen)."""
    global _discovery
    _discovery = None
    _asked_models.clear()


def probe_ports(timeout: float = 0.6) -> list[dict]:
    """Every usual local port, and what answered. No cache: this is an explicit question."""
    found: list[dict] = []
    bases = {port: f"http://127.0.0.1:{port}/v1" for port in LOCAL_PORTS}
    answers = openai_compat.scan(list(bases.values()), timeout=timeout)
    for port, base in bases.items():
        models = answers.get(base)
        if models is None:
            continue
        found.append({"url": base, "model": models[0] if models else "", "port": port,
                      "models": models[:6]})
    return found


def check_url(url: str, timeout: float = 3.0) -> dict:
    """Does this endpoint answer like an OpenAI-compatible server? Says why if not."""
    cleaned = (url or "").strip().rstrip("/")
    if not cleaned:
        return {"ok": False, "reason": "Give the address of a local model server."}
    # A prefix test is not host validation: `http://127.0.0.1@evil.example` and
    # `http://localhost.evil.example` both passed it, and the reader's book text is
    # POSTed to whatever answered. Parse the URL and require an exact loopback host.
    try:
        parts = urlsplit(cleaned)
    except ValueError:
        return {"ok": False, "reason": "That is not a valid address."}
    if parts.scheme != "http" or parts.username or parts.password:
        return {"ok": False, "reason": "Use a server on this machine: http://127.0.0.1:<port>/v1."}
    if (parts.hostname or "").lower() not in config.LOOPBACK:
        return {"ok": False, "reason": "Use a server on this machine: http://127.0.0.1:<port>/v1."}
    # Accept what a person is likely to paste: a base, a base with /v1, or the full
    # chat-completions URL an OpenAI client config uses.
    for _ in range(3):
        for suffix in ("/chat/completions", "/completions", "/models", "/v1"):
            if cleaned.endswith(suffix):
                cleaned = cleaned[: -len(suffix)]
                break
        else:
            break
    base = f"{cleaned}/v1"
    try:
        import httpx

        with httpx.Client(timeout=timeout) as client:
            response = client.get(f"{base}/models")
    except Exception as exc:
        return {"ok": False, "reason": f"Nothing answered at {base} ({exc.__class__.__name__})."}
    if response.status_code != 200:
        return {"ok": False, "reason": f"{base} answered {response.status_code}."}
    try:
        models = response.json().get("data") or []
    except Exception:
        return {"ok": False, "reason": f"{base} answered, but not with a model list."}
    model = str(models[0].get("id", "")) if models else ""
    return {"ok": True, "url": base, "model": model,
            "models": [str(m.get("id", "")) for m in models][:6]}


def _discover() -> tuple[str, str] | None:
    """First local server answering /v1/models, and the first model it offers."""
    global _discovery
    now = time.monotonic()
    if _discovery is not None and now - _discovery[0] < _DISCOVERY_TTL:
        return _discovery[1]

    found: tuple[str, str] | None = None
    bases = [f"http://127.0.0.1:{port}/v1" for port in LOCAL_PORTS]
    answers = openai_compat.scan(bases, timeout=0.3)
    for base in bases:  # the usual port order still decides between two servers
        models = answers.get(base)
        if models is None:
            continue
        found = (f"{base}/chat/completions", models[0] if models else "local-model")
        break

    _discovery = (now, found)
    return found


class Translator:
    name = "apple"

    def __init__(self, binary: Path | None = None) -> None:
        self.binary = Path(binary) if binary else config.TRANSLATE_BIN
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._next_id = 0
        self.last_error: str | None = None

    def available(self) -> bool:
        try:
            return self.binary.exists() and os.access(self.binary, os.X_OK)
        except OSError:
            return False

    def _start(self) -> None:
        if not self.available():
            raise TranslateUnavailable(
                "Translation is unavailable — the murmur-translate helper is missing."
            )
        self._process = proc.spawn(
            [str(self.binary)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )

    def _ensure(self) -> None:
        if self._process is None or self._process.poll() is not None:
            self._start()

    def translate(self, text: str, target: str, source: str = "auto") -> dict:
        """Return {text, source, translated}. Raises TranslateUnavailable/Error."""
        with self._lock:
            self._ensure()
            self._next_id += 1
            request_id = self._next_id
            payload = json.dumps(
                {"id": request_id, "text": text, "source": source, "target": target},
                ensure_ascii=False,
            )

            try:
                assert self._process and self._process.stdin and self._process.stdout
                self._process.stdin.write(payload + "\n")
                self._process.stdin.flush()

                ready, _, _ = select.select([self._process.stdout], [], [], 25)
                if not ready:
                    self._process.kill()
                    self._process = None
                    raise TranslateError("Translation timed out")

                line = self._process.stdout.readline()
                data = json.loads(line)
            except (BrokenPipeError, OSError, ValueError) as exc:
                self._process = None
                raise TranslateError(f"Translation failed: {exc}") from exc

            if data.get("id") != request_id:
                raise TranslateError("Translation worker returned a mismatched response")

            if data.get("error") == "not-installed":
                self.last_error = "language-pack"
                raise TranslateUnavailable(
                    "The language pack for that voice is not installed. Open System Settings → "
                    "General → Language & Region → Translation Languages and add it."
                )
            if data.get("error"):
                self.last_error = str(data["error"])
                raise TranslateError(str(data["error"]))

            return {
                "text": data.get("text", text),
                "source": data.get("source", ""),
                "translated": bool(data.get("translated")),
            }


_WRAPPERS = (('"', '"'), ("“", "”"), ("«", "»"), ("「", "」"), ("『", "』"), ("'", "'"))


def _unwrap(translated: str, source: str) -> str:
    """Remove quotes a model wrapped its whole answer in, and nothing else.

    Stripping every quote character from both ends broke dialogue: "“Oui,” dit-il."
    lost its opening quote. A pair is removed only when it encloses the whole answer
    and the source sentence did not itself start with a quote.
    """
    out = translated.strip()
    src = source.strip()
    for left, right in _WRAPPERS:
        if (len(out) > 1 and out.startswith(left) and out.endswith(right)
                and not src[:1] in {q for pair in _WRAPPERS for q in pair}
                and left not in out[1:-1] and right not in out[1:-1]):
            return out[1:-1].strip()
    return out


class HttpTranslator:
    """Translate through an OpenAI-compatible endpoint on this machine.

    macOS has Apple's Translation framework behind the Swift worker. Everywhere
    else — and optionally on macOS too — point `MURMUR_TRANSLATE_URL` at a local
    server (llama-server, LM Studio, Ollama's /v1) and sentences are translated
    by a model that never leaves the machine. With no URL set, the usual local
    ports are probed, so a lane that is already running is picked up on its own.
    """

    name = "http"

    def __init__(self, url: str | None = None, model: str | None = None,
                 *, local: bool = False, bound: bool = False) -> None:
        self.configured = (url if url is not None else config.TRANSLATE_URL).rstrip("/")
        self.url = self.configured
        self.model = model or config.TRANSLATE_MODEL
        self.last_error: str | None = None
        # `local` marks the server this app starts itself: it accepts llama.cpp's
        # repetition penalty, and it is the backend that needs the sentence cap.
        self.local = local
        # `bound` is a URL fixed by the caller (the local supervisor), so discovery and
        # a saved endpoint must not replace it.
        self.bound = bound

    def _lookup(self) -> tuple[str, str] | None:
        """(url, model) for this call, computed without touching `self`.

        The translator is a shared singleton. The old resolver set `self.url = ""` and
        then probed ports for up to a second and a half; a translate() on another thread
        read the empty URL in that window and POSTed to a relative path.
        """
        if self.bound:
            return (self.url, self.model) if self.url else None
        # Recompute rather than cache: the reader can connect or change a server while the
        # app is running, and a stale URL meant "available" for one that had gone away.
        # Order: what the reader connected, then the environment (a script's choice), then
        # whatever is listening - a UI choice must not be silently overridden by an old
        # MURMUR_TRANSLATE_URL left in a shell.
        saved = _saved_url()
        if saved:
            return saved, _saved_model(saved) or self.model
        if self.configured:
            # Same rule as the saved setting: every sentence is POSTed here, so an
            # environment value off this machine is ignored rather than trusted.
            if is_loopback_url(self.configured):
                return self.configured, self.model
            self.last_error = "MURMUR_TRANSLATE_URL is not on this machine; ignored."
        return _discover()

    def resolve(self) -> openai_compat.Endpoint | None:
        """The endpoint to use now, or None. Pure: two threads can call it at once."""
        found = self._lookup()
        if found is None:
            return None
        url, model = found
        return openai_compat.Endpoint(openai_compat.base_url(url), model, self.local)

    def _resolve(self) -> bool:
        """Resolve and remember the answer for status(); a single assignment, never cleared."""
        found = self._lookup()
        if found is None:
            self.url = ""
            return False
        self.url, self.model = found
        return True

    def available(self) -> bool:
        return self._resolve()

    def _payload(self, text: str, target: str, source: str, model: str | None = None) -> dict:
        language = LANGUAGE_NAMES.get(target, target)
        instructions = (
            f"Translate the text the user sends into {language}. "
            "Keep the meaning, tone and paragraph breaks. "
            "Reply with the translation only: no notes, no explanations, no quotes."
        )
        if source and source not in {"auto", target}:
            instructions += f" The text is in {LANGUAGE_NAMES.get(source, source)}."
        payload = {
            "model": model or self.model,
            "temperature": 0,
            "stream": False,
            # A cap is not optional. At temperature 0 an unstable decode repeats the same
            # phrase until the context ends - measured on the local models, where Japanese
            # ran the full 200-token budget on one clause. Without a limit that is a read
            # that never finishes. Room for a translated paragraph, not for a ramble.
            "max_tokens": max(256, min(2048, len(text) * 3)),
            "messages": [
                {"role": "system", "content": instructions},
                {"role": "user", "content": text},
            ],
        }
        if self.local:
            # llama.cpp accepts this; a plain OpenAI endpoint may reject an unknown field,
            # so the penalty only goes to a server this app started.
            payload["repeat_penalty"] = 1.2
        return payload

    def _endpoint(self) -> str:
        """The URL a completion is POSTed to, from whatever shape the URL has.

        `check_url()` stores a base (`http://host/v1`), a person may paste a full
        `…/v1/chat/completions`, and discovery returns the full one. Only the last two
        are POSTable: POSTing the bare base answers 404 from every OpenAI-compatible
        server, which is what a connected server did before this existed.
        """
        return openai_compat.chat_url(self.url)

    def translate(self, text: str, target: str, source: str = "auto") -> dict:
        endpoint = self.resolve()
        if endpoint is None:
            raise TranslateUnavailable(
                "No local translation server is running. Set MURMUR_TRANSLATE_URL, "
                "or start one (llama-server, LM Studio, Ollama)."
            )
        try:
            data = openai_compat.chat(endpoint.base,
                                      self._payload(text, target, source, endpoint.model))
            translated = str(data["choices"][0]["message"]["content"] or "").strip()
        except openai_compat.TransportError as exc:
            self.last_error = str(exc)
            if exc.status is not None:
                raise TranslateError(str(exc).replace("The model server", "Translation server", 1)) from exc
            raise TranslateError(f"Translation failed: {exc}") from exc
        except Exception as exc:  # noqa: BLE001 - a reply that is not chat-shaped
            self.last_error = str(exc)
            raise TranslateError(f"Translation failed: {exc}") from exc

        translated = _unwrap(translated, text)
        if not translated:
            raise TranslateError("The translation server returned nothing.")
        return {
            "text": translated,
            "source": "" if source == "auto" else source,
            "translated": translated != text.strip(),
        }


def missing_advice() -> str:
    """What to tell the reader when nothing can translate.

    Off macOS the only route is a local OpenAI-compatible server, so pointing at
    ``MURMUR_TRANSLATE_URL`` is the right advice. On macOS the usual cause is
    different: the shipped .app was built without the Swift helper (it needs the
    macOS 26 SDK), or the Mac predates macOS 26 entirely - in both cases the
    environment variable advice is misleading and the reader cannot act on it.
    """
    if sys.platform != "darwin":
        return (
            "Translation is not set up on this machine, so the original text is being read. "
            "Point MURMUR_TRANSLATE_URL at a local model, or turn off Settings \u2192 "
            "Translate to voice language."
        )

    version = platform.mac_ver()[0] or ""
    try:
        major = int(version.split(".")[0])
    except ValueError:
        major = 0
    if major and major < 26:
        return (
            f"Apple Translation needs macOS 26 or newer; this Mac runs macOS {version}. "
            "The original text is being read - turn off Settings \u2192 Translate to voice "
            "language, or point MURMUR_TRANSLATE_URL at a local model."
        )
    return (
        "This build has no Apple translation helper, so the original text is being read. "
        "Rebuild on a Mac with the macOS 26 SDK, point MURMUR_TRANSLATE_URL at a local "
        "model, or turn off Settings \u2192 Translate to voice language."
    )


class LocalTranslator:
    """The translator this app installs and starts itself: llama.cpp plus a GGUF model.

    `available()` is cheap - it checks files - and starting the server is expensive (it
    loads gigabytes of weights), so it happens on the first sentence rather than at
    import. A failure here must not take translation down: the chain falls back to a
    server the reader runs, and says why in `last_error`.
    """

    name = "local"

    def __init__(self) -> None:
        self.last_error: str | None = None
        self._http: HttpTranslator | None = None

    def available(self) -> bool:
        return localmt.enabled() and localmt.installed()

    def _client(self) -> HttpTranslator:
        url = localmt.ensure_server()
        if self._http is None or self._http.url != url:
            self._http = HttpTranslator(url=url, local=True, bound=True)
        return self._http

    def translate(self, text: str, target: str, source: str = "auto") -> dict:
        try:
            return self._client().translate(text, target, source)
        except Exception as exc:  # noqa: BLE001 - the chain reports, it does not crash
            self.last_error = str(exc)
            raise


class TranslatorChain:
    """Apple Translation, the translator this app installs, or a server the reader runs.

    The order is per language. A language the on-device model cannot do (Hindi, measured;
    see `localmt`) is routed to the reader's own server when they have connected one, via
    Settings -> Translation; everything else prefers the bundled model, because that is
    the one that needs no setup.
    """

    def __init__(self) -> None:
        self.swift = Translator()
        self.http = HttpTranslator()
        self.local = LocalTranslator()

    @property
    def last_error(self) -> str | None:
        return self.swift.last_error or self.http.last_error or self.local.last_error

    def _server_only(self) -> set[str]:
        """Languages the reader routed to their own server."""
        try:
            chosen = store.get_settings().get("translateServerOnly") or []
        except Exception:  # pragma: no cover - a store that is not open yet
            return set()
        return {str(item).strip().lower() for item in chosen if str(item).strip()}

    def _local_can_do(self, target: str) -> bool:
        """Whether the bundled model translates this language well (measured, not claimed)."""
        return localmt.enabled() and localmt.supports(target)

    def _pick(self, target: str):
        if self.swift.available():
            return self.swift
        base = target.split("-")[0].lower()
        if base in self._server_only():
            if self.http.available():
                return self.http
            if self.local.available() and self._local_can_do(target):
                return self.local
            return None
        if self.local.available() and self._local_can_do(target):
            return self.local
        if self.http.available():
            return self.http
        return None

    def _refusal(self, target: str) -> str:
        name = LANGUAGE_NAMES.get(target.split("-")[0].lower(), target)
        if self.local.available() and not localmt.supports(target):
            # Refusing is the point: the model produces fluent nonsense in Hindi (issue
            # #150), and speaking that is worse than reading the original with an accent.
            return (
                f"The on-device translator cannot translate {name}. Connect a model server "
                "you run in Settings -> Translation to translate it; until then the "
                "original text is read with the accent of the chosen voice."
            )
        return (
            "Translation needs a model on this machine: download the on-device translator "
            "in Settings -> Translation, or point MURMUR_TRANSLATE_URL at an "
            "OpenAI-compatible server."
        )

    def available(self) -> bool:
        return bool(self.swift.available() or self.http.available() or self.local.available())

    def backend(self, target: str | None = None) -> str | None:
        if target is None:
            if self.swift.available():
                return self.swift.name
            if self.http.available():
                return self.http.name
            if self.local.available():
                return self.local.name
            return None
        chosen = self._pick(target)
        return chosen.name if chosen is not None else None

    def status(self, probe: bool = False) -> dict:
        """What translation can do here, in the terms a person needs to act on.

        `probe` scans the usual ports now; otherwise the 30-second discovery cache answers,
        which is what a page-load poll can afford.
        """
        backend = self.backend()
        local = localmt.status()
        saved = _saved_url()
        target = self.http.url if backend == self.http.name else saved
        if probe:
            servers = probe_ports()
        else:
            discovered = _discover()  # once: it was called twice per status
            servers = [{"url": discovered[0], "model": discovered[1]}] if discovered else []
        # A saved endpoint is a promise; check it now rather than at the first foreign
        # sentence, because that is the whole point of asking before it is needed.
        if backend == self.http.name and target:
            checked = check_url(target, timeout=1.5)
            if not checked["ok"]:
                backend = None
                reason = f"{checked['reason']} Start it again, or pick another address."
                return {
                    "available": False,
                    "backend": None,
                    "apple": self.swift.available(),
                    "configuredUrl": target,
                    "savedUrl": saved,
                    "servers": servers,
                    "local": local,
                    "serverOnly": sorted(self._server_only()),
                    "reason": reason,
                    "ports": list(LOCAL_PORTS),
                }
        reason = ""
        if backend is None:
            if local["installed"]:
                reason = (
                    "The on-device translator is installed but did not start. "
                    "Open Settings -> Translation to start it again, or connect a server "
                    "you run."
                )
            elif local["enabled"]:
                reason = (
                    "Translation is not set up yet. Download the on-device translator in "
                    "Settings -> Translation (one time, then nothing leaves this machine), "
                    "or connect a model server you already run: llama.cpp, LM Studio, "
                    "Ollama or vLLM on "
                    + ", ".join(str(port) for port in LOCAL_PORTS)
                    + "."
                )
            else:
                reason = (
                    "Translation needs a local model server. Rhapsode uses one you already "
                    "run: llama.cpp, LM Studio, Ollama or vLLM, on any of "
                    + ", ".join(str(port) for port in LOCAL_PORTS)
                    + "."
                )
        return {
            "available": backend is not None,
            "backend": backend,
            "apple": self.swift.available(),
            "configuredUrl": target or "",
            "savedUrl": saved,
            "servers": servers,
            "local": local,
            "serverOnly": sorted(self._server_only()),
            "reason": reason,
            "ports": list(LOCAL_PORTS),
        }

    def translate(self, text: str, target: str, source: str = "auto") -> dict:
        chosen = self._pick(target)
        if chosen is None:
            raise TranslateUnavailable(self._refusal(target))
        # Every result names the backend that actually produced it: the speech cache
        # keys on it, and a fallback must not be filed under the backend that failed.
        try:
            return {**chosen.translate(text, target, source), "backend": chosen.name}
        except TranslateUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 - try the next backend before failing
            if chosen is self.local and self.http.available():
                self.local.last_error = str(exc)
                return {**self.http.translate(text, target, source), "backend": self.http.name}
            if isinstance(exc, TranslateError):
                raise
            # Anything else (the on-device server would not start, a socket error) is
            # still "translation is not working", which the reader is told about and
            # reads on in the original language - not a 500 that stops playback.
            raise TranslateUnavailable(f"Translation stopped working: {exc}") from exc


translator = TranslatorChain()

"""Standalone Murmur engine sidecar.

Run with:

    python -m murmur.engine_api

It exposes the same film API as the Rhapsode server, without the UI/static
routes. The desktop app can keep using the in-process router, or other clients
can point at this service.
"""
from __future__ import annotations

import contextlib
import os

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import __version__, access, film, jobs, ocr, store
from .backends import detect
from .engine import cache_stats, engine
from .film_api import router as film_router


@contextlib.asynccontextmanager
async def _lifespan(_app: FastAPI):
    """The sidecar has one startup task: make sure the store exists."""
    store.init()
    yield


app = FastAPI(title="Rhapsode Engine", docs_url=None, redoc_url=None, lifespan=_lifespan)
app.include_router(film_router)


@app.middleware("http")
async def sidecar_guard(request: Request, call_next):
    """The main server's browser guards, for a sidecar that only listens on loopback.

    Binding to loopback keeps the LAN out, not a web page the user has open: a
    cross-site `no-cors` POST reaches 127.0.0.1 all the same (FastAPI reads a body
    with no Content-Type as JSON), and a rebound DNS name can read the answers.
    Refuse writes from another site and any Host that is not this machine.
    """
    # The sidecar has no token: it must only ever answer this machine, even if it is
    # started by hand with a wider --host than main() allows.
    if not access.is_local(request):
        return JSONResponse({"detail": "The engine sidecar only answers this machine."},
                            status_code=403)
    if request.method not in {"GET", "HEAD", "OPTIONS"} and not access.same_origin(request):
        return JSONResponse({"detail": "Refused: this request came from another site."},
                            status_code=403)
    if access.is_local(request) and not access.local_host_ok(request):
        return JSONResponse({"detail": "Unexpected host header."}, status_code=403)
    return await call_next(request)


def _health() -> dict:
    engine.recheck()
    return {
        "ok": True,
        "name": "murmur-engine",
        "version": __version__,
        "modelReady": engine.ready,
        "modelError": engine.last_error,
        "ocr": ocr.available(),
        "ocrBackend": ocr.backend_name(),
        "platform": detect.snapshot(),
        "cache": cache_stats(),
        "films": jobs.active(film.JOBS),
    }


@app.get("/health")
@app.get("/api/engine/health")
def health() -> dict:
    return _health()


@app.get("/version")
@app.get("/api/engine/version")
def version() -> dict:
    return {
        "name": "murmur-engine",
        "version": __version__,
        "api": 1,
        "film": True,
    }


def main() -> None:
    import uvicorn

    port = int(os.environ.get("MURMUR_ENGINE_PORT", "8931"))
    host = os.environ.get("MURMUR_ENGINE_HOST", "127.0.0.1")
    # This sidecar has no token guard of its own (the main server's middleware is not
    # mounted here), and it can paint and delete film files. A non-loopback bind would
    # put those routes on the LAN unauthenticated, so it is refused rather than warned
    # about.
    if host.strip().lower() not in {"127.0.0.1", "localhost", "::1"}:
        raise SystemExit(
            "murmur.engine_api only listens on loopback: it has no authentication, "
            "so binding it to another interface would expose the film routes to the "
            "network. Use the main app for remote access."
        )
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()

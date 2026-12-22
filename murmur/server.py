"""FastAPI backend for Murmur.

The app, the access guard and the static mounts. Routes live in their own modules:
documents in `library_api`, health and settings in `system_api`, model downloads and
setup in `models_api`, speech and the event stream in `speech_api`, audio export in
`export_api`, films in `film_api`, search in `search_api`, and notes, flashcards and
glossaries in `notes_api`.
"""
from __future__ import annotations

import contextlib
import threading

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from . import access, config, export_api, netinfo, search, store
from .engine import engine, prune_cache
from .film_api import router as film_router
from .library_api import router as library_router
from .librarian_api import router as librarian_router
from .models_api import router as models_router
from .notes_api import router as notes_router
from .search_api import router as search_router
from .speech_api import router as speech_router
from .system_api import router as system_router


from . import lifecycle


@contextlib.asynccontextmanager
async def _lifespan(_app: FastAPI):
    """Startup work, run once before the app serves the first request.

    This replaces the `on_event("startup")` hook: the same calls in the same
    order, on the mechanism FastAPI still supports.
    """
    store.init()
    engine.warm_async()
    threading.Thread(target=_maintenance, name="cache-prune", daemon=True).start()
    # Search indexing is a background nicety: the reader must be usable before
    # the first chunk is written, so this only wakes a worker after startup.
    search.start_background(delay=2.0)
    if access.public():
        print("Rhapsode is available on the network:")
        for line in netinfo.announce_lines(config.PORT):
            print(line)
        print(f"  token file: {config.HOME / 'access_token'}", flush=True)
    yield
    # uvicorn is stopping: stop the painter and drop the voice model here, so the
    # VRAM is free the moment the app looks closed rather than whenever the
    # interpreter gets around to it.
    lifecycle.release("server stopped")


app = FastAPI(title="Rhapsode", docs_url=None, redoc_url=None, lifespan=_lifespan)
app.include_router(film_router)
app.include_router(search_router)
app.include_router(system_router)
app.include_router(models_router)
app.include_router(speech_router)
app.include_router(export_api.router)
app.include_router(librarian_router)
app.include_router(notes_router)
app.include_router(library_router)

# Network exposure. Loopback requests (the desktop window, Quick Read) are always
# allowed; other devices must present the token once.
# Export lives in export_api; these names stay importable from server.
JOBS = export_api.JOBS
export_name = export_api.export_name
export_file = export_api.export_file
export_status = export_api.export_status

# None means "ask access at request time"; tests set these to pin a mode.
PUBLIC: bool | None = None
TOKEN: str | None = None


def _is_local(request: Request) -> bool:
    return access.is_local(request)


def _local_host_ok(request: Request) -> bool:
    return access.local_host_ok(request)


def _matches(value: str, expected: str) -> bool:
    return access.matches(value, expected)


@app.middleware("http")
async def access_guard(request: Request, call_next):
    if request.method not in {"GET", "HEAD", "OPTIONS"} and not access.same_origin(request):
        return JSONResponse({"detail": "Refused: this request came from another site."},
                            status_code=403)
    local = _is_local(request)
    if local and not _local_host_ok(request):
        return JSONResponse({"detail": "Unexpected host header."}, status_code=403)
    public = access.public() if PUBLIC is None else PUBLIC
    if not public or local:
        return await call_next(request)

    token = access.token() if TOKEN is None else TOKEN
    if _matches(request.cookies.get("murmur_token", ""), token):
        return await call_next(request)

    supplied = request.query_params.get("token", "")
    if _matches(supplied, token):
        response = RedirectResponse(url=request.url.path or "/", status_code=303)
        response.set_cookie(
            "murmur_token",
            token,
            max_age=60 * 60 * 24 * 365,
            httponly=True,
            samesite="lax",
        )
        return response

    return JSONResponse(
        {"detail": "Rhapsode is private. Open the link containing ?token=… to continue."},
        status_code=401,
    )


# Answers, proposals waiting for approval, notes and glossaries carry book text and the
# reader's own words: never kept in the browser's disk cache.
_PRIVATE_API = ("/api/librarian", "/api/notes", "/api/cards", "/api/glossaries")


@app.middleware("http")
async def api_headers(request: Request, call_next):
    """Headers for every API response, refusals included (registered after access_guard,
    so it wraps it). The page itself sets its own, stricter set in `index`."""
    response = await call_next(request)
    path = request.url.path
    if path.startswith("/api/"):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        if path.startswith(_PRIVATE_API):
            response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def _validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
    """422s without the submitted values. FastAPI's default puts each bad field's input in
    the response, which echoed an API key pasted twice into the Librarian's key field."""
    detail = [{key: value for key, value in error.items() if key not in {"input", "ctx", "url"}}
              for error in exc.errors()]
    return JSONResponse({"detail": detail}, status_code=422)


# ---------------------------------------------------------------- startup
def _maintenance() -> None:
    export_api._prune_exports()
    prune_cache()


# ---------------------------------------------------------------- static
class RevalidatingStaticFiles(StaticFiles):
    """Serve assets that a browser must revalidate before using.

    Without a Cache-Control header the browser applies its own freshness
    heuristic to `/assets/*`, and a module it already holds will be run again
    after a reload - so an updated `app.js` or view stays invisible to a source
    install long after the file on disk changed (this cost a round of
    "the fix is not there" during 0.3.0-beta). A local file answers a
    conditional request with 304 in well under a millisecond, so revalidating
    every load is the cheaper mistake.
    """

    async def get_response(self, path: str, scope):  # type: ignore[override]
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount(
    "/assets",
    RevalidatingStaticFiles(directory=str(config.WEB_DIR)),
    name="assets",
)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(
        config.WEB_DIR / "index.html",
        headers={
            "Cache-Control": "no-cache",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": (
                "default-src 'self'; script-src 'self'; "
                "style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data: blob:; media-src 'self' blob:; "
                "connect-src 'self'; frame-src 'self'; "
                "object-src 'none'; base-uri 'none'; form-action 'self'; "
                "frame-ancestors 'none'"
            ),
        },
    )


@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)  # a 204 carries no body

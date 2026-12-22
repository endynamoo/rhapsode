"""System routes: health, quit, network, voices, fonts and settings.

The model routes live in models_api and the speech routes in speech_api; this module
describes and configures the server itself.
"""
from __future__ import annotations

import os
import threading

from fastapi import APIRouter, HTTPException, Request, Response

from . import (
    access,
    bootstrap,
    config,
    fonts,
    imaging,
    langs,
    lifecycle,
    netinfo,
    ocr,
    polish,
    store,
    translate,
)
from .backends import detect
from .engine import cache_stats, clip_cache_stats, engine, prune_cache
from .voices import DEFAULT_VOICE, VOICES, voice_groups

router = APIRouter()


@router.post("/api/quit")
def quit_app(request: Request) -> dict:
    """Stop Rhapsode and give the models back.

    Needed by browser mode, which has no window to close: without it, closing the tab
    left the server, the voice model and (if Cinema had been opened) the painter
    running until the machine was restarted. Loopback only - a device on the network
    can never stop the app.
    """
    if not access.is_local(request) or not access.local_host_ok(request):
        raise HTTPException(
            status_code=403, detail="Rhapsode can only be quit from this computer."
        )
    threading.Thread(target=lifecycle.quit_process, kwargs={"reason": "quit button"},
                     name="quit", daemon=True).start()
    return {"quitting": True}


@router.get("/api/health")
def health() -> dict:
    engine.recheck()
    return {
        "ok": True,
        "modelReady": engine.ready,
        "modelError": engine.last_error,
        # Why the weights cannot be used, and what a repair is doing: a truncated
        # file used to be invisible until ONNX Runtime threw.
        "modelProblem": config.voice_model_problem(),
        "modelDownload": bootstrap.state(),
        # The licence text beside the weights (S9): a link for Settings, and "missing"
        # when the weights are on disk without it.
        "modelLicence": bootstrap.licence_state(),
        # A stranger's install has no weights. The UI uses this to prepare the voice before
        # offering a play button; MURMUR_FIRST_RUN=0 keeps the old behaviour (tests, and
        # anybody who would rather meet it in Settings).
        "firstRun": {
            # "Are the weights on disk" - engine.ready only means "loaded into memory", and
            # is false on a healthy install until the first sentence is spoken.
            "needed": bool(config.voice_model_problem()),
            "auto": os.environ.get("MURMUR_FIRST_RUN", "1") != "0",
        },
        "voices": len(VOICES),
        "ocr": ocr.available(),
        "ocrBackend": ocr.backend_name(),
        # MP3 export falls back to WAV and chapter films need it, so say whether this machine
        # has one instead of letting the failure surface only when someone presses Export.
        "ffmpeg": bool(config.find_tool("ffmpeg")),
        "translate": translate.translator.available(),
        # Which voices can actually be spoken here, and why not when they cannot.
        "languages": {code: langs.support(code) for code in langs.SPECIAL},
        "profile": {
            "name": config.PROFILE.get("profile"),
            # Set once, on the start after a saved profile this build could not honour:
            # the UI can say "still images were off because of an old CPU profile".
            "reconciled": dict(__import__("murmur.profile", fromlist=["RECONCILED"]).RECONCILED),
            "summary": __import__("murmur.profile", fromlist=["describe"]).describe(config.PROFILE),
        },
        "polish": polish.status(),
        "painter": imaging.painter_info(),
        "caches": {
            "clips": {**cache_stats(), "hot": clip_cache_stats()},
            "translations": store._translations.stats(),
        },
        "platform": detect.snapshot(),
        "cache": cache_stats(),
    }



# ---------------------------------------------------------------- network and settings
@router.get("/api/network")
def network_info(request: Request, response: Response) -> dict:
    """Connection details, including the token — only for local callers."""
    if not access.is_local(request):
        raise HTTPException(status_code=403, detail="Local access only")
    response.headers["Cache-Control"] = "no-store"
    settings = store.get_settings()
    urls = access.access_urls()
    if not access.public():
        # Avoid advertising LAN/Tailscale addresses while remote access is off.
        urls = [item for item in urls if item["label"] == netinfo.LOCAL_LABEL]
    return {
        "enabled": access.public(),
        "host": config.HOST,
        "port": config.PORT,
        "token": access.token(),
        "remoteAccess": bool(settings.get("remoteAccess")),
        "tailscale": netinfo.tailscale_state(),
        "urls": urls,
    }


@router.get("/api/voices")
def voices() -> dict:
    return {"groups": voice_groups(), "default": DEFAULT_VOICE}


@router.get("/api/fonts")
def font_list() -> dict:
    """Font families installed on this machine (cached for a week)."""
    return {"fonts": fonts.system_fonts()}


@router.get("/api/settings")
def read_settings() -> dict:
    return store.get_settings()


#: Settings that reconfigure the machine rather than the reading: only this machine
#: may change them, even with the remote token.
LOCAL_ONLY_SETTINGS = frozenset({"remoteAccess", "translateUrl", "translateModel",
                                 "translateVariant",
                                 # Sending book passages to a cloud provider is this
                                 # computer's owner's decision, not a remote device's.
                                 "librarianProvider", "librarianCloudConsent",
                                 # Turning the Librarian on can spend the owner's cloud credit.
                                 "librarianEnabled"})


@router.put("/api/settings")
def write_settings(patch: dict, request: Request) -> dict:
    if not access.is_local(request) and LOCAL_ONLY_SETTINGS & set(patch):
        raise HTTPException(status_code=403,
                            detail="That setting can only be changed on this computer.")
    before = store.get_settings()
    after = store.set_settings(patch)
    # A proposal waiting for approval was made under the old setup (on, this model, this
    # consent). If any of that changes, it is dropped rather than approved later.
    if any(before.get(key) != after.get(key) for key in _LIBRARIAN_SETUP):
        try:
            from .librarian import agent
        except ImportError:       # the Librarian's optional requirements are not installed
            pass
        else:
            agent.decline_all()
    return after


_LIBRARIAN_SETUP = ("librarianEnabled", "librarianProvider", "librarianCloudConsent")


@router.post("/api/cache/prune")
def prune() -> dict:
    removed = prune_cache()
    return {"removed": removed, **cache_stats()}

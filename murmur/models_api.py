"""Model routes: the translation server and model, the voice weights, the stills
engine, ffmpeg and the engine profile.

Everything here downloads, installs or reconfigures something on this machine, which
is why these routes are limited to this machine (deps.require_local).
"""
from __future__ import annotations


from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from . import (
    deps,
    bootstrap,
    config,
    enginesetup,
    ffmpeg,
    imaging,
    licences,
    localmt,
    store,
    translate,
)

# Status reads are allowed from any device with the token; every download, install
# or reconfiguration is refused unless it comes from this machine.
router = APIRouter(dependencies=[Depends(deps.require_local_for_changes)])


class TranslateIn(BaseModel):
    url: str | None = None


class TranslateModelIn(BaseModel):
    variant: str | None = None
    download: bool = False
    stop: bool = False


@router.post("/api/translate/model", status_code=202)
def translation_model(payload: TranslateModelIn | None = None) -> dict:
    """Fetch the on-device translator (llama.cpp + a GGUF model), or report its state.

    A reader should not have to install a model server to hear a foreign book. This is the
    one call that fetches what that needs - the runtime, the weights and the model's
    licence - and it is only made when someone asked (the first-run checkbox, or Settings).
    """
    data = payload or TranslateModelIn()
    if data.stop:
        localmt.stop()
        return localmt.status()
    if data.variant:
        try:
            store.set_settings({"translateVariant": data.variant})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if data.download:
        try:
            localmt.start_download(data.variant)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return localmt.status()


@router.get("/api/translate")
def translate_status(probe: bool = False) -> dict:
    """What translation can do here: which endpoint, whether it answers, what it offers.

    `?probe=1` scans the usual local ports instead of trusting the discovery cache.
    """
    return translate.translator.status(probe=probe)


@router.post("/api/translate")
def connect_translation(payload: TranslateIn) -> dict:
    """Save the endpoint the reader picked, after checking that it actually answers.

    Storing an address that does not work is how a reader ends up with a promise the app
    cannot keep, so the check happens here rather than at the first foreign sentence.
    """
    url = (payload.url or "").strip()
    if not url:
        store.set_settings({"translateUrl": "", "translateModel": ""})
        translate.reset_discovery()
        return translate.translator.status(probe=True)
    checked = translate.check_url(url)
    if not checked["ok"]:
        raise HTTPException(status_code=400, detail=checked["reason"])
    # The model is saved with the URL: Ollama refuses an unknown model name, and the
    # default "local-model" is only a placeholder llama-server happens to accept.
    store.set_settings({"translateUrl": checked["url"], "translateModel": checked["model"]})
    translate.reset_discovery()
    status = translate.translator.status(probe=True)
    status["connected"] = {"url": checked["url"], "model": checked["model"]}
    return status


@router.get("/api/voice-model")
def voice_model_status() -> dict:
    """Cheap poll for the first-run screen: is the voice ready, and how far is the download.

    `/api/health` answers a dozen subsystems and re-checks the engine; a progress bar that
    polls once a second should not do that.
    """
    return {"ready": config.voice_model_ready(), "state": bootstrap.state(),
            "licence": bootstrap.licence_state()}


@router.post("/api/voice-model", status_code=202)
def repair_voice_model() -> dict:
    """Download the voice weights again, in the background.

    Reached from the error that names the cause: a truncated or placeholder
    `kokoro-v1.0.onnx` used to leave an install broken with no way back short of
    hand-deleting files. Weights that are fine but have no licence beside them fetch just
    the licence.
    """
    if config.voice_model_ready() and bootstrap.licence_ready():
        return {"started": False, "state": bootstrap.state()}
    try:
        state = bootstrap.start_download()
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"started": True, "state": state}



# ---------------------------------------------------------------- engine profile
class EngineProfileIn(BaseModel):
    profile: str
    precision: str | None = None
    text_device: str | None = None
    reserve_mib: int | None = None
    quality: str | None = None
    polish: bool | None = None


def _engine_state() -> dict:
    from . import profile as engine_profile


    active = config.PROFILE
    return {
        "profile": active.get("profile"),
        "summary": engine_profile.describe(active),
        "reconciled": dict(engine_profile.RECONCILED),
        "settings": {
            key: active.get(key)
            for key in ("precision", "text_device", "reserve_mib", "quality", "polish")
        },
        "profiles": [
            {
                "name": name,
                "why": preset.get("why", ""),
                "precision": preset.get("precision"),
                "text_device": preset.get("text_device"),
                "quality": preset.get("quality"),
                "polish": preset.get("polish"),
            }
            for name, preset in engine_profile.PROFILES.items()
        ],
        "painter": imaging.painter_info(),
        "setup": enginesetup.status(),
    }


@router.get("/api/engine")
def read_engine() -> dict:
    """Which profile is active, what it means, and what the painter is doing."""
    return _engine_state()


@router.post("/api/engine/setup", status_code=202)
def setup_engine() -> dict:
    """Install the stills engine now, from inside the app.

    Runs the same script the installer's optional task runs: torch for this card's vendor,
    diffusers, the q4 transformer, the text encoder, then the profile. Only started when
    someone asked (the first-run card or Settings), and never on a machine with no GPU
    profile - a placeholder is the correct answer there, not a 16 GB download.
    """
    active = config.PROFILE or {}
    if active.get("profile") in {None, "", "cpu"}:
        raise HTTPException(
            status_code=400,
            detail="This machine has no usable GPU for stills; the placeholder painter is "
                   "what Cinema uses here (CPU painting is planned for 0.4).",
        )
    return enginesetup.start()


@router.get("/api/licences/{key}", response_class=PlainTextResponse)
def licence_text(key: str) -> PlainTextResponse:
    """The licence text delivered beside a download - what each card's licence link opens.

    Only the delivered copy is served, and only when it is the pinned text: a link never
    shows a file the app could not verify. A missing one answers 404 with the pinned
    source, so the reader still learns where the terms are.
    """
    resolved = licences.resolve(key)
    if resolved is None:
        raise HTTPException(status_code=404, detail=f"no licence called {key!r}")
    path, spec = resolved
    present = licences.verified(spec, path) if spec is not None else path.is_file()
    if not present:
        where = f" Its text is at {spec.url}" if spec is not None else ""
        raise HTTPException(
            status_code=404,
            detail=f"The licence for {key} has not been downloaded to this computer.{where}",
        )
    return PlainTextResponse(path.read_text(encoding="utf-8", errors="replace"))


@router.get("/api/ffmpeg")
def ffmpeg_status() -> dict:
    """Whether this machine can cut MP3 exports and chapter films, and what it is using."""
    return ffmpeg.state()


@router.post("/api/ffmpeg", status_code=202)
def ffmpeg_download() -> dict:
    """Fetch the pinned GPL ffmpeg build into the data directory.

    gyan.dev's release essentials build: libmp3lame for the MP3 export, libass for the
    burned-in subtitles, libx264 for the H.264 chapter film. Its licence travels with it
    (licenses/SOURCES.md carries the offer and the source commit).
    """
    return ffmpeg.start_download()


@router.post("/api/engine/profile")
def write_engine_profile(payload: EngineProfileIn) -> dict:
    """Switch profile: save it, seed the reading defaults, restart the painter."""
    from . import profile as engine_profile

    if payload.profile not in engine_profile.PROFILES:
        raise HTTPException(status_code=400, detail=f"unknown profile {payload.profile}")
    engine_profile.activate(
        config.HOME,
        payload.profile,
        precision=payload.precision,
        text_device=payload.text_device,
        reserve_mib=payload.reserve_mib,
        quality=payload.quality,
        polish=payload.polish,
    )
    imaging.restart_painter()
    return _engine_state()


@router.post("/api/engine/restart")
def restart_engine() -> dict:
    """Drop the resident painter so the next still reloads the active profile."""
    return {"painter": imaging.restart_painter()}

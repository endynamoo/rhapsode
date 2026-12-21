"""Audio export: render a book to one audio file in the background, then hand it over.

Moved out of server.py, which is now the app factory, the access guard and the
static mounts.
"""
from __future__ import annotations


import re
import threading
import time
import uuid
from pathlib import Path

import numpy as np
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from . import config, jobs, proc, speak, store
from .engine import engine
from .voices import DEFAULT_VOICE


router = APIRouter()


def _prune_exports(max_age_days: int = 7) -> int:
    """Remove finished export files that were never downloaded."""
    cutoff = time.time() - max_age_days * 86400
    removed = 0
    for path in config.EXPORT_DIR.glob("*"):
        try:
            if path.is_file() and path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except OSError:
            pass
    return removed



# ---------------------------------------------------------------- export
JOBS: dict[str, dict] = {}
_EXPORT_LOCK = threading.Lock()


def _export_worker(job_id: str, doc: dict, voice: str) -> None:
    job = JOBS[job_id]
    if job.get("cancelled"):
        # Cancelled while it waited behind another export: never start it.
        job["state"] = "cancelled"
        return
    job["state"] = "running"
    units = doc["units"]
    job["total"] = len(units)
    try:
        import soundfile as sf

        settings = store.get_settings()
        translate_on = bool(settings.get("translateToVoice", True))
        pieces: list[np.ndarray] = []
        sample_rate = config.SAMPLE_RATE
        for index, unit in enumerate(units):
            if job.get("cancelled"):
                job["state"] = "cancelled"
                return
            prepared = speak.prepare(unit, voice, translate_on)
            meta = engine.synthesize(prepared["text"], voice)
            data, sample_rate = sf.read(meta["path"], dtype="float32")
            pieces.append(np.asarray(data))
            job["done"] = index + 1
            if job.get("cancelled"):
                job["state"] = "cancelled"
                return
        audio = np.concatenate(pieces) if pieces else np.zeros(1, dtype="float32")
        wav_path = config.EXPORT_DIR / f"{job_id}.wav"
        mp3_path = config.EXPORT_DIR / f"{job_id}.mp3"
        sf.write(wav_path, audio, sample_rate, subtype="PCM_16")

        ffmpeg = config.find_tool("ffmpeg")
        if ffmpeg:
            proc.run(
                [ffmpeg, "-y", "-loglevel", "error", "-i", str(wav_path),
                 "-codec:a", "libmp3lame", "-q:a", "4", str(mp3_path)],
                check=True,
            )
            wav_path.unlink(missing_ok=True)
            job["file"] = str(mp3_path)
            job["mime"] = "audio/mpeg"
            job["ext"] = "mp3"
        else:
            job["file"] = str(wav_path)
            job["mime"] = "audio/wav"
            job["ext"] = "wav"
        job["state"] = "done"
    except Exception as exc:  # pragma: no cover
        job["state"] = "error"
        job["error"] = str(exc)


@router.get("/api/export/format")
def export_format() -> dict:
    """What an export will actually be written as, before any audio exists.

    Without ffmpeg the worker writes a WAV. The UI hardcoded `.mp3`, so a machine
    without ffmpeg put WAV bytes behind an .mp3 name in the save dialog.
    """
    ext = "mp3" if config.find_tool("ffmpeg") else "wav"
    return {"ext": ext, "mime": "audio/mpeg" if ext == "mp3" else "audio/wav"}


@router.post("/api/docs/{doc_id}/export")
def start_export(doc_id: str, payload: dict | None = None) -> dict:
    doc = store.get_doc(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    voice = (payload or {}).get("voice") or doc.get("voice") or DEFAULT_VOICE
    job_id = uuid.uuid4().hex[:12]
    ext = "mp3" if config.find_tool("ffmpeg") else "wav"
    jobs.prune(JOBS)
    JOBS[job_id] = {
        "id": job_id,
        "state": "queued",
        "created": time.time(),
        "done": 0,
        "total": len(doc["units"]),
        "title": doc["title"],
        "docId": doc_id,
        "ext": ext,
        "suggestedName": export_name({"title": doc["title"], "ext": ext}),
    }
    def _run() -> None:
        _EXPORT_LOCK.acquire()
        try:
            _export_worker(job_id, doc, voice)
        finally:
            _EXPORT_LOCK.release()

    threading.Thread(target=_run, daemon=True).start()
    return dict(JOBS[job_id])


@router.get("/api/export/{job_id}")
def export_status(job_id: str) -> dict:
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Export not found")
    # A copy: the worker adds keys (file, mime, error) while the response is encoded,
    # and iterating the live dict then raises "dictionary changed size".
    return dict(job)


def export_name(job: dict) -> str:
    """The filename an export should be saved as, built from the book's title."""
    safe = re.sub(r"[^\w\s-]", "", job.get("title", "murmur"))[:80].strip() or "murmur"
    return f"{safe}.{job.get('ext', 'mp3')}"


@router.get("/api/export/{job_id}/file")
def export_file(job_id: str, consume: bool = False):
    """Serve the finished audio.

    `consume=1` is sent by a client that has already put the bytes where the
    reader asked for them: the copy under the data directory is then removed, so an
    export does not quietly leave a second file on disk.
    """
    job = JOBS.get(job_id)
    if not job or job.get("state") != "done":
        raise HTTPException(status_code=404, detail="Export is not ready")
    path = Path(job["file"])
    if not path.exists():
        raise HTTPException(status_code=404)
    response = FileResponse(
        path, media_type=job.get("mime", "audio/mpeg"), filename=export_name(job)
    )
    if consume:
        def _drop() -> None:
            try:
                path.unlink(missing_ok=True)
            finally:
                job["consumed"] = True

        response.background = BackgroundTask(_drop)
    return response


@router.delete("/api/export/{job_id}")
def cancel_export(job_id: str) -> dict:
    job = JOBS.get(job_id)
    if job:
        job["cancelled"] = True
    return {"ok": True}

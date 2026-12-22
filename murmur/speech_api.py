"""Speech routes: synthesis, audio files, the event stream, quick read and the
clipboard reader.
"""
from __future__ import annotations

import asyncio
import json
import re
import sys

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from . import (
    config,
    events,
    extract,
    ocr,
    search,
    speak,
    store,
)
from .engine import engine
from .voices import DEFAULT_VOICE, VOICES

router = APIRouter()


class TTSIn(BaseModel):
    text: str
    voice: str = DEFAULT_VOICE



# ---------------------------------------------------------------- speech
@router.post("/api/tts")
def synthesize(payload: TTSIn) -> dict:
    voice = payload.voice if payload.voice in VOICES else DEFAULT_VOICE
    settings = store.get_settings()
    prepared = speak.prepare(
        payload.text,
        voice,
        bool(settings.get("translateToVoice", True)),
    )
    try:
        meta = engine.synthesize(prepared["text"], voice)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # pragma: no cover
        raise HTTPException(status_code=500, detail=f"Speech synthesis failed: {exc}") from exc
    return {
        "key": meta["key"],
        "url": f"/api/audio/{meta['key']}.wav",
        "duration": meta["duration"],
        "sampleRate": meta["sample_rate"],
        "words": meta["words"],
        "spoken": prepared["text"],
        "translated": prepared["translated"],
        "sourceLang": prepared["source"],
        "targetLang": prepared["target"],
        "translateError": prepared["error"],
    }


@router.get("/api/audio/{name}")
def audio(name: str, request: Request):
    if not re.fullmatch(r"[0-9a-f]{8,40}\.wav", name):
        raise HTTPException(status_code=404)
    path = config.CACHE_DIR / name
    if not path.exists():
        raise HTTPException(status_code=404, detail="Audio not found")

    size = path.stat().st_size
    range_header = request.headers.get("range")
    base_headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "public, max-age=31536000, immutable",
    }

    if not range_header:
        return FileResponse(path, media_type="audio/wav", headers=base_headers)

    match = re.match(r"bytes=(\d*)-(\d*)", range_header)
    if not match:
        raise HTTPException(status_code=416, headers={"Content-Range": f"bytes */{size}"})
    if match.group(1):
        start = int(match.group(1))
        end = int(match.group(2)) if match.group(2) else size - 1
    else:
        # `bytes=-500` asks for the LAST 500 bytes. An empty start used to become 0, so
        # the client got the first 501 bytes - a different part of the file, silently.
        suffix = int(match.group(2) or 0)
        if suffix <= 0:
            raise HTTPException(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        start = max(0, size - suffix)
        end = size - 1
    end = min(end, size - 1)
    if start > end or start >= size:
        raise HTTPException(status_code=416, headers={"Content-Range": f"bytes */{size}"})

    length = end - start + 1

    def stream():
        with open(path, "rb") as handle:
            handle.seek(start)
            remaining = length
            while remaining > 0:
                chunk = handle.read(min(64 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    headers = {
        **base_headers,
        "Content-Range": f"bytes {start}-{end}/{size}",
        "Content-Length": str(length),
    }
    return StreamingResponse(stream(), status_code=206, media_type="audio/wav", headers=headers)


# ---------------------------------------------------------------- event bus
# The bus itself lives in murmur.events (thread-safe); `broadcast` stays importable here.
broadcast = events.broadcast


@router.get("/api/events")
async def event_stream():
    """Server-sent events so an open tab can pick up quick-read requests.

    Not named `events`: that would hide the `events` module this function subscribes to,
    and every connection failed with AttributeError (found in an end-to-end run).
    """
    queue = events.subscribe()

    async def stream():
        try:
            yield ": connected\n\n"
            while True:
                try:
                    message = await asyncio.wait_for(queue.get(), timeout=20)
                    yield f"data: {json.dumps(message)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            events.unsubscribe(queue)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


# ---------------------------------------------------------------- clipboard and quick read
async def _quick_read_body(request: Request) -> bytes:
    """Read the body on the loop (cheap), refusing it past the cap before it is kept."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > QUICK_READ_MAX_BYTES:
        raise HTTPException(status_code=413, detail="That text is too long for a quick read.")
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > QUICK_READ_MAX_BYTES:
            raise HTTPException(status_code=413,
                                detail="That text is too long for a quick read.")
        chunks.append(chunk)
    return b"".join(chunks)


#: Quick read is pasted or shared text. A body past this is refused rather than parsed.
QUICK_READ_MAX_BYTES = 5_000_000


@router.post("/api/quick-read")
def quick_read(body: bytes = Depends(_quick_read_body)) -> dict:
    """A plain `def`, so FastAPI runs it in its thread pool: splitting and saving the
    text is synchronous SQLite work that must not hold the loop streaming the audio."""
    raw = body.decode("utf-8", errors="replace").strip()
    if not raw:
        raise HTTPException(status_code=400, detail="No text was provided.")
    lines = [line for line in raw.splitlines() if line.strip()]
    first = re.sub(r"\s+", " ", lines[0])[:70] if lines else "Quick read"
    title = first or "Quick read"
    if len(raw) > 80:
        title += "…"
    try:
        doc = store.create_doc(title, raw, kind="quick")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    search.note_document(doc["id"])
    return {"id": doc["id"], "delivered": broadcast({"type": "quick", "id": doc["id"]})}


def _ocr_advice() -> str:
    """What to install here. Tesseract is the Linux answer, not the Windows one."""
    if sys.platform.startswith("win"):
        return (
            "OCR is unavailable: Windows needs the OCR language pack and the winsdk "
            "binding. Add a language in Settings > Time & language, then restart Rhapsode."
        )
    if sys.platform == "darwin":
        return "OCR is unavailable: install pyobjc-framework-Vision (uv pip install pyobjc-framework-Vision)."
    return "OCR is unavailable: install Tesseract (apt install tesseract-ocr)."


@router.post("/api/ocr-clipboard")
def ocr_clipboard() -> dict:
    """OCR the image on the clipboard and queue it for reading.

    A plain `def`, so FastAPI runs it in its thread pool: recognising a screenshot
    takes seconds and must not hold the event loop that streams the audio.
    """
    if not ocr.available():
        raise HTTPException(status_code=503, detail=_ocr_advice())
    data = ocr.clipboard_image()
    if not data:
        raise HTTPException(status_code=400, detail="There is no image on the clipboard.")
    try:
        raw = ocr.recognize_bytes(data)
    except ocr.OCRUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    text = extract.clean_ocr(raw)
    if not text.strip():
        raise HTTPException(status_code=400, detail="No readable text was found in that image.")

    first = next(
        (re.sub(r"\s+", " ", line).strip() for line in raw.splitlines() if line.strip()), ""
    )
    title = f"Screenshot — {first[:50]}…" if first else "Screenshot"
    try:
        doc = store.create_doc(title[:120], text, kind="ocr")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    search.note_document(doc["id"])
    return {
        "id": doc["id"],
        "chars": len(text),
        "delivered": broadcast({"type": "quick", "id": doc["id"]}),
    }

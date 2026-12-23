"""Shared film/engine HTTP API.

The same router is mounted by the Rhapsode server and by the standalone
Murmur engine sidecar, so both expose an identical contract.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import export_api, film, imaging, store
from .voices import DEFAULT_VOICE, VOICES

router = APIRouter()


class FilmSceneIn(BaseModel):
    doc: str
    chapter: int = 0
    index: int = 0
    count: int = 10


class FilmCancelIn(BaseModel):
    doc: str


class FilmRegenerateIn(BaseModel):
    doc: str
    chapter: int = 0
    index: int = 0
    mode: str = "whole"
    rect: list[float] | None = None
    prompt: str = ""
    seed: int | None = None


def _document(doc_id: str) -> dict:
    document = store.get_doc(doc_id)
    if not document:
        raise HTTPException(status_code=404, detail="Document not found")
    return document


def _chapter(document: dict, chapter: int) -> int:
    return max(0, min(int(chapter), film.chapter_count(document) - 1))


def _url(doc_id: str, chapter: int, index: int, path: Path) -> str:
    return (
        f"/api/film/image/{doc_id}/{chapter}/{index}.png"
        f"?v={int(path.stat().st_mtime)}"
    )


@router.get("/api/film/plan")
def film_plan(doc: str, chapter: int = 0) -> dict:
    document = _document(doc)
    chapter = _chapter(document, chapter)
    scenes = film.plan_chapter(document, chapter)
    model = film.film_model()[0]
    if any(
        not film.still_final(film.scene_image_path(document["id"], chapter, scene.index, model), model)
        for scene in scenes
    ):
        # The plan is asked for before a scene is clicked, so this is where the
        # twenty-second load can happen without anybody waiting for it.
        try:
            film.warm_engine()
        except Exception as exc:  # noqa: BLE001 - warming never fails a plan
            # The scene itself reports a painter problem when it is painted; this only
            # leaves a trace of why the early warm-up did not happen.
            print(f"Stills engine warm-up skipped: {exc}", file=sys.stderr)
    return {
        "doc": document["id"],
        "chapter": chapter,
        "chapters": film.chapter_count(document),
        "scenes": [scene.public() for scene in scenes],
        "progress": film.painter.status(document, chapter, scenes),
        "activity": film.scene_activity(document, chapter, scenes),
    }


@router.get("/api/film/activity")
def film_activity(doc: str | None = None, chapter: int = 0) -> dict:
    """What the stills engine is doing, for any surface that needs to say so.

    Without a document this is the raw painter state (Settings); with one the
    counts are the chapter's own, so Cinema and the queue cannot disagree.
    """
    if not doc:
        return film.activity.snapshot()
    document = _document(doc)
    chapter = _chapter(document, chapter)
    return film.scene_activity(document, chapter, film.plan_chapter(document, chapter))


@router.get("/api/film/images")
def film_images(doc: str, chapter: int = 0) -> dict:
    document = _document(doc)
    chapter = _chapter(document, chapter)
    scenes = film.plan_chapter(document, chapter)
    model = film.film_model()[0]
    images = []
    for scene in scenes:
        path = film.scene_image_path(document["id"], chapter, scene.index, model)
        images.append(
            {
                "index": scene.index,
                "first": scene.units[0] if scene.units else 0,
                "last": scene.units[-1] if scene.units else 0,
                "text": scene.text[:160],
                "url": _url(document["id"], chapter, scene.index, path) if film.still_delivered(path) else None,
            }
        )
    return {"doc": document["id"], "chapter": chapter, "images": images}


@router.post("/api/film/scene")
def film_scene(payload: FilmSceneIn) -> dict:
    document = _document(payload.doc)
    chapter = _chapter(document, payload.chapter)
    scenes = film.plan_chapter(document, chapter)
    if payload.index < 0 or payload.index >= len(scenes):
        raise HTTPException(status_code=404, detail="Scene out of range")

    scene = scenes[payload.index]
    path = film.scene_image_path(document["id"], chapter, scene.index)
    if not film.still_delivered(path):
        film.painter.enqueue(document, chapter, [scene])
        return {
            "ready": False,
            "index": scene.index,
            "progress": film.painter.status(document, chapter, scenes),
            "activity": film.scene_activity(document, chapter, scenes),
        }

    return {
        "ready": True,
        "url": _url(document["id"], chapter, scene.index, path),
        "index": scene.index,
        "duration": round(scene.duration, 2),
        "backend": imaging.image_gen.backend(film.film_model()[0]).name,
        "model": film.film_model()[0],
        "placeholder": film.placeholder_path(path).exists(),
        "activity": film.scene_activity(document, chapter, scenes),
    }


@router.post("/api/film/scene/regenerate")
def film_regenerate(payload: FilmRegenerateIn) -> dict:
    document = _document(payload.doc)
    chapter = _chapter(document, payload.chapter)
    scenes = film.plan_chapter(document, chapter)
    if payload.index < 0 or payload.index >= len(scenes):
        raise HTTPException(status_code=404, detail="Scene out of range")
    try:
        path = film.regenerate_scene(
            document, chapter, payload.index,
            mode="region" if payload.mode == "region" else "whole",
            rect=payload.rect, prompt=payload.prompt, seed=payload.seed,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - the painter's reason, not a bare 500
        # The still the reader had is restored by regenerate_scene; say why the new
        # one is not there (out of memory, engine stopped, timed out).
        reason = str(exc).strip()[:300] or exc.__class__.__name__
        raise HTTPException(
            status_code=503, detail=f"The scene could not be repainted: {reason}"
        ) from exc
    return {
        "ready": True,
        "index": payload.index,
        "url": _url(document["id"], chapter, payload.index, path),
        "mode": "region" if payload.mode == "region" else "whole",
    }


@router.post("/api/film/prefetch")
def film_prefetch(payload: FilmSceneIn) -> dict:
    document = _document(payload.doc)
    chapter = _chapter(document, payload.chapter)
    scenes = film.plan_chapter(document, chapter)
    count = payload.count
    if film.lean():
        # Ten scenes ahead is seconds of GPU work and most of an hour on the CPU: paint
        # the scene on screen and the next one, so the queue never outruns the reader.
        count = max(1, min(int(count or 2), 2))
    queued = film.painter.retarget(
        document, chapter, scenes,
        start=payload.index, count=count,
    )
    return {
        "queued": queued,
        "progress": film.painter.status(document, chapter, scenes),
    }


@router.post("/api/film/scene/cancel")
def film_scene_cancel(payload: FilmCancelIn) -> dict:
    """Cancel in Cinema: drop this book's queued scenes and stop the still in hand.

    The still being painted stops within a block or two of the model, not at the end
    of its step - on the CPU a step is a minute or more (issue #81).
    """
    result = film.painter.cancel(payload.doc)
    return {**result, "activity": film.activity.snapshot()}


@router.get("/api/film/progress")
def film_progress(doc: str, chapter: int = 0) -> dict:
    document = _document(doc)
    chapter = _chapter(document, chapter)
    scenes = film.plan_chapter(document, chapter)
    return film.painter.status(document, chapter, scenes)


@router.get("/api/film/image/{doc_id}/{chapter}/{index}.png")
def film_image(doc_id: str, chapter: int, index: int):
    # The document id is a 12-character hex string the store generated. It is joined into
    # a path below, so anything else (`..\..\windows`, an absolute path) must be refused
    # before that happens - and the document must actually exist.
    if not re.fullmatch(r"[0-9a-f]{12}", doc_id) or not store.get_doc(doc_id):
        raise HTTPException(status_code=404, detail="Document not found")
    path = film.scene_image_path(doc_id, chapter, index)
    # A placeholder prompt card is a delivered scene: serving it is what lets
    # the reader see why the stills are missing instead of watching a spinner.
    if not film.still_delivered(path):
        raise HTTPException(status_code=404, detail="Scene image not rendered yet")
    return FileResponse(
        path,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.post("/api/docs/{doc_id}/film")
def start_film(doc_id: str, payload: dict | None = None) -> dict:
    document = _document(doc_id)
    data = payload or {}
    chapter = int(data.get("chapter", 0))
    voice = data.get("voice") or document.get("voice") or DEFAULT_VOICE
    if voice not in VOICES:
        voice = DEFAULT_VOICE
    return film.start_job(document, chapter, voice, auto=bool(data.get("auto")))


@router.post("/api/film/stop-auto")
def stop_auto_films() -> dict:
    """Drain queued auto jobs; the running chapter is left to its own Cancel."""
    return {"stopped": film.stop_auto()}


@router.get("/api/film/{job_id}")
def film_status(job_id: str) -> dict:
    job = film.JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Film job not found")
    return dict(job)  # the worker mutates the live one while it is encoded


@router.get("/api/film/{job_id}/video")
def film_video(job_id: str):
    job = film.JOBS.get(job_id)
    if not job or job.get("state") != "done":
        raise HTTPException(status_code=404, detail="Film is not ready")
    path = Path(job["file"])
    if not path.exists():
        raise HTTPException(status_code=404)
    # Same naming rule as audio exports: one place decides what a safe filename is.
    name = export_api.export_name({"title": job.get("title", "murmur"), "ext": "mp4"})
    return FileResponse(path, media_type="video/mp4", filename=name)


@router.delete("/api/film/{job_id}")
def cancel_film(job_id: str) -> dict:
    job = film.JOBS.get(job_id)
    if job:
        job["cancelled"] = True
        if job.get("state") == "queued":
            job["state"] = "cancelled"
        elif job.get("state") == "running" and job.get("phase") == "images":
            # The job checks the flag between stills; a CPU still is minutes, so stop
            # the one in hand too - but only if it is this job's book and chapter.
            now = film.activity.snapshot()
            if now.get("doc") == job.get("docId") and now.get("chapter") == job.get("chapter"):
                imaging.cancel_paint()
    return {"ok": True}

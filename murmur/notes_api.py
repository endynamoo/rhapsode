"""Notes, flashcards and glossaries: read and delete only (murmur/notes.py).

Nothing is created here. Notes and cards are made by the Librarian's write tools, which
run only after the reader approves them (docs/LIBRARIAN.md section 7). Reading works from
any device the reader let in; deleting is for this computer only.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from . import deps, notes

router = APIRouter()


@router.get("/api/notes")
def list_notes(doc: str | None = Query(None, max_length=64)) -> dict:
    return {"notes": notes.list_notes(doc)}


@router.delete("/api/notes/{note_id}", dependencies=[Depends(deps.require_local)])
def delete_note(note_id: str) -> dict:
    if not notes.delete_note(note_id):
        raise HTTPException(status_code=404, detail="Note not found")
    return {"ok": True}


@router.get("/api/cards")
def list_cards(deck: str | None = Query(None, max_length=notes.NAME_MAX)) -> dict:
    return {"cards": notes.list_cards(deck), "decks": notes.decks()}


@router.get("/api/glossaries")
def list_glossaries() -> dict:
    return {"glossaries": notes.list_glossaries()}


@router.get("/api/glossaries/{glossary_id}/terms")
def glossary_terms(glossary_id: str) -> dict:
    glossary = notes.get_glossary(glossary_id)
    if glossary is None:
        raise HTTPException(status_code=404, detail="Glossary not found")
    return {"glossary": glossary, "terms": notes.terms(glossary_id)}

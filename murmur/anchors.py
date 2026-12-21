"""Passages and chapters by position: what the Librarian's read tools return.

A position is (book, unit). Units are the reader's own sentences, the same anchors
search results and the reader's "jump" use, so a citation opens at the exact
sentence. Every answer carries the book's fingerprint: a citation recorded earlier
can tell whether the text it pointed at has changed since.

Reads go through `store.reader()`, a read-only connection: a tool can never write.
"""
from __future__ import annotations

import hashlib
import json
import threading
from collections import OrderedDict

from . import store

_CACHE_SIZE = 8
_cache: "OrderedDict[tuple[str, float], dict]" = OrderedDict()
_cache_lock = threading.Lock()


def fingerprint(body: str) -> str:
    """The book's text digest. The search index stores the same value per book."""
    return hashlib.sha256((body or "").encode("utf-8")).hexdigest()[:32]


def _book(doc_id: str) -> dict | None:
    """Units, contents and fingerprint of one book, cached by its content stamp."""
    with store.reader() as conn:
        stamp = conn.execute("SELECT content_updated FROM docs WHERE id = ?",
                             (doc_id,)).fetchone()
        if stamp is None:
            return None
        key = (doc_id, float(stamp[0] or 0))
        with _cache_lock:
            hit = _cache.get(key)
            if hit is not None:
                _cache.move_to_end(key)
                return hit
        row = conn.execute("SELECT title, body, units, toc FROM docs WHERE id = ?",
                           (doc_id,)).fetchone()
    if row is None:
        return None
    book = {
        "docId": doc_id,
        "title": row["title"],
        "units": json.loads(row["units"] or "[]"),
        "toc": json.loads(row["toc"] or "[]"),
        "fingerprint": fingerprint(row["body"] or ""),
    }
    with _cache_lock:
        _cache[key] = book
        while len(_cache) > _CACHE_SIZE:
            _cache.popitem(last=False)
    return book


def _chapters(toc: list) -> list[tuple[int, int, str]]:
    """(first unit, chapter index, title), sorted by first unit."""
    entries: list[tuple[int, int, str]] = []
    for index, entry in enumerate(toc or []):
        try:
            unit = int(entry.get("unit", 0))
        except (TypeError, ValueError, AttributeError):
            continue
        entries.append((max(0, unit), index, str(entry.get("title") or "")))
    entries.sort(key=lambda item: item[0])
    return entries


def _shape(book: dict, start: int, stop: int) -> dict:
    units = book["units"]
    start = max(0, min(start, len(units)))
    stop = max(start, min(stop, len(units)))
    return {
        "docId": book["docId"],
        "title": book["title"],
        "fingerprint": book["fingerprint"],
        "unitCount": len(units),
        "start": start,
        "stop": stop,
        "units": [{"unit": index, "text": units[index]} for index in range(start, stop)],
    }


def units_slice(doc_id: str, start: int, stop: int) -> dict | None:
    """Units `start` (inclusive) to `stop` (exclusive), clamped to the book."""
    book = _book(doc_id)
    return None if book is None else _shape(book, int(start), int(stop))


def chapter_of(doc_id: str, unit: int) -> int:
    """Index of the contents entry `unit` falls in, or -1 (no contents, or before it)."""
    book = _book(doc_id)
    if book is None:
        return -1
    current = -1
    for first, index, _title in _chapters(book["toc"]):
        if first <= unit:
            current = index
        else:
            break
    return current


def chapter(doc_id: str, index: int) -> dict | None:
    """The units of contents entry `index`, up to where the next entry starts."""
    book = _book(doc_id)
    if book is None:
        return None
    entries = _chapters(book["toc"])
    for position, (first, entry_index, title) in enumerate(entries):
        if entry_index == index:
            stop = entries[position + 1][0] if position + 1 < len(entries) else len(book["units"])
            return {**_shape(book, first, stop), "chapter": index, "chapterTitle": title}
    return None

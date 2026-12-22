"""Notes, flashcards and translation glossaries: the store behind the Librarian's write tools.

docs/LIBRARIAN.md section 4: `save_note`, `save_flashcards` and `export` write, so the
agent only ever reaches these functions through the approval gate. Nothing here knows
about the agent; the text it is given comes from books and model output and is treated
as untrusted (length caps, no empty strings, formula-safe CSV).

Writes go through the store's shared connection (`store._db`), reads through the
read-only `store.reader()`.
"""
from __future__ import annotations

import hashlib
import csv
import io
import re
import sqlite3
import time
import uuid
from pathlib import Path

from . import config, store

NOTE_MAX = 4000
CARD_SIDE_MAX = 2000
TERM_MAX = 200
TARGET_MAX = 200
GLOSSARY_NOTE_MAX = 1000
NAME_MAX = 100
LANG_MAX = 16
CARDS_PER_CALL = 500

_SOURCE = re.compile(r"[a-z][a-z0-9_-]{0,31}")


# ---------------------------------------------------------------- validation
def _new_id() -> str:
    """Twelve hex characters, the same shape as a document id."""
    return uuid.uuid4().hex[:12]


def _text(value: object, what: str, limit: int, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{what} must be text.")
    value = value.strip()
    if not value and not allow_empty:
        raise ValueError(f"{what} is empty.")
    if len(value) > limit:
        raise ValueError(f"{what} is longer than {limit} characters.")
    return value


def _source(value: object) -> str:
    if not isinstance(value, str) or not _SOURCE.fullmatch(value):
        raise ValueError("source must be a short lowercase name such as 'reader' or 'librarian'.")
    return value


def _id(value: object, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{what} is empty.")
    return value


def _check_anchor(conn: sqlite3.Connection, doc_id: object, unit: object) -> tuple[str, int]:
    """The document exists and `unit` is one of its units."""
    doc_id = _id(doc_id, "doc_id")
    row = conn.execute(
        "SELECT json_array_length(units) AS n FROM docs WHERE id = ?", (doc_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"No document with id {doc_id!r}.")
    if isinstance(unit, bool) or not isinstance(unit, int):
        raise ValueError("unit must be a whole number.")
    if not 0 <= unit < row["n"]:
        raise ValueError(f"unit {unit} is outside this document (0 to {row['n'] - 1}).")
    return doc_id, unit


# ---------------------------------------------------------------- notes
def _note(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"], "docId": row["doc_id"], "unit": row["unit"],
        "text": row["text"], "created": row["created"], "source": row["source"],
    }


def add_note(doc_id: str, unit: int, text: str, source: str = "reader") -> dict:
    text = _text(text, "The note", NOTE_MAX)
    source = _source(source)
    note_id, now = _new_id(), time.time()
    with store._db() as conn:
        doc_id, unit = _check_anchor(conn, doc_id, unit)
        conn.execute(
            "INSERT INTO notes (id, doc_id, unit, text, created, source) VALUES (?,?,?,?,?,?)",
            (note_id, doc_id, unit, text, now, source),
        )
    return {"id": note_id, "docId": doc_id, "unit": unit, "text": text,
            "created": now, "source": source}


def list_notes(doc_id: str | None = None) -> list[dict]:
    with store.reader() as conn:
        if doc_id is None:
            rows = conn.execute(
                "SELECT * FROM notes ORDER BY doc_id, unit, created").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM notes WHERE doc_id = ? ORDER BY unit, created", (doc_id,)
            ).fetchall()
    return [_note(row) for row in rows]


def delete_note(note_id: str) -> bool:
    with store._db() as conn:
        return conn.execute("DELETE FROM notes WHERE id = ?", (note_id,)).rowcount > 0


# ---------------------------------------------------------------- flashcards
def _card(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"], "deck": row["deck"], "docId": row["doc_id"], "unit": row["unit"],
        "front": row["front"], "back": row["back"], "created": row["created"],
        "source": row["source"],
    }


def add_cards(deck: str, cards: list[dict], source: str = "reader") -> list[dict]:
    """Save cards to a deck, all or none.

    Each card is `{front, back, doc_id?, unit?}`. A unit needs a document; a document
    without a unit is allowed (a card about the whole book).
    """
    deck = _text(deck, "The deck name", NAME_MAX)
    source = _source(source)
    if not isinstance(cards, list) or not cards:
        raise ValueError("There are no cards to save.")
    if len(cards) > CARDS_PER_CALL:
        raise ValueError(f"At most {CARDS_PER_CALL} cards can be saved at once.")
    clean: list[dict] = []
    for number, card in enumerate(cards, 1):
        if not isinstance(card, dict):
            raise ValueError(f"Card {number} is not a card.")
        clean.append({
            "front": _text(card.get("front"), f"Card {number}'s front", CARD_SIDE_MAX),
            "back": _text(card.get("back"), f"Card {number}'s back", CARD_SIDE_MAX),
            "doc_id": card.get("doc_id"),
            "unit": card.get("unit"),
        })
    now = time.time()
    saved: list[dict] = []
    with store._db() as conn:
        for number, card in enumerate(clean, 1):
            doc_id, unit = card["doc_id"], card["unit"]
            if unit is not None:
                if doc_id is None:
                    raise ValueError(f"Card {number} has a unit but no document.")
                doc_id, unit = _check_anchor(conn, doc_id, unit)
            elif doc_id is not None:
                doc_id = _id(doc_id, "doc_id")
                if conn.execute("SELECT 1 FROM docs WHERE id = ?", (doc_id,)).fetchone() is None:
                    raise ValueError(f"No document with id {doc_id!r}.")
            card_id = _new_id()
            conn.execute(
                "INSERT INTO cards (id, deck, doc_id, unit, front, back, created, source)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (card_id, deck, doc_id, unit, card["front"], card["back"], now, source),
            )
            saved.append({"id": card_id, "deck": deck, "docId": doc_id, "unit": unit,
                          "front": card["front"], "back": card["back"], "created": now,
                          "source": source})
    return saved


def list_cards(deck: str | None = None) -> list[dict]:
    with store.reader() as conn:
        if deck is None:
            rows = conn.execute("SELECT * FROM cards ORDER BY deck, created, rowid").fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM cards WHERE deck = ? ORDER BY created, rowid", (deck,)
            ).fetchall()
    return [_card(row) for row in rows]


def delete_card(card_id: str) -> bool:
    with store._db() as conn:
        return conn.execute("DELETE FROM cards WHERE id = ?", (card_id,)).rowcount > 0


def decks() -> list[str]:
    with store.reader() as conn:
        rows = conn.execute(
            "SELECT DISTINCT deck FROM cards ORDER BY deck COLLATE NOCASE").fetchall()
    return [row["deck"] for row in rows]


# ---------------------------------------------------------------- Anki export
#: A spreadsheet runs a cell that starts with one of these as a formula. Card text
#: comes from books and model output, so a CSV opened in Excel must not run it.
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")

#: Anki 2.1.54+ file headers (docs.ankiweb.net/importing/text-files.html): `#key:value`
#: lines at the top. `html:false` makes Anki show card text as text, never as markup.
ANKI_HEADER = (
    "#separator:Comma\n"
    "#html:false\n"
    "#columns:Front,Back,Tags\n"
    "#tags column:3\n"
)
ANKI_TAG = "rhapsode"


def _defuse(cell: str) -> str:
    return "'" + cell if cell.startswith(_FORMULA_START) else cell


def anki_csv(cards: list[dict]) -> str:
    """Cards as an Anki text import: Front, Back, Tags.

    Every field is quoted, so commas, quotes and newlines survive, and a front that
    starts with `#` is not mistaken for a header line.
    """
    out = io.StringIO()
    out.write(ANKI_HEADER)
    writer = csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator="\n")
    for card in cards:
        writer.writerow([_defuse(str(card.get("front", ""))),
                         _defuse(str(card.get("back", ""))),
                         ANKI_TAG])
    return out.getvalue()


#: Names Windows will not create as a file, whatever the extension.
# Windows device names, including the superscript digits Windows also treats as devices.
_RESERVED = {"CON", "PRN", "AUX", "NUL",
             *(f"{port}{digit}" for port in ("COM", "LPT")
               for digit in (*"0123456789", "\u00b9", "\u00b2", "\u00b3"))}


def _export_filename(deck: str) -> str:
    """The deck name made safe for a file name, the way audio exports are named."""
    from .export_api import export_name  # lazy: export_api loads the audio stack

    # export_name keeps whitespace, and a newline or tab is not a legal file name
    # character on Windows: fold every run of it into one space first.
    folded = " ".join(deck.split())
    name = export_name({"title": folded, "ext": "csv"})
    stem = name[: -len(".csv")]
    if stem.upper() in _RESERVED:
        stem += "_"
    if stem != folded:
        # The name had to change ("Deck!" and "Deck?" both become "Deck"), so two decks
        # could share one file and overwrite each other: a short id of the real name
        # keeps them apart. A name that was already safe is kept as it is.
        stem = f"{stem} ({hashlib.sha1(deck.encode('utf-8')).hexdigest()[:6]})"
    return f"{stem}.csv"


def export_cards(deck: str) -> Path:
    """Write a deck as an Anki CSV into the export folder and return the file.

    The export folder is where audio exports are written (`config.EXPORT_DIR`); like
    them, a file there that is not collected is pruned after a week. Exporting the same
    deck again replaces its file.
    """
    deck = _text(deck, "The deck name", NAME_MAX)
    cards = list_cards(deck)
    if not cards:
        raise ValueError(f"The deck {deck!r} has no cards.")
    config.EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    folder = config.EXPORT_DIR.resolve()
    path = (folder / _export_filename(deck)).resolve()
    if path.parent != folder:
        raise ValueError("That deck name cannot be used as a file name.")
    path.write_text(anki_csv(cards), encoding="utf-8", newline="")
    return path


# ---------------------------------------------------------------- glossaries
def _glossary(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"], "name": row["name"], "sourceLang": row["source_lang"],
        "targetLang": row["target_lang"], "created": row["created"],
    }


def _term(row: sqlite3.Row) -> dict:
    return {
        "glossaryId": row["glossary_id"], "term": row["term"], "target": row["target"],
        "note": row["note"], "critical": bool(row["critical"]),
    }


def create_glossary(name: str, source_lang: str, target_lang: str) -> dict:
    name = _text(name, "The glossary name", NAME_MAX)
    source_lang = _text(source_lang, "The source language", LANG_MAX)
    target_lang = _text(target_lang, "The target language", LANG_MAX)
    glossary_id, now = _new_id(), time.time()
    with store._db() as conn:
        conn.execute(
            "INSERT INTO glossaries (id, name, source_lang, target_lang, created)"
            " VALUES (?,?,?,?,?)",
            (glossary_id, name, source_lang, target_lang, now),
        )
    return {"id": glossary_id, "name": name, "sourceLang": source_lang,
            "targetLang": target_lang, "created": now}


def list_glossaries() -> list[dict]:
    with store.reader() as conn:
        rows = conn.execute(
            "SELECT * FROM glossaries ORDER BY name COLLATE NOCASE, created").fetchall()
    return [_glossary(row) for row in rows]


def get_glossary(glossary_id: str) -> dict | None:
    with store.reader() as conn:
        row = conn.execute("SELECT * FROM glossaries WHERE id = ?", (glossary_id,)).fetchone()
    return _glossary(row) if row else None


def delete_glossary(glossary_id: str) -> bool:
    with store._db() as conn:
        conn.execute("DELETE FROM glossary_terms WHERE glossary_id = ?", (glossary_id,))
        return conn.execute(
            "DELETE FROM glossaries WHERE id = ?", (glossary_id,)).rowcount > 0


def set_term(glossary_id: str, term: str, target: str, note: str = "",
             critical: bool = False) -> dict:
    """Add a term, or replace the one that differs from it only in case."""
    term = _text(term, "The term", TERM_MAX)
    target = _text(target, "The translation", TARGET_MAX)
    note = _text(note, "The note", GLOSSARY_NOTE_MAX, allow_empty=True)
    if not isinstance(critical, bool):
        raise ValueError("critical must be true or false.")
    with store._db() as conn:
        if conn.execute("SELECT 1 FROM glossaries WHERE id = ?", (glossary_id,)).fetchone() is None:
            raise ValueError(f"No glossary with id {glossary_id!r}.")
        conn.execute(
            "INSERT INTO glossary_terms (glossary_id, term, target, note, critical)"
            " VALUES (?,?,?,?,?)"
            " ON CONFLICT(glossary_id, term COLLATE NOCASE) DO UPDATE SET"
            " term = excluded.term, target = excluded.target, note = excluded.note,"
            " critical = excluded.critical",
            (glossary_id, term, target, note, int(critical)),
        )
    return {"glossaryId": glossary_id, "term": term, "target": target, "note": note,
            "critical": critical}


def lookup(glossary_id: str, term: str) -> dict | None:
    """The approved entry for a term, ignoring case (ASCII letters; SQLite NOCASE)."""
    if not isinstance(term, str) or not term.strip():
        return None
    with store.reader() as conn:
        row = conn.execute(
            "SELECT * FROM glossary_terms WHERE glossary_id = ? AND term = ? COLLATE NOCASE",
            (glossary_id, term.strip()),
        ).fetchone()
    return _term(row) if row else None


def terms(glossary_id: str) -> list[dict]:
    with store.reader() as conn:
        rows = conn.execute(
            "SELECT * FROM glossary_terms WHERE glossary_id = ? ORDER BY term COLLATE NOCASE",
            (glossary_id,),
        ).fetchall()
    return [_term(row) for row in rows]

"""Notes, flashcards and glossaries (murmur/notes.py): the store behind the Librarian's
write tools. Every test runs in a throwaway data directory (temp_home)."""
from __future__ import annotations

import csv
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from murmur import config, notes, search, store
from tests.test_search import make_doc, temp_home

UNITS = ["One sentence.", "Two sentences.", "Three sentences."]
LOCAL = ("127.0.0.1", 50000)
REMOTE = ("192.168.1.30", 50000)
TOKEN = "tok-0123456789abcdef"


class Base(unittest.TestCase):
    def setUp(self) -> None:
        home = temp_home()
        self.home = home.__enter__()
        self.addCleanup(home.__exit__, None, None, None)
        self.doc = make_doc("Lighthouse", UNITS)


def _tables(conn: sqlite3.Connection) -> set[str]:
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


class MigrationTests(unittest.TestCase):
    def test_a_version_1_library_is_brought_to_version_2_and_keeps_its_books(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            db = base / "murmur.db"
            # A library as version 1 left it: the old tables, one book, user_version 1.
            old = sqlite3.connect(db)
            old.executescript(store.SCHEMA)
            old.execute(
                "INSERT INTO docs (id,title,body,units,created,updated,content_updated)"
                " VALUES ('abc123','Old book','Hello.','[\"Hello.\"]',1,1,1)")
            old.execute("INSERT INTO settings(key,value) VALUES('theme','\"paper\"')")
            old.execute("PRAGMA user_version = 1")
            old.commit()
            old.close()
            with mock.patch.multiple(
                config, HOME=base, MODELS_DIR=base / "models", CACHE_DIR=base / "cache",
                PAGES_DIR=base / "cache" / "pages", FILES_DIR=base / "files",
                EXPORT_DIR=base / "exports", FILM_DIR=base / "film", DB_PATH=db,
            ):
                try:
                    store.init()
                    store.init()  # a second start is a no-op
                    self.assertEqual("Old book", store.get_doc("abc123")["title"])
                    self.assertEqual("paper", store.get_settings()["theme"])
                    note = notes.add_note("abc123", 0, "Kept.")
                    self.assertEqual([note], notes.list_notes("abc123"))
                finally:
                    search.stop()
                    store.close()
            conn = sqlite3.connect(db)
            try:
                self.assertEqual(2, conn.execute("PRAGMA user_version").fetchone()[0])
                self.assertLessEqual({"docs", "settings", "translations", "notes", "cards",
                                      "glossaries", "glossary_terms"}, _tables(conn))
            finally:
                conn.close()

    def test_the_step_is_idempotent(self) -> None:
        with temp_home():
            with store._db() as conn:
                store._migrate_2(conn)
                store._migrate_2(conn)
                self.assertEqual(2, conn.execute("PRAGMA user_version").fetchone()[0])
                indexes = {row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index'")}
        self.assertIn("notes_doc", indexes)
        self.assertEqual(2, store.SCHEMA_VERSION)


class NoteTests(Base):
    def test_add_list_delete(self) -> None:
        first = notes.add_note(self.doc["id"], 2, "  The lamp.  ")
        second = notes.add_note(self.doc["id"], 0, "Opening.", source="librarian")
        self.assertEqual("The lamp.", first["text"])
        self.assertEqual("reader", first["source"])
        self.assertEqual(12, len(first["id"]))
        self.assertEqual([second, first], notes.list_notes(self.doc["id"]))
        self.assertEqual([second, first], notes.list_notes())
        self.assertEqual([], notes.list_notes("other"))
        self.assertTrue(notes.delete_note(first["id"]))
        self.assertFalse(notes.delete_note(first["id"]))
        self.assertEqual([second], notes.list_notes())

    def test_validation(self) -> None:
        doc = self.doc["id"]
        cases = {
            "unknown doc": ("nope", 0, "x"),
            "unit past the end": (doc, 3, "x"),
            "negative unit": (doc, -1, "x"),
            "unit not a number": (doc, "1", "x"),
            "unit a bool": (doc, True, "x"),
            "empty text": (doc, 0, ""),
            "blank text": (doc, 0, "   \n"),
            "text not a string": (doc, 0, None),
            "text too long": (doc, 0, "x" * (notes.NOTE_MAX + 1)),
            "empty doc id": ("", 0, "x"),
        }
        for name, args in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                notes.add_note(*args)
        with self.assertRaises(ValueError):
            notes.add_note(doc, 0, "x", source="")
        with self.assertRaises(ValueError):
            notes.add_note(doc, 0, "x", source="Robert'); DROP TABLE notes;--")
        notes.add_note(doc, 0, "x" * notes.NOTE_MAX)  # the cap itself is allowed
        self.assertEqual(1, len(notes.list_notes()))


class CardTests(Base):
    def test_add_list_delete_and_decks(self) -> None:
        saved = notes.add_cards("Moby-Dick", [
            {"front": "Ishmael", "back": "The narrator", "doc_id": self.doc["id"], "unit": 1},
            {"front": "Pequod", "back": "The ship", "doc_id": self.doc["id"]},
            {"front": "Whale", "back": "Big"},
        ], source="librarian")
        notes.add_cards("Faraday", [{"front": "Induction", "back": "1831"}])
        self.assertEqual(3, len(saved))
        self.assertEqual(1, saved[0]["unit"])
        self.assertIsNone(saved[1]["unit"])
        self.assertIsNone(saved[2]["docId"])
        self.assertEqual(saved, notes.list_cards("Moby-Dick"))
        self.assertEqual(4, len(notes.list_cards()))
        self.assertEqual(["Faraday", "Moby-Dick"], notes.decks())
        self.assertTrue(notes.delete_card(saved[0]["id"]))
        self.assertFalse(notes.delete_card(saved[0]["id"]))
        self.assertEqual(2, len(notes.list_cards("Moby-Dick")))

    def test_one_bad_card_saves_none(self) -> None:
        good = {"front": "a", "back": "b"}
        bad_batches = {
            "empty list": [],
            "not a dict": [good, "card"],
            "empty back": [good, {"front": "a", "back": ""}],
            "side too long": [good, {"front": "a" * (notes.CARD_SIDE_MAX + 1), "back": "b"}],
            "unknown doc": [good, {"front": "a", "back": "b", "doc_id": "nope"}],
            "unknown doc with unit": [good, {"front": "a", "back": "b", "doc_id": "nope", "unit": 0}],
            "unit out of range": [good, {"front": "a", "back": "b", "doc_id": self.doc["id"], "unit": 9}],
            "unit without doc": [good, {"front": "a", "back": "b", "unit": 0}],
            "too many": [good] * (notes.CARDS_PER_CALL + 1),
        }
        for name, batch in bad_batches.items():
            with self.subTest(name), self.assertRaises(ValueError):
                notes.add_cards("Deck", batch)
        for deck in ("", "  ", "d" * (notes.NAME_MAX + 1), None):
            with self.subTest(deck=deck), self.assertRaises(ValueError):
                notes.add_cards(deck, [good])
        self.assertEqual([], notes.list_cards())


class DeleteDocCascadeTests(Base):
    def test_deleting_a_book_removes_its_notes_and_cards_only(self) -> None:
        other = make_doc("Other", UNITS)
        notes.add_note(self.doc["id"], 0, "Gone.")
        kept_note = notes.add_note(other["id"], 0, "Kept.")
        notes.add_cards("Deck", [
            {"front": "a", "back": "b", "doc_id": self.doc["id"], "unit": 0},
            {"front": "c", "back": "d", "doc_id": self.doc["id"]},
            {"front": "e", "back": "f", "doc_id": other["id"]},
            {"front": "g", "back": "h"},
        ])
        self.assertTrue(store.delete_doc(self.doc["id"]))
        self.assertEqual([kept_note], notes.list_notes())
        self.assertEqual(["e", "g"], [card["front"] for card in notes.list_cards()])
        with store.reader() as conn:
            for table in ("notes", "cards"):
                count = conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE doc_id = ?", (self.doc["id"],)
                ).fetchone()[0]
                self.assertEqual(0, count, table)


class AnkiCsvTests(unittest.TestCase):
    TRICKY = [
        {"front": 'He said, "Call me Ishmael."', "back": "line one\nline two"},
        {"front": "=HYPERLINK(\"http://x\")", "back": "+1"},
        {"front": "-2", "back": "@SUM(A1)"},
        {"front": "\tTabbed", "back": "\rReturn"},
        {"front": "#columns:evil", "back": "a,b;c|d"},
        {"front": "Ünïcödé — ok", "back": "'already quoted"},
    ]

    def parse(self, text: str) -> tuple[list[str], list[list[str]]]:
        lines = text.split("\n")
        header = []
        while lines and lines[0].startswith("#"):
            header.append(lines.pop(0))
        return header, list(csv.reader(io.StringIO("\n".join(lines))))

    def test_the_header_is_anki_syntax(self) -> None:
        header, _ = self.parse(notes.anki_csv([]))
        self.assertEqual(["#separator:Comma", "#html:false", "#columns:Front,Back,Tags",
                          "#tags column:3"], header)

    def test_round_trip_quoting_and_formula_defusing(self) -> None:
        header, rows = self.parse(notes.anki_csv(self.TRICKY))
        self.assertEqual(4, len(header), "a card was read as a header line")
        expected = [
            ['He said, "Call me Ishmael."', "line one\nline two", "rhapsode"],
            ["'=HYPERLINK(\"http://x\")", "'+1", "rhapsode"],
            ["'-2", "'@SUM(A1)", "rhapsode"],
            ["'\tTabbed", "'\rReturn", "rhapsode"],
            ["#columns:evil", "a,b;c|d", "rhapsode"],
            ["Ünïcödé — ok", "'already quoted", "rhapsode"],
        ]
        self.assertEqual(expected, rows)

    def test_no_data_line_starts_with_a_hash(self) -> None:
        text = notes.anki_csv([{"front": "#deck:Other", "back": "x"}])
        data = text[len(notes.ANKI_HEADER):]
        self.assertTrue(data.startswith('"'))


class ExportTests(Base):
    def test_the_csv_lands_in_the_export_folder(self) -> None:
        notes.add_cards("Moby Dick", [{"front": "Ishmael", "back": "narrator"}])
        path = notes.export_cards("Moby Dick")
        self.assertEqual(config.EXPORT_DIR.resolve(), path.parent)
        self.assertEqual("Moby Dick.csv", path.name)
        text = path.read_bytes().decode("utf-8")
        self.assertEqual(notes.anki_csv(notes.list_cards("Moby Dick")), text)
        self.assertNotIn("\r\n", text)

    def test_hostile_deck_names_stay_in_the_folder(self) -> None:
        folder = config.EXPORT_DIR.resolve()
        # A name that had to change gets a short id of the real name: " (1a2b3c).csv".
        for deck, expected in (("../../evil", r"evil \([0-9a-f]{6}\)\.csv"),
                               ("..\\..\\x:y", r"xy \([0-9a-f]{6}\)\.csv"),
                               ("a\nb\tc", r"a b c\.csv"), ("CON", r"CON_ \([0-9a-f]{6}\)\.csv"),
                               ("///", r"murmur \([0-9a-f]{6}\)\.csv"),
                               ("lpt1", r"lpt1_ \([0-9a-f]{6}\)\.csv")):
            with self.subTest(deck=deck):
                notes.add_cards(deck, [{"front": "f", "back": "b"}])
                path = notes.export_cards(deck)
                self.assertEqual(folder, path.parent)
                self.assertRegex(path.name, f"^{expected}$")
                self.assertTrue(path.is_file())

    def test_an_empty_deck_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            notes.export_cards("Nothing here")
        self.assertEqual([], list(config.EXPORT_DIR.glob("*.csv")))


class GlossaryTests(Base):
    def test_terms_are_case_insensitive_and_replaced(self) -> None:
        glossary = notes.create_glossary("Faraday", "en", "de")
        self.assertEqual([glossary], notes.list_glossaries())
        notes.set_term(glossary["id"], "Induction", "Induktion", note="physics", critical=True)
        hit = notes.lookup(glossary["id"], "INDUCTION")
        self.assertEqual({"glossaryId": glossary["id"], "term": "Induction",
                          "target": "Induktion", "note": "physics", "critical": True}, hit)
        notes.set_term(glossary["id"], "induction", "Elektromagnetische Induktion")
        self.assertEqual(1, len(notes.terms(glossary["id"])))
        hit = notes.lookup(glossary["id"], " Induction ")
        self.assertEqual("Elektromagnetische Induktion", hit["target"])
        self.assertFalse(hit["critical"])
        self.assertIsNone(notes.lookup(glossary["id"], "magnet"))
        self.assertIsNone(notes.lookup(glossary["id"], ""))

    def test_terms_stay_in_their_glossary_and_go_with_it(self) -> None:
        one = notes.create_glossary("One", "en", "fr")
        two = notes.create_glossary("Two", "en", "fr")
        notes.set_term(one["id"], "light", "lumière")
        notes.set_term(two["id"], "light", "léger")
        notes.set_term(one["id"], "Beam", "rayon")
        self.assertEqual(["Beam", "light"], [t["term"] for t in notes.terms(one["id"])])
        self.assertEqual("léger", notes.lookup(two["id"], "light")["target"])
        self.assertTrue(notes.delete_glossary(one["id"]))
        self.assertFalse(notes.delete_glossary(one["id"]))
        self.assertEqual([], notes.terms(one["id"]))
        self.assertIsNone(notes.lookup(one["id"], "light"))
        self.assertEqual([two], notes.list_glossaries())

    def test_validation(self) -> None:
        glossary = notes.create_glossary("G", "en", "de")
        bad = {
            "unknown glossary": ("nope", "a", "b"),
            "empty term": (glossary["id"], "", "b"),
            "empty target": (glossary["id"], "a", " "),
            "term too long": (glossary["id"], "t" * (notes.TERM_MAX + 1), "b"),
        }
        for name, args in bad.items():
            with self.subTest(name), self.assertRaises(ValueError):
                notes.set_term(*args)
        with self.assertRaises(ValueError):
            notes.set_term(glossary["id"], "a", "b", critical="yes")
        with self.assertRaises(ValueError):
            notes.set_term(glossary["id"], "a", "b", note="n" * (notes.GLOSSARY_NOTE_MAX + 1))
        for args in (("", "en", "de"), ("G", "", "de"), ("G", "en", "x" * 17)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                notes.create_glossary(*args)
        self.assertEqual([], notes.terms(glossary["id"]))


class ApiTests(Base):
    def setUp(self) -> None:
        super().setUp()
        from murmur import server

        for patch in (mock.patch.object(server, "PUBLIC", True),
                      mock.patch.object(server, "TOKEN", TOKEN)):
            patch.start()
            self.addCleanup(patch.stop)
        self.note = notes.add_note(self.doc["id"], 1, "A note.")
        self.cards = notes.add_cards("Deck", [{"front": "f", "back": "b"}])
        self.glossary = notes.create_glossary("G", "en", "de")
        notes.set_term(self.glossary["id"], "light", "Licht")

    def client(self, where=LOCAL) -> TestClient:
        from murmur import server

        host = "127.0.0.1" if where == LOCAL else "192.168.1.10"
        client = TestClient(server.app, client=where, base_url=f"http://{host}:8765")
        if where != LOCAL:
            client.cookies.set("murmur_token", TOKEN)
        return client

    def test_reads(self) -> None:
        client = self.client()
        self.assertEqual([self.note], client.get(f"/api/notes?doc={self.doc['id']}").json()["notes"])
        self.assertEqual([self.note], client.get("/api/notes").json()["notes"])
        cards = client.get("/api/cards?deck=Deck").json()
        self.assertEqual(self.cards, cards["cards"])
        self.assertEqual(["Deck"], cards["decks"])
        self.assertEqual([self.glossary], client.get("/api/glossaries").json()["glossaries"])
        terms = client.get(f"/api/glossaries/{self.glossary['id']}/terms").json()
        self.assertEqual(["light"], [t["term"] for t in terms["terms"]])
        self.assertEqual(404, client.get("/api/glossaries/nope/terms").status_code)

    def test_a_remote_device_can_read_but_not_delete(self) -> None:
        remote = self.client(REMOTE)
        self.assertEqual(200, remote.get("/api/notes").status_code)
        response = remote.delete(f"/api/notes/{self.note['id']}")
        self.assertEqual(403, response.status_code)
        # Refused by the route's own rule, not by the global guard or the origin check.
        self.assertEqual("This can only be done on this computer.", response.json()["detail"])
        self.assertEqual([self.note], notes.list_notes())

    def test_this_computer_can_delete(self) -> None:
        client = self.client()
        self.assertEqual(200, client.delete(f"/api/notes/{self.note['id']}").status_code)
        self.assertEqual([], notes.list_notes())
        self.assertEqual(404, client.delete(f"/api/notes/{self.note['id']}").status_code)

    def test_there_is_no_create_route(self) -> None:
        client = self.client()
        for path, body in (("/api/notes", {"doc_id": self.doc["id"], "unit": 0, "text": "x"}),
                           ("/api/cards", {"deck": "D", "cards": []}),
                           ("/api/glossaries", {"name": "G"})):
            with self.subTest(path=path):
                self.assertEqual(405, client.post(path, json=body).status_code)


if __name__ == "__main__":
    unittest.main()


class ExportNameFindingsTests(unittest.TestCase):
    def test_different_decks_never_share_a_file_and_reserved_names_are_avoided(self) -> None:
        from tests.test_search import make_doc, UNITS, temp_home
        from murmur import notes

        with temp_home():
            doc = make_doc("Book", UNITS)
            names = {}
            for deck in ("Deck", "Deck!", "Deck?", " .. ", "COM\u00b9", "LPT\u00b3"):
                notes.add_cards(deck, [{"front": "f", "back": deck, "doc_id": doc["id"], "unit": 0}])
                names[deck] = notes.export_cards(deck).name
        self.assertEqual(len(names), len(set(names.values())), names)
        self.assertEqual("Deck.csv", names["Deck"], "a plain name stays plain")
        for deck in ("COM\u00b9", "LPT\u00b3"):
            self.assertNotEqual(f"{deck}.csv", names[deck])

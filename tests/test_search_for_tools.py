"""Search and data ready for agent tools (docs/REVIEW-2026-12.md B7, structure 2-3).

The Librarian cites passages, so a citation must survive a reindex, the index must
survive being deleted while the app runs, and tools need a read-only way in.
"""
from __future__ import annotations

import sqlite3
import unittest
from unittest import mock

from murmur import anchors, search, semantic, store
from tests.test_search import UNITS, make_doc, temp_home


class IndexSurvivesDeletionTests(unittest.TestCase):
    """B7: search.db is derived data (AGENTS.md: safe to delete)."""

    def test_a_deleted_index_is_rebuilt_on_the_next_connection(self) -> None:
        with temp_home():
            doc = make_doc("Lighthouse", UNITS)
            search.index_book(doc["id"])
            self.assertTrue(search.search("lighthouse")["hits"])
            for suffix in ("", "-wal", "-shm"):
                path = search.db_path().with_name("search.db" + suffix)
                path.unlink(missing_ok=True)
            # Before the fix the schema was skipped (the path was already "ready"),
            # the FTS error was swallowed, and this returned no hits forever.
            search.index_book(doc["id"])
            self.assertTrue(search.search("lighthouse")["hits"])


class HonestErrorsTests(unittest.TestCase):
    """B7: every FTS OperationalError used to read as 'no results'."""

    def test_a_broken_index_is_an_error_not_an_empty_answer(self) -> None:
        with temp_home():
            make_doc("Lighthouse", UNITS)
            with search._db() as conn:
                conn.execute("DROP TABLE chunks_fts")
                with self.assertRaises(sqlite3.OperationalError):
                    search._lexical_rows(conn, ["lighthouse"], None, None, 10)


class SchemaVersionTests(unittest.TestCase):
    def test_an_index_from_an_older_schema_is_rebuilt(self) -> None:
        with temp_home():
            doc = make_doc("Lighthouse", UNITS)
            search.index_book(doc["id"])
            with search._db() as conn:
                conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('schema', '1')")
            search._ready.clear()  # as after an app update
            with search._db() as conn:
                version = conn.execute("SELECT value FROM meta WHERE key='schema'").fetchone()[0]
                books = conn.execute("SELECT COUNT(*) FROM books").fetchone()[0]
            self.assertEqual(str(search.SCHEMA_VERSION), version)
            self.assertEqual(0, books, "an old index is dropped and rebuilt, not reused")

    def test_chunk_ids_are_never_reused(self) -> None:
        with temp_home():
            with search._db() as conn:
                sql = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE name='chunks'").fetchone()[0]
            self.assertIn("AUTOINCREMENT", sql.upper())


class CitationTests(unittest.TestCase):
    """Citations use (doc, unit, ord) plus the book fingerprint, not chunk ids."""

    def test_every_hit_carries_a_stable_citation(self) -> None:
        with temp_home():
            doc = make_doc("Lighthouse", UNITS)
            search.index_book(doc["id"])
            hit = search.search("lighthouse")["hits"][0]
        cite = hit["cite"]
        self.assertEqual(doc["id"], cite["docId"])
        self.assertEqual(0, cite["unit"])
        self.assertEqual(0, cite["ord"])
        self.assertTrue(cite["fingerprint"])
        self.assertIn("start", hit)
        self.assertIn("stop", hit)

    def test_a_citation_survives_a_forced_reindex(self) -> None:
        with temp_home():
            doc = make_doc("Lighthouse", UNITS)
            search.index_book(doc["id"])
            before = search.search("shutter")["hits"][0]["cite"]
            search.index_book(doc["id"], force=True)
            after = search.search("shutter")["hits"][0]["cite"]
        self.assertEqual(before, after)


class AnchorsTests(unittest.TestCase):
    def test_a_slice_of_units_with_their_indices(self) -> None:
        with temp_home():
            doc = make_doc("Lighthouse", UNITS)
            passage = anchors.units_slice(doc["id"], 1, 3)
        self.assertEqual([1, 2], [unit["unit"] for unit in passage["units"]])
        self.assertEqual(UNITS[1], passage["units"][0]["text"])
        self.assertEqual(len(UNITS), passage["unitCount"])
        self.assertTrue(passage["fingerprint"])

    def test_a_slice_is_clamped_to_the_book(self) -> None:
        with temp_home():
            doc = make_doc("Lighthouse", UNITS)
            passage = anchors.units_slice(doc["id"], -5, 999)
        self.assertEqual(len(UNITS), len(passage["units"]))

    def test_a_missing_book_is_none(self) -> None:
        with temp_home():
            self.assertIsNone(anchors.units_slice("nope", 0, 3))

    def test_chapters_from_the_contents(self) -> None:
        toc = [{"title": "One", "unit": 0}, {"title": "Two", "unit": 3}]
        with temp_home():
            doc = make_doc("Lighthouse", UNITS, toc=toc)
            chapter = anchors.chapter(doc["id"], 1)
            where = anchors.chapter_of(doc["id"], 4)
        self.assertEqual("Two", chapter["chapterTitle"])
        self.assertEqual("Lighthouse", chapter["title"])
        self.assertEqual([3, 4, 5], [unit["unit"] for unit in chapter["units"]])
        self.assertEqual(1, where)


class StoreMigrationsTests(unittest.TestCase):
    def test_init_records_the_schema_version(self) -> None:
        with temp_home():
            with store._db() as conn:
                version = conn.execute("PRAGMA user_version").fetchone()[0]
        self.assertEqual(store.SCHEMA_VERSION, version)

    def test_the_reader_cannot_write(self) -> None:
        with temp_home():
            make_doc("Lighthouse", UNITS)
            with store.reader() as conn:
                self.assertEqual(1, conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0])
                with self.assertRaises(sqlite3.OperationalError):
                    conn.execute("DELETE FROM docs")


class SemanticLoadErrorTests(unittest.TestCase):
    def test_a_model_that_failed_to_load_is_not_available(self) -> None:
        with mock.patch.object(semantic, "files_present", return_value=True), \
             mock.patch.object(semantic, "enabled", return_value=True), \
             mock.patch.object(semantic, "_load_error", "bad model"):
            self.assertFalse(semantic.available())


if __name__ == "__main__":
    unittest.main()

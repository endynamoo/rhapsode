"""Background work reports honestly and never loses or truncates what it was given."""
from __future__ import annotations

import io
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from murmur import imaging, search, semantic, server


class ExportJobTests(unittest.TestCase):
    def tearDown(self) -> None:
        server.JOBS.pop("t1", None)

    def test_a_job_cancelled_while_queued_never_starts(self) -> None:
        server.JOBS["t1"] = {"id": "t1", "state": "queued", "cancelled": True}
        with mock.patch.object(server.engine, "synthesize",
                               side_effect=AssertionError("synthesised after cancel")):
            server._export_worker("t1", {"units": ["One.", "Two."], "title": "B"}, "af_heart")
        self.assertEqual("cancelled", server.JOBS["t1"]["state"])

    def test_status_is_a_copy_of_the_live_job(self) -> None:
        server.JOBS["t1"] = {"id": "t1", "state": "running"}
        answer = server.export_status("t1")
        answer["state"] = "changed by the encoder"
        self.assertEqual("running", server.JOBS["t1"]["state"])


class FakeResponse(io.BytesIO):
    def __init__(self, data: bytes, declared: int) -> None:
        super().__init__(data)
        self.headers = {"Content-Length": str(declared)}

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()


class SemanticDownloadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.saved = dict(semantic._download)
        self.addCleanup(lambda: (semantic._download.clear(), semantic._download.update(self.saved)))

    def test_a_download_cut_short_is_not_published(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            with mock.patch.object(semantic, "folder", return_value=base), \
                 mock.patch.object(semantic.urllib.request, "urlopen",
                                   side_effect=lambda *_a, **_k: FakeResponse(b"x" * 100, 5000)):
                semantic._download_files()
                self.assertFalse(semantic.files_present())
            self.assertFalse((base / "model.onnx").exists(), "a short model was published")
            self.assertIn("cut off", semantic._download["error"])


class BackendChoiceTests(unittest.TestCase):
    def test_forgetting_the_backend_chooses_again(self) -> None:
        gen = imaging.FilmImages()
        gen._backend = imaging.PlaceholderBackend()
        gen._model_key = imaging.DEFAULT_MODEL
        imaging._PLACEHOLDER_WHY = "installing"
        gen.forget_backend()
        self.assertIsNone(gen._backend)
        self.assertIsNone(imaging._PLACEHOLDER_WHY)


class SearchWakeTests(unittest.TestCase):
    def test_a_book_queued_during_backfill_is_still_indexed(self) -> None:
        indexed = []
        started = threading.Event()

        calls = []

        def backfill() -> None:
            # Queued after the worker decided it was done, before it cleared "running".
            calls.append(1)
            if len(calls) == 1:
                search._queued.append("late-book")

        def index_book(doc_id, force=False):
            indexed.append(doc_id)
            started.set()
            return {"state": "indexed", "chunks": 1}

        with mock.patch.object(search, "backfill_embeddings", side_effect=backfill), \
             mock.patch.object(search, "index_book", side_effect=index_book), \
             mock.patch.object(search, "_scan", return_value=[]):
            search._queued.clear()
            search.start_background()
            self.assertTrue(started.wait(5), "the late book was never indexed")
            for _ in range(50):
                if not search._work["running"]:
                    break
                threading.Event().wait(0.05)
        self.assertIn("late-book", indexed)


if __name__ == "__main__":
    unittest.main()

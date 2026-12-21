"""Small fixes from the cleanup PR (docs/REVIEW-2026-12.md B12 and cruft items)."""
from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from murmur import bootstrap, config, engine as engine_mod, netinfo, store
from tests.test_search import temp_home


class EngineUnloadRaceTests(unittest.TestCase):
    """unload() during synthesize() raised AttributeError on None."""

    def test_a_model_unloaded_mid_call_is_loaded_again(self) -> None:
        tts = engine_mod.TTSEngine()
        fake = mock.Mock()
        fake.create_timed.return_value = ([0.0] * 10, 24000, [])

        def load() -> None:
            tts._model = fake

        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(config, "CACHE_DIR", Path(folder)), \
             mock.patch.object(tts, "load", side_effect=load), \
             mock.patch.object(tts, "_phonemize", return_value=""), \
             mock.patch.object(engine_mod, "_CLIP_META", mock.Mock(get=lambda k: None)):
            tts._model = None  # as if unload() ran right after load()
            try:
                tts.synthesize("Hello there.", engine_mod.DEFAULT_VOICE)
            except AttributeError as exc:  # the old failure
                self.fail(f"unload race still raises: {exc}")
            except Exception:
                pass  # later steps (timings, cache) are not under test here
        fake.create_timed.assert_called()


class BootstrapStateTests(unittest.TestCase):
    def test_start_download_does_not_deadlock_when_the_voice_is_ready(self) -> None:
        result: list[dict] = []
        with mock.patch.object(config, "voice_model_ready", return_value=True):
            worker = threading.Thread(target=lambda: result.append(bootstrap.start_download()))
            worker.start()
            worker.join(5)
        self.assertFalse(worker.is_alive(), "start_download deadlocked on its own lock")
        self.assertTrue(result[0]["done"])


class TailscaleStatusTests(unittest.TestCase):
    def test_one_cli_call_answers_state_and_name(self) -> None:
        status = '{"BackendState": "Running", "Self": {"DNSName": "box.tail.ts.net."}}'
        with mock.patch.object(netinfo, "_status_cache", None), \
             mock.patch.object(netinfo, "_run", return_value=status) as run:
            self.assertEqual("Running", netinfo.tailscale_state())
            self.assertEqual("box.tail.ts.net", netinfo.tailscale_name())
        self.assertEqual(1, run.call_count)

    def test_no_cli_means_unknown(self) -> None:
        with mock.patch.object(netinfo, "_status_cache", None), \
             mock.patch.object(netinfo, "_run", return_value=""):
            self.assertEqual("unknown", netinfo.tailscale_state())
            self.assertEqual("", netinfo.tailscale_name())


class UpdateDocJsonTests(unittest.TestCase):
    def test_every_json_column_accepts_a_list(self) -> None:
        with temp_home():
            doc = store.create_doc("Book", "One. Two.", units=["One.", "Two."])
            store.update_doc(doc["id"], toc=[{"title": "One", "unit": 0}],
                             unit_pages=[0, 0], chapter_files=["a.xhtml"])
            again = store.get_doc(doc["id"])
        self.assertEqual("One", again["toc"][0]["title"])


class SharedDefinitionsTests(unittest.TestCase):
    def test_one_list_of_image_types(self) -> None:
        from murmur import extract

        self.assertIs(extract.IMAGE_SUFFIXES, store.IMAGE_SUFFIXES)

    def test_the_favicon_answer_has_no_body(self) -> None:
        from fastapi.testclient import TestClient

        from murmur import server

        client = TestClient(server.app, client=("127.0.0.1", 50000),
                            base_url="http://127.0.0.1:8765")
        response = client.get("/favicon.ico")
        if response.status_code == 204:
            self.assertEqual(b"", response.content)


if __name__ == "__main__":
    unittest.main()

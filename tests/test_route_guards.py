"""Routes that had no test of their own: audio ranges, document patches, upload limits,
the remote-access token, the film image guard, cache pruning and the engine sidecar.

Each test drives the real FastAPI app through its HTTP surface, in a throwaway data
directory, so it checks what a client actually gets back.
"""
from __future__ import annotations

import os
import time
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from murmur import config, engine as engine_mod, engine_api, export_api, film, library_api, server, store

from test_import_flow import temp_home

LOOPBACK = ("127.0.0.1", 50000)


class AudioRangeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = temp_home()
        self.home.__enter__()
        self.addCleanup(self.home.__exit__, None, None, None)
        self.data = bytes(range(256)) * 8  # 2048 bytes
        (config.CACHE_DIR / "0123456789abcdef.wav").write_bytes(self.data)
        self.client = TestClient(server.app)

    def get(self, headers=None):
        return self.client.get("/api/audio/0123456789abcdef.wav", headers=headers or {})

    def test_a_name_that_is_not_a_clip_key_is_404(self) -> None:
        for name in ("..%2Fmurmur.db", "x.wav", "0123456789ABCDEF.wav", "0123456789abcdef.mp3"):
            with self.subTest(name=name):
                self.assertEqual(404, self.client.get(f"/api/audio/{name}").status_code)

    def test_the_whole_file(self) -> None:
        response = self.get()
        self.assertEqual(200, response.status_code)
        self.assertEqual(self.data, response.content)

    def test_a_suffix_range_is_the_end_of_the_file(self) -> None:
        response = self.get({"Range": "bytes=-500"})
        self.assertEqual(206, response.status_code)
        self.assertEqual("bytes 1548-2047/2048", response.headers["content-range"])
        self.assertEqual(self.data[-500:], response.content)

    def test_an_open_range(self) -> None:
        response = self.get({"Range": "bytes=2000-"})
        self.assertEqual(206, response.status_code)
        self.assertEqual(self.data[2000:], response.content)

    def test_a_range_past_the_end_is_416(self) -> None:
        response = self.get({"Range": "bytes=5000-6000"})
        self.assertEqual(416, response.status_code)
        self.assertEqual("bytes */2048", response.headers["content-range"])


class DocPatchTests(unittest.TestCase):
    def test_position_and_speed_are_clamped_and_unknown_ids_are_404(self) -> None:
        with temp_home():
            client = TestClient(server.app)
            doc = store.create_doc("Book", "One sentence here is long enough. Two sentences here "
                                   "are long enough. Three sentences here are long enough.")
            last = len(doc["units"]) - 1
            patched = client.patch(f"/api/docs/{doc['id']}", json={"position": 9999, "speed": 10})
            self.assertEqual(200, patched.status_code)
            self.assertEqual(last, patched.json()["position"])
            self.assertEqual(3.0, patched.json()["speed"])
            slow = client.patch(f"/api/docs/{doc['id']}", json={"position": -4, "speed": 0.1})
            self.assertEqual(0, slow.json()["position"])
            self.assertEqual(0.5, slow.json()["speed"])
            self.assertEqual(404, client.patch("/api/docs/ffffffffffff", json={"speed": 1}).status_code)


class UploadLimitTests(unittest.TestCase):
    def test_an_oversized_upload_is_413_and_creates_nothing(self) -> None:
        with temp_home():
            client = TestClient(server.app)
            with mock.patch.object(library_api, "MAX_UPLOAD", 1024):
                response = client.post(
                    "/api/docs/upload",
                    files={"file": ("big.txt", b"word " * 1000, "text/plain")},
                )
            self.assertEqual(413, response.status_code)
            self.assertEqual([], client.get("/api/docs").json()["docs"])


class RemoteTokenTests(unittest.TestCase):
    """With remote access on, another device must present the token once."""

    def setUp(self) -> None:
        self.home = temp_home()
        self.home.__enter__()
        self.addCleanup(self.home.__exit__, None, None, None)
        for patch in (mock.patch.object(server, "PUBLIC", True),
                      mock.patch.object(server, "TOKEN", "s3cret-token")):
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_device_without_the_token_is_refused(self) -> None:
        client = TestClient(server.app, client=("192.168.1.20", 5000))
        self.assertEqual(401, client.get("/api/docs").status_code)
        self.assertEqual(401, client.get("/api/docs", params={"token": "wrong"}).status_code)

    def test_the_token_link_sets_a_cookie_that_is_then_accepted(self) -> None:
        client = TestClient(server.app, client=("192.168.1.20", 5000), follow_redirects=False)
        first = client.get("/api/docs", params={"token": "s3cret-token"})
        self.assertEqual(303, first.status_code)
        cookie = first.headers["set-cookie"].lower()
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=lax", cookie)
        self.assertEqual(200, client.get("/api/docs").status_code)

    def test_this_machine_needs_no_token(self) -> None:
        client = TestClient(server.app, client=LOOPBACK, base_url="http://127.0.0.1:8765")
        self.assertEqual(200, client.get("/api/docs").status_code)

    def test_a_rebound_name_reaching_loopback_is_refused(self) -> None:
        client = TestClient(server.app, client=LOOPBACK, base_url="http://evil.example:8765")
        self.assertEqual(403, client.get("/api/docs").status_code)


class FilmImageGuardTests(unittest.TestCase):
    def test_a_doc_id_that_is_not_a_store_id_never_reaches_the_path(self) -> None:
        with temp_home():
            client = TestClient(server.app)
            with mock.patch.object(film, "scene_image_path",
                                   side_effect=AssertionError("path built from a bad id")):
                for doc_id in ("..", "..%5C..%5Cwindows", "ffffffffffff", "ABCDEF123456"):
                    with self.subTest(doc_id=doc_id):
                        response = client.get(f"/api/film/image/{doc_id}/0/0.png")
                        self.assertEqual(404, response.status_code)


class PruneCacheTests(unittest.TestCase):
    def test_the_oldest_clips_go_first_with_their_sidecars(self) -> None:
        with temp_home():
            now = time.time()
            for n in range(5):
                wav = config.CACHE_DIR / f"{n:016x}.wav"
                wav.write_bytes(b"x" * 1000)
                wav.with_suffix(".json").write_text("{}")
                os.utime(wav, (now - 1000 + n, now - 1000 + n))
            removed = engine_mod.prune_cache(limit=2500)
            self.assertEqual(3, removed)
            left = sorted(p.name for p in config.CACHE_DIR.glob("*.wav"))
            self.assertEqual([f"{3:016x}.wav", f"{4:016x}.wav"], left)
            self.assertEqual(2, len(list(config.CACHE_DIR.glob("*.json"))))

    def test_under_the_limit_nothing_is_removed(self) -> None:
        with temp_home():
            (config.CACHE_DIR / f"{1:016x}.wav").write_bytes(b"x" * 10)
            self.assertEqual(0, engine_mod.prune_cache(limit=1000))


class ExportPruneTests(unittest.TestCase):
    def test_only_week_old_exports_are_removed(self) -> None:
        with temp_home():
            old = config.EXPORT_DIR / "old.mp3"
            fresh = config.EXPORT_DIR / "fresh.mp3"
            old.write_bytes(b"x")
            fresh.write_bytes(b"x")
            eight_days = time.time() - 8 * 86400
            os.utime(old, (eight_days, eight_days))
            self.assertEqual(1, export_api._prune_exports())
            self.assertFalse(old.exists())
            self.assertTrue(fresh.exists())


class SidecarGuardTests(unittest.TestCase):
    """The engine sidecar listens on loopback only, which keeps the LAN out but not a
    web page the reader has open."""

    def test_a_cross_site_write_is_refused(self) -> None:
        client = TestClient(engine_api.app, client=LOOPBACK, base_url="http://127.0.0.1:8931")
        response = client.post(
            "/api/film/scene/regenerate",
            content=b'{"doc":"abcdefabcdef","chapter":0,"index":0}',
            headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
        )
        self.assertEqual(403, response.status_code)

    def test_a_rebound_host_is_refused(self) -> None:
        client = TestClient(engine_api.app, client=LOOPBACK, base_url="http://evil.example:8931")
        self.assertEqual(403, client.get("/health").status_code)

    def test_this_machine_is_answered(self) -> None:
        with temp_home():
            with TestClient(engine_api.app, client=LOOPBACK,
                            base_url="http://127.0.0.1:8931") as client:
                self.assertEqual(200, client.get("/api/engine/version").status_code)


if __name__ == "__main__":
    unittest.main()

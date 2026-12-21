"""Server structure from docs/REVIEW-2026-12.md (S5, structure 4)."""
from __future__ import annotations

import unittest
from unittest import mock

from fastapi.testclient import TestClient

from murmur import access, config, server

REMOTE = ("192.168.1.30", 50000)
TOKEN = "s3cret-token-0123456789"


def remote_client() -> TestClient:
    client = TestClient(server.app, client=REMOTE, base_url="http://192.168.1.10:8765")
    client.cookies.set("murmur_token", TOKEN)
    return client


class LazyAccessTests(unittest.TestCase):
    """access.PUBLIC/TOKEN were frozen at import: right only if runtime.apply ran first."""

    def test_public_follows_the_config_at_call_time(self) -> None:
        with mock.patch.object(config, "PUBLIC", True):
            self.assertTrue(access.public())
        with mock.patch.object(config, "PUBLIC", False):
            self.assertFalse(access.public())

    def test_no_token_when_private(self) -> None:
        with mock.patch.object(config, "PUBLIC", False):
            self.assertEqual("", access.token())


class RemoteTokenCannotChangeTheMachineTests(unittest.TestCase):
    """S5: a remote token could install multi-GB engines and turn remote access on/off."""

    def setUp(self) -> None:
        for patch in (mock.patch.object(server, "PUBLIC", True),
                      mock.patch.object(server, "TOKEN", TOKEN)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_installs_are_refused_from_another_device(self) -> None:
        client = remote_client()
        for method, path in (("post", "/api/engine/setup"), ("post", "/api/ffmpeg"),
                             ("post", "/api/voice-model"), ("post", "/api/translate/model"),
                             ("post", "/api/translate"), ("post", "/api/engine/restart"),
                             ("post", "/api/search/model")):
            with self.subTest(path=path):
                response = getattr(client, method)(path, json={})
                self.assertEqual(403, response.status_code, response.text[:200])

    def test_remote_access_cannot_be_switched_from_another_device(self) -> None:
        with mock.patch("murmur.store.set_settings") as saved:
            response = remote_client().put("/api/settings", json={"remoteAccess": False})
        self.assertEqual(403, response.status_code)
        saved.assert_not_called()

    def test_reading_settings_still_work_from_another_device(self) -> None:
        with mock.patch("murmur.store.set_settings", return_value={"speed": 1.2}) as saved:
            response = remote_client().put("/api/settings", json={"speed": 1.2})
        self.assertEqual(200, response.status_code, response.text[:200])
        saved.assert_called_once()


if __name__ == "__main__":
    unittest.main()

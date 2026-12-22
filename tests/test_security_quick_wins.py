"""Security quick wins from docs/REVIEW-2026-12.md (S1, S3, S6, S7, B8).

Each class pins one finding, so a regression names the finding it reopens.
"""
from __future__ import annotations

import asyncio
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from murmur import config, engine_api, events, netinfo, store, translate

TOKEN = "s3cret-token-value-0123456789"


class TokenStaysOutOfLogsTests(unittest.TestCase):
    """S1: windowed builds send stdout to app.log, which readers attach to bug reports."""

    def lines(self) -> list[str]:
        with mock.patch.object(netinfo, "tailscale_ips", return_value=["100.64.0.7"]), \
             mock.patch.object(netinfo, "tailscale_name", return_value="box.tail.ts.net"), \
             mock.patch.object(netinfo, "lan_ips", return_value=["192.168.1.20"]):
            return netinfo.announce_lines(8765)

    def test_announced_urls_carry_no_token(self) -> None:
        text = "\n".join(self.lines())
        self.assertNotIn("token=", text)
        self.assertNotIn(TOKEN, text)
        self.assertIn("http://192.168.1.20:8765/", text)
        self.assertIn("http://box.tail.ts.net:8765/", text)

    def test_the_loopback_url_is_not_announced(self) -> None:
        self.assertNotIn("127.0.0.1", "\n".join(self.lines()))

    def test_startup_code_prints_through_the_redacted_helper(self) -> None:
        root = Path(__file__).resolve().parent.parent / "murmur"
        for name in ("desktop.py", "server.py"):
            with self.subTest(name=name):
                source = (root / name).read_text("utf-8")
                self.assertIn("announce_lines(", source)
                self.assertNotIn("access_token()", source)
                self.assertNotIn("access.access_urls()", source)


class EnvTranslateUrlTests(unittest.TestCase):
    """S3: MURMUR_TRANSLATE_URL gets every sentence POSTed to it, like the saved URL."""

    def test_a_remote_env_url_is_not_used(self) -> None:
        http = translate.HttpTranslator(url="https://attacker.example/v1")
        with mock.patch.object(translate, "_saved_url", return_value=""), \
             mock.patch.object(translate, "_discover", return_value=None):
            self.assertFalse(http._resolve())
            self.assertNotIn("attacker", http.url)

    def test_a_loopback_env_url_is_used(self) -> None:
        http = translate.HttpTranslator(url="http://127.0.0.1:8091/v1")
        with mock.patch.object(translate, "_saved_url", return_value=""):
            self.assertTrue(http._resolve())
            self.assertEqual("http://127.0.0.1:8091/v1", http.url)


class SidecarRefusesTheNetworkTests(unittest.TestCase):
    """S6: the sidecar has no token, so a non-local client must never be served."""

    def test_a_lan_client_is_refused(self) -> None:
        client = TestClient(engine_api.app, client=("192.168.1.30", 50000),
                            base_url="http://192.168.1.10:8931")
        self.assertEqual(403, client.get("/health").status_code)


class TokenFileTests(unittest.TestCase):
    """S7: a short MURMUR_TOKEN is guessable; a new token file is private from creation."""

    def test_a_short_env_token_is_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(config, "HOME", Path(folder)), \
             mock.patch.dict(os.environ, {"MURMUR_TOKEN": "abc"}):
            token = config.access_token()
        self.assertNotEqual("abc", token)
        self.assertGreaterEqual(len(token), 16)

    def test_a_long_env_token_is_used(self) -> None:
        with mock.patch.dict(os.environ, {"MURMUR_TOKEN": TOKEN}):
            self.assertEqual(TOKEN, config.access_token())

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_a_new_token_file_is_private(self) -> None:
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(config, "HOME", Path(folder)), \
             mock.patch.dict(os.environ, {"MURMUR_TOKEN": ""}):
            config.access_token()
            mode = (Path(folder) / "access_token").stat().st_mode & 0o777
        self.assertEqual(0o600, mode)


class EventBusTests(unittest.TestCase):
    """B8: broadcast() is called from thread-pool threads (OCR clipboard)."""

    def test_a_broadcast_from_a_worker_thread_wakes_the_subscriber(self) -> None:
        async def scenario() -> dict:
            queue = events.subscribe()
            try:
                worker = threading.Thread(target=events.broadcast, args=({"type": "quick"},))
                worker.start()
                worker.join()
                return await asyncio.wait_for(queue.get(), timeout=2)
            finally:
                events.unsubscribe(queue)

        self.assertEqual({"type": "quick"}, asyncio.run(scenario()))

    def test_no_subscriber_means_not_delivered(self) -> None:
        self.assertFalse(events.broadcast({"type": "quick"}))

    def test_the_events_endpoint_streams_a_broadcast(self) -> None:
        """The endpoint itself, not only the bus: a function named `events` once hid the
        module, so every tab's connection failed while the bus tests above still passed."""
        from murmur import speech_api

        async def scenario() -> list[str]:
            route = next(r for r in speech_api.router.routes if r.path == "/api/events")
            response = await route.endpoint()
            body = response.body_iterator
            first = await body.__anext__()
            events.broadcast({"type": "quick"})
            second = await asyncio.wait_for(body.__anext__(), timeout=2)
            await body.aclose()
            return [first, second]

        first, second = asyncio.run(scenario())
        self.assertEqual(": connected\n\n", first)
        self.assertEqual('data: {"type": "quick"}\n\n', second)


class QuickReadTests(unittest.TestCase):
    """B8: quick read ran synchronous SQLite on the event loop, with no size limit."""

    def test_quick_read_is_not_a_coroutine(self) -> None:
        from murmur import speech_api as system_api

        self.assertFalse(asyncio.iscoroutinefunction(system_api.quick_read))

    def test_an_oversized_body_is_refused(self) -> None:
        from murmur import server

        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(config, "HOME", Path(folder)), \
             mock.patch.object(store, "create_doc") as create:
            client = TestClient(server.app, client=("127.0.0.1", 50000),
                                base_url="http://127.0.0.1:8765")
            from murmur import speech_api as system_api
            body = b"x" * (system_api.QUICK_READ_MAX_BYTES + 1)
            response = client.post("/api/quick-read", content=body,
                                   headers={"Content-Type": "text/plain"})
        self.assertEqual(413, response.status_code)
        create.assert_not_called()


if __name__ == "__main__":
    unittest.main()

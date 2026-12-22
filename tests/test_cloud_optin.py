"""Cloud AI opt-in for the Librarian (docs/LIBRARIAN.md decision 5): keys never leak.

The keychain is an in-memory backend here; the real Credential Manager is never touched.
Each test that handles a key checks that the key does not appear in the place under test.
"""
from __future__ import annotations

import contextlib
import io
import sqlite3
import unittest
from unittest import mock

import keyring
from fastapi.testclient import TestClient
from keyring.backend import KeyringBackend

from murmur import apikeys, config, store
from murmur.llm import claude
from tests.test_search import temp_home

KEY = "sk-ant-api03-" + "Q" * 40 + "-unique-marker-7781"
LOCAL = ("127.0.0.1", 50000)
REMOTE = ("192.168.1.30", 50000)


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self) -> None:
        super().__init__()
        self.items: dict[tuple[str, str], str] = {}

    def set_password(self, service, username, password):
        self.items[(service, username)] = password

    def get_password(self, service, username):
        return self.items.get((service, username))

    def delete_password(self, service, username):
        self.items.pop((service, username), None)


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.previous = keyring.get_keyring()
        self.ring = MemoryKeyring()
        keyring.set_keyring(self.ring)
        self.addCleanup(keyring.set_keyring, self.previous)
        home = temp_home()
        self.home = home.__enter__()
        self.addCleanup(home.__exit__, None, None, None)
        check = mock.patch.object(claude, "check_key", return_value="")
        check.start()
        self.addCleanup(check.stop)

    def client(self, where=LOCAL) -> TestClient:
        from murmur import server

        host = "127.0.0.1" if where == LOCAL else "192.168.1.10"
        return TestClient(server.app, client=where, base_url=f"http://{host}:8765")

    def save_key(self) -> None:
        response = self.client().post("/api/librarian/key", json={"provider": "claude", "key": KEY})
        self.assertEqual(200, response.status_code, response.text[:200])


class HardeningTests(Base):
    """2026-12-22 hardening, after the first live run with a real key."""

    def test_no_read_route_anywhere_returns_the_key(self) -> None:
        """Every GET route the app has, not a list that goes stale as routes are added
        (the live check on a real key covered 33 of 38; the rest stream media)."""
        import re
        from murmur import server
        from tests.test_search import UNITS, make_doc

        self.save_key()
        doc = make_doc("Book", UNITS)
        client = self.client()
        paths = server.app.openapi()["paths"]
        checked = 0
        for path, operations in sorted(paths.items()):
            if "get" not in operations or path == "/api/events":
                continue
            url = re.sub(r"\{doc_id\}", doc["id"], path)
            url = re.sub(r"\{[^}]+\}", "0", url)
            with self.subTest(path=path):
                self.assertNotIn(KEY, client.get(url).text)
            checked += 1
        self.assertGreater(checked, 30)

    def test_private_api_responses_are_not_cached_and_all_are_nosniff(self) -> None:
        client = self.client()
        for path in ("/api/librarian", "/api/notes", "/api/cards", "/api/glossaries"):
            with self.subTest(path=path):
                response = client.get(path)
                self.assertEqual("no-store", response.headers.get("cache-control"))
                self.assertEqual("nosniff", response.headers.get("x-content-type-options"))
        refused = client.post("/api/librarian/ask", json={"question": "q"},
                              headers={"Origin": "https://evil.example"})
        self.assertEqual(403, refused.status_code)
        self.assertEqual("nosniff", refused.headers.get("x-content-type-options"))
        self.assertEqual("nosniff", client.get("/api/settings").headers.get("x-content-type-options"))

    def test_one_paid_question_at_a_time(self) -> None:
        import threading
        from murmur.llm.provider import ChatResult

        store.set_settings({"librarianEnabled": True})
        entered, release = threading.Event(), threading.Event()

        class Paid:
            name, cloud, model = "claude", True, "claude-opus-5-5"

            def available(self):
                return True

            def chat(self, messages, tools=None, **_):
                entered.set()
                release.wait(5)
                return ChatResult(text="An answer.")

        results = {}
        with mock.patch("murmur.librarian_api._provider", return_value=Paid()):
            client = self.client()
            first = threading.Thread(target=lambda: results.update(
                first=client.post("/api/librarian/ask", json={"question": "One?"})))
            first.start()
            self.assertTrue(entered.wait(5))
            second = client.post("/api/librarian/ask", json={"question": "Two?"})
            release.set()
            first.join(10)
        self.assertEqual(429, second.status_code)
        self.assertIn("already answering", second.json()["detail"])
        self.assertEqual(200, results["first"].status_code)
        # The slot is free again afterwards.
        with mock.patch("murmur.librarian_api._provider", return_value=Paid()):
            release.set()
            self.assertEqual(200, self.client().post("/api/librarian/ask",
                                                     json={"question": "Three?"}).status_code)


class KeyStorageTests(Base):
    def test_the_key_lands_in_the_keychain_and_nowhere_else(self) -> None:
        self.save_key()
        self.assertEqual(KEY, self.ring.items[("Rhapsode", "api-key:claude")])
        for name in ("murmur.db", "search.db"):
            path = self.home / name
            if path.exists():
                store.close()
                self.assertNotIn(KEY.encode(), path.read_bytes(), name)
        self.assertNotIn(KEY, repr(store.get_settings()))

    def test_no_route_returns_the_key(self) -> None:
        self.save_key()
        client = self.client()
        for path in ("/api/librarian", "/api/settings", "/api/health"):
            with self.subTest(path=path):
                self.assertNotIn(KEY, client.get(path).text)
        status = client.get("/api/librarian").json()
        claude_row = [p for p in status["providers"] if p["id"] == "claude"][0]
        self.assertTrue(claude_row["hasKey"])

    def test_nothing_prints_the_key(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.save_key()
            self.client().get("/api/librarian")
            self.client().delete("/api/librarian/key", params={"provider": "claude"})
        self.assertNotIn(KEY, out.getvalue() + err.getvalue())

    def test_a_keychain_failure_does_not_echo_the_key(self) -> None:
        class Leaky(MemoryKeyring):
            def set_password(self, service, username, password):
                raise RuntimeError(f"backend exploded holding {password}")

        keyring.set_keyring(Leaky())
        response = self.client().post("/api/librarian/key", json={"provider": "claude", "key": KEY})
        self.assertEqual(500, response.status_code)
        self.assertNotIn(KEY, response.text)

    def test_a_rejected_key_is_not_saved_and_not_echoed(self) -> None:
        with mock.patch.object(claude, "check_key", return_value="Anthropic did not accept that key."):
            response = self.client().post("/api/librarian/key", json={"provider": "claude", "key": KEY})
        self.assertEqual(400, response.status_code)
        self.assertNotIn(KEY, response.text)
        self.assertEqual({}, self.ring.items)

    def test_junk_is_refused_before_any_network_call(self) -> None:
        with mock.patch.object(claude, "check_key") as check:
            response = self.client().post("/api/librarian/key",
                                          json={"provider": "claude", "key": "hello world"})
        self.assertEqual(400, response.status_code)
        check.assert_not_called()

    def test_the_provider_object_does_not_show_its_key(self) -> None:
        provider = claude.ClaudeProvider(api_key=KEY)
        self.assertNotIn(KEY, repr(provider))
        self.assertNotIn(KEY, str(provider))


class ConsentAndChoiceTests(Base):
    def provider_name(self) -> str:
        from murmur import librarian_api

        return librarian_api._provider().name

    def test_local_by_default(self) -> None:
        self.assertEqual("local", store.get_settings()["librarianProvider"])
        self.assertEqual("local", self.provider_name())

    def test_cloud_needs_the_key_and_the_notice(self) -> None:
        store.set_settings({"librarianProvider": "claude"})
        self.assertEqual("local", self.provider_name(), "no key, no notice: stay local")
        self.save_key()
        self.assertEqual("local", self.provider_name(), "key but no notice accepted: stay local")
        self.client().post("/api/librarian/consent", json={"provider": "claude"})
        self.assertEqual("claude", self.provider_name())

    def test_removing_the_key_falls_back_to_local_and_forgets_consent(self) -> None:
        self.save_key()
        self.client().post("/api/librarian/consent", json={"provider": "claude"})
        store.set_settings({"librarianProvider": "claude"})
        self.client().delete("/api/librarian/key", params={"provider": "claude"})
        settings = store.get_settings()
        self.assertEqual("local", settings["librarianProvider"])
        self.assertEqual([], settings["librarianCloudConsent"])
        self.assertEqual("local", self.provider_name())

    def test_the_notice_names_what_is_sent(self) -> None:
        status = self.client().get("/api/librarian").json()
        notice = [p for p in status["providers"] if p["id"] == "claude"][0]["notice"]
        self.assertIn("passages", notice)
        self.assertIn("stay on this computer", notice)


class RemoteDeviceTests(Base):
    """A phone with the reading link must not move the reader's books to the cloud."""

    def setUp(self) -> None:
        super().setUp()
        from murmur import server

        for patch in (mock.patch.object(server, "PUBLIC", True),
                      mock.patch.object(server, "TOKEN", "tok-0123456789abcdef")):
            patch.start()
            self.addCleanup(patch.stop)

    def remote(self) -> TestClient:
        client = self.client(REMOTE)
        client.cookies.set("murmur_token", "tok-0123456789abcdef")
        return client

    def test_a_remote_device_cannot_save_a_key_or_consent_or_switch_to_cloud(self) -> None:
        client = self.remote()
        self.assertEqual(403, client.post("/api/librarian/key",
                                          json={"provider": "claude", "key": KEY}).status_code)
        self.assertEqual(403, client.post("/api/librarian/consent",
                                          json={"provider": "claude"}).status_code)
        self.assertEqual(403, client.put("/api/settings",
                                         json={"librarianProvider": "claude"}).status_code)
        self.assertEqual(403, client.put("/api/settings",
                                         json={"librarianCloudConsent": ["claude"]}).status_code)
        self.assertEqual({}, self.ring.items)


class ReviewFindingsTests(Base):
    """The security review's findings, each pinned (docs/LIBRARIAN.md decision 5)."""

    def test_no_malformed_request_echoes_the_key(self) -> None:
        client = self.client()
        for body in ({"provider": "claude", "key": KEY + "Q" * 400}, {"key": KEY},
                     {"provider": "claude", "key": [KEY]}):
            with self.subTest(body=str(body)[:40]):
                response = client.post("/api/librarian/key", json=body)
                self.assertGreaterEqual(response.status_code, 400)
                self.assertNotIn(KEY, response.text)
        response = client.post("/api/librarian/key", content=f"not json {KEY}",
                               headers={"Content-Type": "application/json"})
        self.assertNotIn(KEY, response.text)

    def test_no_validation_error_anywhere_echoes_input(self) -> None:
        response = self.client().post("/api/librarian/ask", json={"question": KEY * 30})
        self.assertNotIn(KEY, response.text)

    def test_cloud_set_up_but_a_remote_question_uses_the_local_model(self) -> None:
        from murmur import librarian_api

        self.save_key()
        self.client().post("/api/librarian/consent", json={"provider": "claude"})
        store.set_settings({"librarianProvider": "claude"})
        self.assertEqual("claude", librarian_api._provider(True).name)
        self.assertEqual("local", librarian_api._provider(False).name)

    def test_developer_mode_is_reported_not_hidden(self) -> None:
        with mock.patch.dict("os.environ", {"MURMUR_DEV_CLAUDE": "1"}):
            status = self.client().get("/api/librarian").json()
        self.assertEqual("local", status["provider"])
        self.assertEqual("claude", status["answering"])
        self.assertTrue(status["developerMode"])

    def test_a_rejected_saved_key_points_to_settings(self) -> None:
        import anthropic

        provider = claude.ClaudeProvider(api_key=KEY, client=mock.Mock())
        provider.client().beta.messages.create.side_effect = anthropic.AuthenticationError(
            message="bad", response=mock.Mock(status_code=401, headers={}), body=None)
        with self.assertRaises(Exception) as caught:
            provider.chat([{"role": "user", "content": "q"}])
        self.assertIn("Settings", str(caught.exception))
        self.assertNotIn(KEY, str(caught.exception))


class RemoteEnableTests(RemoteDeviceTests):
    def test_a_remote_device_cannot_turn_the_librarian_on(self) -> None:
        self.assertEqual(403, self.remote().put("/api/settings",
                                                json={"librarianEnabled": True}).status_code)


class KeyCheckTests(unittest.TestCase):
    def test_an_unexpected_error_is_a_sentence_not_a_traceback(self) -> None:
        import anthropic

        with mock.patch.object(anthropic, "Anthropic") as client_cls:
            client_cls.return_value.models.list.side_effect = ValueError(f"weird {KEY}")
            problem = claude.check_key(KEY)
        self.assertEqual("The key could not be checked (ValueError).", problem)

    def test_a_rejected_key_message_does_not_repeat_it(self) -> None:
        import anthropic

        error = anthropic.AuthenticationError(
            message=f"invalid x-api-key {KEY}", response=mock.Mock(status_code=401, headers={}),
            body=None)
        with mock.patch.object(anthropic, "Anthropic") as client_cls:
            client_cls.return_value.models.list.side_effect = error
            problem = claude.check_key(KEY)
        self.assertEqual("Anthropic did not accept that key.", problem)


if __name__ == "__main__":
    unittest.main()

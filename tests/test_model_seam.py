"""Translation fixes and the model seam (docs/REVIEW-2026-12.md B2, B5, B6; structure 1).

The seam is what the Librarian's LocalProvider stands on: one OpenAI-compatible
transport, one endpoint resolver (saved > environment > discovery, loopback only),
and a provider interface that returns text, tool calls, usage and a stop reason.
"""
from __future__ import annotations

import threading
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from murmur import speak, store, translate
from murmur.llm import openai_compat, provider


class FakeResponse:
    def __init__(self, status: int, payload: dict | None = None) -> None:
        self.status_code = status
        self._payload = payload or {}
        self.text = str(payload)

    def json(self) -> dict:
        return self._payload


class SavedModelTests(unittest.TestCase):
    """B2: connecting a server saved its URL but threw away the model it offered."""

    def test_connecting_saves_the_model_too(self) -> None:
        from murmur import server

        checked = {"ok": True, "url": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b",
                   "models": ["qwen2.5:7b"]}
        with mock.patch.object(translate, "check_url", return_value=checked), \
             mock.patch.object(store, "set_settings") as saved, \
             mock.patch.object(translate, "reset_discovery"), \
             mock.patch.object(translate.translator, "status", return_value={}):
            client = TestClient(server.app, client=("127.0.0.1", 50000),
                                base_url="http://127.0.0.1:8765")
            response = client.post("/api/translate", json={"url": "http://127.0.0.1:11434/v1"})
        self.assertEqual(200, response.status_code)
        saved.assert_called_with({"translateUrl": "http://127.0.0.1:11434/v1",
                                  "translateModel": "qwen2.5:7b"})

    def test_the_saved_model_is_the_one_used(self) -> None:
        http = translate.HttpTranslator(url="")
        with mock.patch.object(store, "get_settings",
                               return_value={"translateUrl": "http://127.0.0.1:11434/v1",
                                             "translateModel": "qwen2.5:7b"}):
            endpoint = http.resolve()
        self.assertEqual("qwen2.5:7b", endpoint.model)
        self.assertEqual("http://127.0.0.1:11434/v1", endpoint.base)


class PureResolveTests(unittest.TestCase):
    """B5: _resolve cleared the shared translator's URL while it probed for a server."""

    def test_resolving_never_clears_the_url_another_thread_is_using(self) -> None:
        http = translate.HttpTranslator(url="")
        http.url = "http://127.0.0.1:8091/v1"
        seen: list[str] = []

        def slow_discover():
            seen.append(http.url)  # what a translate() on another thread would read now
            return ("http://127.0.0.1:8080/v1/chat/completions", "m")

        with mock.patch.object(translate, "_saved_url", return_value=""), \
             mock.patch.object(translate, "_discover", side_effect=slow_discover):
            endpoint = http.resolve()
        self.assertEqual(["http://127.0.0.1:8091/v1"], seen)
        self.assertEqual("http://127.0.0.1:8080/v1", endpoint.base)

    def test_translate_posts_to_the_endpoint_it_resolved(self) -> None:
        http = translate.HttpTranslator(url="http://127.0.0.1:8091/v1")
        answer = {"choices": [{"message": {"content": "Hola."}}]}
        with mock.patch.object(translate, "_saved_url", return_value=""), \
             mock.patch("httpx.Client") as client_cls:
            client = client_cls.return_value.__enter__.return_value
            client.post.return_value = FakeResponse(200, answer)
            out = http.translate("Hello.", "es")
        self.assertEqual("Hola.", out["text"])
        self.assertEqual("http://127.0.0.1:8091/v1/chat/completions",
                         client.post.call_args.args[0])


class CacheKeyTests(unittest.TestCase):
    """B6: a fallback translation was cached under the backend that failed."""

    def test_the_cache_key_names_the_backend_that_translated(self) -> None:
        chain = mock.Mock()
        chain.backend.return_value = "local"
        chain.available.return_value = True
        chain.translate.return_value = {"text": "Hola.", "translated": True,
                                        "source": "en", "backend": "http"}
        with mock.patch.object(translate, "translator", chain), \
             mock.patch.object(store, "translation_get", return_value=None), \
             mock.patch.object(store, "translation_put") as put, \
             mock.patch("murmur.language.detect", return_value="en"):
            speak.prepare("Hello there.", "ef_dora")
        key = put.call_args.args[0]
        self.assertEqual(speak._cache_key("http", "es", "Hello there."), key)

    def test_the_chain_reports_which_backend_answered(self) -> None:
        chain = translate.TranslatorChain()
        with mock.patch.object(chain, "_pick", return_value=chain.local), \
             mock.patch.object(chain.local, "translate", side_effect=RuntimeError("boom")), \
             mock.patch.object(chain.http, "available", return_value=True), \
             mock.patch.object(chain.http, "translate",
                               return_value={"text": "Hola.", "translated": True}):
            out = chain.translate("Hello.", "es")
        self.assertEqual("http", out["backend"])


class TransportTests(unittest.TestCase):
    def test_list_models(self) -> None:
        payload = {"data": [{"id": "a"}, {"id": "b"}]}
        with mock.patch("httpx.Client") as client_cls:
            client_cls.return_value.__enter__.return_value.get.return_value = FakeResponse(200, payload)
            self.assertEqual(["a", "b"], openai_compat.list_models("http://127.0.0.1:1/v1"))

    def test_list_models_is_none_when_nothing_answers(self) -> None:
        with mock.patch("httpx.Client") as client_cls:
            client_cls.return_value.__enter__.return_value.get.side_effect = OSError("refused")
            self.assertIsNone(openai_compat.list_models("http://127.0.0.1:1/v1"))

    def test_a_scan_uses_one_client_for_every_port(self) -> None:
        # One client per port (sequential) made the setup probe take seconds on Windows,
        # long enough for the translation card to open after the page had loaded.
        bases = [f"http://127.0.0.1:{port}/v1" for port in (8091, 8080, 8000, 1234, 11434)]
        with mock.patch("httpx.Client") as client_cls:
            client_cls.return_value.__enter__.return_value.get.side_effect = OSError("refused")
            answers = openai_compat.scan(bases)
        self.assertEqual(1, client_cls.call_count)
        self.assertEqual({base: None for base in bases}, answers)

    def test_base_and_chat_urls_agree(self) -> None:
        for url in ("http://127.0.0.1:8091", "http://127.0.0.1:8091/v1/",
                    "http://127.0.0.1:8091/v1/chat/completions"):
            with self.subTest(url=url):
                self.assertEqual("http://127.0.0.1:8091/v1", openai_compat.base_url(url))
                self.assertEqual("http://127.0.0.1:8091/v1/chat/completions",
                                 openai_compat.chat_url(url))


class ProviderTests(unittest.TestCase):
    def test_local_provider_returns_text_tool_calls_and_usage(self) -> None:
        endpoint = openai_compat.Endpoint("http://127.0.0.1:8091/v1", "m", True)
        answer = {
            "choices": [{
                "finish_reason": "tool_calls",
                "message": {"content": None, "tool_calls": [{
                    "id": "call_1", "type": "function",
                    "function": {"name": "search_library", "arguments": '{"query": "lighthouse"}'},
                }]},
            }],
            "usage": {"prompt_tokens": 12, "completion_tokens": 5},
        }
        local = provider.LocalProvider(resolve=lambda: endpoint)
        with mock.patch("httpx.Client") as client_cls:
            client_cls.return_value.__enter__.return_value.post.return_value = FakeResponse(200, answer)
            result = local.chat([{"role": "user", "content": "Where is the lighthouse?"}],
                                tools=[{"name": "search_library", "description": "d",
                                        "input_schema": {"type": "object"}}])
        self.assertEqual("tool_use", result.stop_reason)
        self.assertEqual("search_library", result.tool_calls[0].name)
        self.assertEqual({"query": "lighthouse"}, result.tool_calls[0].arguments)
        self.assertEqual(12, result.usage["input_tokens"])

    def test_local_provider_is_unavailable_without_an_endpoint(self) -> None:
        self.assertFalse(provider.LocalProvider(resolve=lambda: None).available())

    def test_the_default_local_provider_uses_the_translation_resolver(self) -> None:
        endpoint = openai_compat.Endpoint("http://127.0.0.1:8091/v1", "m", False)
        with mock.patch.object(translate, "resolve_endpoint", return_value=endpoint):
            self.assertTrue(provider.LocalProvider().available())

    def test_a_remote_endpoint_is_never_used(self) -> None:
        endpoint = openai_compat.Endpoint("https://attacker.example/v1", "m", False)
        self.assertFalse(provider.LocalProvider(resolve=lambda: endpoint).available())


if __name__ == "__main__":
    unittest.main()

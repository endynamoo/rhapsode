"""The developer-only Claude provider: conversion and gating, without a network call."""
from __future__ import annotations

import json
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from murmur.llm import claude, openai_compat, provider
from murmur.llm.openai_compat import TransportError
from tests.test_search import temp_home

HISTORY = [
    {"role": "system", "content": "You are the Librarian."},
    {"role": "user", "content": "Who lit the lights?"},
    {"role": "assistant", "content": "", "tool_calls": [
        {"id": "auto_search_0", "type": "function",
         "function": {"name": "search_library", "arguments": '{"query": "lights"}'}}]},
    {"role": "tool", "tool_call_id": "auto_search_0", "content": json.dumps({"passages": []})},
    {"role": "assistant", "content": "", "_raw": ["NATIVE-BLOCKS"], "tool_calls": [
        {"id": "toolu_1", "type": "function",
         "function": {"name": "read_passage", "arguments": '{"cite": "x:1"}'}}]},
    {"role": "tool", "tool_call_id": "toolu_1", "content": json.dumps({"error": "nope"})},
]


class ConversionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.system, self.messages = claude.to_claude(HISTORY)

    def test_system_becomes_the_system_parameter(self) -> None:
        self.assertEqual("You are the Librarian.", self.system)
        self.assertNotIn("system", [m["role"] for m in self.messages])

    def test_an_agent_built_turn_is_converted_to_tool_use(self) -> None:
        block = self.messages[1]["content"][0]
        self.assertEqual(("tool_use", "auto_search_0", "search_library", {"query": "lights"}),
                         (block["type"], block["id"], block["name"], block["input"]))

    def test_a_claude_turn_is_replayed_unchanged(self) -> None:
        self.assertEqual(["NATIVE-BLOCKS"], self.messages[3]["content"])

    def test_tool_results_are_user_blocks_and_errors_are_marked(self) -> None:
        result = self.messages[4]["content"][0]
        self.assertEqual(("user", "tool_result", "toolu_1", True),
                         (self.messages[4]["role"], result["type"], result["tool_use_id"],
                          result.get("is_error")))

    def test_roles_alternate(self) -> None:
        roles = [m["role"] for m in self.messages]
        self.assertEqual(["user", "assistant", "user", "assistant", "user"], roles)


class GatingTests(unittest.TestCase):
    def test_off_unless_the_developer_flag_is_set(self) -> None:
        with mock.patch.dict(os.environ, {"MURMUR_DEV_CLAUDE": ""}):
            self.assertFalse(claude.ClaudeProvider().available())
        with mock.patch.dict(os.environ, {"MURMUR_DEV_CLAUDE": "1"}):
            self.assertTrue(claude.ClaudeProvider().available())

    def test_the_librarian_uses_the_local_model_by_default(self) -> None:
        from murmur import librarian_api
        from tests.test_search import temp_home

        with temp_home(), mock.patch.dict(os.environ, {"MURMUR_DEV_CLAUDE": ""}):
            self.assertEqual("local", librarian_api._provider().name)
        with temp_home(), mock.patch.dict(os.environ, {"MURMUR_DEV_CLAUDE": "1"}):
            self.assertEqual("claude", librarian_api._provider().name)


class ResponseTests(unittest.TestCase):
    def response(self, **overrides):
        content = [SimpleNamespace(type="thinking", thinking=""),
                   SimpleNamespace(type="text", text="Searching."),
                   SimpleNamespace(type="tool_use", id="toolu_9", name="search_library",
                                   input={"query": "lights"})]
        data = dict(content=content, stop_reason="tool_use", model="claude-opus-5-5",
                    usage=SimpleNamespace(input_tokens=100, output_tokens=20,
                                          cache_read_input_tokens=80,
                                          cache_creation_input_tokens=0))
        data.update(overrides)
        return SimpleNamespace(**data)

    def provider_with(self, response):
        client = mock.Mock()
        client.beta.messages.create.return_value = response
        return claude.ClaudeProvider(client=client), client

    def test_tool_calls_usage_and_the_native_reply(self) -> None:
        provider_, client = self.provider_with(self.response())
        result = provider_.chat([{"role": "user", "content": "q"}],
                                tools=[{"name": "search_library", "description": "d",
                                        "input_schema": {"type": "object", "properties": {},
                                                         "additionalProperties": False}}])
        self.assertEqual("tool_use", result.stop_reason)
        self.assertEqual({"query": "lights"}, result.tool_calls[0].arguments)
        self.assertEqual(80, result.usage["cache_read_input_tokens"])
        self.assertEqual(3, len(result.raw), "every block, thinking included, kept for replay")
        sent = client.beta.messages.create.call_args.kwargs
        self.assertTrue(sent["tools"][0]["strict"])
        self.assertNotIn("temperature", sent)
        self.assertNotIn("tool_choice", sent, "forced tool choice is a 400 on Opus 5.5")
        self.assertEqual("default", sent["fallbacks"])

    def test_a_refusal_is_reported_not_parsed(self) -> None:
        refused = self.response(stop_reason="refusal", content=[],
                                stop_details=SimpleNamespace(category="cyber"))
        provider_, _ = self.provider_with(refused)
        result = provider_.chat([{"role": "user", "content": "q"}])
        self.assertEqual("refusal", result.stop_reason)
        self.assertIn("cyber", result.text)


class StrictSchemaTests(unittest.TestCase):
    def test_the_real_tools_have_no_keywords_strict_mode_rejects(self) -> None:
        from murmur.librarian import tools

        sent = json.dumps(claude._claude_tools(tools.SPECS))
        for keyword in ("minimum", "maximum"):
            self.assertNotIn(f'"{keyword}"', sent)
        self.assertIn('"additionalProperties": false', sent)


class LocalProviderStripsNativeRepliesTests(unittest.TestCase):
    def test_raw_never_reaches_llama_cpp(self) -> None:
        endpoint = openai_compat.Endpoint("http://127.0.0.1:8091/v1", "m", True)
        local = provider.LocalProvider(resolve=lambda: endpoint)
        with mock.patch.object(provider, "chat",
                               return_value={"choices": [{"message": {"content": "ok"}}]}) as post:
            local.chat([{"role": "assistant", "content": "x", "_raw": object()}])
        self.assertNotIn("_raw", post.call_args.args[1]["messages"][0])



class TimeLimitTests(unittest.TestCase):
    """A stalled call once left the panel spinning for minutes (end-to-end run)."""

    def test_the_client_gets_our_limits_not_the_sdks(self) -> None:
        import anthropic

        with mock.patch.object(anthropic, "Anthropic") as client_cls:
            claude.ClaudeProvider(api_key="sk-ant-api03-" + "Q" * 40).client()
            claude.ClaudeProvider().client()
        for made in client_cls.call_args_list:
            self.assertEqual(claude.REQUEST_TIMEOUT, made.kwargs["timeout"])
            self.assertEqual(1, made.kwargs["max_retries"])
        self.assertLessEqual(claude.REQUEST_TIMEOUT, 90)

    def test_a_timeout_is_a_plain_message(self) -> None:
        import anthropic
        import httpx

        client = mock.Mock()
        client.beta.messages.create.side_effect = anthropic.APITimeoutError(
            request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
        with self.assertRaises(TransportError) as caught:
            claude.ClaudeProvider(client=client).chat([{"role": "user", "content": "q"}])
        self.assertEqual(504, caught.exception.status)
        self.assertIn("took longer than", str(caught.exception))

    def test_a_question_past_its_deadline_stops_with_a_message(self) -> None:
        from murmur.librarian import agent
        from murmur.llm.provider import ChatResult, ToolCall

        class Slow:
            name = "slow"
            calls = 0

            def available(self):
                return True

            def chat(self, messages, tools=None, **_):
                Slow.calls += 1
                return ChatResult(text="", tool_calls=[ToolCall(
                    id=f"c{Slow.calls}", name="search_library", arguments={"query": "x"})],
                    stop_reason="tool_use")

        clock = iter([0.0, 0.0, 10.0, agent.ASK_DEADLINE + 1, agent.ASK_DEADLINE + 2])
        with temp_home(), mock.patch.object(agent, "_now", lambda: next(clock)):
            with self.assertRaises(TransportError) as caught:
                agent.ask("anything?", Slow())
        self.assertEqual(504, caught.exception.status)
        self.assertEqual(2, Slow.calls, "the third call is never made")


if __name__ == "__main__":
    unittest.main()

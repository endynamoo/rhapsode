"""The model interface the Librarian's agents call (docs/LIBRARIAN.md section 5).

`ModelProvider.chat(messages, tools)` returns a `ChatResult`: text, tool calls,
usage and a stop reason, in one shape whichever model answered. Tools are given in
the Anthropic-style shape (`name`, `description`, `input_schema`); each provider
converts them for its own API.

`LocalProvider` talks to the model server on this machine through the same
resolver translation uses, so the reader configures one server for both. A
developer-only Claude provider is added later behind `MURMUR_DEV_CLAUDE=1`.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from .openai_compat import Endpoint, TransportError, chat


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict
    #: Set when the model's arguments were not valid JSON: the call is not run.
    error: str | None = None


@dataclass
class ChatResult:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    #: "end_turn", "tool_use", "max_tokens" or "error".
    stop_reason: str = "end_turn"
    model: str = ""
    #: The provider's own reply, for providers that must get it back unchanged on the
    #: next turn (Claude's thinking blocks). The agent stores it as `_raw`.
    raw: Any = None


class ModelProvider(Protocol):
    name: str

    def available(self) -> bool: ...

    def chat(self, messages: list[dict], tools: list[dict] | None = None, *,
             max_tokens: int = 2048, temperature: float = 0.0) -> ChatResult: ...


_STOP = {"stop": "end_turn", "tool_calls": "tool_use", "length": "max_tokens"}


def _default_resolve() -> Endpoint | None:
    from .. import translate  # lazy: translate imports a lot, and nothing here needs it early

    return translate.resolve_endpoint()


def _openai_tools(tools: list[dict]) -> list[dict]:
    return [{"type": "function", "function": {
        "name": tool["name"],
        "description": tool.get("description", ""),
        "parameters": tool.get("input_schema") or {"type": "object", "properties": {}},
    }} for tool in tools]


def _tool_calls(message: dict) -> list[ToolCall]:
    calls: list[ToolCall] = []
    for index, raw in enumerate(message.get("tool_calls") or []):
        function = raw.get("function") or {}
        text = function.get("arguments") or "{}"
        try:
            arguments = json.loads(text) if isinstance(text, str) else dict(text)
            error = None if isinstance(arguments, dict) else "arguments were not an object"
        except (ValueError, TypeError) as exc:
            arguments, error = {}, f"arguments were not valid JSON: {exc}"
        calls.append(ToolCall(id=str(raw.get("id") or f"call_{index}"),
                              name=str(function.get("name") or ""),
                              arguments=arguments if isinstance(arguments, dict) else {},
                              error=error))
    return calls


class LocalProvider:
    """A model server on this machine (llama.cpp, LM Studio, Ollama's /v1)."""

    name = "local"
    cloud = False

    def __init__(self, resolve: Callable[[], Endpoint | None] | None = None) -> None:
        self._resolve = resolve or _default_resolve

    def endpoint(self) -> Endpoint | None:
        from .. import translate

        found = self._resolve()
        # The resolver already refuses remote addresses; checking again here keeps the
        # rule true for any resolver a caller passes in.
        if found is None or not translate.is_loopback_url(found.base):
            return None
        return found

    def available(self) -> bool:
        return self.endpoint() is not None

    def chat(self, messages: list[dict], tools: list[dict] | None = None, *,
             max_tokens: int = 2048, temperature: float = 0.0) -> ChatResult:
        found = self.endpoint()
        if found is None:
            raise TransportError("No model server on this machine is configured or running.")
        # Only the OpenAI fields: `_raw` (another provider's native reply) is not JSON.
        keep = ("role", "content", "tool_calls", "tool_call_id")
        clean = [{key: m[key] for key in keep if key in m} for m in messages]
        payload: dict = {"model": found.model, "messages": clean, "stream": False,
                         "max_tokens": max_tokens, "temperature": temperature}
        if tools:
            payload["tools"] = _openai_tools(tools)
        data = chat(found.base, payload)
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        usage = data.get("usage") or {}
        calls = _tool_calls(message)
        reason = _STOP.get(choice.get("finish_reason") or "stop", "end_turn")
        if calls and reason == "end_turn":
            reason = "tool_use"  # some servers report "stop" alongside tool calls
        return ChatResult(
            text=str(message.get("content") or ""),
            tool_calls=calls,
            usage={"input_tokens": int(usage.get("prompt_tokens") or 0),
                   "output_tokens": int(usage.get("completion_tokens") or 0)},
            stop_reason=reason,
            model=str(data.get("model") or found.model),
        )

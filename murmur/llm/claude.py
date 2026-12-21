"""Claude provider: developer-only (docs/LIBRARIAN.md section 13, decision 2).

Active only with `MURMUR_DEV_CLAUDE=1`. It is not offered to readers until key
handling (keychain storage, nothing in logs, traces or exports) has its own security
review, so it reads credentials the SDK's standard way: `ant auth login`, or
`ANTHROPIC_API_KEY` in the developer's environment. It never stores a key.

The agent keeps its history in the OpenAI shape the local provider speaks. This
module converts it to the Messages API shape on every call:

* system messages become the `system` parameter (cached: it is byte-stable);
* an assistant turn this provider produced is sent back exactly as Claude returned
  it (`_raw`), thinking blocks included, which Opus 5.5 requires; one built by the
  agent itself (its automatic first search) is converted from `tool_calls`;
* consecutive tool messages become one user message of `tool_result` blocks.

The manual tool loop is the agent's own (agent.py); this is one request per call.
"""
from __future__ import annotations

import json
import os
from typing import Any

from .openai_compat import TransportError
from .provider import ChatResult, ToolCall

DEFAULT_MODEL = "claude-opus-5-5"
#: Server-side fallback on a refusal, routed by category (no model list to maintain).
FALLBACK_BETA = "server-side-fallback-2026-07-01"


def enabled() -> bool:
    return os.environ.get("MURMUR_DEV_CLAUDE", "").strip() == "1"


def _sdk():
    import anthropic

    return anthropic


def to_claude(messages: list[dict]) -> tuple[str, list[dict]]:
    """(system text, Messages API messages) from the agent's OpenAI-shaped history."""
    system: list[str] = []
    out: list[dict] = []
    pending_results: list[dict] = []

    def flush() -> None:
        if pending_results:
            out.append({"role": "user", "content": list(pending_results)})
            pending_results.clear()

    for message in messages:
        role = message.get("role")
        if role == "system":
            system.append(str(message.get("content") or ""))
            continue
        if role == "tool":
            content = str(message.get("content") or "")
            block = {"type": "tool_result", "tool_use_id": message["tool_call_id"],
                     "content": content}
            try:
                if isinstance(json.loads(content), dict) and "error" in json.loads(content):
                    block["is_error"] = True
            except ValueError:
                pass
            pending_results.append(block)
            continue
        flush()
        if role == "assistant":
            raw = message.get("_raw")
            if raw is not None:
                out.append({"role": "assistant", "content": raw})
                continue
            blocks: list[dict] = []
            if message.get("content"):
                blocks.append({"type": "text", "text": str(message["content"])})
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                try:
                    arguments = json.loads(function.get("arguments") or "{}")
                except ValueError:
                    arguments = {}
                blocks.append({"type": "tool_use", "id": call["id"],
                               "name": function.get("name", ""), "input": arguments})
            out.append({"role": "assistant", "content": blocks or [{"type": "text", "text": ""}]})
        else:
            out.append({"role": "user", "content": str(message.get("content") or "")})
    flush()
    return "\n\n".join(system), out


#: JSON Schema keywords strict tool use rejects (a 400). The tools clamp these values
#: themselves, so dropping them from what Claude sees changes nothing it can send.
_STRICT_UNSUPPORTED = frozenset({"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"})


def _strict_schema(schema):
    if isinstance(schema, dict):
        return {key: _strict_schema(value) for key, value in schema.items()
                if key not in _STRICT_UNSUPPORTED}
    if isinstance(schema, list):
        return [_strict_schema(item) for item in schema]
    return schema


def _claude_tools(tools: list[dict]) -> list[dict]:
    # strict: schema-valid arguments (the schemas set additionalProperties: false).
    return [{"name": tool["name"], "description": tool.get("description", ""),
             "input_schema": _strict_schema(tool["input_schema"]), "strict": True}
            for tool in tools]


class ClaudeProvider:
    name = "claude"

    def __init__(self, model: str | None = None, effort: str = "medium", client=None) -> None:
        self.model = model or os.environ.get("MURMUR_CLAUDE_MODEL", "").strip() or DEFAULT_MODEL
        self.effort = effort
        self._client = client

    def available(self) -> bool:
        if not enabled():
            return False
        try:
            _sdk()
        except ImportError:
            return False
        return True

    def client(self):
        if self._client is None:
            # Zero-argument client: ANTHROPIC_API_KEY, or the `ant auth login` profile.
            self._client = _sdk().Anthropic()
        return self._client

    def chat(self, messages: list[dict], tools: list[dict] | None = None, *,
             max_tokens: int = 2048, temperature: float = 0.0) -> ChatResult:
        # `temperature` is accepted for the shared interface and not sent: the API version
        # this SDK speaks rejects sampling parameters.
        anthropic = _sdk()
        system, converted = to_claude(messages)
        request: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max(max_tokens, 4096),  # room for adaptive thinking before the answer
            "messages": converted,
            "output_config": {"effort": self.effort},
            # Stable prefix (tools, then system) cached across the agent's turns.
            "cache_control": {"type": "ephemeral"},
            "betas": [FALLBACK_BETA],
            "fallbacks": "default",
        }
        if system:
            request["system"] = system
        if tools:
            request["tools"] = _claude_tools(tools)
        try:
            response = self.client().beta.messages.create(**request)
        except anthropic.AuthenticationError as exc:
            raise TransportError("Claude has no valid credentials here. Run `ant auth login`, "
                                 "or set ANTHROPIC_API_KEY.", status=401) from exc
        except anthropic.RateLimitError as exc:
            raise TransportError("Claude is rate limited right now; try again shortly.",
                                 status=429) from exc
        except anthropic.APIStatusError as exc:
            raise TransportError(f"Claude said {exc.status_code}: {exc.message}",
                                 status=exc.status_code) from exc
        except anthropic.APIConnectionError as exc:
            raise TransportError(f"Claude could not be reached: {exc}") from exc

        usage = response.usage
        counts = {
            "input_tokens": int(getattr(usage, "input_tokens", 0) or 0),
            "output_tokens": int(getattr(usage, "output_tokens", 0) or 0),
            "cache_read_input_tokens": int(getattr(usage, "cache_read_input_tokens", 0) or 0),
            "cache_creation_input_tokens": int(getattr(usage, "cache_creation_input_tokens", 0) or 0),
        }
        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            category = getattr(details, "category", None) if details else None
            return ChatResult(text=f"Claude declined to answer this ({category or 'no category'}).",
                              usage=counts, stop_reason="refusal", model=response.model)
        text = "".join(block.text for block in response.content if block.type == "text")
        calls = [ToolCall(id=block.id, name=block.name,
                          arguments=dict(block.input) if isinstance(block.input, dict) else {})
                 for block in response.content if block.type == "tool_use"]
        reason = {"end_turn": "end_turn", "tool_use": "tool_use",
                  "max_tokens": "max_tokens"}.get(response.stop_reason or "", "end_turn")
        return ChatResult(text=text, tool_calls=calls, usage=counts, stop_reason=reason,
                          model=response.model,
                          raw=list(response.content))  # replayed unchanged next turn

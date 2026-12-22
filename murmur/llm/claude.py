"""Claude provider (docs/LIBRARIAN.md decisions 2 and 5).

Two ways in:

* A reader who chose Claude in Settings, saved a key (kept in the OS keychain by
  murmur.apikeys) and accepted the notice: the key is passed in here and nowhere else.
* A developer with `MURMUR_DEV_CLAUDE=1`: the SDK's standard credentials
  (`ant auth login` or `ANTHROPIC_API_KEY`). This module never stores a key.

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
REQUEST_TIMEOUT = 60.0  # seconds for one model call
MIN_OUTPUT_TOKENS = 4096  # every call leaves room for adaptive thinking before the answer

#: US$ per million tokens: input, output, cache read, cache write (5-minute).
#: Estimates only; the Console shows what was actually billed.
PRICES = {"claude-opus-5-5": (4.00, 20.00, 0.20, 5.00),
          "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50)}
# A reply a server-side fallback model wrote is priced at the requested model's rate.


def estimate_usd(usage: dict, model: str = DEFAULT_MODEL) -> float | None:
    """Dollars for a usage dict (the four token counts), or None for an unknown model."""
    prices = PRICES.get(model)
    if prices is None:
        return None
    price_in, price_out, price_read, price_write = prices
    return (int(usage.get("input_tokens", 0)) * price_in
            + int(usage.get("output_tokens", 0)) * price_out
            + int(usage.get("cache_read_input_tokens", 0)) * price_read
            + int(usage.get("cache_creation_input_tokens", 0)) * price_write) / 1e6


def enabled() -> bool:
    return os.environ.get("MURMUR_DEV_CLAUDE", "").strip() == "1"


def _sdk():
    import anthropic

    return anthropic


def _request_block(block: Any) -> Any:
    """A response block as the SDK itself would send it back: plain JSON, so the agent's
    state can be saved by a checkpointer (a reply can wait for the reader's approval) and
    replayed unchanged, thinking blocks and their signatures included."""
    dump = getattr(block, "model_dump", None)
    if dump is None:
        return block
    return dump(exclude_unset=True, mode="json", by_alias=True,
                exclude=getattr(block, "__api_exclude__", None))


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
        if role == "user" and pending_results:
            # Text right after tool results joins their turn, after them: tool_result
            # blocks must open the turn that follows the tool calls.
            pending_results.append({"type": "text", "text": str(message.get("content") or "")})
            flush()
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


def check_key(key: str) -> str:
    """"" when Anthropic accepts the key, else what to tell the reader. Free: lists models.

    The messages never repeat the key.
    """
    try:
        anthropic = _sdk()
    except ImportError:
        return "Claude needs the optional `anthropic` package (requirements-agents.txt)."
    try:
        anthropic.Anthropic(api_key=key, max_retries=1, timeout=20.0).models.list(limit=1)
    except anthropic.AuthenticationError:
        return "Anthropic did not accept that key."
    except anthropic.PermissionDeniedError:
        return "That key is not allowed to use the API."
    except anthropic.APIConnectionError:
        return "Anthropic could not be reached; check the internet connection and try again."
    except anthropic.APIStatusError as exc:
        return f"Anthropic answered {exc.status_code} while checking the key."
    except Exception as exc:  # noqa: BLE001 - never a traceback (or a key) in the log
        return f"The key could not be checked ({exc.__class__.__name__})."
    return ""


class ClaudeProvider:
    name = "claude"
    cloud = True   # each call costs the reader money: extra calls go through approval

    def __init__(self, model: str | None = None, effort: str = "medium", client=None,
                 api_key: str | None = None) -> None:
        self.model = model or os.environ.get("MURMUR_CLAUDE_MODEL", "").strip() or DEFAULT_MODEL
        self.effort = effort
        self._client = client
        # A reader's key from the OS keychain (librarian_api). Held only on this object,
        # handed to the SDK, never logged or returned. None: the developer's own sign-in.
        self._api_key = api_key

    def __repr__(self) -> str:  # never let a key reach a log through repr()
        return f"ClaudeProvider(model={self.model!r}, key={'set' if self._api_key else 'none'})"

    def available(self) -> bool:
        if not (self._api_key or enabled()):
            return False
        try:
            _sdk()
        except ImportError:
            return False
        return True

    def client(self):
        if self._client is None:
            # Zero-argument client: ANTHROPIC_API_KEY, or the `ant auth login` profile.
            # Our own limits, not the SDK's (10 minutes a request, 2 retries): one question
            # makes up to five calls, and a stalled connection left the panel spinning.
            limits = {"timeout": REQUEST_TIMEOUT, "max_retries": 1}
            self._client = (_sdk().Anthropic(api_key=self._api_key, **limits) if self._api_key
                            else _sdk().Anthropic(**limits))
        return self._client

    def chat(self, messages: list[dict], tools: list[dict] | None = None, *,
             max_tokens: int = 2048, temperature: float = 0.0) -> ChatResult:
        # `temperature` is accepted for the shared interface and not sent: the API version
        # this SDK speaks rejects sampling parameters.
        anthropic = _sdk()
        system, converted = to_claude(messages)
        request: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max(max_tokens, MIN_OUTPUT_TOKENS),  # room for thinking first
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
        except anthropic.AuthenticationError:
            if self._api_key:
                raise TransportError("Anthropic rejected the saved key. Replace it in "
                                     "Settings > Librarian model.", status=401) from None
            raise TransportError("Claude has no valid credentials here (developer mode: "
                                 "`ant auth login`).", status=401) from None
        except anthropic.RateLimitError as exc:
            raise TransportError("Claude is rate limited right now; try again shortly.",
                                 status=429) from exc
        except anthropic.APIStatusError as exc:
            raise TransportError(f"Claude said {exc.status_code}: {exc.message}",
                                 status=exc.status_code) from exc
        except anthropic.APITimeoutError:  # before its parent, APIConnectionError
            raise TransportError(f"Claude took longer than {REQUEST_TIMEOUT:.0f} s to answer; "
                                 "try again.", status=504) from None
        except anthropic.APIConnectionError:
            raise TransportError("Claude could not be reached; check the internet "
                                 "connection.") from None
        except Exception as exc:  # noqa: BLE001 - e.g. a response the SDK could not parse
            raise TransportError(f"Claude's answer could not be read ({exc.__class__.__name__}).") from None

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
                          raw=[_request_block(block) for block in response.content])

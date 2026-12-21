"""Cloud AI API keys, kept in the operating system's keychain (docs/LIBRARIAN.md decision 5).

Windows Credential Manager, the macOS Keychain or the Linux Secret Service, through
`keyring` (an optional install, requirements-agents.txt). A key is never written to
murmur.db, the settings, a log, an error message, a trace or an export, and no route
returns it: the web page can only learn *whether* a key is saved.

`get()` exists for the provider that sends the request, and for nothing else.
"""
from __future__ import annotations

import re

SERVICE = "Rhapsode"

#: Cloud providers a reader can choose for the Librarian. `pattern` is a sanity check on
#: what was pasted (catching a stray space or the wrong field), not a validation: the
#: key is checked with the provider when it is saved.
PROVIDERS: dict[str, dict] = {
    "claude": {
        "name": "Claude (Anthropic)",
        "pattern": re.compile(r"^sk-ant-[A-Za-z0-9_\-]{20,200}$"),
        "where": "console.anthropic.com > API keys",
    },
}


class KeyStoreError(Exception):
    """The keychain could not store or read a key. Never carries the key itself."""


def _keyring():
    try:
        import keyring
    except ImportError as exc:
        raise KeyStoreError("Saving a key needs the optional `keyring` package "
                            "(requirements-agents.txt).") from exc
    return keyring


def _account(provider: str) -> str:
    if provider not in PROVIDERS:
        raise KeyStoreError(f"Unknown provider {provider!r}.")
    return f"api-key:{provider}"


def looks_valid(provider: str, key: str) -> bool:
    spec = PROVIDERS.get(provider)
    return bool(spec and spec["pattern"].match(key or ""))


def save(provider: str, key: str) -> None:
    account = _account(provider)
    key = (key or "").strip()
    if not looks_valid(provider, key):
        raise KeyStoreError(f"That does not look like a {PROVIDERS[provider]['name']} API key.")
    try:
        _keyring().set_password(SERVICE, account, key)
    except KeyStoreError:
        raise
    except Exception as exc:  # noqa: BLE001 - the backend's message never includes the key
        raise KeyStoreError(f"The system keychain refused to save the key ({exc.__class__.__name__}).") from None


def get(provider: str) -> str | None:
    """The key, for the provider making the request. Never return it from a route or log it."""
    try:
        return _keyring().get_password(SERVICE, _account(provider)) or None
    except KeyStoreError:
        return None
    except Exception:  # noqa: BLE001 - an unreadable keychain means "no key"
        return None


def has(provider: str) -> bool:
    return get(provider) is not None


def delete(provider: str) -> None:
    try:
        _keyring().delete_password(SERVICE, _account(provider))
    except KeyStoreError:
        raise
    except Exception:  # noqa: BLE001 - nothing to delete is fine
        pass

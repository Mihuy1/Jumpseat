"""The key of a cloud service, in the macOS Keychain. Stored per host, so that the key of one
service is never sent to another. No message in here may contain the key."""
from __future__ import annotations

import json
import re
from typing import Any

from . import keychain
from .client import ModelError

# A quote or a backslash is a mistake in copying, not part of a key.
USABLE = re.compile(r"""[^\s"'\\]{1,2000}""")


class Unreadable(ModelError):
    """Something is stored, but it is of no use any more. Storing again replaces it."""


def usable(key: str) -> bool:
    return key.isascii() and key.isprintable() and USABLE.fullmatch(key) is not None


def store(host: str, key: str) -> None:
    """Replaces the key that is there."""
    if not key:
        raise ModelError("No key was given, so nothing was changed.")
    if not usable(key):
        raise ModelError("This is not a key: it has spaces, quotes or other characters that keys "
                         "don’t have, or is too long. Nothing was changed.")
    _store(host, key.encode("ascii"), "The key could not be saved in the Keychain")


def has(host: str) -> bool:
    """True when there is a key for `host` that can be read. Never returns the secret."""
    return _find_key(host) is not None


def read(host: str) -> str:
    stored = _find_key(host)
    if stored is None:
        raise ModelError(f"There is no key for {host} yet. Add it in Settings, or run "
                         "“jumpseat key” in a terminal, then try again.")
    key = stored.decode("ascii", errors="replace")
    if not usable(key):
        raise ModelError(f"The key for {host} in the Keychain can’t be used. Replace it in "
                         "Settings, or run “jumpseat key” in a terminal.")
    return key


def delete(account: str) -> bool:
    """Removes a Keychain entry if present. Returns True when one was deleted."""
    status = keychain.remove(account)
    if status == keychain.NOT_FOUND:
        return False
    if status != keychain.OK:
        raise ModelError(f"The Keychain could not remove the item (code {status}).")
    return True


def store_blob(account: str, data: dict[str, Any]) -> None:
    """Stores a JSON object, replacing the one that is there."""
    _store(account, json.dumps(data, separators=(",", ":")).encode("utf-8"),
           "The sign-in data could not be saved in the Keychain")


def read_blob(account: str) -> dict[str, Any] | None:
    """Reads a JSON object stored with `store_blob`, or None if absent."""
    again = "Sign in again in Settings, or run “jumpseat login” in a terminal."
    stored = _find(account, "macOS no longer lets Jumpseat read your sign-in, which happens after "
                            f"Python is updated. {again}")
    if stored is None:
        return None
    try:
        parsed = json.loads(stored)
    except ValueError:
        parsed = None
    if not isinstance(parsed, dict):
        raise Unreadable(f"The stored sign-in data in the Keychain can’t be read. {again}")
    return parsed


def _find_key(host: str) -> bytes | None:
    return _find(host, f"macOS no longer lets Jumpseat read the key for {host}, which happens after "
                       "Python is updated. Enter it again in Settings, or run “jumpseat key” in a "
                       "terminal.")


def _store(account: str, secret: bytes, error: str) -> None:
    status, old = keychain.get(account)
    if status == keychain.OK and old == secret:
        return
    if status == keychain.OK:
        status = keychain.update(account, secret)
    else:
        if status == keychain.REFUSED:
            delete(account)  # made by another Python, so changing it would leave it unreadable
        elif status != keychain.NOT_FOUND:
            raise ModelError(f"{error} (code {status}).")
        status = keychain.add(account, secret)
    if status != keychain.OK:
        raise ModelError(f"{error} (code {status}).")
    if keychain.get(account) != (keychain.OK, secret):
        raise ModelError(f"{error}.")


def _find(account: str, refused: str) -> bytes | None:
    status, data = keychain.get(account)
    if status == keychain.NOT_FOUND:
        return None
    if status == keychain.REFUSED:
        raise Unreadable(refused)
    if status == keychain.LOCKED:
        raise ModelError("The Keychain is locked. Unlock it, then try again.")
    if status != keychain.OK:
        raise ModelError(f"The Keychain did not give the key (code {status}).")
    return data

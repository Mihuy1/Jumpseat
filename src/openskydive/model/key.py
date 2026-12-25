"""The key of a cloud service, in the macOS Keychain. Stored per host, so that the key of one
service is never sent to another. No message in here may contain the key."""
from __future__ import annotations

import base64
import json
import re
import subprocess
from typing import Any

from .client import ModelError

SECURITY = "/usr/bin/security"
SERVICE = "openskydive"
NOT_FOUND = 44
TIMEOUT = 60  # seconds; macOS may ask the user to unlock the Keychain
# Nothing that means something to `security -i`, which also cuts lines at about 4000 characters.
USABLE = re.compile(r"""[^\s"'\\]{1,2000}""")
BLOB_CHUNK = 1500  # base64url bytes per Keychain item; well below security -i's line limit
MAX_CHUNKS = 128


def usable(key: str) -> bool:
    return key.isascii() and key.isprintable() and USABLE.fullmatch(key) is not None


def store(host: str, key: str) -> None:
    """Replaces the key that is there."""
    if not key:
        raise ModelError("No key was given, so nothing was changed.")
    if not usable(key):
        raise ModelError("This is not a key: it has spaces, quotes or other characters that keys "
                         "don’t have, or is too long. Nothing was changed.")
    _store_raw(host, key, "The key could not be saved in the Keychain.")


def has(host: str) -> bool:
    """True when a Keychain entry exists for `host`. Never returns the secret."""
    return _find(host) is not None


def read(host: str) -> str:
    key = _find(host)
    if key is None:
        raise ModelError(f"There is no key for {host} yet. Add it in Settings, or run "
                         "“openskydive key” in a terminal, then try again.")
    if not usable(key):
        raise ModelError(f"The key for {host} in the Keychain can’t be used. Replace it in "
                         "Settings, or run “openskydive key” in a terminal.")
    return key


def delete(account: str) -> bool:
    """Removes a Keychain entry if present. Returns True when one was deleted."""
    if not usable(account):
        raise ModelError("The Keychain account name can’t be used.")
    done = _security(["delete-generic-password", "-a", account, "-s", SERVICE])
    if done.returncode == NOT_FOUND:
        return False
    if done.returncode:
        raise ModelError(f"The Keychain could not remove the item (code {done.returncode}).")
    return True


def store_blob(account: str, data: dict[str, Any]) -> None:
    """Stores a JSON object across chunked Keychain items so long OAuth JWTs fit safely within
    `security -i`'s line-length limit. Secrets are passed only on stdin."""
    if not usable(account):
        raise ModelError("The Keychain account name can’t be used.")
    raw = base64.urlsafe_b64encode(
        json.dumps(data, separators=(",", ":")).encode("utf-8")
    ).decode("ascii")
    chunks = [raw[i:i + BLOB_CHUNK] for i in range(0, len(raw), BLOB_CHUNK)]
    if len(chunks) > MAX_CHUNKS:
        raise ModelError("The sign-in data is too large for the Keychain.")
    # Alternate between two sets of chunks. Only switching the manifest publishes a write.
    old_prefix, old_count = _blob_parts(account, _find(account))
    version = "v2" if old_count and old_prefix == account else "v1"
    prefix = account if version == "v1" else account + "#next"
    # A previous process may have exited before publishing or cleaning up its chunks.
    _remove_orphans(prefix)
    error = "The sign-in data could not be saved in the Keychain."
    try:
        for index, chunk in enumerate(chunks):
            _store_raw(f"{prefix}#{index}", chunk, error)
        _store_raw(account, f"{version}:{len(chunks)}", error)
    except ModelError:
        # Verification may have failed after the manifest was actually committed.
        if _find(account) != f"{version}:{len(chunks)}":
            for index in reversed(range(len(chunks))):
                delete(f"{prefix}#{index}")
        raise
    for index in reversed(range(old_count)):
        delete(f"{old_prefix}#{index}")


def read_blob(account: str) -> dict[str, Any] | None:
    """Reads a JSON object stored with `store_blob`, or None if absent."""
    if not usable(account):
        raise ModelError("The Keychain account name can’t be used.")
    manifest = _find(account)
    if manifest is None:
        return None
    prefix, count = _blob_parts(account, manifest)
    if count <= 0:
        raise ModelError("The stored sign-in data in the Keychain can’t be read. Run "
                         "“openskydive login” to sign in again.")
    parts: list[str] = []
    for index in range(count):
        part = _find(f"{prefix}#{index}")
        if part is None:
            raise ModelError("The stored sign-in data in the Keychain is incomplete. Run "
                             "“openskydive login” to sign in again.")
        parts.append(part)
    try:
        decoded = base64.urlsafe_b64decode("".join(parts).encode("ascii"))
        parsed = json.loads(decoded.decode("utf-8"))
    except (ValueError, UnicodeError):
        raise ModelError("The stored sign-in data in the Keychain can’t be read. Run "
                         "“openskydive login” to sign in again.") from None
    if not isinstance(parsed, dict):
        raise ModelError("The stored sign-in data in the Keychain can’t be read. Run "
                         "“openskydive login” to sign in again.")
    return parsed


def delete_blob(account: str) -> bool:
    """Deletes a chunked Keychain blob and its manifest."""
    if not usable(account):
        raise ModelError("The Keychain account name can’t be used.")
    # Remove chunks first so an interrupted deletion can be retried.
    prefix, count = _blob_parts(account, _find(account))
    removed = False
    for index in reversed(range(count)):
        removed = delete(f"{prefix}#{index}") or removed
    removed = _remove_orphans(account) or removed
    removed = _remove_orphans(account + "#next") or removed
    return delete(account) or removed


def _remove_orphans(prefix: str) -> bool:
    count = 0
    while count < MAX_CHUNKS and _find(f"{prefix}#{count}") is not None:
        count += 1
    for index in reversed(range(count)):
        delete(f"{prefix}#{index}")
    return count > 0


def _blob_parts(account: str, manifest: str | None) -> tuple[str, int]:
    match = re.fullmatch(r"v([12]):([1-9][0-9]{0,2})", manifest or "")
    if not match or int(match[2]) > MAX_CHUNKS:
        return account, 0
    return (account if match[1] == "1" else account + "#next"), int(match[2])


def _store_raw(account: str, secret: str, error_message: str) -> None:
    if not usable(account) or not usable(secret):
        raise ModelError(error_message)
    # On stdin, because other programs can see the arguments of a command.
    _security(["-i"], f'add-generic-password -U -a "{account}" -s "{SERVICE}" -w "{secret}"\n')
    if _find(account) != secret:
        raise ModelError(error_message)


def _find(host: str) -> str | None:
    done = _security(["find-generic-password", "-a", host, "-s", SERVICE, "-w"])
    if done.returncode == NOT_FOUND:
        return None
    if done.returncode:
        raise ModelError(f"The Keychain did not give the key (code {done.returncode}).")
    return done.stdout.removesuffix("\n")


def _security(arguments: list[str], text: str = "") -> subprocess.CompletedProcess[str]:
    """What it prints can contain the key, so it is never shown."""
    try:
        return subprocess.run([SECURITY, *arguments], input=text, capture_output=True,
                              encoding="utf-8", errors="replace", timeout=TIMEOUT, check=False)
    except subprocess.TimeoutExpired:
        raise ModelError("The Keychain did not answer.") from None
    except OSError as error:
        raise ModelError(f"The Keychain can’t be used: {error.strerror}.") from None

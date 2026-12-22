"""The key of a cloud service, in the macOS Keychain. Stored per host, so that the key of one
service is never sent to another. No message in here may contain the key."""
from __future__ import annotations

import re
import subprocess

from .client import ModelError

SECURITY = "/usr/bin/security"
SERVICE = "openskydive"
NOT_FOUND = 44
TIMEOUT = 60  # seconds; macOS may ask the user to unlock the Keychain
# Nothing that means something to `security -i`, which also cuts lines at about 4000 characters.
USABLE = re.compile(r"""[^\s"'\\]{1,2000}""")


def usable(key: str) -> bool:
    return key.isascii() and key.isprintable() and USABLE.fullmatch(key) is not None


def store(host: str, key: str) -> None:
    """Replaces the key that is there."""
    if not key:
        raise ModelError("No key was given, so nothing was changed.")
    if not usable(key):
        raise ModelError("This is not a key: it has spaces, quotes or other characters that keys "
                         "don’t have, or is too long. Nothing was changed.")
    # On stdin, because other programs can see the arguments of a command.
    _security(["-i"], f'add-generic-password -U -a "{host}" -s "{SERVICE}" -w "{key}"\n')
    if _find(host) != key:
        raise ModelError("The key could not be saved in the Keychain.")


def read(host: str) -> str:
    key = _find(host)
    if key is None:
        raise ModelError(f"There is no key for {host} yet. Run “openskydive key” in a terminal, "
                         "then try again.")
    if not usable(key):
        raise ModelError(f"The key for {host} in the Keychain can’t be used. Run “openskydive key” "
                         "to replace it.")
    return key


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

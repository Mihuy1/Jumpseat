"""One generic password per account in the user's login Keychain, through Apple's Security framework.

macOS ties an item to the program that made it, which is the Python that runs Jumpseat. After that
Python changes, the item can't be read any more. Everything here fails then instead of asking for the
user's password. Statuses are Apple's `OSStatus` codes."""
from __future__ import annotations

import subprocess
from threading import Lock

import Security
from Foundation import NSData

SERVICE = "jumpseat"
OK = Security.errSecSuccess
NOT_FOUND = Security.errSecItemNotFound
REFUSED = Security.errSecAuthFailed
LOCKED = Security.errSecInteractionNotAllowed
NOT_OURS = Security.errSecInvalidOwnerEdit
UNLOCKED = 1  # kSecUnlockStateStatus
TIMEOUT = 60  # seconds

_prompts = Lock()  # whether macOS may ask is one setting for the whole process


def get(account: str) -> tuple[int, bytes]:
    """`REFUSED` when another program made the item."""
    status, data = _get(account)
    # A locked Keychain gives the same status.
    if status == REFUSED and _locked():
        with _prompts:
            if Security.SecKeychainUnlock(None, 0, None, False) != OK:  # asks the user
                return LOCKED, b""
        status, data = _get(account)
    return status, data


def add(account: str, secret: bytes) -> int:
    return Security.SecItemAdd({**_item(account), Security.kSecValueData: _data(secret)}, None)[0]


def update(account: str, secret: bytes) -> int:
    """Only for an item that can be read: macOS also lets another program's item be changed, and
    then neither program can read it."""
    return Security.SecItemUpdate(_item(account), {Security.kSecValueData: _data(secret)})


def remove(account: str) -> int:
    status = Security.SecItemDelete(_item(account))
    if status != NOT_OURS:
        return status
    # macOS lets its own tool delete the items of any program without asking.
    try:
        done = subprocess.run(["/usr/bin/security", "delete-generic-password", "-a", account,
                               "-s", SERVICE], capture_output=True, timeout=TIMEOUT, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return status
    return status if done.returncode else OK


def _get(account: str) -> tuple[int, bytes]:
    with _prompts:
        Security.SecKeychainSetUserInteractionAllowed(False)
        try:
            status, data = Security.SecItemCopyMatching(
                {**_item(account), Security.kSecReturnData: True}, None)
        finally:
            Security.SecKeychainSetUserInteractionAllowed(True)
    return status, bytes(data) if data is not None else b""


def _locked() -> bool:
    status, state = Security.SecKeychainGetStatus(None, None)
    return status == OK and not state & UNLOCKED


def _item(account: str) -> dict:
    return {
        Security.kSecClass: Security.kSecClassGenericPassword,
        Security.kSecAttrService: SERVICE,
        Security.kSecAttrAccount: account,
    }


def _data(secret: bytes) -> NSData:
    return NSData.dataWithBytes_length_(secret, len(secret))

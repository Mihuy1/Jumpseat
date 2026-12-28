"""Posts keyboard, mouse and scroll events. Every event carries TAG so the input watcher can tell
ours from the user's, and the stop token is checked before each one."""
from __future__ import annotations

import ctypes
import threading
import time
from collections.abc import Callable
from typing import Any

import Quartz as Q

from ..types import StopToken
from .macos_keys import US_LAYOUT, Press, utf16_len

TAG = 0x534B5944  # "SKYD"

# A private source keeps modifier keys the user happens to hold out of our events.
_source = Q.CGEventSourceCreate(Q.kCGEventSourceStatePrivate)
Q.CGEventSourceSetUserData(_source, TAG)


def is_ours(event: Any) -> bool:
    return Q.CGEventGetIntegerValueField(event, Q.kCGEventSourceUserData) == TAG


def _post(event: Any, flags: int = 0, *, pid: int | None = None) -> None:
    Q.CGEventSetFlags(event, flags)
    if pid is None:
        Q.CGEventPost(Q.kCGHIDEventTap, event)
    else:
        Q.CGEventPostToPid(pid, event)


def press(key: Press, stop: StopToken, *, pid: int | None = None) -> None:
    stop.check()
    _post(Q.CGEventCreateKeyboardEvent(_source, key.code, True), key.flags, pid=pid)
    try:
        time.sleep(0.008)
    finally:
        _post(Q.CGEventCreateKeyboardEvent(_source, key.code, False), key.flags, pid=pid)


def type_chunk(chunk: str, stop: StopToken, *, pid: int | None = None) -> None:
    """One key event carrying up to a few characters, independent of the keyboard layout."""
    stop.check()
    for down in (True, False):
        event = Q.CGEventCreateKeyboardEvent(_source, 0, down)
        Q.CGEventKeyboardSetUnicodeString(event, utf16_len(chunk), chunk)
        _post(event, pid=pid)
    time.sleep(0.006)


def _mouse(kind: int, x: float, y: float, clicks: int = 0) -> None:
    event = Q.CGEventCreateMouseEvent(_source, kind, (x, y), Q.kCGMouseButtonLeft)
    Q.CGEventSetIntegerValueField(event, Q.kCGMouseEventClickState, clicks)
    _post(event)


def move(x: float, y: float, stop: StopToken) -> None:
    stop.check()
    _mouse(Q.kCGEventMouseMoved, x, y)
    time.sleep(0.02)  # apps update hover state before they accept a click


def click(
    x: float, y: float, count: int, stop: StopToken, recheck: Callable[[], None]
) -> None:
    """`recheck` runs after the pointer moved and before the button goes down."""
    move(x, y, stop)
    recheck()
    for n in range(1, count + 1):
        stop.check()
        _mouse(Q.kCGEventLeftMouseDown, x, y, n)
        try:
            time.sleep(0.02)
        finally:
            _mouse(Q.kCGEventLeftMouseUp, x, y, n)
        time.sleep(0.03)


def scroll(x: float, y: float, dx: float, dy: float, stop: StopToken) -> None:
    """Scrolls the content by dx, dy points in small steps. Positive is towards right and down."""
    move(x, y, stop)
    steps = max(1, round(max(abs(dx), abs(dy)) / 60))
    for _ in range(steps):
        stop.check()
        event = Q.CGEventCreateScrollWheelEvent(
            _source, Q.kCGScrollEventUnitPixel, 2, round(-dy / steps), round(-dx / steps)
        )
        Q.CGEventSetLocation(event, (x, y))
        _post(event)
        time.sleep(0.008)


def current_layout() -> dict[str, tuple[int, bool]]:
    """Characters of the user's ASCII keyboard layout, so cmd+a is not cmd+q on a French keyboard.
    The system only allows this on the main thread; elsewhere the US layout is assumed."""
    if threading.current_thread() is not threading.main_thread():
        return US_LAYOUT
    carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
    core = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr = ctypes.c_void_p
    carbon.TISCopyCurrentASCIICapableKeyboardLayoutInputSource.restype = ptr
    carbon.TISGetInputSourceProperty.restype = ptr
    carbon.TISGetInputSourceProperty.argtypes = [ptr, ptr]
    core.CFDataGetBytePtr.restype = ptr
    core.CFDataGetBytePtr.argtypes = [ptr]
    core.CFRelease.argtypes = [ptr]
    source = carbon.TISCopyCurrentASCIICapableKeyboardLayoutInputSource()
    if not source:
        return US_LAYOUT
    try:
        name = ptr.in_dll(carbon, "kTISPropertyUnicodeKeyLayoutData")
        data = carbon.TISGetInputSourceProperty(source, name)
        if not data:
            return US_LAYOUT
        table = ptr(core.CFDataGetBytePtr(data))
        found: dict[str, tuple[int, bool]] = {}
        for shifted in (True, False):
            for code in range(51):
                ch = _translate(carbon, table, code, shifted)
                if len(ch) == 1 and ch.isprintable() and ch != " ":
                    found[ch] = (code, shifted)
        return found if len(found) > 40 else US_LAYOUT
    finally:
        core.CFRelease(source)


def _translate(carbon: Any, table: Any, code: int, shifted: bool) -> str:
    dead, length = ctypes.c_uint32(), ctypes.c_ulong()
    out = (ctypes.c_uint16 * 4)()
    keyboard = carbon.LMGetKbdType() & 0xFF
    carbon.UCKeyTranslate(
        table, ctypes.c_uint16(code), ctypes.c_uint16(3),  # 3: what the key displays
        ctypes.c_uint32(2 if shifted else 0), ctypes.c_uint32(keyboard), ctypes.c_uint32(1),
        ctypes.byref(dead), ctypes.c_ulong(4), ctypes.byref(length), out,
    )
    return bytes(out)[: length.value * 2].decode("utf-16-le", "ignore")


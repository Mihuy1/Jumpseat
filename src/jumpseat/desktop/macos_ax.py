"""Thin wrapper over the macOS accessibility (AX) C API. No policy lives here."""
from __future__ import annotations

import ctypes
from typing import Any

import ApplicationServices as AS
import objc
from AppKit import NSWorkspace

from ..types import Rect

OK = 0
FAILURE = -25200
INVALID_ELEMENT = -25202
CANNOT_COMPLETE = -25204  # the app did not answer within the messaging timeout
ATTRIBUTE_UNSUPPORTED = -25205
ACTION_UNSUPPORTED = -25206
NO_VALUE = -25212

READ_TIMEOUT = 0.3

_hi = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
_carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
_carbon.IsSecureEventInputEnabled.restype = ctypes.c_ubyte
_hi._AXUIElementGetWindow.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]


class _PSN(ctypes.Structure):
    _fields_ = [("high", ctypes.c_uint32), ("low", ctypes.c_uint32)]


SYSTEM = AS.AXUIElementCreateSystemWide()
# On the system-wide element this sets the default for every element in this process.
AS.AXUIElementSetMessagingTimeout(SYSTEM, READ_TIMEOUT)


def frontmost_pid() -> int:
    """NSWorkspace only updates while a run loop turns, so a worker thread would see a stale app.
    The old Process Manager call asks the window server directly."""
    psn, pid = _PSN(), ctypes.c_int()
    if (
        _hi.GetFrontProcess(ctypes.byref(psn)) == 0
        and _hi.GetProcessPID(ctypes.byref(psn), ctypes.byref(pid)) == 0
    ):
        return pid.value
    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    return app.processIdentifier() if app else 0


def secure_input() -> bool:
    return bool(_carbon.IsSecureEventInputEnabled())


def app_element(pid: int) -> Any:
    return AS.AXUIElementCreateApplication(pid)


def pid_of(ref: Any) -> int:
    err, pid = AS.AXUIElementGetPid(ref, None)
    return 0 if err else pid


def window_id(ref: Any) -> int:
    """CGWindowID of the window an element belongs to; 0 when unknown."""
    wid = ctypes.c_uint32()
    err = _hi._AXUIElementGetWindow(objc.pyobjc_id(ref), ctypes.byref(wid))
    return 0 if err else wid.value


def unpack(value: Any) -> Any:
    """CGPoint/CGSize/CFRange out of an AXValue. None for errors and missing attributes."""
    if not isinstance(value, AS.AXValueRef):
        return value
    kind = AS.AXValueGetType(value)
    if kind == AS.kAXValueAXErrorType:
        return None
    ok, out = AS.AXValueGetValue(value, kind, None)
    return out if ok else None


def get(ref: Any, name: str) -> Any:
    return read(ref, name)[1]


def read(ref: Any, name: str) -> tuple[int, Any]:
    err, value = AS.AXUIElementCopyAttributeValue(ref, name, None)
    return err, None if err else unpack(value)


def get_many(ref: Any, names: list[str]) -> tuple[int, dict[str, Any]]:
    err, values = AS.AXUIElementCopyMultipleAttributeValues(ref, names, 0, None)
    if err:
        return err, {}
    unpacked = ((n, unpack(v)) for n, v in zip(names, values, strict=True))
    return OK, {n: v for n, v in unpacked if v is not None}  # so .get() defaults apply


def count(ref: Any, name: str) -> int | None:
    """How many values an attribute has, without fetching them. None when the app doesn't say."""
    err, number = AS.AXUIElementGetAttributeValueCount(ref, name, None)
    return None if err else int(number)


def get_param(ref: Any, name: str, param: Any) -> Any:
    err, value = AS.AXUIElementCopyParameterizedAttributeValue(ref, name, param, None)
    return None if err else unpack(value)


def make_range(location: int, length: int) -> Any:
    return AS.AXValueCreate(AS.kAXValueCFRangeType, (location, length))


def put(ref: Any, name: str, value: Any) -> int:
    return AS.AXUIElementSetAttributeValue(ref, name, value)


def settable(ref: Any, name: str) -> bool:
    err, yes = AS.AXUIElementIsAttributeSettable(ref, name, None)
    return not err and bool(yes)


def attribute_names(ref: Any) -> list[str]:
    err, names = AS.AXUIElementCopyAttributeNames(ref, None)
    return [] if err or not names else list(names)


def actions(ref: Any) -> list[str]:
    err, names = AS.AXUIElementCopyActionNames(ref, None)
    return [] if err or not names else list(names)


def timeout(ref: Any, seconds: float) -> None:
    """How long questions to this element wait for the app; 0 for the default."""
    AS.AXUIElementSetMessagingTimeout(ref, seconds)


def perform(ref: Any, action: str, timeout: float) -> int:
    AS.AXUIElementSetMessagingTimeout(ref, timeout)
    try:
        return AS.AXUIElementPerformAction(ref, action)
    finally:
        AS.AXUIElementSetMessagingTimeout(ref, 0)  # back to the process default


def at(root: Any, x: float, y: float) -> Any:
    err, ref = AS.AXUIElementCopyElementAtPosition(root, x, y, None)
    return None if err else ref


def rect_from(attrs: dict[str, Any]) -> Rect | None:
    pos, size = attrs.get("AXPosition"), attrs.get("AXSize")
    if pos is None or size is None:
        return None
    return Rect(pos.x, pos.y, size.width, size.height)


def frame(ref: Any) -> Rect | None:
    return rect_from(get_many(ref, ["AXPosition", "AXSize"])[1])


def text(value: Any) -> str:
    return str(value).strip() if isinstance(value, str) else ""

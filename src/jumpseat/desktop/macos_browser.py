"""Asks Chrome and its relatives whether the tab in front is loading. Their older toolbar doesn't tell accessibility
that a page was asked for until the server answers. This is AppleScript's `loading of active tab of window 1`, sent as a
plain Apple event: unlike a script it may be sent from any thread.

macOS lets the user allow this once for each browser. Without that, `loading` is None and nothing else changes."""
from __future__ import annotations

import functools
import threading
from pathlib import Path

TIMEOUT = 0.3  # seconds; an answer takes about 0.03, up to 0.1
ANSWER = 60.0  # seconds for the user to answer the permission pop-up
NEVER_INTERACT, WAIT, DO_NOT_ASK = 0x10, 0x3, 0x20000  # kAENeverInteract, kAEWaitReply, kAEDoNotPromptForUserConsent
WOULD_ASK = -1744  # errAEEventWouldRequireUserConsent


@functools.lru_cache(maxsize=64)
def _tells(bundle: Path) -> bool:
    """Whether the browser offers this at all: asking for a permission that is of no use would only annoy."""
    from AppKit import NSBundle

    found = NSBundle.bundleWithPath_(str(bundle))
    name = found.objectForInfoDictionaryKey_("OSAScriptingDefinition") if found else None
    if not name:
        return False
    try:
        offers = (bundle / "Contents/Resources" / str(name)).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return 'code="acTa"' in offers and 'code="ldng"' in offers


def _code(text: str) -> int:
    return int.from_bytes(text.encode("ascii"), "big")


def _ask(pid: int, options: int, timeout: float) -> tuple[bool | None, int]:
    """The answer, and the number of the error if there is none."""
    from Foundation import NSAppleEventDescriptor as Descriptor

    def part(kind: str, form: str, which, of):
        record = Descriptor.recordDescriptor()
        for key, value in (("want", Descriptor.descriptorWithTypeCode_(_code(kind))),
                           ("form", Descriptor.descriptorWithEnumCode_(_code(form))), ("seld", which), ("from", of)):
            record.setDescriptor_forKeyword_(value, _code(key))
        return record.coerceToDescriptorType_(_code("obj "))

    def named(name: str, of):
        return part("prop", "prop", Descriptor.descriptorWithTypeCode_(_code(name)), of)

    window = part("cwin", "indx", Descriptor.descriptorWithInt32_(1), Descriptor.nullDescriptor())
    event = Descriptor.appleEventWithEventClass_eventID_targetDescriptor_returnID_transactionID_(
        _code("core"), _code("getd"), Descriptor.descriptorWithProcessIdentifier_(pid), -1, 0)
    event.setParamDescriptor_forKeyword_(named("ldng", named("acTa", window)), _code("----"))
    reply, error = event.sendEventWithOptions_timeout_error_(WAIT | NEVER_INTERACT | options, timeout, None)
    if error is not None or reply is None:
        return None, error.code() if error is not None else 0
    return _read(reply)


def _read(reply) -> tuple[bool | None, int]:
    """A missing permission comes as an error inside a reply."""
    if (error := reply.paramDescriptorForKeyword_(_code("errn"))) is not None and error.int32Value():
        return None, error.int32Value()
    answer = reply.paramDescriptorForKeyword_(_code("----"))
    return (bool(answer.booleanValue()) if answer is not None else None), 0


class Browsers:
    def __init__(self) -> None:
        self._waiting: dict[Path, int] = {}  # browsers to ask the user about, and their pid
        self._asked: set[Path] = set()

    def loading(self, pid: int, bundle: Path) -> bool | None:
        """None when the browser doesn't tell. Never brings up the permission pop-up: it would be in the way."""
        if not _tells(bundle):
            return None
        answer, error = _ask(pid, DO_NOT_ASK, TIMEOUT)
        if error == WOULD_ASK and bundle not in self._asked:
            self._waiting[bundle] = pid
        return answer

    def ask_permission(self) -> None:
        """Between Requests: macOS asks the user about the browsers that were used, once each. Returns at once."""
        waiting, self._waiting = self._waiting, {}
        self._asked.update(waiting)
        if waiting:
            threading.Thread(target=lambda: [_ask(pid, 0, ANSWER) for pid in waiting.values()],
                             name="browser-permission", daemon=True).start()

"""Asks Chrome and its relatives whether the tab in front is loading, including before the server answers."""
from __future__ import annotations

import functools
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import objc
from AppKit import NSRunningApplication

log = logging.getLogger(__name__)

TIMEOUT = 0.3  # seconds; an answer takes about 0.03, up to 0.1
ANSWER = 60.0  # reply timeout when asking for permission
NEVER_INTERACT, WAIT, DO_NOT_ASK = 0x10, 0x3, 0x20000  # kAENeverInteract, kAEWaitReply, kAEDoNotPromptForUserConsent
WOULD_ASK = -1744  # errAEEventWouldRequireUserConsent
NO_PROCESS = -600  # procNotFound


@dataclass(frozen=True, slots=True)
class Browser:
    pid: int
    bundle: Path
    launched: float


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
    if answer is not None and answer.descriptorType() in (_code("bool"), _code("true"), _code("fals")):
        return bool(answer.booleanValue()), 0
    return None, 0


def _query(target: Browser, options: int, timeout: float) -> tuple[bool | None, int] | None:
    try:
        with objc.autorelease_pool():
            live = NSRunningApplication.runningApplicationWithProcessIdentifier_(target.pid)
            if not live or live.isTerminated():
                return None
            url, launched = live.bundleURL(), live.launchDate()
            # The browser can quit before the worker runs, especially when asking for permission.
            if (url and launched and Path(str(url.path())) == target.bundle
                    and launched.timeIntervalSinceReferenceDate() == target.launched):
                return _ask(target.pid, options, timeout)
    except Exception:
        log.exception("Could not ask %s about page loading", target.bundle.name)
    return None


class Browsers:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._waiting: Browser | None = None
        self._asked: set[Path] = set()

    def loading(self, target: Browser, deadline: float) -> bool:
        """Only wait within the observation's budget, even if the Apple event call gets stuck."""
        end = min(deadline, time.monotonic() + TIMEOUT)
        if time.monotonic() >= end or not _tells(target.bundle):
            return False
        answer, error = None, 0

        def read() -> None:
            nonlocal answer, error
            answer, error = _query(target, DO_NOT_ASK, TIMEOUT) or (None, 0)

        with self._lock:
            worker = self._start(read) if time.monotonic() < end else None
        if worker is None:
            return False
        worker.join(max(0.0, end - time.monotonic()))
        if worker.is_alive() or time.monotonic() >= end:
            return False
        with self._lock:
            if self._worker is worker:
                if error == WOULD_ASK and target.bundle not in self._asked:
                    self._waiting = target
                elif self._waiting and self._waiting.bundle == target.bundle:
                    self._waiting = None
        return answer is True

    def ask_permission(self) -> threading.Thread | None:
        """Between Requests, ask about the last browser that needed permission."""
        with self._lock:
            if (target := self._waiting) is None:
                return None

            def prompt() -> None:
                reply = _query(target, 0, ANSWER)
                if reply is not None and reply[1] != NO_PROCESS:
                    with self._lock:
                        self._asked.add(target.bundle)

            worker = self._start(prompt)
            if worker is not None:
                self._waiting = None
            return worker

    def _start(self, job: Callable[[], None]) -> threading.Thread | None:
        """Called with the lock held. One send at a time, even when a caller has stopped waiting."""
        if self._worker is not None and self._worker.is_alive():
            return None
        worker = threading.Thread(target=job, name="browser-event", daemon=True)
        try:
            worker.start()
        except RuntimeError:
            log.exception("Could not start the browser's Apple event worker")
            return None
        self._worker = worker
        return worker

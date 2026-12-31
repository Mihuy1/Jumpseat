"""Asking the browser itself whether it is loading, and the permission for it."""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

from Foundation import NSAppleEventDescriptor

from jumpseat.desktop import macos_browser as browser

CHROME = Path("/Applications/Google Chrome.app")
TARGET = browser.Browser(7, CHROME, 100.0)


def test_a_missing_permission_is_an_error_inside_the_reply():
    reply = NSAppleEventDescriptor.appleEventWithEventClass_eventID_targetDescriptor_returnID_transactionID_(
        browser._code("aevt"), browser._code("ansr"), NSAppleEventDescriptor.nullDescriptor(), -1, 0)
    reply.setParamDescriptor_forKeyword_(
        NSAppleEventDescriptor.descriptorWithInt32_(browser.WOULD_ASK), browser._code("errn"))
    assert browser._read(reply) == (None, browser.WOULD_ASK)


def test_permission_is_asked_once_and_only_for_the_process_that_needed_it(monkeypatch):
    sent = []
    launched = TARGET.launched
    app = SimpleNamespace(
        bundleURL=lambda: SimpleNamespace(path=lambda: str(CHROME)),
        launchDate=lambda: SimpleNamespace(timeIntervalSinceReferenceDate=lambda: launched),
        isTerminated=lambda: False,
    )
    monkeypatch.setattr(browser, "NSRunningApplication",
                        SimpleNamespace(runningApplicationWithProcessIdentifier_=lambda pid: app))
    monkeypatch.setattr(browser, "_tells", lambda bundle: True)

    def ask(pid, options, timeout):
        sent.append((pid, options))
        return (None, browser.WOULD_ASK if options else -1743)

    monkeypatch.setattr(browser, "_ask", ask)
    browsers = browser.Browsers()
    browsers.loading(TARGET, time.monotonic() + 1)
    launched += 1  # the PID now belongs to a different launch of the same bundle
    browsers.ask_permission().join(1)
    assert sent == [(7, browser.DO_NOT_ASK)]

    restarted = browser.Browser(7, CHROME, launched)
    browsers.loading(restarted, time.monotonic() + 1)
    browsers.ask_permission().join(1)
    browsers.loading(restarted, time.monotonic() + 1)
    assert browsers.ask_permission() is None
    assert sent == [(7, browser.DO_NOT_ASK), (7, browser.DO_NOT_ASK), (7, 0), (7, browser.DO_NOT_ASK)]


def test_a_stuck_probe_does_not_hold_up_observations_or_queue_a_late_prompt(monkeypatch):
    entered, release = threading.Event(), threading.Event()
    sends = []

    def blocked(target, options, timeout):
        sends.append(options)
        entered.set()
        release.wait(2)
        return None, browser.WOULD_ASK

    monkeypatch.setattr(browser, "_tells", lambda bundle: True)
    monkeypatch.setattr(browser, "_query", blocked)
    browsers = browser.Browsers()
    start = time.monotonic()
    try:
        assert not browsers.loading(TARGET, start + 0.1)
        assert entered.is_set() and time.monotonic() - start < 0.7
        assert not browsers.loading(TARGET, time.monotonic() + 1)
        assert sends == [browser.DO_NOT_ASK]
    finally:
        release.set()
        browsers._worker.join(1)
    assert browsers.ask_permission() is None

"""Asking the browser itself whether it is loading, and the permission for it."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

from Foundation import NSAppleEventDescriptor

from jumpseat.desktop import macos_browser as browser

CHROME = Path("/Applications/Google Chrome.app")


def test_a_missing_permission_is_an_error_inside_the_reply():
    reply = NSAppleEventDescriptor.recordDescriptor()
    reply.setDescriptor_forKeyword_(
        NSAppleEventDescriptor.descriptorWithInt32_(browser.WOULD_ASK), browser._code("errn"))
    assert browser._read(reply) == (None, browser.WOULD_ASK)


def test_the_user_is_asked_after_the_request_and_only_once(monkeypatch):
    sent = []

    class Now:  # a thread that is done at once
        def __init__(self, target, **_):
            self.start = target

    monkeypatch.setattr(browser.threading, "Thread", Now)
    monkeypatch.setattr(browser, "_tells", lambda bundle: True)
    monkeypatch.setattr(browser, "_ask", lambda pid, options, timeout: sent.append(options) or (None, browser.WOULD_ASK))
    browsers = browser.Browsers()

    assert browsers.loading(7, CHROME) is None and browsers.loading(7, CHROME) is None
    assert sent == [browser.DO_NOT_ASK] * 2
    browsers.ask_permission()
    assert sent.pop() == 0
    browsers.loading(7, CHROME)
    browsers.ask_permission()
    assert set(sent) == {browser.DO_NOT_ASK}

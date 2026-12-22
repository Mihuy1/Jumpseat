import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from openskydive.desktop.browser import BrowserDesktop


@pytest.fixture(scope="module")
def browser():
    with BrowserDesktop() as desktop:
        yield desktop


@pytest.fixture
def desktop(browser):
    browser.reset()
    return browser

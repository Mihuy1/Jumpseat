"""Scroll geometry from fake accessibility readings."""
import math
import sys
from collections import Counter
from types import SimpleNamespace

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

from jumpseat.agent import scrolling
from jumpseat.desktop import macos_scroll
from jumpseat.types import DesktopError, Position, Rect, StopToken


def test_overlapping_end_scans_read_each_text_once_per_position(monkeypatch):
    view = Rect(0, 0, 100, 100)
    part = macos_scroll.Part(view, list(range(5)), None)
    offset = 0
    calls = Counter()

    def value(ref, attr):
        calls["value"] += 1
        return "paragraph"

    def bounds(ref, text, start, end):
        calls["bounds"] += 1
        return Rect(10, ref * 40 - offset, 40, 10)

    def frame(ref):
        calls["frame"] += 1
        if ref == 4:
            return Rect(200, 10, 40, 10)  # outside the part
        y = ref * 40 - offset
        return Rect(10, min(max(y, 0), 90), 40, 10)

    monkeypatch.setattr(macos_scroll.ax, "get", value)
    monkeypatch.setattr(macos_scroll.ax, "frame", frame)
    monkeypatch.setattr(macos_scroll, "bounds", bounds)

    assert part.position() == Position(view, 0, 30)
    assert calls == {"value": 5, "frame": 5, "bounds": 4}

    offset = 20
    assert part.position() == Position(view, 20, 10)
    assert calls == {"value": 10, "frame": 10, "bounds": 8}


LINE = SimpleNamespace(page=True, name="words")


class Pictures:
    """A page with a title, 7200 points of pictures and one line under them. `stuck`: something in front keeps it where it is."""

    def __init__(self, monkeypatch, at, stuck=False):
        self.stop = StopToken()
        self.at, self.stuck, self.view, tops = at, stuck, Rect(0, 0, 100, 800), [20, 7950]
        monkeypatch.setattr(macos_scroll.ax, "get", lambda ref, attr: "words")
        monkeypatch.setattr(macos_scroll, "bounds", lambda ref, *_: Rect(10, tops[ref] - self.at, 50, 20))
        monkeypatch.setattr(macos_scroll.ax, "frame", lambda ref: Rect(10, min(max(tops[ref] - self.at, 0), 800), 50, 0))

    def position(self, element, main=True):
        return macos_scroll.Part(self.view, [0, 1], None).position()

    def move(self, element, far, main=True, wheel=False):
        text = None if wheel else macos_scroll.Part(self.view, [0, 1], None).toward(far, self.position(element))
        if not self.stuck:
            self.at = min(max(self.at + math.copysign(abs(far) + 400, far) if text is None else 7200 * text, 0), 7200)
        return "wheel" if text is None else "text"


def test_a_title_far_above_pictures_is_not_taken_for_one_out_of_reach(monkeypatch):
    page = Pictures(monkeypatch, at=5400)
    assert scrolling.line(page.position(None)) == ""
    with pytest.raises(DesktopError):
        scrolling.go_to(page, page.move, LINE, 0.5, True, lambda *_: True)
    assert scrolling.go_to(page, page.move, LINE, 0, True, lambda *_: True).reached and page.at == 0


def test_a_stuck_page_in_doubt_says_nothing_moved_and_never_claims_the_top(monkeypatch):
    page = Pictures(monkeypatch, at=5400, stuck=True)
    went = scrolling.go_to(page, page.move, LINE, 0, True, lambda *_: True)
    assert not went.reached and "nothing moved" in scrolling.told(went, None)[0]
    assert scrolling.line(page.position(None)) == ""
    page.stuck = False
    assert scrolling.go_to(page, page.move, LINE, 0, True, lambda *_: True).reached and page.at == 0


def test_a_gap_with_several_stray_texts_is_in_doubt_while_even_texts_are_not():
    view = Rect(0, 0, 800, 800)
    even = list(range(20, 12001, 400))
    for tops, expected in [([-9999, -9999, *even], True), ([-1200, *even], True), (list(range(-4000, 12001, 400)), False)]:
        part = macos_scroll.Part(view, tops, None)
        part.place = lambda y: Rect(0, y, 60, 20)
        pos = part.position()
        assert pos.doubt is expected and bool(scrolling.line(pos)) is (not expected)

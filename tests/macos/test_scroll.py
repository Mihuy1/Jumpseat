"""Scroll geometry from fake accessibility readings."""
import sys
from collections import Counter

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

from jumpseat.desktop import macos_scroll
from jumpseat.types import Position, Rect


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

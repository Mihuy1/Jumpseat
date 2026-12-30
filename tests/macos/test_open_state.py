"""Whether a control of a web page is open or closed, from a pretend accessibility tree."""
from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

from jumpseat import listing
from jumpseat.desktop import macos_read
from jumpseat.desktop.macos_tree import build
from jumpseat.types import Observation, Rect

SPOT, SIZE = SimpleNamespace(x=0, y=0), SimpleNamespace(width=200, height=20)
PAGE = Rect(0, 0, 800, 600)


@pytest.mark.parametrize("value, names, said", [
    (False, [], ""),  # Chrome says False for every element
    (False, ["AXExpanded"], ", closed"),
    (True, [], ", open"),
])
def test_a_state_is_written_only_when_it_is_certain(monkeypatch, value, names, said):
    def ref(role, *kids, **attrs):
        return {"AXRole": role, "AXChildren": list(kids), "AXPosition": SPOT, "AXSize": SIZE, **attrs}

    button = ref("AXButton", AXTitle="Toggle History subsection", AXExpanded=value, names=names)
    monkeypatch.setattr(macos_read, "ax", SimpleNamespace(
        CANNOT_COMPLETE=-25204, rect_from=macos_read.ax.rect_from, text=macos_read.ax.text,
        get=lambda r, name: r.get(name), get_many=lambda r, wanted: (0, {n: r[n] for n in wanted if n in r}),
        attribute_names=lambda r: r.get("names", [])))
    root, _ = macos_read.walk(ref("AXWebArea", button), PAGE, deadline=float("inf"))
    elements = build([root])[0]
    shown = listing.describe(Observation("Chrome", "", "", elements)).text
    assert f'1 button "Toggle History subsection"{said}' in shown.splitlines()

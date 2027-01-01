"""Whether a control of a web page is open or closed, from a pretend accessibility tree."""
from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

from fake_mac import DictRef

from jumpseat import listing
from jumpseat.desktop import macos_read, plain
from jumpseat.types import Observation, Rect

SPOT, SIZE = SimpleNamespace(x=0, y=0), SimpleNamespace(width=200, height=20)
PAGE = Rect(0, 0, 800, 600)


@pytest.mark.parametrize("role, value, names, shown", [
    ("AXButton", False, [], 'button "History"'),  # Chrome says False for every element
    ("AXButton", False, ["AXExpanded"], 'button "History", closed'),
    ("AXButton", True, [], 'button "History", open'),
    ("AXComboBox", False, ["AXExpanded"], 'combobox "History"'),  # else a model may open it before `select_option`
])
def test_a_state_is_written_only_when_it_is_certain(monkeypatch, role, value, names, shown):
    """Also when reading the page took all the time there was."""
    def ref(role, *kids, **attrs):
        return DictRef({"AXRole": role, "AXChildren": list(kids), "AXPosition": SPOT, "AXSize": SIZE, **attrs})

    control = ref(role, AXTitle="History", AXExpanded=value, names=names)
    monkeypatch.setattr(macos_read, "ax", SimpleNamespace(
        CANNOT_COMPLETE=-25204, rect_from=macos_read.ax.rect_from, text=macos_read.ax.text,
        get=lambda r, name: r.get(name), get_many=lambda r, wanted: (0, {n: r[n] for n in wanted if n in r}),
        settable=lambda *_: False, attribute_names=lambda r: r.get("names", [])))
    now = iter([0.0] * 2)  # the page and the control are read in time, then it is over
    monkeypatch.setattr(macos_read, "time", SimpleNamespace(monotonic=lambda: next(now, 1.0)))
    root, _ = macos_read.walk(ref("AXWebArea", control), PAGE, deadline=0.6)
    read = plain.read([root], browser=True)
    seen = Observation("Chrome", "", "", read.elements, outline=read.outline)
    assert f"  1 {shown}" in listing.describe(seen).text.splitlines()

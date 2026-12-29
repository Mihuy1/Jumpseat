import json

from evals.real import plain_coverage
from evals.real.ax_snapshot import encode
from jumpseat.desktop.macos_tree import Node
from jumpseat.listing import Listing
from jumpseat.types import Rect


def test_offline_check_reports_roles_and_reasons_without_snapshot_content(tmp_path, capsys, monkeypatch):
    rect = Rect(0, 0, 100, 30)
    address = "https://example.test/hidden-address"
    inner = Node("AXLink", rect, rect, title="Hidden label", href=address)
    outer = Node("AXLink", rect, rect, title=inner.title, href=address, kids=[inner])
    disabled = Node("AXButton", rect, rect, title="Hidden button", enabled=False)
    offscreen = Node("AXButton", rect, title="Hidden offscreen button")
    root = Node("AXWindow", rect, rect, kids=[outer, disabled, offscreen])
    (tmp_path / "hidden-filename.json").write_text(json.dumps({
        "window": "Hidden window title", "roots": [encode(root)], "address": "NONE",
    }), encoding="utf-8")
    (tmp_path / "tasks.json").write_text(json.dumps({"request": "Another hidden label"}), encoding="utf-8")

    assert plain_coverage.main([str(tmp_path)]) == 0
    output = capsys.readouterr().out
    assert "windows 1" in output
    assert "link listed 1" in output
    assert "link exact-double 1" in output
    assert "button disabled 1" in output
    assert "button out-of-view 1" in output
    assert "hidden" not in output.lower()

    monkeypatch.setattr(plain_coverage, "describe", lambda *a, **k: Listing("", frozenset(), trimmed=True))
    assert plain_coverage.main([str(tmp_path)]) == 0
    assert "link over-limit 1" in capsys.readouterr().out

    monkeypatch.setattr(plain_coverage, "describe", lambda *a, **k: Listing("", frozenset()))
    assert plain_coverage.main([str(tmp_path)]) == 1
    assert "link unexplained 1" in capsys.readouterr().out

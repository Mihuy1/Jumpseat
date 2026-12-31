"""Offline regression cases for the page snapshot eval."""
import json
import sys

import pytest

from evals.real import ax_snapshot as ax
from jumpseat.desktop.macos_tree import Node
from jumpseat.never import Never
from jumpseat.types import Address, Observation, Rect

URL = "https://news.example/articles"
TITLE = "A new ferry in Helsinki"


def node(role, *kids, y=100, **kwargs):
    rect = Rect(10, y, 300, 24)
    return Node(role, rect, rect, web=True, ref=object(), kids=list(kids), **kwargs)


def page():
    heading = node("AXHeading", node("AXLink", title=TITLE, href=URL + "/1"), title=TITLE)
    return node("AXWebArea", node("AXGroup", heading, node("AXButton", title=TITLE, y=140),
                                  node("AXLink", title="Go to comments", y=180),
                                  subrole="AXDocumentArticle"))


def observation(**kwargs):
    return Observation("Browser", "browser", "News", [], address=Address.WEBSITE, url=URL, **kwargs)


def test_card_replay_and_baseline_check(tmp_path, monkeypatch, capsys):
    path = tmp_path / "capture.json"
    data = ax.snapshot(observation(), page(), Never(), URL)
    ax.save(path, data)
    assert not path.stat().st_mode & 0o077
    with pytest.raises(FileExistsError):
        ax.save(path, data)
    report = data["baseline"]
    button = next(e for e in report["elements"] if e["role"] == "button")
    assert button["node"] == data["page"]["kids"][0]["kids"][1]["node"]
    assert report["review"] == {"controls_without_element": [], "ids_left_out": []}
    monkeypatch.setattr(sys, "argv", ["ax_snapshot", "replay", str(path), "--check"])
    assert ax.main() == 0
    assert f'button "{TITLE}"' in capsys.readouterr().out
    data["baseline"]["list"] = "old listing"
    path.write_text(json.dumps(data))
    assert ax.main() == 1
    assert "-old listing" in capsys.readouterr().err


def test_private_or_mismatched_page_is_rejected():
    with pytest.raises(ValueError):
        ax.snapshot(observation(), page(), Never(sites=("news.example",)), URL)
    with pytest.raises(ValueError):
        ax.snapshot(observation(secure_input=True), page(), Never(), URL)
    with pytest.raises(ValueError):
        ax.snapshot(observation(), page(), Never(), URL + "/changed")
    with pytest.raises(ValueError):
        ax.encode(node("AXWebArea", node("AXTextField", subrole="AXSecureTextField")))


def test_no_live_references_or_field_values():
    raw = ax.encode(node("AXWebArea", node("AXTextField", value="private draft")))
    assert "private draft" not in json.dumps(raw)
    assert ax.decode(raw).kids[0].ref is None

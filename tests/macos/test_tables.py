"""Tables on a pretend tree made the way Chrome makes it: the rows, then the same cells again by column, and once more the
column headers in a group. The table itself says which of its children those are."""
from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

from jumpseat.desktop import macos, macos_ax, macos_page, macos_read, plain
from jumpseat.desktop.macos_tree import read_tree, row_text
from jumpseat.types import Rect

PAGE = Rect(0, 0, 1000, 800)


class Ref:
    """Like the app's own objects, a cell reached by its column is the one in the row."""

    def __init__(self, role, rect, *kids, **attrs):
        x, y, w, h = rect
        self.attrs = {"AXRole": role, "AXChildren": list(kids), "AXPosition": SimpleNamespace(x=x, y=y),
                      "AXSize": SimpleNamespace(width=w, height=h), **attrs}
        for kid in kids:
            kid.attrs.setdefault("AXParent", self)  # a cell's parent is its row


@pytest.fixture(autouse=True)
def ax(monkeypatch):
    def get(ref, name):
        return ref.attrs.get(name)

    fake = SimpleNamespace(
        CANNOT_COMPLETE=macos_ax.CANNOT_COMPLETE, rect_from=macos_ax.rect_from, text=macos_ax.text, get=get,
        get_many=lambda ref, names: (0, {n: ref.attrs[n] for n in names if n in ref.attrs}),
        count=lambda ref, name: len(get(ref, name) or []), actions=lambda ref: [], settable=lambda ref, name: False,
        make_range=lambda start, length: (start, length), get_param=lambda ref, name, span: None)
    for module in (macos, macos_page, macos_read):
        monkeypatch.setattr(module, "ax", fake)


def text(value, x, y):
    return Ref("AXStaticText", (x, y, 80, 20), AXValue=value)


def button(name, x, y):
    return Ref("AXButton", (x, y, 80, 20), AXTitle=name)


def table(top, *rows):
    """`rows`: what is in each cell, the first row being the column headers."""
    cells = [[Ref("AXCell", (100 * i, top + 30 * n, 100, 30), make(100 * i, top + 30 * n)) for i, make in enumerate(row)]
             for n, row in enumerate(rows)]
    lines = [Ref("AXRow", (0, top + 30 * n, 1000, 30), *row) for n, row in enumerate(cells)]
    columns = [Ref("AXColumn", (0, top, 1, 1), *column) for column in zip(*cells, strict=True)]
    header = Ref("AXGroup", (0, 0, 1, 1), *cells[0])
    return Ref("AXTable", (0, top, 1000, 30 * len(rows)), *lines, *columns, header,
               AXRows=lines, AXColumns=columns, AXHeader=header)


def words(value):
    return lambda x, y: text(value, x, y)


def control(name):
    return lambda x, y: button(name, x, y)


def shops():
    return table(100, [words("Seller"), control("Sort by price")], [words("Acme"), control("Visit")],
                 [words("Birch"), control("Visit")])


def page(*kids):
    return Ref("AXWebArea", PAGE, *kids)


def listed(root, read):
    tree, cut = macos_read.walk(root, PAGE, deadline=float("inf"))
    assert not cut
    return [(e.role, e.name) for e in read(tree)]


@pytest.mark.parametrize("read", [
    lambda tree: plain.read([tree], browser=True).elements, lambda tree: read_tree([tree])[0]], ids=["plain", "grouped"])
def test_each_thing_in_a_table_is_listed_once(read):
    names = [name for _, name in listed(page(shops()), read)]
    assert [names.count(n) for n in ("Sort by price", "Visit")] == [1, 2]
    assert sum("Seller" in n for n in names) == 1 and sum("Birch" in n for n in names) == 1


def test_what_is_only_in_a_column_or_a_header_stays():
    def plainly(root):
        return listed(root, lambda tree: plain.read([tree], browser=True).elements)

    column = Ref("AXColumn", (0, 100, 200, 60), button("Only here", 0, 100))
    header = Ref("AXGroup", (0, 70, 200, 30), button("Name", 0, 70))
    no_rows = Ref("AXTable", (0, 70, 200, 90), column, header, AXRows=[], AXColumns=[column], AXHeader=header)
    assert plainly(page(no_rows)) == [("button", "Only here"), ("button", "Name")]

    # A native table's header is not a copy: its buttons are nowhere else.
    header = Ref("AXGroup", (0, 70, 200, 30), button("Name", 0, 70))
    row = Ref("AXRow", (0, 100, 200, 30), text("report.pdf", 0, 100))
    native = Ref("AXTable", (0, 70, 200, 90), header, row, AXRows=[row], AXColumns=[], AXHeader=header)
    assert set(plainly(Ref("AXWindow", PAGE, native))) == {("button", "Name"), ("row", "report.pdf")}


@pytest.mark.parametrize("height", [30, 0], ids=["skipped", "flat"])
def test_a_header_that_stays_in_view_is_listed_when_its_row_has_scrolled_away(height):
    shop = shops()
    first = shop.attrs["AXRows"][0]
    first.attrs["AXPosition"] = SimpleNamespace(x=0, y=-200)  # its cells are sticky, so they are still where they were
    first.attrs["AXSize"] = SimpleNamespace(width=1000, height=height)  # flat: looked into, but after what is in view
    names = [name for _, name in listed(page(shop), lambda tree: plain.read([tree], browser=True).elements)]
    assert names.count("Seller") == names.count("Sort by price") == 1 and names.count("Visit") == 2


def test_a_row_partly_in_view_keeps_its_words_out_of_view():
    """It is known again by them: a click in a row that lost some is refused."""
    def unseen(kid):  # squeezed flat, as Chrome does
        return Ref("AXGroup", (0, 900, 500, 0), Ref("AXGroup", (0, 900, 500, 0), kid))

    row = Ref("AXRow", (0, 700, 1000, 400), text("Oslo", 0, 710), unseen(text("Norway", 0, 900)))
    tree, cut = macos_read.walk(page(*(unseen(text("Further on", 0, 900)) for _ in range(20)), row), PAGE,
                                deadline=float("inf"), max_nodes=30)
    assert cut and [row_text(n) for n in tree.walk() if n.role == "AXRow"] == ["Oslo, Norway"]


def test_a_long_table_is_read_in_time():
    """Looking for the copies must not take longer the longer the table is, or nothing of it is read."""
    asked = []

    class Counted(Ref):
        __hash__ = Ref.__hash__

        def __eq__(self, other):
            asked.append(1)
            return self is other

    lines = [Counted("AXRow", (0, 30 * n, 1000, 30)) for n in range(1000)]
    columns = [Counted("AXColumn", (0, 0, 1, 1)) for _ in range(50)]
    long = Ref("AXTable", (0, 0, 1000, 30_000), *lines, *columns, AXRows=lines, AXColumns=columns)
    tree, _ = macos_read.walk(page(long), PAGE, deadline=float("inf"))
    assert not [n for n in tree.walk() if n.role == "AXColumn"] and len(asked) < 5000


@pytest.mark.parametrize("start", ["Prices", "Acme", "Footnote"])
def test_the_text_of_a_page_has_each_cell_once(start):
    """Also when it is read upwards, from under the table, and from a cell in it."""
    every = page(before := text("Prices", 0, 50), shop := shops(), after := text("Footnote", 0, 300))
    cell = shop.attrs["AXRows"][1].attrs["AXChildren"][0].attrs["AXChildren"][0]
    here = {"Prices": before, "Acme": cell, "Footnote": after}[start]
    assert every and [p.text for p in macos_page.read_column(here, "1:1", 5, None).passages] == [
        "Prices", "Seller", "Acme", "Birch", "Footnote"]


def test_the_pieces_of_a_text_made_from_a_table_are_found_once():
    small = table(100, [words("Mon"), words("Tue")], [words("9 to 5"), words("Closed")])
    assert [got["AXValue"] for _, got in macos._texts_in(small, web=True)] == ["Mon", "Tue", "9 to 5", "Closed"]

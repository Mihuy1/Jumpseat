"""Reading a page's column and where its words are, on a pretend tree made the way Chrome makes it: the frame of a text out of
view is squeezed to the edge of what hides it, and only the bounds of its characters say where it really is."""
from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

from openskydive.desktop import macos, macos_ax, macos_page, macos_read, macos_screen
from openskydive.desktop.grouping import main_text
from openskydive.desktop.macos_tree import Handle, Node, build
from openskydive.types import Area, DesktopError, Element, Observation, Rect

PAGE = Rect(0, 0, 1000, 1000)


class Ref:
    def __init__(self, role, rect, *kids, value=None, place=None, sub=""):
        self.role, self.rect, self.kids, self.value, self.place, self.sub = role, Rect(*rect), kids, value, place, sub
        self.parent = None
        for kid in kids:
            kid.parent = self


class Ax:
    OK, INVALID_ELEMENT, CANNOT_COMPLETE, SYSTEM = 0, macos_ax.INVALID_ELEMENT, macos_ax.CANNOT_COMPLETE, None
    rect_from = staticmethod(macos_ax.rect_from)
    error, under = 0, ()

    def __init__(self):
        self.done, self.read = [], []

    def get(self, ref, name):
        if name == "AXValue":
            self.read.append(ref.role)
        x, y, w, h = ref.rect
        return {"AXRole": ref.role, "AXSubrole": ref.sub, "AXChildren": ref.kids, "AXParent": ref.parent, "AXValue": ref.value,
                "AXPosition": SimpleNamespace(x=x, y=y), "AXSize": SimpleNamespace(width=w, height=h)}.get(name)

    def get_many(self, ref, names):
        return 0, {n: v for n in names if (v := self.get(ref, n)) is not None}

    def frame(self, ref):
        return ref.rect

    def make_range(self, start, length):
        return start, length

    def get_param(self, ref, name, span):
        """Lines of 20 characters, 10 wide and 20 high."""
        if ref.place is None:
            return None
        (start, length), (x, y) = span, ref.place
        first, last = start // 20, (start + length - 1) // 20
        left = x + 10 * (start % 20) if first == last else x
        width = 10 * length if first == last else 200
        return SimpleNamespace(origin=SimpleNamespace(x=left, y=y + 20 * first),
                               size=SimpleNamespace(width=width, height=20 * (last - first + 1)))

    def perform(self, ref, action, timeout):
        self.done.append((ref, action))
        return self.error

    def at(self, root, x, y):
        return self.under.pop(0) if len(self.under) > 1 else self.under[0]


def text(value, y, seen=None, x=400):
    """`seen`: top and height of what can be seen of it."""
    lines = -(-len(value) // 20)
    top, height = seen or (y, 20 * lines)
    return Ref("AXStaticText", (x, top, 200, height), value=value, place=(x, y))


def group(rect, *kids, role="AXGroup", **more):
    return Ref(role, rect, *kids, **more)


@pytest.fixture
def ax(monkeypatch):
    fake = Ax()
    monkeypatch.setattr(macos_page, "ax", fake)
    monkeypatch.setattr(macos, "ax", fake)
    monkeypatch.setattr(macos_read, "front", lambda pid: SimpleNamespace(pid=1, app=None, window=None, key="1:1"))
    monkeypatch.setattr(macos.MacDesktop, "_front", lambda self: macos_read.front(1))
    monkeypatch.setattr(macos_screen, "usable", lambda area: None)
    return fake


HERE = text("Here is the job", 300)
DEEP = text("Deep down", 2000, (900, 0))
FOLDED = text("Folded away", 520, (499, 1))
FIELD = Ref("AXTextField", (400, 700, 200, 20), Ref("AXStaticText", (400, 700, 200, 20), value="secret"), value="secret")


def job_page():
    """Cards on the left, a column on the right from 100 to 900, and a bar under it."""
    column = group((400, 100, 500, 800), text("Up there", -300, (100, 0)), HERE,
                   group((400, 380, 500, 120), text("Start of it", 390), FOLDED), FIELD,
                   group((400, 880, 500, 20), text("Cut at the edge, as it has two lines", 880, (880, 20))),
                   group((400, 900, 500, 0), DEEP))
    cards = group((0, 100, 300, 800), text("A card", 200, x=50), text("Card out of view", 1500, (900, 0), x=50))
    return group(PAGE, group((0, 100, 1000, 800), cards, column),
                 group((0, 900, 1000, 100), text("Cookies", 950, x=400), sub="AXLandmarkContentInfo"), role="AXWebArea")


def handled(ref):
    e = Element(1, "text", ref.value or "", ref.rect, page=True)
    e.handle = Handle(ref, ref.rect, ref.rect.center, e.name, web=True, window_key="1:1")
    return e


def test_a_column_is_read_with_what_is_out_of_view(ax):
    job_page()
    column = macos_page.read_column(HERE, "1:1", 5, None)
    assert column.view == Rect(400, 100, 500, 800)
    assert [(p.text, p.where, p.cut) for p in column.passages] == [
        ("Up there", "above", ""), ("Here is the job", "", ""), ("Start of it", "", ""), ("Folded away", "folded", ""),
        ("Cut at the edge, as it has two lines", "", "edge"), ("Deep down", "below", "")]
    assert column.passages[-1].place.y == 2000 and column.passages[-1].element.rect.h == 0
    assert not (column.more_above or column.more_below)
    assert "AXTextField" not in ax.read  # what somebody typed is not even asked for


def test_a_fold_that_is_out_of_view_is_known_by_what_comes_after_it(ax):
    """All frames are squeezed to the bottom of the window, so only the real places tell."""
    def out(value, y, x=400):
        return text(value, y, (900, 0), x)

    fold = group((400, 860, 500, 40), text("Begins here", 870), out("Hidden one", 1100), out("Hidden two", 2000))
    after = group((400, 900, 500, 0), out("About the bakery", 1010), out("Its history", 1050))
    group(PAGE, group((400, 100, 500, 800), HERE, fold, after), role="AXWebArea")
    column = macos_page.read_column(HERE, "1:1", 5, None)
    assert [p.text for p in column.passages if p.tucked] == ["Hidden one", "Hidden two"]
    assert {p.where for p in column.passages if p.tucked} == {"below"}


def test_text_that_flows_around_a_caption_is_no_sign_of_a_fold(ax):
    caption = text("A loaf", 1300, (900, 0), x=700)
    beside = text("Bread is baked early and sold until noon.", 1100, (900, 0))
    beside.place = (450, 1100)
    group(PAGE, group((400, 100, 500, 800), HERE, group((400, 900, 500, 0), caption), group((400, 900, 500, 0), beside)),
          role="AXWebArea")
    assert not any(p.tucked for p in macos_page.read_column(HERE, "1:1", 5, None).passages)


def test_without_time_the_rest_is_said_to_be_missing(ax):
    job_page()
    column = macos_page.read_column(HERE, "1:1", 0, None)
    assert column.more_above and column.more_below and [p.text for p in column.passages] == ["Here is the job"]


def test_outside_a_page_there_is_no_column(ax):
    alone = text("Label", 10)
    group((0, 0, 500, 500), alone, role="AXWindow")
    assert macos_page.read_column(alone, "1:1", 1, None) is None


def test_words_have_a_line_each_and_nothing_larger_is_given_instead(ax):
    desktop, long = macos.MacDesktop(), text("Bread is baked early and sold until noon.", 100)
    written = desktop.written(handled(long), "early and sold")
    assert written.lines == (Rect(550, 100, 50, 20), Rect(410, 120, 80, 20)) and written.shown
    assert desktop.written(handled(long), "sourdough") is None
    long.place = None  # an app that doesn't tell
    assert desktop.written(handled(long), "early and sold") is None
    assert desktop.written(handled(long)).lines == (long.rect,)


def test_words_past_the_edge_have_their_real_place_and_are_not_shown(ax):
    cut = text("Bread is baked early and sold until noon.", 100, (100, 25))
    written = macos.MacDesktop().written(handled(cut), "sold until noon")
    assert written.lines[0].y == 120 and not written.shown
    assert macos.MacDesktop().written(handled(cut), "Bread is").shown


def test_what_the_dock_covers_is_not_shown(ax, monkeypatch):
    monkeypatch.setattr(macos_screen, "usable", lambda area: Rect(0, 0, 1000, 310))
    assert not macos.MacDesktop().written(handled(text("Low", 300))).shown


def test_revealing_uses_no_mouse_and_says_when_it_cannot(ax):
    desktop = macos.MacDesktop()
    desktop.reveal(handled(HERE))
    assert ax.done == [(HERE, "AXScrollToVisible")]
    ax.error = -25206
    with pytest.raises(DesktopError):
        desktop.reveal(handled(HERE))


def test_a_bar_covers_a_text_but_a_link_over_its_card_does_not(ax):
    under, over = text("Under", 100), Ref("AXLink", (400, 90, 300, 60))
    bar = Ref("AXLink", (400, 90, 300, 60))
    group(PAGE, group((400, 90, 300, 100), under, over), group((0, 80, 1000, 50), bar), role="AXWebArea")
    desktop = macos.MacDesktop()
    for hit, covered in ((under, False), (over, False), (bar, True), (None, False)):
        ax.under = [hit]
        assert desktop.covered(handled(under), 450, 110) == covered


def test_the_first_answer_about_a_point_is_not_trusted(ax):
    ax.under = [HERE, None, None]
    assert macos._hit(None, 1, 1) is None


def test_the_wheel_goes_into_the_column_and_by_the_asked_distance(ax, monkeypatch):
    job_page()
    desktop, turned = macos.MacDesktop(), []
    monkeypatch.setattr(macos_read, "surfaces", list)
    monkeypatch.setattr(desktop, "_check_point", lambda *a: None)
    monkeypatch.setattr(desktop, "_wheel", lambda *a: turned.append(a))
    monkeypatch.setattr(desktop, "_verify", lambda e: e.handle)
    desktop.scroll("down", handled(HERE))
    desktop.scroll("up", handled(DEEP), by=300)
    assert [(x, y, round(dy)) for x, y, _, dy in turned] == [(650, 500, 560), (650, 500, -300)]


def test_a_field_in_a_search_landmark_is_known_as_one_to_search():
    def field(name):
        rect = Rect(0, 10, 200, 20)
        return Node("AXTextArea", rect, rect, web=True, editable=True, title=name)

    form = Node("AXGroup", PAGE, PAGE, web=True, subrole="AXLandmarkSearch", kids=[field("Etsi")])
    page = Node("AXWebArea", PAGE, PAGE, web=True, kids=[form, field("Message")])
    assert [(e.name, e.search) for e in build([page])[0]] == [("Etsi", True), ("Message", False)]


def test_a_sliver_of_text_is_not_listed_but_a_button_is():
    def node(role, y, height, **more):
        rect = Rect(0, y, 200, 20)
        return Node(role, rect, Rect(0, y, 200, height), web=True, **more)

    page = Node("AXWebArea", PAGE, PAGE, web=True, kids=[
        node("AXStaticText", 100, 20, value="Whole line"), node("AXStaticText", 980, 5, value="Sliver"),
        node("AXButton", 980, 5, title="Apply")])
    assert [e.name for e in build([page])[0]] == ["Whole line", "Apply"]
    low = Rect(0, 0, 1000, 110)
    assert [e.name for e in macos.read_tree([page], low)[0]] == ["Whole line", "Apply"]
    assert [e.name for e in macos.read_tree([page], Rect(0, 0, 1000, 105))[0]] == ["Apply"]  # behind the Dock


def test_the_main_text_is_in_the_column_with_the_most_to_read():
    def el(id, role, name, x, y):
        return Element(id, role, name, Rect(x, y, 300, 20), page=True)

    cards = [el(i, "link", f"Baker number {i} by the old harbour", 0, 30 * i) for i in range(1, 9)]
    texts = [el(20, "text", "Turku", 0, 50), el(21, "text", "About the job", 400, 50), el(22, "text", "We bake bread. " * 9, 400, 90)]
    obs = Observation("Safari", "", "", [*cards, *texts], areas=(Area("main content", (*range(1, 9), 20, 21, 22)),))
    assert main_text(obs).id == 22
    obs.areas = (Area("dialog", (20,)), *obs.areas)
    assert main_text(obs).id == 20

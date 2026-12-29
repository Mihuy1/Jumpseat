"""Tabs of blocked sites: nothing of their names may reach the model or the log, in words or pictures."""
from dataclasses import replace

import pytest
from fake import FakeDesktop, Watched, call, changed_screen, click, finish, go_to, last, run
from fake import plain as as_plain

from jumpseat import listing
from jumpseat.agent.loop import changes
from jumpseat.agent.tabs import hide
from jumpseat.desktop import plain
from jumpseat.desktop.macos_tree import Node, tab_places
from jumpseat.listing import NESTING
from jumpseat.never import Never
from jumpseat.types import Address, Area, Capture, Element, Image, Item, Observation, Rect

NEVER = Never(sites=("login.mybank.example",), file="~/config.toml", tab_words=("Netbank", "OP"))
SECRET = ("mybank", "my bank", "netbank")
RED, GREEN, GREY = (255, 0, 0), (0, 255, 0), (128, 128, 128)
MODES = ["some", "nothing"]


def tab(id, name, x, w=100, **more):
    return Element(id, "tab", name, Rect(x, 10, w, 30), **more)


def window(*tabs, page=(), grouped=False, **more):
    """A browser with some tabs, the first in front, and a page under them."""
    first = replace(tabs[0], selected=True)
    elements = [first, *tabs[1:], Element(90, "link", "Read more", Rect(20, 200, 80, 20), page=True), *page]
    more.setdefault("tabs", tuple((t.name, t.rect) for t in tabs))
    obs = Observation("Chrome", "com.google.Chrome", **{
        "window": "News", "elements": elements, "window_key": "1:1", "url": "https://news.example/",
        "address": Address.WEBSITE, "areas": (
            Area("main content", tuple(e.id for e in elements if e.page)),
            Area("tabs", tuple(t.id for t in tabs))), **more})
    return obs if grouped else as_plain(obs)


NEWS, PHOTOS = tab(1, "News", 100), tab(4, "Photoshop tips", 400)
BANK, WORD = tab(2, "(1) MyBank – Log in", 200), tab(3, "Netbank | Welcome", 300)
START = window(NEWS, BANK, WORD, PHOTOS)
IN_FRONT = window(tab(1, "Welcome", 100), window="Welcome", url="https://login.mybank.example/")


class Screen(FakeDesktop):
    """Takes pictures: every tab is red, the rest green, two pixels for a point."""

    def capture(self, alone=False):
        assert alone
        image = Image.new("RGB", (1400, 800), GREEN)
        for name, rect in self.now.tabs or ():
            x, y = (rect.x + 50) * 2, (rect.y + 20) * 2  # the window is at -50, -20
            image.paste(RED, (int(x), int(y), int(x + rect.w * 2), int(y + rect.h * 2)))
        self.captures += 1
        self.image = image
        return Capture(image, (-50, -20), 2)


@pytest.fixture
def ask(runs):
    def ask(desktop, *answers, model=None, never=NEVER, **options):
        r = run(desktop, model=model or Watched(*answers), never=never, **options)
        logs = "".join(f.read_text() for f in runs.glob("*.jsonl"))
        logs = logs.replace("“login.mybank.example”", "")  # the user is told what is on their list
        for word in SECRET:
            assert word not in r.model.given.casefold() and word not in logs.casefold()
        return r

    return ask


def pixel(capture, x, y):
    return capture.image.getpixel(tuple(map(int, capture.from_screen(x, y))))


# In words


def test_left_out_of_the_list_and_of_what_changed(ask):
    after = window(NEWS, replace(BANK, name="(2) MyBank – Log in"), WORD, PHOTOS, tab(5, "My Bank help", 500),
                   page=[Element(91, "text", "More news", Rect(20, 300, 80, 20), page=True)])
    r = ask(FakeDesktop(START, {("click", "Read more"): after}), click(90), finish())
    assert '1 tab "News"' in r.model.prompts[0] and '4 tab "Photoshop tips"' in r.model.prompts[0]
    assert "changed on screen: “More news”" in r.model.prompts[1]
    assert r.sent == [("click", "Read more")]


def test_a_hidden_tab_that_changes_is_no_change():
    before = hide(START, NEVER)
    after = hide(window(NEWS, replace(BANK, name="(2) MyBank"), WORD, PHOTOS), NEVER)
    assert changes(before, after, NEVER) == "nothing visible changed"


def test_its_number_can_not_be_chosen(ask):
    r = ask(FakeDesktop(START), click(2))
    assert r.sent == [] and r.outcome.status == "failed"


@pytest.mark.parametrize("answer", [go_to("mybank"), go_to("Netbank"), go_to("My Bank")])
def test_open_does_not_find_it(runs, answer):
    r = run(FakeDesktop(START), answer, finish(), model=(model := Watched(answer, finish())), never=NEVER)
    assert r.sent == [] and "MyBank –" not in model.given and "| Welcome" not in model.given


def test_open_with_the_address_is_refused():
    r = run(FakeDesktop(START), go_to("mybank", "https://login.mybank.example"), never=NEVER)
    assert r.sent == [] and r.outcome.status == "refused"


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("name", ["MyBank – Log in", "Welcome"])
def test_the_page_is_blocked_once_the_tab_is_in_front(ask, mode, name):
    """Whether its name matches or not."""
    there = window(tab(1, name, 100), window=name, url=IN_FRONT.url)
    desktop = Screen(START, {("key", "ctrl+tab"): there})
    r = ask(desktop, call("press_keys", keys="ctrl+tab"), call("look", target="balance"), mode=mode)
    assert "a window that the user has blocked is in front now" in r.model.prompts[1]
    assert name not in r.model.prompts[1] and desktop.captures == 0 and not r.model.pictures


def test_a_harmless_page_whose_name_matches_goes_on_working(ask):
    front = window(BANK, NEWS, window="MyBank reviews")
    r = ask(FakeDesktop(front), last(click(90)))
    assert r.sent == [("click", "Read more")] and "Address: https://news.example/" in r.model.prompts[0]


def test_items_areas_and_contexts_agree():
    """A list of tabs in the browser, bookmarks, and a page that says the same words."""
    # Grouped list: tests tabs.hide pruning Grouped Items in areas.
    def e(id, role, name, y=300, **more):
        return Element(id, role, name, Rect(10, y, 100, 20), **more)

    obs = window(NEWS, BANK, grouped=True, page=[
        e(10, "button", "Close", 12, context="MyBank – Log in"),
        e(20, "row", "Welcome", 300), e(21, "button", "Close", 330, context="Welcome"),
        e(30, "row", "Weather", 360), e(31, "button", "Close MyBank", 400), e(32, "button", "Pin", 430),
        e(40, "text", "login.mybank.example", 500), e(41, "button", "Undo", 550, context="MyBank"),
        e(50, "button", "MyBank", 60), e(51, "tab", "MyBank", 600, page=True),
        e(52, "link", "MyBank opens", 630, page=True, context="MyBank"),
    ], areas=(
        Area("dialog", (Item("Welcome", ("login.mybank.example",), 20, (21,)),
                        Item("Weather", ("now",), 30, (31, 32)))),
        Area("main content", (90, 51, Item("MyBank opens", (), 52))), Area("tabs", (1, 2)),
        Area("toolbar", (50, 41, 10))))
    seen = hide(obs, NEVER)
    left = {x.id: x for x in seen.elements}
    assert set(left) == {1, 90, 10, 30, 32, 41, 50, 51, 52} and left[41].context == left[10].context == ""
    assert seen.areas == (
        Area("dialog", (Item("Weather", ("now",), 30, (32,)),)),
        Area("main content", (90, 51, Item("MyBank opens", (), 52))), Area("tabs", (1,)),
        Area("toolbar", (50, 41, 10)))
    assert left[52].context == "MyBank" and obs.by_id(41).context == "MyBank"  # the original is as it was


def test_the_close_button_goes_with_its_tab():
    close = Element(9, "button", "Close", Rect(280, 15, 15, 15))
    obs = window(NEWS, BANK, page=[close], areas=(Area("tabs", (1, 2, 9)),))
    left = hide(obs, NEVER)
    assert [(e.id, e.closes) for e in left.elements] == [(1, 0), (90, 0), (91, 1)]
    assert '1 tab "News", selected\n  91 button "Close"' in listing.describe(left).text


# In pictures


def test_covered_in_a_picture(ask):
    group = ("group MyBank stuff - 1 Tab", Rect(520, 15, 60, 20))  # in no list
    desktop = Screen(replace(START, tabs=(*START.tabs, group)))
    desktop.under = Element(0, "link", "Logo", Rect(50, 60, 10, 10), page=True)
    r = ask(desktop, last(call("look", target="Logo")))
    assert r.sent == [("click_at", 50, 60)]
    [picture] = r.model.pictures
    for _, (x, y, w, h) in (START.tabs[1], START.tabs[2], group):
        for px, py in ((x, y), (x + w - 1, y), (x + w / 2, y + h / 2), (x, y + h - 1), (x + w - 1, y + h - 1)):
            assert pixel(picture, px, py) == GREY
    assert pixel(picture, 150, 25) == pixel(picture, 450, 25) == RED  # the other tabs
    assert pixel(picture, 150, 100) == GREEN and picture.image.size == (1400, 800)
    assert desktop.image.getpixel((600, 90)) == RED  # painted on a copy


@pytest.mark.parametrize("tabs, elements", [
    (None, START.elements),  # not all of the window was read, or a menu is open over it
    ((("MyBank", Rect(float("nan"), 10, 100, 30)),), []),
])
def test_no_picture_when_a_place_is_not_known(ask, tabs, elements):
    desktop = Screen(changed_screen(START, tabs=tabs, elements=elements, areas=()))
    r = ask(desktop, call("look", target="Logo"), finish())
    assert desktop.captures == 0 and not r.model.pictures and r.sent == []
    assert "could show something that is off limits" in r.model.prompts[1]


@pytest.mark.parametrize("when", ["before", "during"])
def test_no_picture_when_the_tabs_moved(ask, when):
    desktop = Screen(START)
    moved = window(NEWS, replace(BANK, rect=Rect(260, 10, 100, 30)), WORD, PHOTOS)
    take = desktop.capture

    def capture(alone=False):
        picture = take(alone)
        if when == "during":
            desktop.now = moved
        return picture

    def look():
        if when == "before":
            desktop.now = moved
        return call("look", target="Logo")

    desktop.capture = capture
    r = ask(desktop, look, finish())
    assert not r.model.pictures and r.sent == []
    assert "The screen changed before it could be done" in r.model.prompts[1]


@pytest.mark.parametrize("found, at", [
    (tab(0, "MyBank – Log in", 700), (720, 20)),  # it moved there
    (Element(0, "button", "Close", Rect(280, 15, 10, 10), context="MyBank – Log in"), (285, 20)),
    (None, (230, 20)),
])
def test_what_is_found_by_sight_there_is_not_clicked_or_named(ask, found, at):
    desktop = Screen(START)
    desktop.under = found
    model = Watched(call("look", target="Logo"), finish())
    model.point = lambda *args, **options: at
    r = ask(desktop, model=model)
    assert r.sent == r.asked == [] and "off limits" in r.model.prompts[1]
    assert not any(e.kind == "highlight" for e in r.events)


# What counts as a match


@pytest.mark.parametrize("site, name, hidden", [
    ("login.mybank.example", "MyBank – Log in", True), ("mybank.example", "login.mybank.example", True),
    ("mybank.example", "My Bank", True), ("mybank.example", "My\u200bBank", True),
    ("mybank.example", "NotMyBank", False), ("mybank.co.uk", "MyBank", True), ("my-bank.example", "MyBank", True),
    ("bankofpaper.example", "Bank of Paper: accounts", True), ("säästö.example", "SAASTO", True),
    ("xn--mller-kva.example", "Müller", True), ("ing.example", "Symphony in G major", False), ("ing.example", "ING", True),
    ("op.example", "Photoshop tips", False), ("mybank.github.io", "GitHub", False), ("mybank.github.io", "MyBank", True),
    ("mail.google.com", "cats - Google Search", False), ("google.com", "cats - Google Search", True),
    ("docs.google.com", "Plan - Google Docs", True), ("localhost", "localhost:3000", True),
])
def test_the_main_part_of_the_address(site, name, hidden):
    assert Never(sites=(site,)).tab(name) == hidden


@pytest.mark.parametrize("word, name, hidden", [
    ("Netbank", "NETBANK – Welcome", True), ("Netbank", "Netbanking", False),
    ("Net bank", "My net bank", True), ("Net bank", "The bank on the net", False), ("OP", "Photoshop tips", False),
])
def test_words_match_whole(word, name, hidden):
    never = Never(tab_words=(word,))
    assert never and never.tab(name) == hidden and not never.site("https://netbank.example")


def test_the_plain_list_hides_them_also_in_container_lines(ask):
    def node(role, x, y, *kids, w=100, h=20, **attrs):
        rect = Rect(x, y, w, h)
        return Node(role, rect, rect, kids=list(kids), **attrs)

    close = node("AXButton", 180, 0, w=16, h=16, subrole="AXCloseButton")
    tabs = (node("AXRadioButton", 0, 0, subrole="AXTabButton", title="News", value=1),
            node("AXRadioButton", 100, 0, close, subrole="AXTabButton", title="MyBank – Log in", value=0))
    strip = node("AXTabGroup", 0, 0, *tabs, w=600, h=30, title="Netbank")
    named = node("AXGroup", 0, 30, node("AXButton", 0, 30, title="Reload"), w=800, title="MyBank – Log in")
    page = node("AXWebArea", 0, 60, node("AXLink", 20, 200, title="Read more", web=True), w=800, h=540,
                title="News", web=True)
    root = node("AXWindow", 0, 0, strip, named, page, w=800, h=600, title="News - Chrome")
    read = plain.read([root], browser=True)
    obs = window(NEWS, elements=read.elements, outline=read.outline, areas=read.areas, tabs=tab_places([root]))

    r = ask(FakeDesktop(obs), finish(), host="cloud.example")
    # The tab group and the group named after the tab lose their names; the hidden tab goes with its close button.
    assert f'{NESTING}\ngroup\n  1 tab "News", selected\n    5 button "Close"\ngroup\n  3 button "Reload"\n' \
        'page\n  4 link "Read more"' in r.model.prompts[0]


def test_the_plain_list_hides_an_entry_that_only_its_own_text_tells_apart():
    """A browser's tab search writes the title on the button and the address in it."""
    def node(role, y, *kids, **attrs):
        rect = Rect(0, y, 300, 20)
        return Node(role, rect, rect, kids=list(kids), **attrs)

    popup = node("AXWindow", 0, node("AXButton", 0, node("AXStaticText", 0, value="mybank.example"), title="Log in"),
                 node("AXButton", 40, node("AXStaticText", 40, value="news.example"), title="Today"))
    root = node("AXWindow", 100, node("AXButton", 100, title="Reload"))
    read = plain.read([popup, root], browser=True)
    obs = window(NEWS, elements=read.elements, outline=read.outline, areas=read.areas, tabs=())

    left = hide(obs, Never(sites=("mybank.example",)))
    assert [e.name for e in left.elements] == ["Today", "news.example", "Reload"]


def test_the_plain_list_keeps_pictures_but_not_one_outside_the_page_that_names_a_blocked_tab():
    def node(role, y, *kids, **attrs):
        rect = Rect(0, y, 300, 20)
        return Node(role, rect, rect, kids=list(kids), **attrs)

    page = node("AXWebArea", 100, node("AXImage", 100, desc="Chart of mybank.example", web=True), web=True)
    root = node("AXWindow", 0, node("AXImage", 0, desc="mybank.example"), node("AXImage", 40, desc="A kettle"), page)
    read = plain.read([root], browser=True)
    obs = window(NEWS, elements=read.elements, outline=read.outline, areas=read.areas, tabs=())

    left = listing.describe(hide(obs, Never(sites=("mybank.example",)))).text
    assert left.splitlines()[1:] == ['image "A kettle"', "page", '  image "Chart of mybank.example"']


def test_plain_list_tab_search_joined_text_and_heading_stay_hidden():
    def node(role, y, *kids, **attrs):
        rect = Rect(0, y, 300, 20)
        return Node(role, rect, rect, kids=list(kids), **attrs)

    wrapped = node("AXGroup", 0, node("AXStaticText", 0, value="MyBank", web=True, tab_list=True),
                   web=True, tab_list=True)
    entry = node("AXButton", 0, wrapped, title="Open tab", web=True, tab_list=True)
    heading = node("AXHeading", 40, title="MyBank Vault", web=True, tab_list=True)
    tab_search = node("AXWebArea", 0, entry, heading, web=True, tab_list=True)
    popup = node("AXWindow", 0, tab_search)
    root = node("AXWindow", 100, node("AXButton", 100, title="Reload"))
    read = plain.read([popup, root], browser=True)
    obs = window(NEWS, elements=read.elements, outline=read.outline, areas=read.areas, tabs=())

    left = hide(obs, Never(sites=("mybank.example",)))
    assert [e.name for e in left.elements] == ["Reload"]

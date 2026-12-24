"""Several things in one action, and the close buttons of tabs."""
from dataclasses import replace

import pytest
from fake import FakeDesktop, FakeModel, call, click, el, finish, last, run, screen

from openskydive import listing
from openskydive.agent import several
from openskydive.agent.loop import _moved, means_named
from openskydive.agent.prompt import parse, schema
from openskydive.agent.tabs import hide
from openskydive.never import Never
from openskydive.types import (
    Address,
    Area,
    DesktopError,
    Element,
    Item,
    Rect,
    StaleTarget,
    Uncertain,
)


def pick(*picks):
    return call("click_all", targets=[{"title": name, "id": i} for i, name in picks])


class Model(FakeModel):
    """A cloud one, which alone gets the close buttons and click_all."""

    host = "model.example"


class Browser(FakeDesktop):
    """Tabs that move up when one is closed, as ids do. Tab ids are 1, 2, … and their close buttons 101, 102, …"""

    def __init__(self, *titles, front=0, unshown=False, told_apart=True):
        super().__init__(None)
        self.tabs = [(f"tab{i}", t) for i, t in enumerate(titles)]
        self.front, self.unshown, self.told_apart = self.tabs[front][0], unshown, told_apart
        self.dialog, self.closed, self.asks_on, self.gone_by_itself, self.stuck = "", [], (), {}, ()
        self.on_click = None

    def observe(self):
        tabs, closers = [], []
        for i, (key, title) in enumerate(self.tabs):
            rect = Rect(100 + 200 * i, 10, 200, 30)
            handle = key if self.told_apart else None
            tabs.append(Element(i + 1, "tab", title, rect, selected=key == self.front, handle=handle))
            shown = not self.unshown or key == self.front
            closers.append(Element(101 + i, "button", "Close", rect, context=title, closes=i + 1,
                                   unshown=not shown, handle=("x", key) if shown else handle))
        return screen(*tabs, *closers, window=dict(self.tabs).get(self.front, ""), address=Address.WEBSITE,
                      url=f"https://{self.front}.example/", dialog=self.dialog,
                      areas=(Area("tabs", tuple(t.id for t in tabs)),))

    def _remove(self, key):
        title = dict(self.tabs)[key]
        if title in self.asks_on:
            self.front, self.dialog = key, "Leave site? Changes you made may not be saved."
            return
        if title in self.stuck:
            return
        at = [k for k, _ in self.tabs].index(key)
        self.tabs.pop(at)
        self.closed.append(title)
        if self.front == key and self.tabs:
            self.front = self.tabs[min(at, len(self.tabs) - 1)][0]

    def look_at(self, element):
        if element.handle is not None and element.handle not in dict(self.tabs):
            raise StaleTarget("it is gone")
        return element.rect, element.name

    def click(self, element, count=1):
        self.stop.check()
        if self.on_click:
            self.on_click(element)
            self.stop.check()
        key = self.tabs[(element.closes or element.id) - 1][0]
        self.sent.append(("close" if element.closes else "select", dict(self.tabs)[key]))
        if element.closes:
            self._remove(key)
        else:
            self.front = key
        if title := self.gone_by_itself.pop(len(self.sent), None):
            self.tabs = [t for t in self.tabs if t[1] != title]

    def key(self, combo):
        self.stop.check()
        self.sent.append(("key", combo))
        self._remove(self.front)


TITLES = "News", "Sourdough : r/breadit", "Wikipedia - Finland", "Desk Shop"


def left(browser):
    return [title for _, title in browser.tabs]


def test_tabs_that_move_are_found_again_and_the_model_is_asked_once():
    d = Browser(*TITLES, front=3)
    r = run(d, last(pick((101, "News"), (103, "Wikipedia"), (104, "Desk Shop"))), model=Model(
        last(pick((101, "News"), (103, "Wikipedia"), (104, "Desk Shop")))))
    assert d.closed == ["News", "Wikipedia - Finland", "Desk Shop"]  # the one in front last
    assert left(d) == ["Sourdough : r/breadit"]
    assert len(r.model.prompts) == 1
    assert r.outcome.status == "done"
    assert r.outcome.message == "Closed the tabs “News”, “Wikipedia - Finland” and “Desk Shop”."


def test_the_model_sees_a_close_button_under_each_tab():
    d = Browser(*TITLES)
    r = run(d, model=Model(finish()))
    assert '1 tab "News", selected\n  of 1: 101 button "Close"' in r.model.prompts[0]
    assert '  of 4: 104 button "Close"' in r.model.prompts[0]
    assert "click_all" in str(r.model.schemas[0]) and 104 in r.model.schemas[0]["properties"]["tool_call"]["anyOf"][0][
        "properties"]["id"]["enum"]


def test_a_local_model_gets_neither():
    r = run(Browser(*TITLES), finish())
    assert '"Close"' not in r.model.prompts[0] and "click_all" not in str(r.model.schemas[0])
    assert "click_all" not in str(schema(frozenset({1, 2})))


def test_another_action_after_it_goes_on():
    d = Browser("News", "Desk Shop", "Home", front=2)
    r = run(d, model=Model(pick((101, "News"), (102, "Desk Shop")), finish()))
    assert d.closed == ["News", "Desk Shop"] and len(r.model.prompts) == 2
    assert "Closed the tabs “News” and “Desk Shop”. Result:" in r.model.prompts[1]
    assert r.outcome.status == "done"


def test_the_last_tab_takes_its_window_with_it():
    class Closing(Browser):
        def observe(self):
            seen = super().observe()
            return seen if self.tabs else screen(window="", window_key="Safari:0", address=Address.NONE)

    d = Closing("News", "Desk Shop")
    r = run(d, model=Model(pick((101, "News"), (102, "Desk Shop")), finish()))
    assert d.closed == ["Desk Shop", "News"] or d.closed == ["News", "Desk Shop"]
    assert "The window closed with its last tab" in r.model.prompts[1]
    assert r.outcome.message.startswith("Closed the tabs ")


def test_two_tabs_of_one_name_when_the_app_tells_them_apart():
    d = Browser("Home", "Home", "News", front=2)
    r = run(d, model=Model(last(pick((101, "Home"), (102, "Home")))))
    assert left(d) == ["News"] and r.outcome.status == "done"


def test_nothing_is_clicked_when_two_of_one_name_cannot_be_told_apart():
    d = Browser("Home", "Home", "News", front=2, told_apart=False)
    r = run(d, model=Model(last(pick((101, "Home"), (103, "News")))))
    assert "Home" not in [name for _, name in d.sent]
    assert left(d).count("Home") == 2
    assert r.outcome.status == "unverified"
    assert "I could not tell for sure where “Home” is now" in r.outcome.message
    assert "Not closed: “Home”" in r.outcome.message


def test_a_question_that_comes_up_stops_it_and_is_left_open():
    d = Browser(*TITLES, front=1)
    d.asks_on = ("Wikipedia - Finland",)
    r = run(d, model=Model(pick((101, "News"), (103, "Wikipedia"), (104, "Desk Shop"))))
    assert d.closed == ["News"] and left(d)[-1] == "Desk Shop"
    assert [s for s in d.sent] == [("close", "News"), ("close", "Wikipedia - Finland")]  # nothing after it
    assert d.dialog  # nothing agreed to it
    assert len(r.model.prompts) == 1  # nor was the model asked to
    assert r.outcome.status == "unverified"
    assert "Closed the tab “News”. Not closed: “Wikipedia - Finland” and “Desk Shop”." in r.outcome.message
    assert "A dialog came up, and I left it for you: “Leave site?" in r.outcome.message


def test_a_tab_that_stays_stops_it():
    d = Browser(*TITLES, front=1)
    d.stuck = ("News",)
    r = run(d, model=Model(pick((101, "News"), (104, "Desk Shop"))))
    assert d.sent == [("close", "News")] and r.outcome.status == "unverified"
    assert "The tab “News” is still there" in r.outcome.message
    assert "Nothing was closed. Not closed: “News” and “Desk Shop”" in r.outcome.message


def test_a_tab_that_vanished_stops_it():
    d = Browser(*TITLES, front=0)
    d.gone_by_itself = {1: "Wikipedia - Finland"}
    r = run(d, model=Model(pick((102, "Sourdough"), (103, "Wikipedia"), (104, "Desk Shop"))))
    assert d.sent == [("close", "Sourdough : r/breadit")] and r.outcome.status == "unverified"
    assert "Not closed: “Wikipedia - Finland” and “Desk Shop”" in r.outcome.message


def test_an_interrupt_stops_it_at_once():
    d = Browser(*TITLES, front=1)

    def touch(element):
        if len(d.closed) == 1:
            d.stop.pause(0.05)

    d.on_click = touch
    r = run(d, model=Model(pick((101, "News"), (103, "Wikipedia"), (104, "Desk Shop")), finish()))
    assert d.closed == ["News"]
    assert "The user interrupted it" in r.model.prompts[1]
    assert "Closed the tab “News”. Not closed: “Wikipedia - Finland” and “Desk Shop” (interrupted)" in r.outcome.message
    assert r.outcome.status == "unverified"


def test_the_stop_key_ends_it_and_says_what_was_closed():
    class Stops(Browser):
        def click(self, element, count=1):
            super().click(element, count)
            if len(self.closed) == 2:
                self.stop.stop("Stopped.")

    d = Stops(*TITLES, front=1)
    r = run(d, model=Model(pick((101, "News"), (103, "Wikipedia"), (104, "Desk Shop"))))
    assert d.closed == ["News", "Wikipedia - Finland"] and r.outcome.status == "stopped"
    assert "Closed the tabs “News” and “Wikipedia - Finland”. Not closed: “Desk Shop” (interrupted)" in r.outcome.message


def test_a_name_that_is_another_tabs_clicks_nothing():
    d = Browser(*TITLES)
    r = run(d, model=Model(pick((101, "News"), (102, "Wikipedia - Finland")), finish()))
    assert d.sent == []
    assert "Nothing was clicked: number 102 is “Sourdough : r/breadit”" in r.model.prompts[1]
    assert "103 is “Wikipedia - Finland”" in r.model.prompts[1]


def test_one_close_button_is_the_one_of_the_tab_that_is_named():
    d = Browser(*TITLES)
    run(d, model=Model(last(call("click", id=101, element="Desk Shop"))))
    assert d.closed == ["Desk Shop"]


def test_the_tab_in_front_is_closed_with_the_shortcut():
    for unshown in (False, True):
        d = Browser(*TITLES, front=2, unshown=unshown)
        r = run(d, model=Model(last(call("click", id=103, element="Close"))))
        assert d.sent == [("key", "cmd+w")] and r.outcome.message == "Pressed cmd+w."


def test_a_tab_without_a_button_is_selected_and_then_closed():
    d = Browser(*TITLES, unshown=True)
    r = run(d, model=Model(last(click(103))))
    assert d.sent == [("select", "Wikipedia - Finland"), ("close", "Wikipedia - Finland")]
    assert r.outcome.message == "Clicked “Close” in “Wikipedia - Finland”."


def test_and_closed_with_the_shortcut_when_there_is_still_none():
    class Narrow(Browser):
        def observe(self):
            seen = super().observe()
            seen.elements = [replace(e, unshown=True) if e.closes else e for e in seen.elements]
            return seen

    d = Narrow(*TITLES, front=3)
    r = run(d, model=Model(last(pick((101, "News"), (103, "Wikipedia")))))
    assert d.sent == [("select", "News"), ("key", "cmd+w"), ("select", "Wikipedia - Finland"), ("key", "cmd+w")]
    assert left(d) == ["Sourdough : r/breadit", "Desk Shop"] and r.outcome.status == "done"


def test_a_tab_that_cannot_be_selected_is_not_closed_with_the_shortcut():
    class Deaf(Browser):
        def click(self, element, count=1):
            self.sent.append(("select", element.name))  # nothing comes to the front

    d = Deaf(*TITLES, front=3, unshown=True)
    r = run(d, model=Model(pick((101, "News"), (103, "Wikipedia"))))
    assert d.sent == [("select", "News")] and r.outcome.status == "unverified"
    assert "did not close it" in r.outcome.message


def test_a_tab_with_unsaved_changes_is_asked_about_in_a_group():
    d = Browser("News", "Report — Edited", "Shop", front=2)
    r = run(d, model=Model(pick((101, "News"), (102, "Report"))), allow=False)
    assert d.closed == ["News"]
    assert len(r.asked) == 1 and "unsaved changes" in r.asked[0]
    assert r.outcome.status == "stopped"
    assert "Not closed: “Report — Edited”" in r.outcome.message


def test_a_blocked_page_that_comes_to_the_front_is_left_alone():
    d = Browser(*TITLES, front=3, unshown=True)
    r = run(d, model=Model(pick((102, "Sourdough"), (103, "Wikipedia"))), never=Never(sites=("tab1.example",), file="f"))
    assert d.sent == [("select", "Sourdough : r/breadit")] and d.closed == []
    assert r.outcome.status == "unverified" and "did not close it" in r.outcome.message


def mails(*gone, **more):
    rows = [el(i, "button", "Delete", context=name, handle=name)
            for i, name in enumerate(["Anna", "Tom", "Gym", "Nils"], 1) if name not in gone]
    return screen(*(replace(e, id=n, rect=Rect(10, 30 * n, 100, 20)) for n, e in enumerate(rows, 1)), **more)


class Mail(FakeDesktop):
    def __init__(self, **more):
        super().__init__(mails(**more))
        self.gone = []

    def click(self, element, count=1):
        self.stop.check()
        self.sent.append(("click", element.context))
        self.gone.append(element.context)
        self.now = mails(*self.gone)


def test_a_group_of_buttons_that_need_approval_asks_for_each():
    d = Mail()
    r = run(d, model=Model(last(pick((1, "Anna"), (2, "Tom"), (4, "Nils")))))
    assert d.gone == ["Anna", "Tom", "Nils"] and len(r.asked) == 3
    assert "delete something" in r.asked[0]
    assert r.outcome.message.startswith("Clicked “Delete” in “Anna”, “Delete” in “Tom” and “Delete” in “Nils”")
    assert r.outcome.status == "done"


def test_saying_no_to_one_ends_it():
    d = Mail()
    answers = iter([True, False])
    r = run(d, model=Model(pick((1, "Anna"), (2, "Tom"), (4, "Nils"))), allow=lambda: next(answers))
    assert d.gone == ["Anna"] and r.outcome.status == "stopped"
    assert "Not clicked: “Delete” in “Tom” and “Delete” in “Nils”" in r.outcome.message
    assert "You didn’t allow it: Click “Delete” in “Tom”" in r.outcome.message


def test_no_question_when_the_user_wants_none():
    d = Mail()
    r = run(d, model=Model(last(pick((1, "Anna"), (2, "Tom")))), mode="nothing")
    assert d.gone == ["Anna", "Tom"] and r.asked == []


def test_tick_boxes_count_as_done_only_when_they_are_ticked():
    def boxes(*on):
        return screen(*(el(i, "checkbox", n, checked=n in on, handle=n) for i, n in enumerate("ABC", 1)))

    d = FakeDesktop(boxes())
    ticked = []
    d.click = lambda e, count=1: (ticked.append(e.name), setattr(d, "now", boxes(*[n for n in ticked if n != "B"])))
    r = run(d, model=Model(last(pick((1, "A"), (2, "B"), (3, "C"))), finish()))
    assert ticked == ["A", "B", "C"] and r.outcome.status == "unverified"
    assert "Clicked “A” and “C”. Clicked “B”, but saw nothing change there" in r.outcome.message


def test_a_hidden_tab_has_no_close_button_either():
    d = Browser("News", "My Bank", "Shop")
    seen = hide(d.observe(), Never(tab_words=("My Bank",), file="f"))
    assert [e.context for e in seen.elements if e.closes] == ["News", "Shop"]
    assert "Bank" not in listing.describe(seen, more=listing.MORE).text
    r = run(d, model=Model(pick((102, "Shop"))), never=Never(tab_words=("My Bank",), file="f"))
    assert d.sent == [] and "Bank" not in r.model.prompts[0]


def test_close_buttons_push_nothing_out_of_a_full_list():
    d = Browser(*[f"Page number {i} with a fairly long title" for i in range(12)])
    seen = d.observe()
    links = [el(200 + i, "link", f"A link of the page, the {i}th of very many of them") for i in range(150)]
    seen.elements += links
    seen.areas += (Area("main content", tuple(e.id for e in links)),)
    with_them = listing.describe(seen, more=listing.MORE)
    without = listing.describe(replace(seen, elements=[e for e in seen.elements if not e.closes]), more=listing.MORE)
    assert with_them.trimmed and without.trimmed
    assert with_them.ids - without.ids == {101 + i for i in range(12)} & with_them.ids
    assert without.ids <= with_them.ids and len(with_them.ids - without.ids) == sum(i in with_them.ids for i in range(1, 13))
    assert [line for line in with_them.text.splitlines() if 'button "Close"' not in line] == without.text.splitlines()


def test_ids_outside_the_list_click_nothing():
    r = run(Browser(*TITLES), model=Model(pick((101, "News"), (999, "x")), finish()))
    assert r.sent == [] and "there is no 999 on the list" in r.model.prompts[1]


def test_the_service_is_not_given_the_ids_a_third_time():
    calls = schema(frozenset({1, 2}), cloud=True)["properties"]["tool_call"]["anyOf"]
    picks = next(c for c in calls if c["properties"]["tool_name"] == {"const": "click_all"})
    assert picks["properties"]["targets"]["items"]["properties"]["id"] == {"type": "integer"}


def test_a_tab_named_twice_is_closed_once():
    action = parse('{"tool_call": {"tool_name": "click_all", "targets": [{"id": 1, "element": "a"}, {"id": 1}]}}')
    assert action.picks == ((1, "a"), (1, ""))
    d = Browser(*TITLES, front=3)
    r = run(d, model=Model(last(pick((101, "News"), (101, "News"), (102, "Sourdough")))))
    assert d.closed == ["News", "Sourdough : r/breadit"] and r.outcome.status == "done"


def test_identity():
    d = Browser("Video - Memory usage - 210 MB", "Home")
    before = d.observe()
    d.tabs[0] = ("tab0", "(3) Video - Audio playing - Memory usage - 164 MB")
    tab = before.by_id(1)
    assert several.find(d, tab, before, d.observe()).id == 1
    d.tabs[0] = ("tab0", "Something else entirely")
    assert several.find(d, tab, before, d.observe()) is None


# --- found by review -----------------------------------------------------------------------------


@pytest.mark.parametrize("said", ["Close button for this tab", "Close the current tab"])
def test_one_shared_word_does_not_move_a_single_close(said):
    d = Browser("Recipes for dinner", "Inbox", "Current affairs - News", front=1)
    r = run(d, model=Model(call("click", id=102, element=said), finish()))
    assert d.sent == [] and "number 102 closes “Inbox”" in r.model.prompts[1]


def test_words_that_fit_no_tab_leave_the_number():
    d = Browser("Recipes for dinner", "Inbox", front=1)
    run(d, model=Model(last(call("click", id=102, element="Close button of the front tab"))))
    assert d.sent == [("key", "cmd+w")] and d.closed == ["Inbox"]


class Rows(FakeDesktop):
    """A page that shows the next thing in the same node when one is taken out."""

    def __init__(self, *names):
        self.names, self.archived = list(names), []
        super().__init__(self.shown())

    def click(self, element, count=1):
        self.stop.check()
        name = self.names.pop(self.row(element))
        self.archived.append(name)
        self.now = self.shown()


class Orders(Rows):
    def shown(self):
        return screen(*(Element(i, "button", "Archive", Rect(10, 30 * i, 100, 20), context=f"Order {n}",
                                handle=f"node{i}", page=True) for i, n in enumerate(self.names, 1)))

    def row(self, element):
        return element.id - 1


class Letters(Rows):
    """The name is only in the title of the item."""

    def shown(self):
        links = [Element(2 * i - 1, "link", n, Rect(10, 30 * i, 100, 20), handle=f"l{i}", page=True)
                 for i, n in enumerate(self.names, 1)]
        buttons = [Element(2 * i, "button", "Archive", Rect(200, 30 * i, 50, 20), handle=f"b{i}", page=True)
                   for i in range(1, len(self.names) + 1)]
        items = tuple(Item(title=e.name, details=(), open=e.id, parts=(e.id + 1,)) for e in links)
        return screen(*links, *buttons, areas=(Area("main", items),))

    def row(self, element):
        return element.id // 2 - 1


def test_a_reused_row_is_not_taken_for_one_that_differs_in_a_number():
    d = Orders(1001, 1002, 1003, 1004)
    r = run(d, model=Model(last(pick((1, "Order 1001"), (2, "Order 1002")))))
    assert d.archived == [1001, 1002] and r.outcome.status == "done"


def test_a_reused_row_is_told_by_the_title_of_its_item():
    d = Letters("Anna", "Tom", "Gym", "Nils")
    r = run(d, model=Model(last(pick((2, "Anna"), (4, "Tom")))))
    assert d.archived == ["Anna", "Tom"] and r.outcome.status == "done"


def nameless():
    return FakeDesktop(screen(el(1, "button", "", context="Anna", handle="a"), el(2, "button", "", context="Tom", handle="b")))


@pytest.mark.parametrize("names", [("Delete Anna", "Delete Tom"), ("Anna", "Tom")])
def test_buttons_without_a_name_are_not_clicked_in_a_group(names):
    d = nameless()
    r = run(d, model=Model(pick((1, names[0]), (2, names[1])), call("click", id=1, element="Delete")), allow=False)
    assert d.sent == [] and "number 1 has no name" in r.model.prompts[1]
    assert len(r.asked) == 1 and "delete" in r.asked[0]  # on its own it is asked about


class Titled(Browser):
    """With the title of the front tab in the window's, as a browser has it."""

    def observe(self):
        seen = super().observe()
        return replace(seen, window=f"{seen.window} - Google Chrome")


@pytest.mark.parametrize("front", [0, 1])
def test_unsaved_changes_are_asked_about_before_one_tab_is_closed(front):
    d = Titled("News", "Report — Edited", front=front)
    r = run(d, model=Model(last(call("click", id=102, element="Close"))), allow=False)
    assert d.sent == [] and "unsaved changes" in r.asked[0] and r.outcome.status == "stopped"


class Leaving(Browser):
    """A question comes up instead of the tab closing, with a button that agrees."""

    def observe(self):
        seen = super().observe()
        if self.dialog:
            seen.elements.append(el(900, "button", "Leave"))
            seen.areas += (Area("dialog", (900,)),)
        return seen

    def click(self, element, count=1):
        if element.name == "Leave":
            self.sent.append(("LEAVE",))
            return
        super().click(element, count)


@pytest.mark.parametrize("action", [call("click", id=102, element="Close"), call("click", id=103, element="Close"),
                                    call("press_keys", keys="cmd+w")])
def test_a_question_after_closing_one_tab_is_left_open(action):
    d = Leaving(*TITLES, front=1)
    d.asks_on = TITLES
    r = run(d, model=Model(last(action), click(900), finish()))
    assert ("LEAVE",) not in d.sent and d.dialog and len(r.model.prompts) == 1
    assert r.outcome.status == "unverified" and "A dialog came up" in r.outcome.message


def test_a_question_that_comes_up_with_an_interrupt_is_left_open():
    d = Leaving(*TITLES, front=1)
    d.asks_on = ("News",)
    remove = d._remove

    def and_touch(key):
        remove(key)
        d.stop.pause(0.05)

    d._remove = and_touch
    r = run(d, model=Model(pick((101, "News"), (103, "Wikipedia")), click(900), finish()))
    assert ("LEAVE",) not in d.sent and d.dialog and len(r.model.prompts) == 1
    assert r.outcome.status == "unverified" and "A dialog came up" in r.outcome.message


def test_after_another_action_a_dialog_is_the_models_again():
    d = Leaving("News", "Shop", "Home", front=2)

    def later():
        d.dialog = "Sign up for the newsletter?"
        return call("scroll", direction="up")

    down = call("scroll", direction="down")
    run(d, model=Model(call("click", id=101, element="Close"), down, later, click(900), finish()))
    assert ("LEAVE",) in d.sent


def test_a_tab_without_a_button_is_asked_about_once():
    d = Browser("News", "● Report", "Shop", front=2, unshown=True)
    r = run(d, model=Model(last(call("click", id=102, element="Close"))))
    assert len(r.asked) == 1 and d.closed == ["● Report"] and r.outcome.status == "done"


class Draft(Browser):
    """Only in front does the window say that there are unsaved changes, and no tab shows a button."""

    def observe(self):
        seen = super().observe()
        window = "● Draft" if self.front == "tab1" else seen.window
        return replace(seen, window=window, elements=[replace(e, unshown=True) if e.closes else e for e in seen.elements])


@pytest.mark.parametrize("action", [last(call("click", id=102, element="Close")), pick((102, "Draft"), (103, "Shop"))])
def test_a_no_after_the_tab_was_selected_ends_it_as_stopped(action):
    d = Draft("News", "Draft", "Shop", front=2)
    r = run(d, model=Model(action, finish()), allow=False)
    assert d.sent == [("select", "Draft")] and d.closed == []
    assert r.outcome.status == "stopped" and "You didn’t allow closing “Draft”" in r.outcome.message


def test_nothing_is_closed_when_another_tab_came_to_the_front_during_the_question():
    d = Draft("News", "Draft", "Shop", front=2)

    def yes():
        d.front = "tab0"
        return True

    r = run(d, model=Model(last(pick((102, "Draft"), (103, "Shop")))), allow=yes)
    assert d.sent == [("select", "Draft")] and d.closed == [] and r.outcome.status == "unverified"


def test_a_tab_that_stays_under_another_title_is_not_closed():
    class Renamed(Browser):
        def click(self, element, count=1):
            super().click(element, count)
            self.tabs[0] = ("tab0", "Quarterly figures")

    d = Renamed("Loading", "Home", "Shop", front=1)
    d.stuck = ("Loading",)
    r = run(d, model=Model(pick((101, "Loading"), (103, "Shop"))))
    assert r.outcome.status == "unverified" and "Nothing was closed" in r.outcome.message


def test_another_window_in_front_does_not_show_that_the_last_tab_closed():
    class Popup(Browser):
        other = False

        def observe(self):
            return screen(window="Popup", window_key="Safari:9", address=Address.WEBSITE) if self.other else super().observe()

        def click(self, element, count=1):
            super().click(element, count)
            self.other = element.context == "Shop"

    d = Popup("News", "Shop", front=1)
    d.stuck = ("Shop",)
    r = run(d, model=Model(pick((101, "News"), (102, "Shop")), finish()))
    assert "Closed the tab “News”. Not closed: “Shop”" in r.outcome.message and r.outcome.status == "unverified"


def test_a_press_that_was_not_confirmed_counts_when_the_tab_is_gone():
    class Unsure(Browser):
        def click(self, element, count=1):
            super().click(element, count)
            raise Uncertain("the app did not confirm the press")

    d = Unsure(*TITLES, front=1)
    r = run(d, model=Model(last(pick((101, "News"), (103, "Wikipedia")))))
    assert d.closed == ["News", "Wikipedia - Finland"] and r.outcome.message.startswith("Closed the tabs ")


@pytest.mark.parametrize("how", ["stop", "pause"])
def test_what_was_closed_is_told_when_it_ends_while_the_next_page_loads(how):
    class Loading(Browser):
        unread = False

        def observe(self):
            seen = super().observe()
            return replace(seen, address=Address.UNREADABLE) if self.unread else seen

        def click(self, element, count=1):
            super().click(element, count)
            if len(self.closed) == 2:
                self.unread = True
                self.stop.stop("Stopped.") if how == "stop" else self.stop.pause(0.05)

    d = Loading(*TITLES, front=1)

    def loaded():
        d.unread = False
        return finish()

    r = run(d, model=Model(pick((101, "News"), (103, "Wikipedia"), (104, "Desk Shop")), loaded))
    said = "Closed the tabs “News” and “Wikipedia - Finland”. Not closed: “Desk Shop” (interrupted)"
    assert said in r.outcome.message and "saw that it changed" not in r.outcome.message
    if how == "pause":
        assert said.removesuffix(" (interrupted)") in r.model.prompts[1]


def test_an_id_that_is_not_on_the_list_presses_nothing():
    d = Browser(*TITLES, front=1)
    r = run(d, click(102))  # the local model, which does not see close buttons
    assert d.sent == [] and r.outcome.status == "failed"


def test_more_tabs_than_thirty_are_all_closed():
    d = Browser(*[f"Page {chr(65 + i % 26)}{chr(65 + i // 26)}" for i in range(34)], front=33)
    r = run(d, model=Model(last(pick(*((101 + i, t) for i, (_, t) in enumerate(d.tabs[:33]))))))
    assert len(d.tabs) == 1 and r.outcome.status == "done"


def test_it_is_not_done_while_some_tabs_did_not_fit_in_the_list():
    class Full(Browser):
        def observe(self):
            seen = super().observe()
            links = [el(200 + i, "link", f"A link of the page, the {i}th of very many of them") for i in range(150)]
            seen.elements += links
            seen.areas += (Area("main content", tuple(e.id for e in links)),)
            return seen

    d = Full(*[f"Page number {i} with a fairly long title" for i in range(12)], front=0)
    r = run(d, model=Model(last(pick((102, "Page number 1 with a fairly long title"),
                                     (103, "Page number 2 with a fairly long title"))), finish()))
    assert "left out" in r.model.prompts[0] and len(r.model.prompts) == 2


# --- found by the second review --------------------------------------------------------------------


def test_a_name_that_two_tabs_share_closes_neither_when_the_number_is_the_others():
    d = Browser("Reddit", "Bread at home : Reddit", "News", front=2)
    r = run(d, model=Model(call("click", id=102, element="Reddit"), finish()))
    assert d.sent == [] and "number 102 closes “Bread at home : Reddit”" in r.model.prompts[1]


def test_one_number_for_two_names_clicks_nothing():
    d = Browser(*TITLES)
    r = run(d, model=Model(pick((101, "Desk Shop"), (101, "News"), (103, "Wikipedia")), finish()))
    assert d.sent == [] and "number 101 is “News”, not “Desk Shop”" in r.model.prompts[1]


@pytest.mark.parametrize("unshown", [False, True])
def test_the_shortcut_is_not_used_while_several_tabs_are_selected(unshown):
    class Marked(Browser):
        """cmd+w closes all that are selected. Selecting one leaves only that."""
        also = "tab2"

        def observe(self):
            seen = super().observe()
            seen.elements = [replace(e, selected=True) if e.handle == self.also else
                             replace(e, unshown=unshown) if e.closes else e for e in seen.elements]
            return seen

        def click(self, element, count=1):
            if not element.closes:
                self.also = ""
            super().click(element, count)

        def key(self, combo):
            super().key(combo)
            if self.also:
                self._remove(self.also)

    d = Marked(*TITLES, front=0, unshown=unshown)
    run(d, model=Model(last(call("click", id=101, element="News"))))
    assert d.closed == ["News"]


class Threads(Letters):
    """Several of one sender: only the details differ."""

    def shown(self):
        seen = super().shown()
        items = tuple(replace(i, title="Anna", details=(i.title,)) for i in seen.areas[0].entries)
        return replace(seen, areas=(Area("main", items),),
                       elements=[replace(e, name="Anna") if e.role == "link" else e for e in seen.elements])


def test_a_reused_row_is_told_by_the_details_of_its_item():
    d = Threads("Dinner", "Invoice", "Photos", "Tickets")
    r = run(d, model=Model(last(pick((2, "Anna Dinner"), (4, "Anna Invoice")))))
    assert d.archived == ["Dinner", "Invoice"] and r.outcome.status == "done"


def test_a_click_that_brought_up_a_dialog_is_told_as_clicked():
    d = Mail()
    d.click = lambda e, count=1: (d.sent.append(e.context), setattr(d, "now", mails(dialog="Delete this mail for good?")))
    r = run(d, model=Model(pick((1, "Anna"), (2, "Tom"))))
    assert d.sent == ["Anna"] and r.outcome.status == "unverified"
    assert "Clicked “Delete” in “Anna”. Not clicked: “Delete” in “Tom”. A dialog came up" in r.outcome.message


@pytest.mark.real_wait
def test_a_click_right_before_an_interrupt_is_told_as_clicked():
    class Touched(Mail):
        def click(self, element, count=1):
            super().click(element, count)
            self.stop.pause(0.05)

    r = run(Touched(), model=Model(pick((1, "Anna"), (2, "Tom")), finish()))
    assert "Clicked “Delete” in “Anna”. Not clicked: “Delete” in “Tom”. The user interrupted it" in r.model.prompts[1]


def test_what_was_closed_is_told_when_the_screen_cannot_be_read_any_more():
    class Lost(Browser):
        def observe(self):
            if len(self.closed) == 1:
                raise DesktopError("the app does not answer")
            return super().observe()

    r = run(Lost(*TITLES, front=1), model=Model(pick((101, "News"), (103, "Wikipedia"))))
    assert r.outcome.status == "unverified" and "the app does not answer" in r.outcome.message
    assert "“News”" in r.outcome.message


def test_one_tab_that_stays_is_not_told_as_closed():
    class Stays(Browser):
        def click(self, element, count=1):
            super().click(element, count)
            if element.closes:
                self.tabs[1] = ("tab1", "Sourdough : r/breadit (2)")

    d = Stays(*TITLES, front=3)
    d.stuck = (TITLES[1],)
    r = run(d, model=Model(last(call("click", id=102, element="Sourdough : r/breadit")), finish()))
    assert r.outcome.status == "unverified"
    assert "Tried to close the tab “Sourdough : r/breadit”, but did not see it close" in r.outcome.message


def test_the_model_is_told_which_tab_was_in_front():
    d = Browser(*TITLES, front=3, unshown=True)
    r = run(d, model=Model(pick((101, "News"), (102, "Sourdough")), finish()))
    assert d.front == "tab2" and "“Desk Shop” was in front before" in r.model.prompts[1]


def test_close_buttons_are_no_sign_of_scrolling():
    def tabs(front):
        seen = Browser("A", "B", "C", front=front).observe()
        return replace(seen, elements=[replace(e, rect=Rect(e.rect.x, 15, 10, 10)) if e.closes == front + 1 else e
                                       for e in seen.elements])
    assert not _moved(tabs(2), tabs(2))


def test_a_close_button_of_the_page_is_still_found_by_its_name():
    d = Browser("News", "Shop")
    seen = d.observe()
    seen.elements += [el(200, "button", "Close", page=True), el(201, "link", "Offers", page=True)]
    assert means_named("Close", seen.by_id(201), seen, frozenset({1, 2, 101, 102, 200, 201})).id == 200


def test_a_question_after_a_close_button_found_by_sight_is_left_open():
    d = Leaving(*TITLES, front=1)
    d.under = el(0, "button", "Close")
    d.click_at = lambda *a, **k: setattr(d, "dialog", "Leave site?")
    r = run(d, model=Model(call("look", target="the x of the tab"), click(900), finish()))
    assert ("LEAVE",) not in d.sent and d.dialog and r.outcome.status == "unverified"

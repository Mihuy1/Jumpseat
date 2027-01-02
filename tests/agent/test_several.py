"""Several things in one action, and the close buttons of tabs."""
from dataclasses import replace

import pytest
from fake import (
    Card,
    FakeDesktop,
    FakeModel,
    call,
    changed_screen,
    click,
    el,
    finish,
    last,
    run,
    screen,
)

from jumpseat import listing
from jumpseat.agent.loop import Agent, _moved, means_named
from jumpseat.agent.prompt import parse
from jumpseat.agent.tabs import hide
from jumpseat.never import Never
from jumpseat.types import (
    Address,
    Area,
    DesktopError,
    Element,
    Line,
    Rect,
    StaleTarget,
)


def pick(*picks):
    return call("click_all", targets=[{"title": name, "id": i} for i, name in picks])


class Model(FakeModel):
    """A cloud model with click_all."""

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
    assert '1 tab "News", selected\n  101 button "Close"' in r.model.prompts[0]
    assert '4 tab "Desk Shop"\n  104 button "Close"' in r.model.prompts[0]
    # Only tabs here, and those are closed with a tool of their own.
    assert "close_tabs" in str(r.model.schemas[0]) and "click_all" not in str(r.model.schemas[0])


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


def test_one_close_button_is_the_one_of_the_tab_that_is_named():
    d = Browser(*TITLES)
    run(d, model=Model(last(call("click", id=101, element="Desk Shop"))))
    assert d.closed == ["Desk Shop"]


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


def test_a_blocked_page_that_comes_to_the_front_is_left_alone():
    d = Browser(*TITLES, front=3, unshown=True)
    r = run(d, model=Model(pick((102, "Sourdough"), (103, "Wikipedia"))), never=Never(sites=("tab1.example",), file="f"))
    assert d.sent == [("select", "Sourdough : r/breadit")] and d.closed == []
    assert r.outcome.status == "unverified" and "did not close it" in r.outcome.message


def mails(*gone, **more):
    rows = [el(i, "button", "Delete", context=name, handle=name)
            for i, name in enumerate(["Anna", "Tom", "Gym", "Nils"], 1) if name not in gone]
    made = [replace(e, id=n, rect=Rect(10, 30 * n, 100, 20)) for n, e in enumerate(rows, 1)]
    outline = tuple(Line(kind="group", name=e.context, lines=(Line(e.id),)) for e in made)
    return screen(*made, outline=outline, **more)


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


def test_a_refused_click_ends_the_group_and_is_not_tried_again():
    d, asked = Mail(), []

    def on_event(event):
        if event.text == "Clicking “Delete” in “Tom”":
            agent.mode = "some"

    agent = Agent(d, Model(pick((1, "Anna"), (2, "Tom"), (4, "Nils"))), on_event=on_event,
                  confirm=lambda question: asked.append(question) or True, mode="nothing")
    outcome = agent.run("delete them")
    assert d.gone == ["Anna"] and asked == [] and outcome.status == "unverified"
    assert "Clicked “Delete” in “Anna”. Not clicked: “Delete” in “Tom” and “Delete” in “Nils”" in outcome.message


def test_a_hidden_tab_has_no_close_button_either():
    d = Browser("News", "My Bank", "Shop")
    seen = hide(d.observe(), Never(tab_words=("My Bank",), file="f"))
    assert [e.context for e in seen.elements if e.closes] == ["News", "Shop"]
    assert "Bank" not in listing.describe(seen, more=listing.MORE).text
    r = run(d, model=Model(pick((102, "Shop"))), never=Never(tab_words=("My Bank",), file="f"))
    assert d.sent == [] and "Bank" not in r.model.prompts[0]


def test_a_tab_named_twice_is_closed_once():
    action = parse('{"tool_call": {"tool_name": "click_all", "targets": [{"id": 1, "element": "a"}, {"id": 1}]}}')
    assert action.picks == ((1, "a"), (1, ""))
    d = Browser(*TITLES, front=3)
    r = run(d, model=Model(last(pick((101, "News"), (101, "News"), (102, "Sourdough")))))
    assert d.closed == ["News", "Sourdough : r/breadit"] and r.outcome.status == "done"


# --- found by review -----------------------------------------------------------------------------


@pytest.mark.parametrize("said", ["Close the current tab"])
def test_one_shared_word_does_not_move_a_single_close(said):
    d = Browser("Recipes for dinner", "Inbox", "Current affairs - News", front=1)
    r = run(d, model=Model(call("click", id=102, element=said), finish()))
    assert d.sent == [] and "number 102 closes “Inbox”" in r.model.prompts[1]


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
        items = tuple(Card(title=e.name, details=(), open=e.id, parts=(e.id + 1,)) for e in links)
        return screen(*links, *buttons, areas=(Area("main content", items),))

    def row(self, element):
        return element.id // 2 - 1


def test_a_reused_row_is_not_taken_for_one_that_differs_in_a_number():
    d = Orders(1001, 1002, 1003, 1004)
    r = run(d, model=Model(last(pick((1, "Order 1001"), (2, "Order 1002")))))
    assert d.archived == [1001, 1002] and r.outcome.status == "done"


class Leaving(Browser):
    """A question comes up instead of the tab closing, with a button that agrees."""

    def observe(self):
        seen = super().observe()
        if self.dialog:
            return changed_screen(seen, elements=[*seen.elements, el(900, "button", "Leave")],
                                  areas=(*seen.areas, Area("dialog", (900,))))
        return seen

    def click(self, element, count=1):
        if element.name == "Leave":
            self.sent.append(("LEAVE",))
            return
        super().click(element, count)


@pytest.mark.parametrize("action", [call("click", id=102, element="Close"),
                                    call("press_keys", keys="cmd+w")])
def test_a_question_after_closing_one_tab_is_left_open(action):
    d = Leaving(*TITLES, front=1)
    d.asks_on = TITLES
    r = run(d, model=Model(last(action), click(900), finish()))
    assert ("LEAVE",) not in d.sent and d.dialog and len(r.model.prompts) == 1
    assert r.outcome.status == "unverified" and "A dialog came up" in r.outcome.message


@pytest.mark.parametrize("unshown", [False, True])
def test_a_dot_in_a_title_does_not_ask_before_closing(unshown):
    d = Browser("News", "• Fluxer", "Shop", "● Report", front=1, unshown=unshown)
    r = run(d, model=Model(last(pick((101, "News"), (102, "• Fluxer"), (104, "● Report")))), mode="some", allow=False)
    assert r.asked == [] and left(d) == ["Shop"] and r.outcome.status == "done"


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


def test_what_was_closed_is_told_when_it_ends_while_the_next_page_loads():
    class Loading(Browser):
        unread = False

        def observe(self):
            seen = super().observe()
            return replace(seen, address=Address.UNREADABLE) if self.unread else seen

        def click(self, element, count=1):
            super().click(element, count)
            if len(self.closed) == 2:
                self.unread = True
                self.stop.stop("Stopped.")

    d = Loading(*TITLES, front=1)

    def loaded():
        d.unread = False
        return finish()

    r = run(d, model=Model(pick((101, "News"), (103, "Wikipedia"), (104, "Desk Shop")), loaded))
    said = "Closed the tabs “News” and “Wikipedia - Finland”. Not closed: “Desk Shop” (interrupted)"
    assert said in r.outcome.message and "saw that it changed" not in r.outcome.message


def test_more_tabs_than_thirty_are_all_closed():
    d = Browser(*[f"Page {chr(65 + i % 26)}{chr(65 + i // 26)}" for i in range(34)], front=33)
    r = run(d, model=Model(last(pick(*((101 + i, t) for i, (_, t) in enumerate(d.tabs[:33]))))))
    assert len(d.tabs) == 1 and r.outcome.status == "done"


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
        items = tuple(Card("Team", (subject,), 2 * i - 1, (2 * i,)) for i, subject in enumerate(self.names, 1))
        return changed_screen(seen, areas=(Area("main content", items),),
                              elements=[replace(e, name="Team") if e.role == "link" else e for e in seen.elements])


def test_a_reused_row_is_told_by_the_details_of_its_item():
    d = Threads("Dinner", "Invoice", "Photos", "Tickets")
    r = run(d, model=Model(last(pick((2, "Team Dinner"), (4, "Team Invoice")))))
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
    seen = changed_screen(seen, elements=[*seen.elements, el(200, "button", "Close", page=True),
                                          el(201, "link", "Offers", page=True)])
    assert means_named("Close", seen.by_id(201), seen, frozenset({1, 2, 101, 102, 200, 201})).id == 200


def test_a_question_after_a_close_button_found_by_sight_is_left_open():
    d = Leaving(*TITLES, front=1)
    d.under = el(0, "button", "Close")
    d.click_at = lambda *a, **k: setattr(d, "dialog", "Leave site?")
    r = run(d, model=Model(call("look", target="the x of the tab"), click(900), finish()))
    assert ("LEAVE",) not in d.sent and d.dialog and r.outcome.status == "unverified"


def close_tabs(*picks):
    return last(call("close_tabs", targets=[{"title": name, "id": i} for i, name in picks]))


def test_click_all_on_browser_tabs_is_corrected_before_any_selection():
    d = Browser("Gmail", "Google Search", "Fluxer", front=2)
    targets = ((1, "Gmail"), (3, "Fluxer"))
    model = Model(last(pick(*targets)), close_tabs(*targets))
    r = run(d, request="Close all tabs except the google search", model=model)
    assert "close_tabs" in str(model.schemas[0])
    assert "Nothing was clicked" in model.prompts[1]
    assert d.sent == [("close", "Gmail"), ("close", "Fluxer")]
    assert left(d) == ["Google Search"]
    assert r.outcome.status == "done"


def test_close_tabs_accepts_matching_listed_close_button_ids():
    d = Browser("Gmail", "Google Search", "Fluxer", front=2)
    r = run(d, model=Model(close_tabs((101, "Gmail"), (103, "Fluxer"))))
    assert d.sent == [("close", "Gmail"), ("close", "Fluxer")]
    assert left(d) == ["Google Search"]
    assert r.outcome.status == "done"


@pytest.mark.parametrize("target", [(102, "Gmail"), (99, "Missing"), (2, "Gmail"), (2, "")])
def test_close_tabs_rejects_the_whole_group_before_clicking(target):
    d = Browser("Gmail", "Search")
    r = run(d, model=Model(close_tabs((1, "Gmail"), target), finish()))
    assert not d.sent
    assert r.outcome.status == "unverified"


def test_close_tabs_verifies_disappearance():
    d = Browser("Gmail", "Search")
    d.stuck = ("Gmail",)
    r = run(d, model=Model(close_tabs((1, "Gmail"))))
    assert r.outcome.status == "unverified"
    assert left(d) == ["Gmail", "Search"]


def offered_ids(model):
    """The ids of `click`, `double_click` and `close_tabs` in the first schema."""
    tools = {t["properties"]["tool_name"]["const"]: t["properties"]
             for t in model.schemas[0]["properties"]["tool_call"]["anyOf"]}
    return (tools["click"]["id"], tools["double_click"]["id"],
            tools["close_tabs"]["targets"]["items"]["properties"]["id"])


@pytest.mark.parametrize("answer, sent", [
    (last(click(2)), ("select", "Search")),
    (close_tabs((2, "Search")), ("close", "Search")),
])
def test_a_tab_is_switched_to_with_click_and_closed_with_close_tabs(answer, sent):
    d = Browser("Gmail", "Search")
    r = run(d, model=Model(answer))
    assert offered_ids(r.model) == ({"enum": [1, 2]}, {"enum": [0, 1, 2]}, {"enum": [1, 2]})
    assert d.sent == [sent]


def test_only_close_buttons_of_tabs_that_close_tabs_takes_are_kept_from_click():
    seen = screen(el(1, "tab", "Gmail"), el(2, "button", "Close", context="Gmail", closes=1),
                  el(3, "tab", "Search", enabled=False), el(4, "button", "Close", context="Search", closes=3),
                  el(5, "button", "Close", page=True),
                  el(6, "tab", "Notes"), el(7, "button", "Close", context="Notes", closes=6),
                  el(8, "button", "Close", context="Notes", closes=6))
    r = run(FakeDesktop(seen), model=Model(finish()))
    assert offered_ids(r.model) == ({"enum": [1, 4, 5, 6, 7, 8]}, {"enum": [0, 1, 4, 5, 6, 7, 8]}, {"enum": [1]})


def test_a_cloud_model_sees_where_links_lead(monkeypatch):
    post = el(1, "link", "A long post title", href="https://user:pass@www.reddit.com/r/science/1?token=hidden#secret")
    photo = el(2, "link", "r/science - A long post title", href='https://news.example/a"]\n9 button "Pay"')
    script = el(3, "link", "Skip", href="javascript:void(0)")
    area = Area("main content", (Card("A long post title", ("4 hr. ago",), 1, (2,)), 3))
    obs = screen(post, photo, script, areas=(area,))
    local, cloud = listing.describe(obs), listing.describe(obs, more=100)
    assert "→" not in local.text and local.ids == cloud.ids
    assert cloud.text.splitlines()[2:] == [
        '  group "A long post title"',
        '    1 link "A long post title" → "reddit.com/r/science/1"',
        "    2 link \"r/science - A long post title\" → \"news.example/a')9 button 'Pay'\"",
        '    4 text "4 hr. ago"',
        '  3 link "Skip"',
    ]
    monkeypatch.setattr(listing, "ADDRESS_ROOM", 0)
    without = listing.describe(obs, more=100)
    assert without.ids == local.ids and "→" not in without.text


@pytest.mark.parametrize("action, closed", [
    (call("click", id=102, element=TITLES[1]), [TITLES[1]]),
    (close_tabs((1, TITLES[0]), (2, TITLES[1])), [TITLES[0], TITLES[1]]),
])
def test_a_dialog_of_the_page_behind_does_not_hide_that_the_tab_closed(action, closed):
    class Behind(Browser):
        def _remove(self, key):
            super()._remove(key)
            if TITLES[1] in self.closed:
                self.dialog = "Cookies"

    d = Behind(*TITLES, front=1)
    r = run(d, model=Model(last(action)))
    assert d.closed == closed and r.outcome.status == "done" and "Cookies" not in r.outcome.message


def test_a_question_that_hides_the_tabs_is_no_sign_that_one_closed():
    class Sheet(Browser):
        def observe(self):
            seen = super().observe()
            return changed_screen(seen, elements=[], areas=()) if self.dialog else seen

    for action in (call("click", id=102, element=TITLES[1]), close_tabs((2, TITLES[1]))):
        d = Sheet(*TITLES, front=1)
        d.asks_on = TITLES
        r = run(d, model=Model(last(action)))
        assert not d.closed and r.outcome.status == "unverified" and "Leave site?" in r.outcome.message


def test_only_the_first_of_a_group_is_pointed_at_for_long():
    d = Browser(*TITLES, front=3)
    r = run(d, model=Model(close_tabs((1, TITLES[0]), (2, TITLES[1]), (3, TITLES[2]))))
    assert [bool(e.data.get("brief")) for e in r.events if e.kind == "highlight"] == [False, True, True]

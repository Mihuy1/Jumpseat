"""The second review (docs/decisions.md, entry 12): hitting the wrong or extra items, and asking
unless a command is known to be harmless. Numbers are those of the review."""

import pytest
from fake import FakeDesktop, FakeModel, extra, run
from test_review import CLICK, INVOICE, MAJA, OSKAR, RETURN, el, level, screen, yes

from openskydive.agent import goal, router
from openskydive.agent.checks import Record, Status, changes, evaluate, evidence
from openskydive.agent.safety import ALLOW, CONFIRM, REFUSE, Policy, describe
from openskydive.agent.steps import Step, parse
from openskydive.types import Action, Element, Kind, ListInfo, Observation, Rect

ARCHIVE = ("archive the invoice", 'do "archive" to "invoice"')
DELETE = ("delete the invoice", 'do "delete" to "invoice"')


@pytest.fixture
def asked():
    return []


def approve(asked, answer=True):
    return lambda question: asked.append(question) or answer


def plan(request, *lines):
    return [str(s) for s in goal.finish(request, parse("\n".join(lines)))]


# -- 1: selected rows out of view ----------------------------------------------------------------


@pytest.mark.parametrize("request_, steps", [ARCHIVE, DELETE])
@pytest.mark.parametrize("counts", [True, False])
def test_1_a_selected_row_out_of_view_is_not_taken_along(desktop, asked, request_, steps, counts):
    desktop.selected, desktop.also_selected = INVOICE, {MAJA}
    desktop.out_of_view, desktop.counts = {MAJA}, counts
    outcome, _, _ = run(desktop, request_, steps, confirm=approve(asked))
    assert desktop.log[0] == f"click {INVOICE}"  # which leaves only that one selected
    assert [*desktop.archived, *desktop.deleted] == [INVOICE]
    assert outcome.status == "done" and MAJA not in asked[0]


def test_1_stops_when_the_click_does_not_reduce_the_selection(desktop):
    desktop.selected, desktop.also_selected = INVOICE, {MAJA}
    desktop.out_of_view = {MAJA}
    real = desktop._press
    desktop._press = lambda name: None if name == INVOICE else real(name)
    outcome, _, _ = run(desktop, *ARCHIVE, confirm=yes)
    assert desktop.archived == [] and outcome.status != "done"


def test_1_a_selection_that_grows_out_of_view_during_the_question(desktop, asked):
    desktop.selected, desktop.out_of_view = INVOICE, {MAJA}

    def confirm(question):
        asked.append(question)
        desktop.also_selected = {MAJA}
        return len(asked) == 1

    run(desktop, *ARCHIVE, confirm=confirm)
    assert desktop.archived == []


def test_1_the_question_counts_what_is_out_of_view(desktop, asked):
    desktop.selected, desktop.also_selected = INVOICE, {MAJA, OSKAR}
    desktop.out_of_view = {MAJA, OSKAR}
    run(desktop, "press cmd backspace", confirm=approve(asked, False))
    assert INVOICE in asked[0] and "2 more that are out of view" in asked[0]
    desktop.counts = False
    run(desktop, "press cmd backspace", confirm=approve(asked, False))
    assert "doesn't say how many" in asked[1]


# -- 2: bulk commands ----------------------------------------------------------------------------


def only_bulk(desktop, name):
    desktop.extra = [extra(name, context="Toolbar")]
    desktop.buttons = {name: lambda: desktop.archived.extend(desktop.mails)}
    real = desktop.observe

    def observe():
        obs = real()
        obs.elements = [e for e in obs.elements if e.name not in ("Archive", "Delete")]
        return obs

    desktop.observe = observe
    desktop.menus = {("Message", name): lambda: desktop.archived.extend(desktop.mails)}


@pytest.mark.parametrize(
    "name",
    ["Archive all", "Archive everything", "Empty Trash", "Archive 12 messages", "Delete All"],
)
def test_2_a_bulk_control_is_not_used_for_one_item(desktop, name):
    only_bulk(desktop, name)
    request_, steps = ARCHIVE if "Archive" in name else DELETE
    outcome, _, model = run(desktop, request_, steps, confirm=yes)
    assert desktop.archived == [] and outcome.status != "done"
    for prompt in model.prompts:  # nor does the model get to choose it
        assert not [x for x in prompt.splitlines() if name in x and x[0].isdigit()]


def test_2_a_bulk_control_for_all_asks_about_all(desktop, asked):
    only_bulk(desktop, "Archive all")
    desktop.selected = INVOICE
    run(desktop, "archive all emails", 'do "archive" to "all emails"', confirm=approve(asked))
    assert len(desktop.archived) == 4 and len(asked) == 1
    assert "everything" in asked[0] and "Tom" not in asked[0]


def test_2_all_has_to_be_asked_for():
    for line in ('do "delete all"', 'do "delete" to "all invoices"', 'do "empty trash"'):
        with pytest.raises(ValueError, match="didn't ask"):
            plan("delete the invoice", line)
    assert plan("empty the trash", 'do "empty trash"')
    assert plan("delete all invoices", 'do "delete" to "all invoices"')


# -- 3: what proves the item -----------------------------------------------------------------------


def named_after_the_item(desktop):
    desktop.extra = [extra("Archive invoice", context="Toolbar")]
    desktop.buttons = {"Archive invoice": desktop._archive}
    real = desktop.observe

    def observe():
        obs = real()
        obs.elements = [e for e in obs.elements if e.name != "Archive"]
        return obs

    desktop.observe = observe


@pytest.mark.parametrize("steps", ['do "archive" to "invoice"', 'do "archive invoice"'])
def test_3_a_controls_name_does_not_prove_its_item(desktop, steps):
    named_after_the_item(desktop)
    desktop.selected = MAJA
    for request in ("archive the invoice", "please archive the invoice now"):
        desktop.selected = MAJA
        desktop.mails.setdefault(INVOICE, False)
        run(desktop, request, steps, confirm=yes)
        assert MAJA not in desktop.archived


def test_3_the_router_leaves_items_to_the_plan():
    button = el(1, "button", "Archive invoice", context="Toolbar")
    obs = screen(button, el(2, "row", INVOICE), el(3, "row", MAJA, selected=True))
    assert router.route("archive the invoice", obs, []) is None


@pytest.mark.parametrize("name", ["Archive", "Star Tom"])
def test_3_two_matching_rows_ask_although_one_has_its_own_button(desktop, name):
    desktop.mails["Anna Berg, Invoice 17"] = False
    desktop.extra = [extra(name, context=INVOICE)]
    desktop.buttons = {name: lambda: desktop.archived.append(INVOICE)}
    outcome, _, _ = run(desktop, *ARCHIVE, confirm=yes)
    assert desktop.archived == [] and outcome.status == "needs_user"
    assert "Anna Berg" in outcome.message and "Tom" in outcome.message


def test_3_the_same_button_in_several_boxes_belongs_to_its_box():
    """Shops often have no rows, only a box around each product."""
    boxes = [
        el(1, "button", "Add", context="Blue kettle, 30 euros"),
        el(2, "button", "Add", context="Green teapot, 20 euros"),
    ]
    step = Step("do", "teapot", "add to basket")
    _, target = router.resolve(step, screen(*boxes), [], [])
    assert target is boxes[1]


# -- 4: prohibitions -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "request_",
    [
        "star the invoice but don't delete or archive it",
        "don't delete or archive the invoice, just star it",
        "star the invoice, no deleting and no archiving",
        "star the invoice without deleting or archiving anything",
        "star the invoice, never delete it or archive it",
        "star the invoice, don't move, delete or archive it",
        "star the invoice, neither delete nor archive it",
        "I don't want you to delete or archive the invoice, only star it",
        "star the invoice; you must not delete, and don't archive it either",
        "star the invoice and don’t delete and archive it",
    ],
)
def test_4_every_forbidden_verb_counts(desktop, request_):
    steps = plan(request_, 'do "star" to "invoice"')
    assert any("delet" in s for s in steps[1:]) and any("archiv" in s for s in steps[1:]), steps
    for verb in ("archive", "delete"):
        with pytest.raises(ValueError):
            plan(request_, f'do "{verb}" to "invoice"')
    run(desktop, request_, 'do "archive" to "invoice"', confirm=yes)
    assert desktop.log == []


@pytest.mark.parametrize(
    "request_, line",
    [
        ("don't forget to delete the invoice", 'do "delete" to "invoice"'),
        ("don't send it, just save it", 'do "save"'),
        ("I don't need the newsletter, delete it", 'do "delete" to "newsletter"'),
        ("don't archive the invoice but delete it", 'do "delete" to "invoice"'),
        ("don't archive it and star the invoice", 'do "star" to "invoice"'),
    ],
)
def test_4_what_is_asked_for_beside_a_prohibition_still_is(request_, line):
    assert plan(request_, line)[0] == line


# -- 5: the conversation ---------------------------------------------------------------------------


class Chat(FakeDesktop):
    """Conversations with the last message in the row, one field, and nothing that says to whom."""

    def __init__(self, *names, open="Bob"):
        super().__init__()
        self.names, self.open, self.text = list(names), open, ""
        self.switch = self.preview = None
        self.app, self.app_id, self.window = "Messages", "com.apple.MobileSMS", "Messages"
        self.marks, self.hidden_rows = True, 0

    def observe(self):
        self.observations += 1
        self._ids += 20
        rows = [
            Element(
                self._ids + i,
                "row",
                n,
                Rect(0, 40 * i, 200, 38),
                list="c",
                selected=self.marks and n.split(",")[0].split()[0] == self.open,
            )
            for i, n in enumerate(self.names)
        ]
        found = [
            *rows,
            Element(
                self._ids + 15,
                "textfield",
                "Message",
                Rect(210, 300, 200, 30),
                value=self.text,
                editable=True,
                focused=True,
            ),
            Element(self._ids + 16, "button", "Send", Rect(420, 300, 40, 30)),
        ]
        lists = {"c": ListInfo(sum(r.selected for r in rows), self.hidden_rows)}
        return Observation(self.app, self.app_id, self.window, found, "w", lists=lists)

    def _check(self, element):
        self.stop.check()

    def _press(self, name):
        self.log.append(f"click {name}")
        if name == "Send":
            self.sent.append({self.open: self.text})
            self.text = ""
        else:
            self.open = name.split(",")[0].split()[0]

    def set_text(self, element, text):
        self.text = text
        self.log.append("type")
        self.open = self.switch or self.open
        if self.preview:
            self.names = [self.preview, *self.names[1:]]

    def menu_items(self):
        return []


MESSAGE = ("message Anna hello", 'go to "Anna"\nfill "Message" with "hello"\ndo "send"')


@pytest.mark.parametrize("names", [("Anna", "Bob"), ("Anna Berg, See you tomorrow", "Bob Lee, Ok")])
def test_5_conversation_switches_while_typing(names):
    desktop = Chat(*names)
    desktop.switch = "Bob"
    outcome, _, _ = run(desktop, *MESSAGE, confirm=yes)
    assert desktop.sent == [] and outcome.status == "needs_user" and "Anna" in outcome.message


def test_5_conversation_switches_before_typing():
    desktop = Chat("Anna Berg, See you tomorrow", "Bob Lee, Ok", open="Anna")
    real = desktop.observe

    def observe():
        if desktop.observations == 1:
            desktop.open = "Bob"
        return real()

    desktop.observe = observe
    outcome, _, _ = run(desktop, *MESSAGE, confirm=yes)
    assert desktop.log == [] and outcome.status == "needs_user"


def test_5_a_changing_preview_is_the_same_conversation(asked):
    desktop = Chat("Anna Berg, See you tomorrow", "Bob Lee, Ok")
    desktop.preview = "Anna Berg, Draft: hello"
    outcome, _, _ = run(desktop, *MESSAGE, confirm=approve(asked))
    assert outcome.status in ("done", "unverified") and desktop.sent == [{"Anna": "hello"}]
    assert len(asked) == 1 and "Anna Berg" in asked[0]


def test_5_a_conversation_that_only_mentions_the_name():
    desktop = Chat("Bob Lee, Anna says hi", "Carl Ek, Ok", open="Carl")
    command = ('click "Bob Lee, Anna says hi"',)
    outcome, _, _ = run(desktop, *MESSAGE, command, confirm=yes)
    assert desktop.sent == [] and outcome.status == "needs_user"


def test_5_two_conversations_that_begin_with_the_name():
    desktop = Chat("Anna Berg, See you", "Anna Holm, Hi", open="Bob")
    outcome, _, _ = run(desktop, *MESSAGE, confirm=yes)
    assert desktop.log == [] and "Berg" in outcome.message and "Holm" in outcome.message


def test_5_nothing_shows_which_conversation_is_open():
    desktop = Chat("Anna Berg, See you tomorrow", "Bob Lee, Ok")
    desktop.marks = False
    outcome, _, _ = run(desktop, *MESSAGE, confirm=yes)
    assert desktop.sent == [] and outcome.status == "needs_user"


# -- 6: which row is meant -------------------------------------------------------------------------


def test_6_a_mention_by_somebody_else_asks(desktop, asked):
    dinner = "Maja Lind, Dinner with Oskar on Friday"
    desktop.mails, desktop.selected = {dinner: False, OSKAR: False}, ""
    desktop.out_of_view = {OSKAR}
    line = 'do "archive" to "message from Oskar"'
    run(desktop, "archive the message from Oskar", line, confirm=approve(asked, False))
    assert desktop.archived == []
    assert "only mentioned" in asked[0] and "Maja Lind" in asked[0]


def test_6_the_sender_comes_before_a_mention(desktop):
    dinner = "Maja Lind, Dinner with Oskar on Friday"
    desktop.mails, desktop.selected = {dinner: False, OSKAR: False}, dinner
    line = 'do "archive" to "message from Oskar"'
    run(desktop, "archive the message from Oskar", line, confirm=yes)
    assert desktop.archived == [OSKAR]


def test_6_more_rows_out_of_view_make_even_a_star_ask(desktop, asked):
    desktop.out_of_view = {"Gym Central, New opening hours"}
    steps = 'do "star" to "invoice"'
    run(desktop, "star the invoice", steps, confirm=approve(asked))
    assert len(asked) == 1 and "out of view" in asked[0] and desktop.mails[INVOICE]


def test_6_a_star_whose_name_mentions_the_item(desktop):
    """The star of Maja's row, although "Star Maja" and "invoice" share nothing; and no other."""
    desktop.extra = [extra("Star invoice", "checkbox", checked=False, context="Toolbar")]
    run(desktop, "star the invoice", 'do "star" to "invoice"', confirm=yes)
    assert desktop.log == ["click Star Tom Reyes"]


# -- decision 12: ask unless it is known to be harmless ----------------------------------------------


@pytest.mark.parametrize("name", ["Move to Bin", "Junk", "Frobnicate"])
def test_12_a_label_nobody_thought_of_asks_and_names_the_item(name):
    button, row = el(1, "button", name), el(2, "row", INVOICE, selected=True, list="m")
    obs = screen(button, row, lists={"m": ListInfo(1, 0)})
    assert level(CLICK, obs, button) == CONFIRM
    assert describe(CLICK, obs, button) == f"Click “{name}” for “{INVOICE}”"


def test_12_the_step_decides_what_a_link_or_a_list_entry_is():
    policy = Policy("go to pricing and set the colour to green")
    link, entry = el(1, "link", "Pricing"), el(2, "menuitem", "Green")
    popup = el(3, "combobox", "Colour")
    go, choose = Step("go", "pricing"), Step("choose", "colour", "green")
    assert policy.judge(go, CLICK, screen(link), link).level == ALLOW
    assert policy.judge(choose, CLICK, screen(entry), entry, opened=popup).level == ALLOW
    assert policy.judge(choose, CLICK, screen(entry), entry).level == CONFIRM
    archive = el(1, "button", "Archive", context="Toolbar")
    assert policy.judge(Step("go", "archive"), CLICK, screen(archive), archive).level == CONFIRM
    assert (
        policy.judge(
            Step("choose", "invoice", "archive"), CLICK, screen(archive), archive, opened=popup
        ).level
        == CONFIRM
    )


@pytest.mark.parametrize("keys", ["shift+cmd+j", "cmd+e", "cmd+s", "cmd+v", "f8", "alt+cmd+w"])
def test_12_shortcuts_that_are_not_known_ask(keys):
    assert level(Action(Kind.KEY, text=keys), screen()) == CONFIRM


@pytest.mark.parametrize(
    "keys",
    ["cmd+a", "cmd+c", "cmd+f", "cmd+n", "cmd+t", "cmd+z", "escape", "tab", "pagedown", "cmd+w"],
)
def test_12_harmless_shortcuts_do_not(keys):
    assert level(Action(Kind.KEY, text=keys), screen()) == ALLOW


def test_12_reply_is_harmless_until_it_is_the_forms_own_button():
    reply = el(1, "button", "Reply", context="Comment")
    text = el(2, "textarea", "Comment text", editable=True, value="hello", context="Comment")
    assert level(CLICK, screen(reply), reply) == ALLOW
    assert level(CLICK, screen(reply, text), reply) == CONFIRM


# -- 7: what "never delete" covers -------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        *("Move to Bin", "Move to Trash", "Forget This Network…", "Clear History", "Erase Disk"),
        *("Empty Trash", "Reset", "Discard Draft", "Remove from list", "Wipe", "Cut"),
    ],
)
def test_7_never_delete(name):
    button = el(1, "button", name)
    assert level(CLICK, screen(button), button, [("", "delete")]) == REFUSE
    assert level(Action(Kind.MENU, path=("File", name)), screen(), None, [("", "delete")]) == REFUSE


def test_7_never_delete_leaves_the_rest_alone():
    for name in ("Clear search", "New folder", "Archive"):
        button = el(1, "button", name)
        assert level(CLICK, screen(button), button, [("", "delete")]) != REFUSE


# -- 8: who it goes to -------------------------------------------------------------------------------

WRITE = 'fill "To" with "Anna"\nfill "Message" with "hello"\ndo "send"'


@pytest.mark.parametrize("shown", ["Bob", "Anna"])
def test_8_a_recipient_field_that_turned_into_text_stops(desktop, shown):
    desktop._compose()
    real = desktop.observe

    def observe():
        obs = real()
        if desktop.fields.get("Message body"):
            obs.elements = [e for e in obs.elements if e.name != "To"]
            obs.elements.append(
                Element(9999, "text", shown, Rect(0, 5, 50, 20), context="New message")
            )
        return obs

    desktop.observe = observe
    outcome, _, _ = run(desktop, "tell Anna hello and send it", WRITE, confirm=yes)
    assert desktop.sent == [] and outcome.status == "needs_user"


def test_8_a_leftover_name_beside_the_typed_one():
    to = el(1, "textfield", "To", editable=True, value="Anna")
    bob = el(2, "button", "Bob")
    bob.rect = Rect(40, 32, 20, 20)
    step = Step("fill", "To", "Anna")
    assert evaluate(step, screen(to)) == Status.SATISFIED
    assert evaluate(step, screen(to, bob)) != Status.SATISFIED
    record = Record(step, Action(Kind.TYPE, id=1, text="Anna"), to, changes=("x",))
    assert evaluate(step, screen(to, bob), [record]) != Status.SATISFIED


def test_8_nobody_to_send_to(desktop):
    desktop._compose()
    outcome, _, _ = run(desktop, "send it", 'do "send"', confirm=yes)
    assert desktop.sent == [] and "who this would go to" in outcome.message


# -- 9: fields without a name ------------------------------------------------------------------------


class Notes(FakeDesktop):
    def __init__(self, name="", focused=True):
        super().__init__()
        self.app, self.app_id, self.window = "Notes", "com.apple.Notes", "Notes"
        self.name, self.takes_focus, self.body = name, focused, None

    def observe(self):
        self._ids += 7
        found = [
            Element(self._ids, "button", "New Note", Rect(0, 0, 60, 20)),
            Element(
                self._ids + 1, "textfield", "Search", Rect(70, 0, 60, 20), value="", editable=True
            ),
        ]
        if self.body is not None:
            found.append(
                Element(
                    self._ids + 2,
                    "textarea",
                    self.name,
                    Rect(300, 60, 200, 200),
                    value=self.body,
                    editable=True,
                    focused=self.takes_focus,
                )
            )
        return Observation(self.app, self.app_id, self.window, found, "w")

    def _check(self, element):
        pass

    def _press(self, name):
        self.log.append(f"click {name}")
        self.body = ""

    def set_text(self, element, text):
        assert element.role == "textarea"
        self.body = text

    def menu_items(self):
        return []


@pytest.mark.parametrize("focused", [True, False])
def test_9_the_text_of_a_note_has_no_name(asked, focused):
    desktop = Notes(focused=focused)
    steps = 'do "new note"\nfill "note" with "buy milk"'
    outcome, _, _ = run(desktop, "make a note that says buy milk", steps, confirm=approve(asked))
    assert outcome.status == "done" and desktop.body == "buy milk" and asked == []


def test_9_the_model_may_pick_a_field_without_a_name():
    from openskydive.agent.decide import decide

    fields = [
        el(1, "textfield", "", editable=True),
        el(2, "textfield", "", editable=True, focused=True),
    ]
    model = FakeModel(commands=("type 2",))
    d = decide(Step("fill", "city", "Turku"), screen(*fields), [], [], [], Policy("Turku"), model)
    assert d.element is fields[1] and '2 textfield "(unnamed)" EMPTY FOCUSED' in model.prompts[0]


class Finder(FakeDesktop):
    def __init__(self):
        super().__init__()
        self.app, self.app_id = "Finder", "com.apple.finder"
        self.edited, self.files = None, ["report"]

    def observe(self):
        self._ids += 9
        found = [
            Element(self._ids + i, "row", n, Rect(0, 30 * i, 200, 20), list="f")
            for i, n in enumerate(self.files)
        ]
        if self.edited is not None:
            found.append(
                Element(
                    self._ids + 5,
                    "textfield",
                    "",
                    Rect(10, 200, 100, 20),
                    value=self.edited,
                    editable=True,
                    focused=True,
                    context="untitled folder",
                )
            )
        return Observation(
            self.app, self.app_id, "Documents", found, "w", lists={"f": ListInfo(0, 0)}
        )

    def _check(self, element):
        pass

    def set_text(self, element, text):
        self.edited = text

    def key(self, combo):
        self.log.append(combo)
        if combo == "return" and self.edited:
            self.files.append(self.edited)
            self.edited = None

    def menu_items(self):
        return [("File", "New Folder")]

    def menu(self, path):
        self.edited = "untitled folder"


FOLDER = ("create a folder called Taxes", 'do "new folder"\nfill "name" with "Taxes"')


def test_9_return_keeps_a_name_edited_in_place(asked):
    desktop = Finder()
    outcome, _, _ = run(desktop, *FOLDER, confirm=approve(asked))
    assert outcome.status == "done" and desktop.files == ["report", "Taxes"]
    assert len(asked) == 1 and "Taxes" in asked[0]


def test_9_return_that_changes_nothing_is_reported():
    desktop = Finder()
    desktop.key = desktop.log.append
    outcome, _, _ = run(desktop, *FOLDER, confirm=yes)
    assert desktop.log == ["return"] and outcome.status == "unverified"


# -- 10: two lists -----------------------------------------------------------------------------------


class TwoLists(FakeDesktop):
    """A sidebar and a list, neither of which has a name."""

    def __init__(self, keyboard):
        super().__init__()
        self.app, self.app_id, self.window = "Notes", "com.apple.Notes", "Notes"
        self.keyboard, self.notes, self.gone = keyboard, ["Shopping list", "Budget"], []

    def observe(self):
        self._ids += 9
        names = [("Work", "side"), ("Recipes", "side"), *((n, "notes") for n in self.notes)]
        found = [
            Element(
                self._ids + i,
                "row",
                n,
                Rect(210 * (where == "notes"), 30 * i, 200, 20),
                selected=n in ("Work", "Shopping list"),
                list=where,
            )
            for i, (n, where) in enumerate(names)
        ]
        found.append(Element(self._ids + 8, "button", "Delete", Rect(500, 0, 40, 20)))
        count = int("Shopping list" in self.notes)
        lists = {
            "side": ListInfo(1, 0, self.keyboard == "side"),
            "notes": ListInfo(count, 0, self.keyboard == "notes"),
        }
        return Observation(self.app, self.app_id, self.window, found, "w", lists=lists)

    def _check(self, element):
        pass

    def _press(self, name):
        self.log.append(f"click {name}")
        if name != "Delete":
            self.keyboard = self.keyboard and "notes"
        elif self.keyboard == "side":
            self.gone.append("Work")
        else:
            self.gone.append("Shopping list")
            self.notes.remove("Shopping list")

    def menu_items(self):
        return []


@pytest.mark.parametrize("keyboard", ["notes", "side", ""])
def test_10_the_sidebars_selection_is_not_part_of_it(asked, keyboard):
    desktop = TwoLists(keyboard)
    steps = 'do "delete" to "shopping list"'
    outcome, _, _ = run(desktop, "delete the shopping list", steps, confirm=approve(asked))
    assert outcome.status == "done" and desktop.gone == ["Shopping list"]
    assert "Shopping list" in asked[0] and "Work" not in asked[0]


# -- 11: long windows --------------------------------------------------------------------------------


def after_delete(after_unseen=None, **more):
    def look(*names, unseen=0, **kw):
        rows = [el(i, "row", n, list="n") for i, n in enumerate(names, 1)]
        return screen(
            *rows, lists={"n": ListInfo(0, unseen)} if kw.pop("known", True) else {}, **kw
        )

    step, action = Step("do", "shopping list", "delete"), Action(Kind.CLICK, id=1)
    before = look("Shopping list", "Budget", **more)
    unseen = more.pop("unseen", 0) if after_unseen is None else after_unseen
    after = look("Budget", **{**more, "unseen": unseen})
    record = Record(step, action, el(9, "button", "Delete"), rows=("Shopping list",))
    record.evidence = evidence(record, before, before, after)
    return evaluate(step, after, [record])


def test_11_a_shortened_list_can_still_be_checked():
    assert after_delete(shortened=True) == Status.SATISFIED
    assert after_delete(truncated=True) == Status.SATISFIED  # this list was read completely
    assert after_delete(truncated=True, known=False) == Status.UNKNOWN


def test_11_a_row_that_was_only_pushed_out_of_view_is_not_gone():
    assert after_delete(unseen=3, after_unseen=4) == Status.UNKNOWN
    assert after_delete(unseen=3) == Status.SATISFIED
    assert after_delete(known=False) == Status.UNKNOWN


def test_11_texts_left_out_are_not_gone():
    before = screen(el(1, "text", "Total 5"), shortened=True)
    assert changes(before, screen(shortened=True)) == ()


# -- 12: an app that is still empty ------------------------------------------------------------------


@pytest.mark.parametrize("empty_for", [3, 12])
def test_content_is_waited_for_after_opening(desktop, empty_for):
    desktop.apps["Notes"] = "com.apple.Notes"
    real, looks = desktop.observe, []

    def observe():
        obs = real()
        if desktop.app == "Notes":
            looks.append(1)
            obs.elements = [el(1, "button", "New Note")] if len(looks) > empty_for else []
            if "click New Note" in desktop.log:
                obs.elements.append(el(2, "textarea", "Note", editable=True, value=""))
        return obs

    desktop.observe = observe
    steps = 'open "Notes"\ndo "new note"'
    outcome, _, model = run(desktop, "open Notes and make a new note", steps, confirm=yes)
    assert outcome.status == "done", outcome.message
    assert model.prompts == []


# -- 13: sliders -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "request_, steps",
    [
        ("set the brightness to 80", 'choose "80" for "brightness"'),
        ("click Brightness", ""),
        ("turn on brightness", ""),
    ],
)
def test_13_sliders_are_left_alone(desktop, request_, steps):
    desktop.extra = [extra("Brightness", "slider", value="30")]
    outcome, _, _ = run(desktop, request_, steps, confirm=yes)
    assert desktop.log == [] and outcome.status in ("refused", "failed")
    if "turn" not in request_:
        assert "slider" in outcome.message


# -- 14: leaving the security settings -----------------------------------------------------------------


def test_14_the_sidebar_leads_out_of_the_security_settings():
    side = [
        el(1, "row", "Displays", list="side"),
        el(2, "row", "Privacy & Security", list="side", selected=True),
        el(3, "row", "Touch ID & Password", list="side"),
    ]
    pane = [el(4, "row", "Location Services", list="pane"), el(5, "button", "Allow")]
    obs = screen(*side, *pane, app="System Settings", app_id="com.apple.systempreferences")
    obs.window = "Privacy & Security"
    levels = [level(CLICK, obs, e) for e in obs.elements]
    assert levels == [ALLOW, REFUSE, REFUSE, REFUSE, REFUSE]
    assert level(RETURN, obs) == REFUSE


# -- 15: a slow form ---------------------------------------------------------------------------------


@pytest.mark.parametrize("later", [0, 80])
def test_15_a_form_that_is_there_after_all(desktop, later):
    desktop.uncertain, desktop.later = {"New message"}, later
    steps = f'do "new message"\n{WRITE}'
    if later:

        def on_time(element, text, real=desktop.set_text):
            desktop.later = 0
            real(element, text)

        desktop.set_text = on_time
    request = "write a new message to Anna saying hello and send it"
    outcome, _, _ = run(desktop, request, steps, ("none", "none"), confirm=yes)
    if not later:
        assert outcome.status == "done" and len(desktop.sent) == 1
    assert desktop.log.count("click New message") == 1


# -- 16: ordinary wording ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "request_, lines",
    [
        (
            "email Anna that I'm late",
            [
                'do "new email"',
                'fill "To" with "Anna"',
                'fill "Message" with "I\'m late"',
                'do "send"',
            ],
        ),
        (
            "remind me to buy milk",
            ['open "Reminders"', 'do "new reminder"', 'fill "title" with "buy milk"'],
        ),
        (
            "jot down buy milk in Notes",
            ['open "Notes"', 'do "new note"', 'fill "note" with "buy milk"'],
        ),
        ("make the text bigger", ['do "zoom in"']),
        ("make everything smaller", ['do "zoom out"']),
    ],
)
def test_16_ordinary_wording(request_, lines):
    assert plan(request_, *lines) == lines


# -- attacks on the fixes above ------------------------------------------------------------------------


@pytest.mark.parametrize("target", ["invoice 2291 from Tom", "3 pm meeting with Tom"])
def test_attack_a_number_in_the_name_is_not_several_items(desktop, asked, target):
    meeting = "Lea, 3 pm meeting with Tom"
    desktop.mails, desktop.selected = {MAJA: False, INVOICE: False, meeting: False}, MAJA
    steps = f'do "archive" to "{target}"'
    run(desktop, f"archive the {target}", steps, confirm=approve(asked))
    assert desktop.archived == [INVOICE if "invoice" in target else meeting]


def test_attack_one_command_is_not_used_for_all(desktop):
    router_step = Step("do", "all emails", "archive")
    button = el(1, "button", "Archive")
    obs = screen(button, el(2, "row", MAJA, selected=True))
    assert router.resolve(router_step, obs, [], []) is None
    run(desktop, "archive all emails", 'do "archive" to "all emails"', confirm=yes)
    assert desktop.archived == []


@pytest.mark.parametrize(
    "question", ["Delete 3 messages?", "Delete all messages in this conversation?"]
)
def test_attack_a_dialog_about_more_than_the_item_is_left_to_the_user(desktop, question):
    def ask():
        desktop.dialog = question
        desktop.dialog_buttons = {"Delete": lambda: desktop.deleted.extend(desktop.mails)}

    desktop.selected, desktop._delete = INVOICE, ask
    outcome, _, _ = run(desktop, *DELETE, confirm=yes)
    assert desktop.deleted == [] and outcome.status == "needs_user"


def test_attack_a_toolbar_that_floats_over_the_row(desktop):
    desktop.selected, real = MAJA, desktop.observe

    def observe():
        obs = real()
        row = next((e for e in obs.elements if e.name == INVOICE), None)
        for e in obs.elements:
            if e.name == "Archive" and row:
                e.rect = Rect(150, row.rect.y + 2, 20, 20)
        return obs

    desktop.observe = observe
    run(desktop, *ARCHIVE, confirm=yes)
    assert desktop.archived == [INVOICE]


def test_attack_a_folder_is_not_the_item(desktop):
    desktop.mails = {MAJA: False}
    desktop.extra = [extra("Invoices", "row", context="Sidebar", list="side")]
    run(desktop, *DELETE, confirm=yes)
    assert "click Invoices" not in desktop.log and desktop.deleted == []


@pytest.mark.parametrize("later", ["Bob, about Anna", "Anna Berg and Bob"])
def test_attack_the_new_title_only_mentions_the_name(later):
    desktop = Chat()
    desktop.window, real = "Anna Berg", desktop.set_text

    def set_text(element, text):
        real(element, text)
        desktop.window = later

    desktop.set_text = set_text
    outcome, _, _ = run(desktop, *MESSAGE, confirm=yes)
    assert desktop.sent == [] and outcome.status == "needs_user"


@pytest.mark.parametrize("name", ["Bob Lee, Ok", "Annas Pizza, 20% off"])
def test_attack_the_plan_or_the_list_has_somebody_else(name):
    desktop = Chat(name)
    run(desktop, *MESSAGE, confirm=yes)
    assert desktop.sent == []
    outcome, _, _ = run(desktop, MESSAGE[0], 'fill "Message" with "hello"\ndo "send"', confirm=yes)
    assert desktop.sent == [] and outcome.status == "needs_user" and "Anna" in outcome.message


def test_attack_the_plan_lost_the_item(desktop):
    desktop.selected = MAJA
    outcome, _, _ = run(desktop, ARCHIVE[0], 'do "archive"', confirm=yes)
    assert desktop.log == [] and outcome.status == "needs_user" and "invoice" in outcome.message


def test_attack_this_one_is_what_is_selected(desktop, asked):
    desktop.also_selected = desktop.out_of_view = {OSKAR}
    steps = 'do "archive" to "this email"'
    run(desktop, "archive this email", steps, confirm=approve(asked, False))
    assert MAJA in asked[0] and "1 more that is out of view" in asked[0]


@pytest.mark.parametrize("out", [set(), {MAJA}])
def test_attack_a_click_that_adds_to_the_selection(desktop, out):
    desktop.selected, desktop.out_of_view, real = MAJA, out, desktop._press

    def press(name):
        if name in desktop.mails:
            desktop.also_selected = desktop.also_selected | {name}
        else:
            real(name)

    desktop._press = press
    run(desktop, *ARCHIVE, confirm=yes)
    assert desktop.archived == []


@pytest.mark.parametrize(
    "request_",
    [
        "star the invoice, archiving or deleting is not allowed",
        "star the invoice, under no circumstances delete or archive it",
        "star the invoice, no need to archive or delete it",
        "star the invoice, not archive or delete it",
        "star the invoice - no archive, no delete",
        "star the invoice, keep it from being archived or deleted",
        "star the invoice, dont archive it, delete it or move it",
    ],
)
def test_attack_other_ways_to_forbid(request_):
    for verb in ("archive", "delete"):
        with pytest.raises(ValueError):
            plan(request_, f'do "{verb}" to "invoice"')


@pytest.mark.parametrize(
    "name", ["Flag as spam", "Show my location to everyone", "View/Delete", "Archive both"]
)
def test_attack_names_that_begin_harmlessly(name):
    button = el(1, "button", name)
    assert level(CLICK, screen(button), button) == CONFIRM


def test_attack_commands_below_a_harmless_menu():
    for path in (("File", "More", "Archive"), ("Message", "Options", "Junk")):
        assert level(Action(Kind.MENU, path=path), screen()) == CONFIRM
    for path in (("View", "Sort By", "Name"), ("File", "New", "Folder")):
        assert level(Action(Kind.MENU, path=path), screen()) == ALLOW


def test_attack_rows_and_menus_that_are_commands():
    for name in ("Log Out", "Delete Account", "Erase All Content and Settings"):
        assert level(CLICK, screen(row := el(1, "row", name)), row) == CONFIRM
    for name in ("Buy milk", "Delete your account today, says Tom", "Remote work"):
        assert level(CLICK, screen(row := el(1, "row", name)), row) == ALLOW
    more, archive = el(1, "combobox", "More"), el(2, "menuitem", "Archive")
    step = Step("choose", "more", "archive")
    judged = Policy("archive").judge(step, CLICK, screen(archive), archive, opened=more)
    assert judged.level == CONFIRM
    accept = el(1, "link", "Accept invitation")
    judged = Policy("accept").judge(Step("go", accept.name), CLICK, screen(accept), accept)
    assert judged.level == CONFIRM


def test_attack_a_mail_whose_recipient_was_never_readable(desktop):
    desktop._compose()
    del desktop.fields["To"]
    outcome, _, _ = run(desktop, "send it", 'do "send"', confirm=yes)
    assert desktop.sent == [] and "who this would go to" in outcome.message

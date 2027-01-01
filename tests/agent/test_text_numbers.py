"""Texts have a number for a cloud model. A click on one goes to its words, and what is there is judged as ever."""
from dataclasses import replace

import pytest
from fake import FakeDesktop, call, el, finish, last, run, screen

from jumpseat import listing
from jumpseat.types import Line, Observation

CLOUD = "cloud"
FOLDERS = (el(1, "button", "New note"), el(2, "text", "Travel"), el(3, "text", "Travel"))


def click(id, name):
    return call("click", element=name, id=id)


def group(*texts):
    return call("click_all", targets=[{"title": e.name, "id": e.id} for e in texts])


def test_the_text_with_that_number_is_clicked_without_a_picture_or_another_look():
    desktop = FakeDesktop(screen(*FOLDERS), {("click_at", 60, 100): screen(el(1, "button", "Lisbon"), window="Travel")})
    desktop.under = FOLDERS[2]
    r = run(desktop, last(click(3, "Travel")), host=CLOUD)
    assert r.sent == [("click_at", 60, 100)] and desktop.captures == 0 and len(r.model.prompts) == 1
    assert (r.outcome.status, r.outcome.message) == ("done", "Clicked “Travel”.")


def test_words_that_the_text_does_not_have_are_looked_for_on_a_picture_and_not_again_when_nothing_changed():
    desktop = FakeDesktop(screen(*FOLDERS))
    desktop.under = FOLDERS[2]
    r = run(desktop, *[click(3, "Matkat")] * 2, finish(), host=CLOUD)
    assert r.sent == [("click_at", 50, 60)] and desktop.captures == 1


def test_a_clock_that_ticks_does_not_confirm_a_click_on_a_text():
    desktop = FakeDesktop(screen(*FOLDERS, el(4, "text", "10:00")), {("click_at", 60, 100): screen(*FOLDERS, el(4, "text", "10:01"))})
    desktop.under = FOLDERS[2]
    assert run(desktop, click(3, "Travel"), finish(), host=CLOUD).outcome.status == "unverified"


@pytest.mark.parametrize("tool, name, under", [
    ("click", "Now", el(0, "button", "Send")), ("double_click", "Now", el(0, "button", "Send")),
    ("click_all", "Now", el(0, "button", "Send")),
    ("click", "Delete", el(0, "text", "Delete")), ("click_all", "Delete", el(0, "text", "Delete"))])
def test_a_serious_control_or_text_is_not_pressed_unasked(tool, name, under):
    texts = [el(1, "text", name), el(2, "text", "Later")]
    desktop = FakeDesktop(screen(*texts))
    desktop.under = under
    r = run(desktop, group(*texts) if tool == "click_all" else call(tool, element=name, id=1), finish(), host=CLOUD, allow=False)
    assert r.sent == [] and len(r.asked) == (tool != "double_click")


@pytest.mark.parametrize("tool, words, text, asked, sent", [
    ("click", "Delete", "Edit Delete Share", 1, 0), ("click", "Share", "Edit Delete Share", 0, 1),
    ("click", "Delete", "Edit Share", 0, 1), ("double_click", "Delete button", "Edit Delete Share", 0, 0),
    ("double_click", "Delete file", "Edit Delete Share", 0, 0)])
def test_the_words_that_are_clicked_in_a_longer_text_are_judged_too(tool, words, text, asked, sent):
    listed = el(2, "text", text)
    desktop = FakeDesktop(screen(listed))
    desktop.under = replace(listed, id=0)
    r = run(desktop, call(tool, element=words, id=2), finish(), host=CLOUD, allow=False)
    assert (len(r.asked), len(r.sent)) == (asked, sent)


@pytest.mark.parametrize("tool", ["click_by_sight", "click_all"])
@pytest.mark.parametrize("beside, asked", [("Delete this photo?", True), ("Update finished", False)])
def test_ok_found_at_a_point_means_what_is_written_around_it(tool, beside, asked):
    """Also on the look right before the click."""
    ok, other = el(2, "text", "OK"), el(3, "text", "Shops")
    desktop = FakeDesktop(screen(el(1, "text", beside), ok, other, outline=(
        Line(kind="group", lines=(Line(1), Line(2))), Line(3))))
    desktop.under = replace(ok, id=0)
    answer = group(ok, other) if tool == "click_all" else call(tool, target="OK")
    r = run(desktop, answer, finish(), host=CLOUD)
    assert bool(r.asked) == asked and r.sent


def test_several_texts_are_clicked_where_each_is_written():
    texts = [el(1, "text", "Online"), el(2, "text", "Shops")]
    off = screen(texts[0], el(2, "text", "Shops (hidden)"))
    desktop = FakeDesktop(screen(*texts), {("click_at", 60, 40): screen(*texts, window="One hidden"), ("click_at", 60, 70): off})
    r = run(desktop, last(group(*texts)), host=CLOUD)
    assert r.sent == [("click_at", 60, 40), ("click_at", 60, 70)] and r.outcome.status == "done"


def test_words_in_a_longer_text_are_not_clicked_in_a_group():
    texts = [el(1, "text", "Start Stop Settings"), el(2, "text", "Shops")]
    r = run(FakeDesktop(screen(*texts)), call("click_all", targets=[{"title": "Stop", "id": 1}, {"title": "Shops", "id": 2}]),
            finish(), host=CLOUD)
    assert r.sent == [] and "click it on its own" in r.model.prompts[1]


def test_a_text_that_belongs_to_a_control_has_no_number_of_its_own():
    """One in it, unless that is a row, or its label. A model would press the text instead."""
    row, card = el(1, "row", "Sender, Weight"), el(3, "link", "Ada Lind")
    label, size = el(5, "text", "Size:"), el(6, "combobox", "Size", value="M")
    obs = Observation("Parcels", "test.parcels", "Parcels", [row, el(2, "text", "Weight"), card, el(4, "text", "2 kg"),
                                                                    label, size],
                      outline=(Line(1, lines=(Line(2),)), Line(3, lines=(Line(kind="group", lines=(Line(4),)),)),
                               Line(5), Line(6)))
    shown = listing.describe(obs, more=100)
    assert (shown.ids, shown.texts) == ({1, 3, 6}, {2})
    assert '\n  2 text "Weight"' in shown.text and '\n    text "2 kg"' in shown.text
    assert not listing.describe(obs).texts


def test_an_option_called_the_same_as_the_button_that_unfolds_it_can_be_clicked():
    option = el(2, "text", "On sale")
    obs = screen(el(1, "button", "On sale", open_state=True), option)
    shown = listing.describe(obs, more=100)
    assert shown.texts == {2}
    assert '1 button "On sale", open, click to collapse\n2 text "On sale"' in shown.text
    desktop = FakeDesktop(obs)
    desktop.under = option
    r = run(desktop, click(2, "On sale"), finish(), host=CLOUD)
    assert r.sent == [("click_at", 60, 70)] and desktop.captures == 0

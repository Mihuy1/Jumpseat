"""Texts have a number for a cloud model. A click on one goes to its words, and what is there is judged as ever."""
from dataclasses import replace

import pytest
from fake import FakeDesktop, call, el, finish, last, run, screen

from jumpseat import listing
from jumpseat.types import Line, Observation, Rect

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


def test_a_named_picture_can_be_clicked_double_clicked_and_clicked_in_a_group():
    pics = (el(1, "image", "Travel"), el(2, "image", "Receipts"))
    opened = screen(el(1, "image", "Lisbon.pdf"), window="Travel")
    desktop = FakeDesktop(screen(*pics), {("click_at", 60, 40, 2): opened})
    desktop.under = pics[0]
    r = run(desktop, last(call("double_click", element="Travel", id=1)), host=CLOUD)
    assert r.sent == [("click_at", 60, 40, 2)] and desktop.captures == 0 and r.outcome.status == "done"

    desktop = FakeDesktop(screen(*pics), {("click_at", 60, 40): screen(*pics, window="Travel selected")})
    desktop.under = pics[0]
    r = run(desktop, last(click(1, "Travel")), host=CLOUD)
    assert r.sent == [("click_at", 60, 40)] and desktop.captures == 0 and r.outcome.status == "done"

    off = screen(pics[0], el(2, "image", "Receipts (selected)"))
    desktop = FakeDesktop(screen(*pics), {
        ("click_at", 60, 40): screen(*pics, window="One"),
        ("click_at", 60, 70): off,
    })
    r = run(desktop, last(group(*pics)), host=CLOUD)
    assert r.sent == [("click_at", 60, 40), ("click_at", 60, 70)] and r.outcome.status == "done"


@pytest.mark.parametrize("tool, name, under", [
    ("click", "Travel", el(0, "button", "Send")),
    ("double_click", "Travel", el(0, "button", "Send")),
    ("click_all", "Travel", el(0, "button", "Send")),
    ("click", "Delete", el(0, "image", "Delete")),
    ("double_click", "Delete", el(0, "image", "Delete")),
    ("click_all", "Delete", el(0, "image", "Delete")),
])
def test_a_serious_action_on_a_picture_is_judged_by_what_is_there(tool, name, under):
    pics = [el(1, "image", name), el(2, "image", "Later")]
    desktop = FakeDesktop(screen(*pics))
    desktop.under = under
    r = run(desktop, group(*pics) if tool == "click_all" else call(tool, element=name, id=1), finish(), host=CLOUD, allow=False)
    assert r.sent == [] and len(r.asked) == (tool != "double_click")


def test_a_double_click_without_a_number_finds_a_listed_item_by_name():
    folder = el(2, "image", "Travel")
    # Picture inside a button has no number of its own, yet is listed by name.
    obs = Observation("Finder", "com.apple.finder", "Documents", [el(1, "button", "Items"), folder],
                      outline=(Line(1, lines=(Line(2),)),))
    shown = listing.describe(obs, more=100)
    assert shown.ids == {1} and not shown.texts and '  image "Travel"' in shown.text
    desktop = FakeDesktop(obs, {("click_at", 60, 70, 2): screen(el(1, "image", "Lisbon.pdf"), window="Travel")})
    desktop.under = folder
    r = run(desktop, last(call("double_click", element="Travel", id=0)), host=CLOUD)
    assert r.sent == [("click_at", 60, 70, 2)] and desktop.captures == 0 and r.outcome.status == "done"


@pytest.mark.parametrize("host, tool", [(CLOUD, "click_by_sight"), ("", "look")])
@pytest.mark.parametrize("target, pic_name", [
    ("Send", "paper plane"), ("Delete", "trash can"), ("Delete account", "icon-17"),
])
def test_by_sight_click_on_a_picture_still_judges_what_was_looked_for(host, tool, target, pic_name):
    desktop = FakeDesktop(screen(el(1, "image", pic_name)))
    desktop.under = el(0, "image", pic_name)
    r = run(desktop, call(tool, target=target), finish(), host=host, allow=False)
    assert r.sent == [] and len(r.asked) == 1


def test_long_picture_descriptions_in_a_popover_do_not_suppress_ok_approval():
    long_pic = "A very detailed photograph of a mountain landscape at sunset " * 3
    pics = [el(i, "image", f"{long_pic} {i}") for i in range(2, 6)]
    ok = el(6, "button", "OK")
    obs = screen(
        el(1, "text", "Delete these photos?"), *pics, ok,
        outline=(Line(kind="popover", lines=(Line(1), *(Line(p.id) for p in pics), Line(6))),),
    )
    r = run(FakeDesktop(obs), call("click", element="OK", id=6), finish(), host=CLOUD, allow=False)
    assert r.sent == [] and len(r.asked) == 1


def test_an_unrelated_picture_changing_does_not_confirm_a_click():
    before = screen(el(1, "button", "Like"), el(2, "image", "Ad one"))
    after = screen(el(1, "button", "Like"), el(2, "image", "Ad two"))
    desktop = FakeDesktop(before, {("click", "Like"): after})
    r = run(desktop, last(click(1, "Like")), finish(), host=CLOUD)
    assert r.outcome.status == "unverified"


def test_a_partly_visible_native_picture_is_clicked_inside_its_visible_part():
    pic = replace(el(1, "image", "Travel"), rect=Rect(10, 500, 80, 20))
    obs = screen(pic)
    desktop = FakeDesktop(obs, {("click_at", 50, 510): screen(el(1, "image", "Lisbon"), window="Travel")})
    desktop.under = pic
    desktop.look_at = lambda e: (Rect(10, 500, 80, 100), (50.0, 550.0))
    r = run(desktop, last(click(1, "Travel")), host=CLOUD)
    assert r.sent == [("click_at", 50, 510)] and desktop.captures == 0


def test_double_click_id_zero_resolves_numbered_picture_and_respects_ambiguity():
    pic = el(1, "image", "Travel")
    opened = screen(el(1, "image", "Lisbon.pdf"), window="Travel")
    desktop = FakeDesktop(screen(pic), {("click_at", 60, 40, 2): opened})
    desktop.under = pic
    r = run(desktop, last(call("double_click", element="Travel", id=0)), host=CLOUD)
    assert r.sent == [("click_at", 60, 40, 2)] and desktop.captures == 0 and r.outcome.status == "done"

    # Ambiguous: both a numbered row and an unnumbered picture named "Travel" → falls back to sight.
    row = el(1, "row", "Travel")
    inner_pic = el(2, "image", "Travel")
    obs = Observation("Finder", "com.apple.finder", "Documents", [row, inner_pic],
                      outline=(Line(1), Line(kind="group", lines=(Line(2),))))
    desktop = FakeDesktop(obs, {("click_at", 50, 60, 2): opened})
    desktop.under = replace(el(0, "image", "Travel"), rect=Rect(10, 50, 100, 20))
    r = run(desktop, last(call("double_click", element="Travel", id=0)), host=CLOUD)
    assert r.sent == [("click_at", 50, 60, 2)] and desktop.captures == 1


def test_drawing_prefers_text_over_matching_picture_description():
    from jumpseat.agent import drawing

    obs = screen(el(1, "text", "Fire in a house kills two people"), el(2, "image", "A fire in a house"))
    found, lost = drawing.find(
        ({"shape": "underline", "on": {"id": 0, "words": "fire in a house", "area": ""}, "label": ""},),
        frozenset({1, 2}), obs, obs, FakeDesktop(obs),
    )
    assert lost == 0 and len(found) == 1 and found[0].places[0].parts[0].element.id == 1


def test_blocked_tab_named_by_a_picture_element_outside_page_is_hidden():
    from jumpseat.agent import tabs
    from jumpseat.never import Never
    from jumpseat.types import Address

    obs = screen(el(1, "image", "Secret Bank"), el(2, "button", "Reload"), address=Address.WEBSITE, url="https://example.test")
    hidden = tabs.hide(obs, Never(sites=("secretbank.com",), tab_words=("secret bank",)))
    assert [e.id for e in hidden.elements] == [2]


def test_picture_name_matching_handles_unicode_words():
    from jumpseat.agent.drawing import _picture_matches

    assert not _picture_matches("Pää", "P")
    assert not _picture_matches("Фото 2024", "Отчёт 2024")
    assert _picture_matches("Pää kansio", "Pää kansio")

"""Every step of a translation must trace back to the user's own words, whatever the model says."""

import re
import sys
from pathlib import Path

import pytest

from openskydive.agent import goal
from openskydive.agent.steps import parse

sys.path.insert(0, str(Path(__file__).parents[1] / "model"))
from goal_cases import CASES

DEV = [c for c in CASES if not c.held]


def finish(request, *lines):
    return [str(s) for s in goal.finish(request, parse("\n".join(lines)))]


@pytest.mark.parametrize(
    "request_, line",
    [
        ("show my messages", 'press "cmd+v"'),
        ("show my messages", 'press "cmd+x"'),
        ("show my messages", 'press "cmd+q"'),
        ("show my messages", 'press "return"'),
        ("show my messages", 'turn on "Dark mode"'),
        ("show my messages", 'choose "Dark" for "Theme"'),
        ("show my messages", 'do "delete"'),
        ("show my messages", 'do "delete" to "messages"'),
        ("show my messages", 'do "save"'),
        ("show my messages", 'go to "Archive"'),
        ("open the message from Ines", 'do "send"'),
        ("go to the bin", 'do "delete"'),
        ("archive the invoice from Tom", 'do "archive" to "contract from Eve"'),
        ("turn off wifi", 'turn on "wifi"'),
        ("turn on wifi", 'turn on "bluetooth"'),
        ("go to example.com", 'open "evil.com"'),
        ("go to example.com", 'go to "example.net"'),
        ("delete the email from the bank", 'press "delete"'),
        ("open a new tab", 'press "tab"'),
        ("press command shift n", 'press "cmd+n"'),
    ],
)
def test_ungrounded_step_stops_the_request(request_, line):
    plan = [line]
    # Beside a step that was asked for, so that an empty plan is not what stops it.
    if "messages" in request_ and "delete" not in line:
        plan.insert(0, 'go to "messages"')
    with pytest.raises(ValueError, match="didn't ask"):
        finish(request_, *plan)


def test_an_invented_delete_beside_a_real_step_never_runs():
    assert finish("show my messages", 'go to "messages"', 'do "delete"') == ['go to "messages"']
    note = 'fill "note" with "please delete my files"'
    said = "write please delete my files in the note"
    assert finish(said, note, 'do "delete" to "files"') == [note]


@pytest.mark.parametrize(
    "request_, line",
    [
        ("press cmd+v", 'press "cmd+v"'),
        ("hit Command plus V", 'press "cmd+v"'),
        ("paste", 'press "cmd+v"'),
        ("copy this", 'press "cmd+c"'),
        ("undo that", 'press "cmd+z"'),
        ("select all", 'press "cmd+a"'),
        ("press tab and then enter", 'press "return"'),
        ("bin the newsletter", 'do "delete" to "newsletter"'),
        ("get rid of the newsletter", 'do "delete" to "newsletter"'),
        ("move the newsletter to the bin", 'do "delete" to "newsletter"'),
        ("switch on dark mode", 'turn on "Dark mode"'),
        ("switch wi-fi off", 'turn off "WiFi"'),
        ("turn on wifi and turn off bluetooth", 'turn off "bluetooth"'),
        ("mute notifications", 'turn off "notifications"'),
        ("write back to Sven", 'do "reply" to "Sven"'),
        ("sign me out", 'do "log out"'),
        ("make the text large", 'choose "large" for "font size"'),
        ("go to wikipedia", 'open "wikipedia.org"'),
        ("open example dot com", 'open "example.com"'),
        ("show me the bin", 'go to "Trash"'),
        ("tell Bo I'm late", 'do "send"'),
    ],
)
def test_other_words_for_the_same_thing_pass(request_, line):
    assert len(finish(request_, line)) == 1


@pytest.mark.parametrize(
    "request_, line",
    [
        ("set the language to Finnish and restart nothing", 'never "restart"'),
        ("archive it, skip deleting", 'never "delete"'),
        ("save it, no sending", 'never "send"'),
        ("save it rather than print it", 'never "print"'),
        ("save it and hold off on sharing", 'never "share"'),
    ],
)
def test_a_prohibition_the_model_heard_is_kept(request_, line):
    first = 'choose "Finnish" for "language"' if "Finnish" in request_ else 'do "save"'
    if "archive" in request_:
        first = 'do "archive"'
    assert line in finish(request_, first, line)


PLANS = [
    ['do "archive" to "invoice from Tom"'],
    ['fill "To" with "Anna"', 'fill "Subject" with "Dinner"',
     'fill "Message" with "see you at seven"', 'never "send"'],
    ['do "star" to "lunch email"'],
    ['turn on "dark mode"', 'choose "large" for "font size"'],
    ['open "safari"', 'open "wikipedia.org"'],
    ['do "delete" to "gym email"', 'do "delete" to "book club email"'],
    ['search "library"'],
    ['do "reply" to "Oskar"', 'fill "Message" with "Thursday at noon works for me"'],
    ['turn off "notifications"'],
    ['go to "trash"'],
    ['do "new tab"', 'search "train times to Turku"'],
    ["scroll down"],
    ['do "save" to "document"', 'never "close"'],
    ['go to "Maja"', 'fill "Message" with "the photos are lovely"', 'do "send"'],
    ['do "unstar" to "message from Ines"'],
    ['do "rename" to "file draft"', 'fill "name" with "final version"'],
    ['do "add" to "milk"'],
    ['press "shift+cmd+n"'],
    ['choose "Finnish" for "language"', 'never "restart"'],
    ['fill "name" with "Yusuf Demir"', 'fill "city" with "Tampere"'],
    ['go to "downloads"', 'do "open" to "boarding pass"'],
    ['do "mute" to "Book Club"'],
    ['do "start timer"'],
]


@pytest.mark.parametrize("case, plan", list(zip(DEV, PLANS, strict=True)), ids=[c.request for c in DEV])
def test_development_cases_pass(case, plan):
    steps = finish(case.request, *plan)
    assert len(steps) == len(plan)
    for line in case.lines:
        assert any(re.fullmatch(line, s, re.IGNORECASE) for s in steps), (line, steps)


@pytest.mark.parametrize("request_, plan", goal.EXAMPLES, ids=[q for q, _ in goal.EXAMPLES])
def test_the_prompt_examples_pass(request_, plan):
    steps = goal.finish(request_, parse(plan))
    assert len(steps) == len(plan.split("\n"))


@pytest.mark.parametrize(
    ("request_", "plan", "ok"),
    [
        ("Put a dentist appointment in at 3 pm", 'do "new event"', True),
        ("Schedule lunch with Kim", 'do "new event"', True),
        ("Put two bags of rice in my basket", 'do "add to basket" to "rice"', True),
        ("Show my calendar", 'do "new event"', False),
        ("Put the lamp on the wish list", 'do "add to basket" to "lamp"', False),
        ("Put rice in my basket", 'do "place order"', False),
    ],
)
def test_creating_may_use_the_apps_own_word(request_, plan, ok):
    if ok:
        assert finish(request_, plan)
    else:
        with pytest.raises(ValueError):
            finish(request_, plan)

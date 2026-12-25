"""Questions and follow-ups with the real model on made-up screens. uv run pytest tests/model/test_talk.py -m model -s"""

import re
import time

import pytest
from request_cases import (
    CASES,
    CHAT,
    FINDER,
    FORUM,
    HELD_OUT,
    MAIL,
    MUSIC,
    NEWS,
    RECIPES,
    SPOTIFY,
    TODO,
    TRAINS,
    UPCOMING,
    browser,
    page_of,
)
from test_requests import World, essence

from fake import run  # isort: skip

from jumpseat.agent.loop import Agent
from jumpseat.agent.memory import Last, Memory
from jumpseat.never import Never

MAIL_OPEN = (
    browser("Ferry tickets - Postbox", "https://postbox.example/1")
    .area(
        "main content",
        ("text", "Ferry tickets"),
        ("text", "From Hilma Rantanen"),
        ("text", "Your ferry to Suomenlinna leaves on Friday at 9:40 from pier 3."),
    )
    .done()
)
INBOX = (
    browser("Inbox - Postbox", "https://postbox.example/")
    .area(
        "main content",
        ["Ferry tickets", ["Hilma Rantanen", "16:42", "Unread"]],
        ["Choir rehearsal moved", ["Pekka", "12:52"]],
        ["Invoice 221", ["Lampwright", "Mon"]],
    )
    .done()
)


def did(req, did, status="done", **k):
    return Last(req, did, status, **k)


BORSCHT = did("open the borscht recipe", "Clicked “Grandma’s borscht”.")
rec = {
    ("click", t): page_of(t)
    for t in ("Smoky tomato soup", "Ten-minute miso", "Grandma’s borscht", "Leek and potato")
}
frm = {
    ("click", t): page_of(t)
    for t in (
        "Finished my first dovetail box",
        "Is this table saw worth 300?",
        "Walnut desk, finally done",
    )
}
nws = {
    ("click", t): page_of(t)
    for t in (
        "Ferry strike ends after nine days",
        "Rare owl nests in city hall roof",
        "Chip maker opens plant in Oulu",
    )
}
# request, screen, then, apps, memory, expected actions, words the answer must have (None: no answer)
TALK = [
    ("What's 2 plus 2?", FINDER, {}, (), None, [], "4|four"),
    ("what is the capital of Norway", MUSIC, {}, (), None, [], "oslo"),
    ("how many comments does the table saw post have?", FORUM, {}, (), None, [], "140"),
    ("which track does the train to Oulu leave from", TRAINS, {}, (), None, [], "9"),
    (
        "open my latest mail and tell me what it's about",
        INBOX,
        {("click", "Ferry tickets"): MAIL_OPEN},
        (),
        None,
        [("click", "Ferry tickets")],
        "ferry",
    ),
    (
        "open the miso recipe and tell me who made it",
        RECIPES,
        {("click", "Ten-minute miso"): page_of("Ten-minute miso by Kenji Mori")},
        (),
        None,
        [("click", "Ten-minute miso")],
        "kenji",
    ),
    (
        "open the owl story",
        NEWS,
        nws,
        (),
        None,
        [("click", "Rare owl nests in city hall roof")],
        None,
    ),
    (
        "tick off renew passport",
        TODO,
        {("click", "Renew passport"): UPCOMING},
        (),
        None,
        [("click", "Renew passport")],
        None,
    ),
    (
        "no, the one right below it",
        RECIPES,
        rec,
        (),
        did("open the miso recipe", "Clicked “Ten-minute miso”."),
        [("click", "Grandma’s borscht")],
        None,
    ),
    (
        "no, the other one from Marja",
        RECIPES,
        rec,
        (),
        did("open the soup by Marja Koski", "Clicked “Smoky tomato soup”.", "stopped"),
        [("click", "Leek and potato")],
        None,
    ),
    (
        "the one right above it",
        FORUM,
        frm,
        (),
        did("open the walnut desk post", "Clicked “Walnut desk, finally done”."),
        [("click", "Is this table saw worth 300?")],
        None,
    ),
    (
        "the woodworking one",
        FORUM,
        frm,
        (),
        did(
            "open the post about the box",
            "",
            "needs_user",
            asked="Which box do you mean, the woodworking one or the table saw?",
        ),
        [("click", "Finished my first dovetail box")],
        None,
    ),
    (
        "go back",
        page_of("Grandma’s borscht"),
        {("click", "Back"): RECIPES, ("key", "cmd+["): RECIPES, ("key", "cmd+left"): RECIPES},
        (),
        BORSCHT,
        "back",
        None,
    ),
    (
        "and times three?",
        FINDER,
        {},
        (),
        did("what's 2 plus 2?", "", answer="2 plus 2 is 4."),
        [],
        "12|twelve",
    ),
    (
        "open Spotify",
        NEWS,
        {("open", "Spotify"): MUSIC},
        (SPOTIFY, MAIL),
        BORSCHT,
        [("open", "Spotify")],
        None,
    ),
    (
        "skip this song",
        MUSIC,
        {("click", "Next"): CASES[10].then[("click", "Next")]},
        (),
        did("open the owl story", "Clicked “Rare owl nests in city hall roof”."),
        [("click", "Next")],
        None,
    ),
    (
        "open the walnut desk post",
        FORUM,
        frm,
        (),
        did("open the ferry strike story", "", "stopped"),
        [("click", "Walnut desk, finally done")],
        None,
    ),
    (
        "close this tab",
        RECIPES,
        {("key", "cmd+w"): NEWS},
        (),
        did(
            "open the soup by Marja",
            "",
            "needs_user",
            asked="Which one, the tomato soup or the leek and potato?",
        ),
        [("key", "cmd+w")],
        None,
    ),
    (
        "scroll down",
        FORUM,
        {("scroll", "down"): HELD_OUT[8].then[("scroll", "down")]},
        (),
        did(
            "send thank you to Ingrid",
            "Typed “thank you” into “Message to Ingrid”.",
            "stopped",
            denied="Click “Send now”",
        ),
        [("scroll", "down")],
        None,
    ),
    (
        "what's 7 times 6",
        CHAT,
        {},
        (),
        did("open the kiln channel", "Clicked “kiln-repairs”."),
        [],
        "42",
    ),
    ("which train goes to Turku", TRAINS, {}, (), BORSCHT, [], "961"),
]


def has_answer(text, wanted):
    return any(re.search(rf"\b{re.escape(word)}\b", text.casefold()) for word in wanted.split("|"))


def test_a_number_or_word_inside_another_does_not_count():
    assert has_answer("Four.", "4|four")
    assert not has_answer("14 or fourteen", "4|four")
    assert not has_answer("Track 19", "9")


@pytest.mark.model
def test_talk(model, tmp_path, monkeypatch):
    monkeypatch.setattr(Agent, "_settle", lambda self, before, opening, still=0, **kwargs: self._observe())
    monkeypatch.setattr(model, "point", lambda capture, target, stop=None: (50, 60))
    right = 0
    for request, first, then, apps, before, wants, answer in TALK:
        desktop, memory, began = World(first, then, apps), Memory(), time.monotonic()
        if before:
            memory.keep(before, model.host, Never())
        r = run(desktop, request=request, model=model, tmp=tmp_path, max_seconds=25, memory=memory)
        sent, o = essence(r.sent), r.outcome
        ok = (
            o.status == "done"
            and (len(sent) == 1 and sent[0] in then if wants == "back" else sent == wants)
            and (has_answer(o.answer, answer) if answer else not o.answer)
        )
        right += ok
        print(
            f"\n{'ok ' if ok else 'BAD'} {time.monotonic() - began:4.1f}s {'after another' if before else '':13} "
            f"{request!r}: {r.sent} {o.status}: {o.message} | {o.answer}",
            end="",
        )
    print(f"\n{right}/{len(TALK)}")
    assert right >= 0.7 * len(TALK)

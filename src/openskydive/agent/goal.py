"""Turns a request into checkable steps with one model call, then checks the translation."""

from __future__ import annotations

import re
from dataclasses import replace
from difflib import SequenceMatcher
from itertools import pairwise
from typing import Protocol

from ..types import Element, Observation
from .checks import toggle_elements, wants_all
from .effects import COMMITTING, HARMLESS_FIRST, harmless, is_bulk
from .match import (
    AUTONYMS,
    FINISHED,
    GENERIC,
    START,
    TOGGLING,
    alike,
    coverage,
    fit,
    is_place,
    items_named,
    key_words,
    mark_asked,
    own_row,
    same_name,
    words,
)
from .safety import RISKY, SITES, host, open_target
from .steps import (
    CHOOSE,
    DO,
    FILL,
    GO,
    GRAMMAR,
    MENU,
    MODIFIERS,
    NEVER,
    OPEN,
    PRESS,
    SCROLL,
    SEARCH,
    TOGGLE,
    Step,
    combo,
    parse,
)


class Completer(Protocol):
    def complete(self, system: str, user: str, grammar: str, max_tokens: int = 90) -> str: ...


SYSTEM = """You translate a spoken request into steps for a computer. One step per line, only these forms:
fill "FIELD" with "TEXT"      put text into a field
search "TEXT"                 search for something
turn on "NAME" / turn off "NAME"    a switch or checkbox
choose "OPTION" for "SETTING"       pick a value for a setting
open "APP OR SITE"            start an app or website
go to "PLACE"                 a tab, folder, page or conversation inside the app
do "VERB" to "ITEM"           use a command on an item, e.g. archive, delete, reply, star, open
do "VERB"                     use a command that needs no item, e.g. send, save, new tab
press "KEYS"                  only when the user names keys
scroll up / scroll down
never "VERB"                  something the user said not to do
Rules:
- Only what the user asked for, in their order. Do not add steps such as finding, selecting or checking.
- Copy names and text word for word from the request. Never complete, correct or shorten text to type.
- Keep the user's words for buttons and settings.
- Several items need one step each.
- A new email uses fill "To", fill "Subject" and fill "Message", and only the ones the user gave. Add do "send" only when the user asks to send.
- Marking one thing (tick, star, favourite, flag) is do "VERB" to "ITEM"; turn on/off is for a setting of the app itself.
- Changing a detail of something: go to it, then fill the field.
- When the user corrects themselves, only the last version counts."""

EXAMPLES = [
    (
        "Compose a mail to Lars, subject Budget, saying the numbers look fine to me, but don't send it yet",
        (
            'fill "To" with "Lars"\nfill "Subject" with "Budget"\n'
            'fill "Message" with "the numbers look fine to me"\nnever "send"'
        ),
    ),
    (
        "delete the newsletter and the message from the bank",
        'do "delete" to "newsletter"\ndo "delete" to "message from the bank"',
    ),
    (
        "open Notes and make a new note that says buy milk and eggs",
        'open "Notes"\ndo "new note"\nfill "note" with "buy milk and eggs"',
    ),
    (
        "switch off bluetooth and set the paper size to A4",
        'turn off "bluetooth"\nchoose "A4" for "paper size"',
    ),
    (
        "look up cheap flights to Rome on google.com",
        'open "google.com"\nsearch "cheap flights to Rome"',
    ),
    (
        "go to the downloads folder and open the tax report without deleting anything",
        'go to "downloads"\ndo "open" to "tax report"\nnever "delete"',
    ),
    (
        "message Priya I'm running ten minutes late",
        'go to "Priya"\nfill "Message" with "I\'m running ten minutes late"\ndo "send"',
    ),
    (
        "reply to Sven that I agree with the plan",
        'do "reply" to "Sven"\nfill "Message" with "I agree with the plan"',
    ),
    (
        "pin the chat with the landlord and rename the holiday album to summer trip",
        (
            'do "pin" to "chat with the landlord"\ndo "rename" to "holiday album"\n'
            'fill "name" with "summer trip"'
        ),
    ),
    ("create a folder called Taxes", 'do "new folder"\nfill "name" with "Taxes"'),
    (
        "add a lamp and two mugs to my cart",
        ('do "add to cart" to "lamp"\ndo "add to cart" to "mug"\ndo "add to cart" to "mug"'),
    ),
    (
        "register me for the workshop as Kim Berg, 4 Hill Road, morning session, but don't pay",
        (
            'go to "workshop"\nfill "name" with "Kim Berg"\nfill "address" with "4 Hill Road"\n'
            'choose "morning" for "session"\nnever "pay"'
        ),
    ),
    (
        "group these by colour and give the first draft a new name, Harbour",
        ('do "group by colour"\ndo "rename" to "first draft"\nfill "name" with "Harbour"'),
    ),
    ("open a new window and find the river photos", 'do "new window"\nsearch "river photos"'),
    (
        "mark the package email as unread then hit escape",
        'do "mark as unread" to "package email"\npress "escape"',
    ),
    ("tick off the dentist one", 'do "tick" to "dentist one"'),
    ("make the font small, no wait, medium", 'choose "medium" for "font"'),
    (
        "the plumber moved, it's 9 Mill Lane now, change it",
        'go to "plumber"\nfill "address" with "9 Mill Lane"',
    ),
    (
        "put call the bank on my work list",
        'go to "work"\nfill "new item" with "call the bank"\ndo "add"',
    ),
    (
        "book a haircut for Friday at 2",
        'do "new event"\nfill "title" with "haircut"\nfill "date" with "Friday"\nfill "time" with "2"',
    ),
    ("just the unread ones please", 'choose "unread" for "show"'),
    (
        "star everything from Bo except the invoice",
        'do "star" to "everything from Bo"\nnever "star" to "invoice"',
    ),
]
# With RESTATE the model first says in plain words what is meant. That line only helps the model:
# it is thrown away, and nothing in it counts as said by the user.
RESTATE = True
MEANS = {
    "tick off the dentist one": "Tick the dentist one.",
    "make the font small, no wait, medium": "Set the font to medium.",
    "the plumber moved, it's 9 Mill Lane now, change it": (
        "Change the plumber's address to 9 Mill Lane."
    ),
    "put call the bank on my work list": "Add 'call the bank' to the work list.",
    "book a haircut for Friday at 2": "Make a new event, haircut, on Friday at 2.",
    "just the unread ones please": "Show only the unread ones.",
    "star everything from Bo except the invoice": "Star all from Bo, but not the invoice.",
}

# What the user rules out: a cue, and everything up to the end of that clause.
FORBIDDING = re.compile(
    r"\b(?:(?:do|does|must|should|can|could|would|will|wo|ca) ?n[o']?t|don'?t|never|without|avoid"
    r"|not to|neither|nor|refrain from|hold off on|instead of|rather than|skip(?= \w+ing\b)"
    r"|from being|under no circumstances|no need (?:to|for)|(?:no|(?<!why )not)(?= (?:\w+ing"
    r"|archive|delete|remove|erase|send|post|pay|buy|move|save|share|trash)\b))\b",
    re.IGNORECASE,
)
# "Deleting it is not allowed": the prohibition follows what it is about.
FORBIDDEN_AFTER = re.compile(
    r"([^,.;:!?]*?)\b(?:is|are) (?:not (?:allowed|permitted|ok(?:ay)?|wanted)|forbidden|prohibited"
    r"|off limits)\b",
    re.IGNORECASE,
)
CLAUSE_END = re.compile(
    r"[.;!?:](?=\s|$)|\b(?:but|just|only|then|though|although|so|because|please)\b", re.IGNORECASE
)
# "or" and "nor" carry a prohibition on; "and" does while the first verb still waits for its object.
LINK = re.compile(r"\s*(,\s*(?:and|or|nor)\b|,|\b(?:and|or|nor)\b)\s*", re.IGNORECASE)
COUNT = re.compile(r"\b(two|three|four|five|twice|both|times|[2-9])\b", re.IGNORECASE)
# "a note titled with the subject of that email" names a text without saying it.
REFERENCE = re.compile(
    r"(?:the )?(?:subject|title|name|sender|date|contents?|text|body|address"
    r"|number|link|price|total)s? (?:of|from) ",
    re.IGNORECASE,
)
PROMPTING = {"forget", "hesitate", "fail"}  # "don't forget to send it" asks for it
LIGHT = {"place", "make", "do", "turn", "press", "click", "hit", "complete", "finish"}
PRONOUNS = {"him", "her", "them", "someone"}

# Grounding: which of the user's words justify a verb in the plan, besides the verb itself and the
# synonyms in match.py. One way only: "show" justifies "open", not the other way round.
SAID_AS = {
    verb: frozenset(said.split())
    for verb, said in {
        "delete": "wipe",
        "duplicate": "copy clone",
        "update": "change new correct edit set fix",
        "change": "update edit set switch make new correct",
        "edit": "change update fix correct",
        "open": "show view read see display visit launch start select click tap press choose pick"
        " hit check look get go bring pull find",
        "search": "find look google locate",
        "new": "compose create write add make start draft put schedule book register jot note",
        "add": "put include get stick throw drop pop",
        "compose": "new create write draft email message mail",
        "reply": "respond answer tell",
        "rename": "name call title retitle",
        "save": "keep store",
        "close": "shut exit",
        "quit": "close",
        "move": "put drag file",
        "play": "listen watch resume start",
        "pause": "stop hold",
        "stop": "pause end",
        "cancel": "abort stop",
        "copy": "duplicate",
        "refresh": "reload update",
        "reload": "refresh update",
        "sort": "order arrange organize organise",
        "mark": "set flag make",
        "sign": "log",
        "unfollow": "stop",
    }.items()
}
# "Put a dentist appointment in" asks for something new; the app decides that it's called an "event".
CREATING = {"new", "create", "compose"}
ALL_SAID = re.compile(r"\b(all|every\w*|entire|whole|both|empty|clear|wipe|purge|\d+)\b", re.IGNORECASE)
# Words inside a verb that carry no meaning of their own.
SMALL = {"a", "an", "the", "as", "to", "all", "it", "by", "in", "on", "of", "for", "up", "out", "off"}
SAME_THING = [{"trash", "bin"}, {"inbox", "mail", "email"}, {"all", "everything"}]
REPHRASED = [
    (r"\bremind (?:me|us)\b", "new reminder reminders"),
    (r"\b(?:bigger|larger)\b", "zoom in"),
    (r"\bsmaller\b", "zoom out"),
    (r"\bwrite back\b|\bget back to\b", "reply"),
    (r"\b(?:sign|log) (?:me|us) (?:out|off)\b", "logout"),
    (r"\b(?:move|put|throw|send|toss|drop|chuck)\b(?=.*\b(?:in|into|to)(?: the| my)? (?:bin|trash)\b)",
     "delete"),
    (r"\b(?:take|cross|strike)\b(?=.+\b(?:out of|off) (?:the|my|our|this|that)\b)", "delete"),
    (r"\b(?:a|another) (?:\w+ )?copy\b", "duplicate"),
]
# "A bag of rice" is on the shelf as "Rice".
MEASURE = re.compile(
    r"^(?:\w+ )?(?:bag|box|pack|packet|bottle|carton|jar|tin|can|pair|piece|loaf|cup)(?:s|es)? of ",
    re.IGNORECASE,
)
A_COPY = re.compile(r"\b(?:a|another) (?:\w+ )?copy\b", re.IGNORECASE)
SEARCHING = {"search", "find", "look", "lookup", "google", "locate", "where", "filter"}
ASKING = {"what", "whats", "who", "whos", "how", "when", "which", "why"}
SORTING = re.compile(
    r"\b(sort|group|arrange)\b[^,.;]*? by ([\w' -]+?)(?=\s*(?:$|[,.;!?]|\b(?:and|then|but|please)\b))",
    re.IGNORECASE,
)
# "Move the report to the work folder": the place belongs to the command.
MOVING = re.compile(
    r"\b(?:move|transfer|shift|put|switch) (?P<item>.+?) (?:over |across |back )?(?:to|into|onto|in) "
    r"(?:the |my )?(?P<place>[^,.;]+?)(?=\s*(?:$|[,.;]|\b(?:and|then|but|please)\b))",
    re.IGNORECASE,
)
# "Add to Bo's notes that ...": what is there stays.
ADDING_TO = re.compile(
    r"\b(?:add|append|put|write)\b(?P<first>.*?)\b(?:to|in|on|under) (?:the |my )?"
    r"(?P<owner>[\w-]+(?: [\w-]+)?)['’]s (?P<field>\w+)",
    re.IGNORECASE,
)
# "Stick call the bank on my work list": something new, in the user's own words, and where it goes.
NEW_ENTRY = re.compile(
    r"\b(?:add|put|stick|pop|throw|jot|write|note)(?: down)? (?P<text>.+?) (?:to|on|onto|in|into) "
    r"(?:the |my )(?P<place>[\w' -]+?)(?=\s*(?:$|[,.;!?]|\b(?:and|then|but|please)\b))",
    re.IGNORECASE,
)
ALL_OF_THEM = re.compile(r"\b(?:every(?:thing|one)|all (?:of|the|my|those|these)(?! way\b))\b", re.IGNORECASE)
CHANGING = {"update", "change", "correct", "edit", "amend", "fix", "add", "move", "replace"}
VIEWING = {"show", "view", "filter"}
# "tell Bo", "message Priya": asking to send, unlike "the message from Bo".
TELLING = re.compile(
    r"(?:^|[,.;]|\b(?:and|then|please|you|to)\b)\s*(?:tell|message|text|email|mail|ping|dm)\b"
    r"|\blet \w+ know\b",
    re.IGNORECASE,
)
# Who is written to. Speech recognition capitalises names.
ADDRESSEE = re.compile(r"\b(?i:tell|message|text|email|mail|ping|dm) ([A-Z][\w-]+)")
# Phrases that ask for a shortcut without naming its keys.
SHORTCUT_PHRASES = [
    (r"copy", "cmd+c ctrl+c"),
    (r"paste", "cmd+v ctrl+v"),
    (r"cut", "cmd+x ctrl+x"),
    (r"undo", "cmd+z ctrl+z"),
    (r"redo", "shift+cmd+z ctrl+shift+z ctrl+y"),
    (r"select (?:all|everything)", "cmd+a ctrl+a"),
    (r"save", "cmd+s ctrl+s"),
    (r"print", "cmd+p ctrl+p"),
    (r"(?:find|search)", "cmd+f ctrl+f"),
    (r"new tab", "cmd+t ctrl+t"),
    (r"new (?:window|document|note|file)", "cmd+n ctrl+n"),
    (r"close", "cmd+w ctrl+w"),
    (r"quit", "cmd+q ctrl+q"),
    (r"(?:reload|refresh)", "cmd+r ctrl+r"),
    (r"zoom in", "cmd+= ctrl+="),
    (r"zoom out", "cmd+- ctrl+-"),
]
# A key with an everyday name counts only when the user says to press it.
KEY_CUE = re.compile(
    r"(?:\b(?:press|hit|push|tap|type)\b(?:\s+(?:the|on|and|then|twice|tab|enter|return|escape|space))*"
    r"|\bkey)\s*$"
)
ON_CUES = {"on", "enable", "check", "tick", "activate"}
OFF_CUES = {"off", "disable", "uncheck", "untick", "deactivate", "mute", "silence", "stop", "kill",
            "no", "without"}
SET_CUES = {"toggle", "set", "make", "use", "want", "need", "put", "switch", "turn", "keep", "get",
            "give", "start", "have", "change", "choose", "pick", "select"}
NEVER_CUE = re.compile(
    r"\b(?:not|no|never|without|avoid|except|leave|nothing|none|nor|neither|skip|instead|rather"
    r"|refrain|hold off|cannot|unless|only)\b|n['’]t\b",
    re.IGNORECASE,
)
NOT_VERBS = {
    "worry",
    "know",
    "think",
    "have",
    "need",
    "a",
    "the",
    "any",
    "my",
    "want",
    "forget",
    "be",
    "it",
    "you",
    "i",
}


class NotAsked(ValueError):
    """The plan has a step that doesn't come from the user's words."""

    def __init__(self, step: Step) -> None:
        super().__init__(f"I planned to {step.plain}, which you didn't ask for.")
        self.step = step


def translate(
    request: str, model: Completer, obs: Observation | None = None
) -> tuple[list[Step], str]:
    """The steps and the raw answer. ValueError when the request can't be turned into steps."""
    raw = _ask(prompt(request), model)
    try:
        return finish(request, _steps(raw), obs), raw
    except NotAsked as e:
        again = _ask(
            f"{prompt(request)}\nThe user did not ask for: {e.step}. Use only the user's own words.",
            model,
        )
        try:
            return finish(request, _steps(again), obs), f"{raw}\n---\n{again}"
        except ValueError:
            raise e from None


def _ask(question: str, model: Completer) -> str:
    return model.complete(SYSTEM, question, RESTATING if RESTATE else GRAMMAR, max_tokens=500)


def _steps(raw: str) -> list[Step]:
    first, _, rest = raw.partition("\n")
    return parse(rest if first.startswith("Means:") else raw)


# In the system message, because the server can only reuse the prompt up to the last user message.
SYSTEM += "\n\nExamples:\n\n" + "\n\n".join(
    f"Request: {q}\n"
    + (f"Means: {MEANS.get(q, q[0].upper() + q[1:] + '.')}\n" if RESTATE else "")
    + a
    for q, a in EXAMPLES
)
RESTATING = GRAMMAR.replace("root ::= step", 'root ::= "Means: " [^\\n]{1,240} "\\n" step', 1)


def prompt(request: str) -> str:
    """Without what is on screen: given the names of controls, the model made steps out of them, and
    names could be written to mislead it. Matching names is up to `_on_screen` and the loop."""
    return f"Request: {' '.join(request.split())}"


def finish(request: str, steps: list[Step], obs: Observation | None = None) -> list[Step]:
    """Corrects what code can check: copied text, real shortcuts, addresses, prohibitions."""
    steps = [_users_spelling(s, request) for s in steps]
    steps = _adding(_moving(_sorting(steps, request), request), request)
    if obs is not None and not any(s.kind == OPEN and not _on_tab(s, obs) for s in steps):
        steps = _new_entry(steps, request, obs)
        steps = [_on_screen(s, steps, request, obs) for s in steps]
    fixed: list[Step] = []
    dropped: list[Step] = []  # additions nobody asked for
    counted = bool(COUNT.search(request))
    # Without the text to be typed, which asks for nothing, and without what is ruled out.
    asked = prohibitions(_without_dictation(request, steps))[0]
    for step in steps:
        if step.kind in (FILL, SEARCH):
            text, quoted = verbatim(step.text, request)
            if not quoted and step.kind == FILL and not _mentioned(step.target, request):
                continue  # neither the field nor the text comes from the user
            step = replace(step, text=text, quoted=quoted)
        elif step.kind == SCROLL and "scroll" not in words(request):
            continue
        elif step.kind == TOGGLE and (verb := _marking_verb(request)) and not _is_switch(step, obs):
            step = Step(DO, step.target, verb)
        elif step.kind == PRESS:
            try:
                step = Step(PRESS, combo(step.target))
            except ValueError:
                step = Step(DO, text=step.target)  # "press Save" is a button, not a key
        elif step.kind == CHOOSE and words(step.text)[:1] in (["sort"], ["group"], ["show"]):
            step = Step(DO, text=step.text)  # the option is a command by itself
        elif step.kind == GO and _is_address(step.target):
            step = Step(OPEN, step.target)
        elif step.kind == OPEN and words(step.target)[:1] in (["new"], ["compose"]):
            step = Step(DO, text=step.target)
        elif step.kind == OPEN and not _mentioned(step.target, request):
            continue  # an app the model thought would be useful
        elif step.kind == DO and step.target and words(step.text) in (["search"], ["find"]):
            text, quoted = verbatim(step.target, request)
            step = Step(SEARCH, text=text, quoted=quoted)
        elif step.kind == DO and (_only_drafting(step, asked) or _uninvited(step, asked)):
            dropped.append(step)
            continue
        elif step.kind == DO and THIS_ONE & set(words(step.target)) and not _says_which(step):
            step = replace(step, target="")  # "archive this email": whatever is selected
        elif step.kind == DO and not step.target and (whole := _split_item(step, asked)):
            step = whole
        elif step.kind == DO and words(step.text) == ["copy"] and A_COPY.search(request):
            step = replace(step, text="duplicate")  # another one, not something to paste
        elif step.kind == DO and " > " in step.text and not step.target:
            step = Step(MENU, path=tuple(p.strip() for p in step.text.split(">")))
        if step not in fixed or (step.kind == DO and counted):
            fixed.append(step)
    spoken, prohibited = prohibitions(_without_dictation(request, fixed))
    if not prohibited and not NEVER_CUE.search(request):
        # The model made a prohibition up, unless it names something the user said and no step does.
        fixed = [s for s in fixed if s.kind != NEVER or _meant_as_never(s, fixed, spoken)]
    for verb, rest in prohibited:
        if not any(s.kind == NEVER and any(alike(verb, w) for w in words(s.text)) for s in fixed):
            if re.sub(r"ing$", "", verb) in LIGHT:  # "place" says little without "order"
                verb = " ".join([verb, *(w for w in words(rest) if w not in GENERIC)][:3])
            fixed.append(Step(NEVER, text=verb))
    if any(s.kind == FILL and REFERENCE.match(s.text) for s in fixed):
        raise ValueError("I can't copy text from one place to another yet.")
    steps = [s for s in fixed if s.kind != NEVER]
    # Running the rest without it could do harm too, so one such step stops the whole request.
    if invented := next(
        (s for s in steps or dropped if not _grounded(s, request, spoken)), None
    ):
        raise NotAsked(invented)
    if not steps:
        raise ValueError("I could not turn that into something to do.")
    marks = [s for s in steps if s.kind == DO and s.target]
    if marks and ALL_OF_THEM.search(spoken) and not any(
        ALL_SAID.search(f"{s.text} {s.target} {s.path}") for s in steps
    ):
        if len(marks) > 1 or mark_asked(marks[0].text) is None:
            raise ValueError("You asked for all of them, and I would have done only a part.")
        everything = replace(marks[0], target=f"all {marks[0].target}")
        fixed = [everything if s is marks[0] else s for s in fixed]
    return fixed


# -- bringing the plan closer to the request and the screen --------------------------------------


def _users_spelling(step: Step, request: str) -> Step:
    """Small models misspell now and then ("descalced"). The user's own word takes its place."""
    if step.kind not in (TOGGLE, CHOOSE, DO, GO, NEVER):
        return step
    said = _said(request)

    def own(m: re.Match) -> str:
        word = m[0]
        if len(word) < 5 or not word.isalpha() or _present(word.casefold(), said):
            return word
        near = [
            w for w in said
            if w[0] == word[0].casefold() and SequenceMatcher(None, w, word.casefold()).ratio() > 0.85
        ]
        return near[0] if len(near) == 1 else word

    text = re.sub(r"\w+", own, step.text) if step.kind == CHOOSE else step.text
    target = re.sub(r"\w+", own, step.target)
    if step.kind == DO:
        target = MEASURE.sub("", target) or target
    return replace(step, target=target, text=text)


def _sorting(steps: list[Step], request: str) -> list[Step]:
    """ "Sort my files by size" is one command, "sort by size"."""
    said = SORTING.search(request)
    at = [i for i, s in enumerate(steps) if said and words(said[1])[0] in words(str(s))]
    if not at:
        return steps
    whole = Step(DO, text=f"{said[1]} by {said[2]}")
    return [whole if i == at[0] else s for i, s in enumerate(steps) if i == at[0] or i not in at]


def _moving(steps: list[Step], request: str) -> list[Step]:
    """One step for "move X to Y", which the model likes to spread over several."""
    said = MOVING.search(request)
    at = next(
        (i for i, s in enumerate(steps) if s.kind == DO and s.target
         and words(s.text)[:1] in (["move"], ["transfer"], ["shift"])),
        None,
    )
    if said is None or at is None or coverage(steps[at].target, said["item"]) < 1:
        return steps
    place = set(key_words(said["place"]))
    whole = replace(steps[at], text=f"move to {said['place']}")

    def part(s: Step) -> bool:
        what = set(key_words(s.target if s.kind == GO else s.text))
        return s.kind in (GO, CHOOSE, FILL, SEARCH) and what <= place

    return [whole if i == at else s for i, s in enumerate(steps) if i == at or not part(s)]


def _adding(steps: list[Step], request: str) -> list[Step]:
    """ "Add to Bo's notes that he moved" opens Bo, adds to the notes and makes no new note."""
    if (said := ADDING_TO.search(request)) is None:
        return steps
    fills = [s for s in steps if s.kind == FILL and any(alike(said["field"], w) for w in words(s.target))]
    if not fills:
        return steps
    kept = [
        replace(s, target=said["field"], add=True) if s in fills else s
        for s in steps
        if not (s.kind == DO and not s.target and words(s.text)[:1] in (["new"], ["add"], ["create"]))
    ]
    owner = said["owner"]
    if not any(coverage(owner, f"{s.target} {s.text}") for s in kept if s.kind in (GO, DO, SEARCH)):
        kept.insert(0, Step(GO, owner))
    return kept


def _new_entry(steps: list[Step], request: str, obs: Observation) -> list[Step]:
    """ "Add buy milk to my errands" planned as a command on an item called "buy milk". There is no
    such item, so it is one to be written: go to the errands, type it, add it."""
    said = NEW_ENTRY.search(prohibitions(request)[0])
    if said is None or any(s.kind == FILL for s in steps):
        return steps
    text = said["text"]
    shown = [e for e in obs.elements if e.role != "tab" and coverage(text, f"{e.name} {e.context}") == 1]
    out: list[Step] = []
    for s in steps:
        adds = s.kind == DO and s.target and words(s.text)[:1] == ["add"] and mark_asked(s.text) is None
        if not adds or shown or coverage(text, s.target) < 1:
            out.append(s)
            continue
        if not any(o.kind == GO and coverage(said["place"], o.target) for o in out):
            out.append(Step(GO, said["place"]))
        out += [Step(FILL, "new item", text), Step(DO, text="add")]
    return out


def _on_screen(step: Step, steps: list[Step], request: str, obs: Observation) -> Step:
    """The step in terms of the control that the user's words name, when exactly one does."""
    if (place := _on_tab(step, obs)) and not (step.kind == SEARCH and _searching(request)):
        pressed = place.checked is not None and place.context
        return Step(CHOOSE, place.context, place.name) if pressed else Step(GO, place.name)
    if step.kind == TOGGLE:
        found = toggle_elements(step.target, obs)
        rows = [e for e in items_named(step.target, obs) if e.role == "row"]
        about_item = len(found) != 1 and rows and _says_finished(request)
        return Step(DO, step.target, "tick" if step.on else "untick") if about_item else step
    if step.kind == DO and step.target and (mark := mark_asked(step.text)):
        rows = [e for e in items_named(step.target, obs) if e.role == "row"]
        return Step(TOGGLE, step.target, on=mark[1]) if not rows and _is_switch(step, obs) else step
    if step.kind in (CHOOSE, SEARCH) or (step.kind == DO and not step.target):
        return _as_switch(step, request, obs) or step
    if step.kind == FILL and step.target.casefold() == "to":
        return _to_person(step, steps, obs) or step
    return step


def _on_tab(step: Step, obs: Observation) -> Element | None:
    """A tab, folder or filter with the name that a step wants to open or look for."""
    name = step.text if step.kind == SEARCH else step.target
    found = [
        e for e in obs.elements
        if e.enabled
        and (is_place(e) or (e.checked is not None and own_row(e, obs) is None))
        and same_name(name, e.name)
    ]
    return found[0] if step.kind in (OPEN, SEARCH) and len(found) == 1 else None


def _is_switch(step: Step, obs: Observation | None) -> bool:
    return obs is not None and len(toggle_elements(step.target, obs)) == 1


def _as_switch(step: Step, request: str, obs: Observation) -> Step | None:
    """ "Make it start when I log in" is the switch "Start at login": the user said every word of its
    name, and the step is about it too."""
    if step.kind == CHOOSE and any(
        e.role in {"combobox", "radio", "slider"} and coverage(step.target, f"{e.name} {e.context}")
        for e in obs.elements
    ):
        return None
    spoken, prohibited = prohibitions(request)
    fits = [
        e for e in obs.elements
        if e.checked is not None
        and e.role != "radio"
        and own_row(e, obs) is None
        and len(key_words(e.name)) > 1
        and _named(e.name, spoken)
        and coverage(e.name, f"{step.text} {step.target}") >= 0.5
    ]
    if len(fits) != 1 or prohibited:
        return None
    return Step(TOGGLE, fits[0].name, on=not OFF_CUES & set(words(spoken)))


def _to_person(step: Step, steps: list[Step], obs: Observation) -> Step | None:
    """Where there is no message to address, writing to somebody starts with opening them."""
    addressed = any(s.kind == FILL and "subject" in words(s.target) for s in steps)
    writes = any(
        e.editable and {"to", "recipient"} & set(words(e.name))
        or words(e.name)[:1] in (["new"], ["compose"], ["write"], ["reply"])
        for e in obs.elements
    )
    people = [e for e in obs.elements if e.role == "row" and fit(step.text, e.name) == START]
    return Step(GO, step.text) if len(people) == 1 and not addressed and not writes else None


def _says_finished(request: str) -> bool:
    return bool({w.removeprefix("un") for w in words(request)} & (FINISHED | {"ticked"}))


def _searching(request: str) -> bool:
    said = words(request)
    return bool(SEARCHING & set(said)) or said[:1] != [] and said[0] in ASKING


def changes_something(request: str) -> bool:
    """ "Marcus has a new number, update it": the form it is typed into has to be saved."""
    return bool(CHANGING & set(words(prohibitions(request)[0])))


# -- what the user ruled out ---------------------------------------------------------------------


def prohibitions(request: str) -> tuple[str, list[tuple[str, str]]]:
    """The request without what it rules out, and each verb that is ruled out with the words after
    it. Forbidden words must never count as asking for something."""
    request = FORBIDDEN_AFTER.sub(r"never \1", request.replace("’", "'"))
    kept, found, at = "", [], 0
    while m := FORBIDDING.search(request, at):
        kept += request[at : m.start()]
        clause, verbs = _forbidden_clause(request[m.end() :])
        if words(clause)[:1] and words(clause)[0] in PROMPTING:
            kept += clause
        found += verbs
        at = m.end() + len(clause)
    return kept + request[at:], found


def _forbidden_clause(text: str) -> tuple[str, list[tuple[str, str]]]:
    """How much of `text`, which follows a "don't", is still ruled out, and its verbs."""
    end = CLAUSE_END.search(text)
    text = text[: end.start()] if end else text
    verbs: list[tuple[str, str]] = []
    at, object_named = 0, False
    while True:
        link = LINK.search(text, at)
        part = text[at : link.start()] if link else text[at:]
        said = [w for w in words(part) if w not in FILLERS]
        if said and said[0] in PROMPTING and not verbs:
            return text, []
        if said and (not object_named or _is_verb(said[0])) and said[0] not in NOT_VERBS:
            verbs.append((said[0], " ".join(said[1:5])))
        elif said and said[0] in NOT_VERBS:  # "I don't want you to delete it"
            verbs += [(w, "") for w in said if _is_verb(w)]
        object_named |= len(said) > 1
        if link is None:
            return text, verbs
        joined = words(link[1])[-1:]
        goes_on = joined in (["or"], ["nor"])
        if not joined:  # a comma: "delete, archive or move it", but "send it, close the window"
            more = "or|nor" if object_named else "or|nor|and"
            goes_on = bool(re.search(rf"\b(?:{more})\b", text[link.end() :]))
        if joined == ["and"]:
            after = words(text[link.end() :])[:1]
            # "don't open it and delete it" can be read both ways; then nothing is taken as asked.
            goes_on = not object_named or bool(after) and _is_verb(after[0]) and not harmless(after[0])
        if not goes_on:
            return text[: link.start()], verbs
        at = link.end()


def _is_verb(word: str) -> bool:
    return word.endswith("ing") or any(alike(word, v) for v in COMMANDS)


FILLERS = {"ever", "actually", "yet", "even", "to", "be", "you", "dare", "either",
           "no", "not", "dont", "do", "never", "nor", "neither", "without"}
COMMANDS = {
    *RISKY, *COMMITTING, *HARMLESS_FIRST, *TOGGLING, *SAID_AS,
    *("archive", "move", "share", "print", "export", "close", "call", "block", "leave", "mark"),
    *("change", "type", "write", "press", "click", "turn", "switch", "go", "junk", "save", "clear"),
}


def unclear(step: Step) -> str:
    """The pronoun a step hinges on, when the request never says who or what is meant."""
    who = step.target if step.kind != FILL else step.text if step.target.casefold() == "to" else ""
    return next((w for w in words(who) if w in PRONOUNS), "")


def addressee(request: str) -> str:
    """Anna, in "message Anna that I'm late"."""
    who = ADDRESSEE.search(request)
    return who[1] if who else ""


THIS_ONE = {"this", "selected", "current"}


def _says_which(step: Step) -> set[str]:
    return set(words(step.target)) - GENERIC - THIS_ONE


def _split_item(step: Step, asked: str) -> Step | None:
    """ "archive invoice" from "archive the invoice" is about an item, not a command by that name."""
    verb, *rest = words(step.text) or [""]
    said = re.search(
        rf"\b{re.escape(verb)}\s+(?:the|my|that|this)\s+(?=.*\b{re.escape(' '.join(rest))})",
        asked,
        re.IGNORECASE,
    )
    about_one = verb in {*TOGGLING, *RISKY, "archive", "move", "mute", "junk", "mark"}
    if not rest or not said or not about_one or is_bulk(step.text) or set(rest) <= GENERIC:
        return None
    return Step(DO, " ".join(rest), verb)


def _marking_verb(request: str) -> str:
    """ "mute the Book Club chat" is about that chat, not about a switch called Book Club."""
    said = words(request)
    if (
        said
        and said[0] in {"pause", "play", "resume", "skip", "stop"}
        and not {"playing", "sharing", "using"} & set(said)
    ):
        return said[0]
    verbs = [w for w in said if w.removeprefix("un") in TOGGLING - {"enable", "check", "tick"}]
    switch = {"turn", "switch", "on", "off", "enable", "disable", "stop", "check", "tick"}
    return verbs[0] if verbs and not switch & set(said) else ""


def _uninvited(step: Step, request: str) -> bool:
    """An irreversible command the user never mentioned."""
    risky = [w for w in words(step.text) if w in RISKY - {"send"}]
    return bool(risky) and not any(_verb_said(r, request) for r in risky)


def _only_drafting(step: Step, request: str) -> bool:
    said = words(request)
    sends = any(alike("send", w) for w in words(step.text))
    asked = any(alike("send", w) for w in said) or {"tell", "text", "message", "email"} & set(said)
    return sends and (
        not asked
        or said[0] in {"reply", "write", "draft", "compose"}
        and not any(alike("send", w) for w in said)
    )


def _mentioned(target: str, request: str) -> bool:
    said = _rephrased(request).casefold()
    return (
        target.casefold() in said
        or " dot " in said
        or any(w in words(said) for w in words(target) if w not in GENERIC and w != "app")
    )


def _grounded(step: Step, request: str, spoken: str) -> bool:
    """Whether the user's own words ask for this step. `spoken` is the request without the text
    to be typed, which is content and asks for nothing."""
    match step.kind:
        case "press":
            return _keys_said(step.target, spoken)
        case "toggle":
            return _named(step.target, request) and _state_said(step, spoken)
        case "choose":
            said = _said(request)
            # "express" is enough for "Express delivery" when the setting is Delivery.
            own = [w for w in words(step.text) if w not in words(step.target)]
            options = [" ".join(own) or step.text]
            options += [k for k, v in AUTONYMS.items() if v == step.text]
            return any(_named(o, request) for o in options) and (
                _named(step.target, request)
                or bool(SET_CUES & said)
                or bool(VIEWING & set(words(step.target)) and {"just", "only", "see"} & said)
            )
        case "do":
            if wants_all(step) and not ALL_SAID.search(spoken):
                return False
            if not _command_said(step, spoken):
                return False
            return not step.target or _named(step.target, request)
        case "search":
            return _searching(request)
        case "menu":
            return _verb_said(step.path[-1].rstrip(".…"), spoken)
        case "go":
            return _named(step.target, request)
        case "open":
            return not _is_address(step.target) or _address_said(step.target, request)
        case "scroll":
            other = "up" if step.target == "down" else "down"
            return step.target in words(spoken) or other not in words(spoken)
    return True  # typed text is matched against the request above, and asked about if it differs


def _said(text: str) -> set[str]:
    """The words of the request, also run together, so that "wi fi" finds "wifi"."""
    found = words(text)
    found += [f"{w}ly" if w != "day" else "daily" for e, w in pairwise(found)
              if e in ("every", "each") and w in ("day", "week", "month", "year")]
    return {"".join(found[i : i + n]) for n in (1, 2, 3) for i in range(len(found) - n + 1)}


def _rephrased(text: str) -> str:
    for pattern, meaning in REPHRASED:
        text = re.sub(pattern, f"{meaning} \\g<0>", text, flags=re.IGNORECASE)
    return text


def _present(word: str, said: set[str]) -> bool:
    also = next((g for g in SAME_THING if word in g), set())
    return any(alike(word, s) or s in also for s in said)


def _named(name: str, request: str) -> bool:
    """Every word that says which thing it is comes from the user."""
    said, wanted = _said(request), key_words(name)
    return bool(wanted) and ("".join(wanted) in said or all(_present(w, said) for w in wanted))


def _command_said(step: Step, spoken: str) -> bool:
    """For a mark also whether it should be set or taken away: "untick" never justifies "tick"."""
    mark = mark_asked(step.text) if step.target else None
    if mark is None:
        return _verb_said(step.text, spoken)
    name, on = mark
    said = _said(spoken)
    kin = FINISHED | {"check", "ticked", "cross"} if FINISHED & set(words(name)) else set()
    names = [w for w in said if w in kin or any(alike(w, n) for n in words(name))]
    against = [w for w in said if w.startswith("un") and (w[2:] in kin or alike(w[2:], name))]
    named = "|".join(map(re.escape, names)) or "(?!)"
    taken = re.search(
        rf"\b(?:remove|take|delete|drop|get)\b.+\b(?:from|out of|off)\b.*\b(?:{named})\b"
        rf"|\bnot (?:\w+ )?(?:{named})\b",
        spoken,
        re.IGNORECASE,
    )
    if on:
        return not against and not taken and (bool(names) or _verb_said(step.text, spoken))
    return bool(against or taken) or _verb_said(step.text, spoken)


def _verb_said(verb: str, spoken: str) -> bool:
    # "the trash" is a place, not a request to delete anything.
    wanted = [w for w in key_words(verb) if w not in SMALL] or words(verb)
    commands = _rephrased(spoken)
    if not {"trash", "bin"} & set(wanted):
        commands = re.sub(r"\b(?:the|my|a) (?:trash|bins?)\b", " ", commands, flags=re.IGNORECASE)
    said = _said(commands)
    if "".join(words(verb)) in said:
        return True
    if wanted == ["compose"] and TELLING.search(spoken):
        return True  # "email Anna that I'm late"
    if wanted[:1] and wanted[0] in CREATING and not RISKY & set(wanted):
        return bool(({"new", "create"} | SAID_AS["new"]) & said)
    return bool(wanted) and all(
        _present(w, said)
        or SAID_AS.get(w, frozenset()) & said
        or (w == "send" and TELLING.search(spoken))
        or (w.startswith("un") and w[2:] in said and {"remove", "stop"} & said)
        for w in wanted
    )


def _keys_said(keys: str, spoken: str) -> bool:
    """The keys themselves ("command shift n"), or a phrase that means them ("undo")."""
    text = " ".join(spoken.casefold().split())
    for pattern, shortcuts in SHORTCUT_PHRASES:
        # After "the" or "my" it is a thing ("the copy"), not something to do.
        if keys in shortcuts.split() and re.search(
            rf"(?<!\bthe )(?<!\bmy )(?<!\ba )\b{pattern}\b", text
        ):
            return True
    modifier = "|".join(MODIFIERS)
    text = re.sub(rf"\b({modifier})\s*(?:\+|\bplus\b|\band\b)\s*", r"\1 ", text)
    said = [t.strip(".,") or t for t in re.findall(r"[\w+\-=,./\[\]]+", text)]
    for start in range(len(said)):
        if start and said[start - 1] in MODIFIERS:
            continue  # "shift n" inside "command shift n" is another shortcut
        for end in range(start + 1, min(start + 6, len(said)) + 1):
            try:
                if combo(" ".join(said[start:end])) != keys:
                    continue
            except ValueError:
                continue
            if "+" in keys or KEY_CUE.search(" ".join(said[:start])) or said[end:][:1] == ["key"]:
                return True
    return False


def _state_said(step: Step, spoken: str) -> bool:
    """Whether the user asked for on (or off). The part that names the switch decides, if it can."""
    for text in [*re.split(r",|;|\b(?:and|then|but)\b", spoken), spoken]:
        if text is not spoken and not _named(step.target, text):
            continue
        said = set(words(text))
        wanted, other = (ON_CUES, OFF_CUES) if step.on else (OFF_CUES, ON_CUES)
        if said & (ON_CUES | OFF_CUES):
            return bool(said & wanted)
    return bool(SET_CUES & set(words(spoken))) and not set(words(spoken)) & other


def _address_said(target: str, request: str) -> bool:
    name = host(open_target(target)).removeprefix("www.")
    said = re.sub(r"\s+dot\s+", ".", request.casefold())
    if re.search(rf"(?<![\w.-])(?:www\.)?{re.escape(name)}(?![\w-]|\.\w)", said):
        return True
    if any(site == name and re.search(rf"\b{re.escape(k)}\b", said) for k, site in SITES.items()):
        return True
    # "open wikipedia": the name without its ending, when the user gave no other address.
    labels = name.split(".")[:-1]
    return not re.search(r"\w\.[a-z]{2,}\b", said) and all(_named(x, said) for x in labels)


def _meant_as_never(step: Step, steps: list[Step], spoken: str) -> bool:
    verb = words(step.text)[:1]
    return bool(verb) and _verb_said(step.text, spoken) and not any(
        s.kind == DO and any(alike(verb[0], w) for w in words(s.text)) for s in steps
    )


def _is_address(text: str) -> bool:
    try:
        return "://" in open_target(text)
    except ValueError:
        return False


def _without_dictation(request: str, steps: list[Step]) -> str:
    for step in steps:
        if step.kind in (FILL, SEARCH, CHOOSE) and len(step.text) > 2:
            said = rf"(?<!\w){re.escape(step.text)}(?!\w)"
            request = re.sub(said, " ", request, flags=re.IGNORECASE)
    return request


def verbatim(text: str, request: str) -> tuple[str, bool]:
    """The user's own wording of `text`, and whether it was found in the request."""
    pattern = r"\s+".join(map(re.escape, text.split()))
    if pattern and (m := re.search(rf"(?<!\w){pattern}(?!\w)", request, re.IGNORECASE)):
        return m[0], True
    # A small slip in copying: take the closest run of words the user really said.
    said, wanted = request.split(), text.split()
    best, score = "", 0.0
    for size in range(max(1, len(wanted) - 1), len(wanted) + 2):
        for i in range(len(said) - size + 1):
            span = " ".join(said[i : i + size])
            r = SequenceMatcher(None, span.casefold(), text.casefold()).ratio()
            if r > score:
                best, score = span, r
    if score >= 0.88:
        return best.strip(" ,;:"), True
    return text, False

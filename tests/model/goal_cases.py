"""Requests and the steps they should become. `held` cases were looked at once, at the end.

Each expected step is a tuple of words that must all occur in one line of the translation, in any
order of lines; `count` is the exact number of steps allowed (None: not checked).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class GoalCase:
    request: str
    lines: tuple[str, ...]  # regular expressions, each matching one whole step
    held: bool = False


C = GoalCase
CASES = [
    C("archive the invoice from Tom", (r'do "archive" to ".*invoice.*Tom.*"',)),
    C(
        "Write an email to Anna with the subject Dinner saying see you at seven, but don't send it",
        (
            r'fill "To" with "Anna"',
            r'fill "Subject" with "Dinner"',
            r'fill "Message" with "see you at seven"',
            r'never "send( it)?"',
        ),
    ),
    C("star the lunch email", (r'do "star" to ".*lunch.*"',)),
    C(
        "turn on dark mode and set the font size to large",
        (r'turn on "dark mode"', r'choose "large" for "font size"'),
    ),
    C("open safari and go to wikipedia.org", (r'open "safari"', r'open "wikipedia.org"')),
    C(
        "delete the gym email and the book club email",
        (r'do "delete" to ".*gym.*"', r'do "delete" to ".*book club.*"'),
    ),
    C("search for library", (r'search "library"',)),
    C(
        "reply to Oskar that Thursday at noon works for me",
        (
            r'do "reply" to ".*Oskar.*"',
            r'fill "(Message|reply)" with "Thursday at noon works for me"',
        ),
    ),
    C("turn off notifications", (r'turn off "notifications"',)),
    C("go to the trash folder", (r'go to "trash.*"',)),
    C(
        "open a new tab and search for train times to Turku",
        (r'do "(open )?(a )?new tab"', r'search "train times to Turku"'),
    ),
    C("scroll down", (r"scroll down",)),
    C(
        "save the document but don't close it",
        (r'do "save"( to ".*document")?', r'never "close"( to .*)?'),
    ),
    C(
        "send Maja a message saying the photos are lovely",
        (
            r'go to "Maja"|fill "To" with "Maja"',
            r'fill "Message" with "the photos are lovely"',
            r'do "send"',
        ),
    ),
    C("unstar the message from Ines", (r'do "unstar" to ".*Ines.*"',)),
    C(
        "rename the file draft to final version",
        (r'do "rename" to ".*draft.*"', r'fill ".*" with "final version"'),
    ),
    C("add milk to the shopping list", (r'(do "add.*" to "milk"|fill ".*" with "milk")',)),
    C("press command shift n", (r'press "shift\+cmd\+n"',)),
    C(
        "set the language to Finnish and restart nothing",
        (r'choose "Finnish" for "language"', r'never "restart.*"'),
    ),
    C(
        "fill in my name as Yusuf Demir and my city as Tampere",
        (r'fill "(my )?name" with "Yusuf Demir"', r'fill "(my )?city" with "Tampere"'),
    ),
    C(
        "find the boarding pass in downloads and open it",
        (r'(go to "downloads"|search "boarding pass")', r'do "open" to ".*boarding pass.*"'),
    ),
    C("mute the conversation with Book Club", (r'do "mute" to ".*Book Club.*"',)),
    C("start a timer for ten minutes", (r"(do|choose|fill) .*",)),
    # -- held out ----------------------------------------------------------------------------
    C(
        "email Priya that I'll be late, subject running late, and send it",
        (
            r'fill "To" with "Priya"',
            r'fill "Subject" with "running late"',
            r'fill "Message" with "I\'ll be late"',
            r'do "send"',
        ),
        True,
    ),
    C("flag the draft contract", (r'do "flag" to ".*contract.*"',), True),
    C("turn on wifi but leave bluetooth alone", (r'turn on "wifi"',), True),
    C(
        "go to example.com and search for blue shoes",
        (r'open "example.com"', r'search "blue shoes"'),
        True,
    ),
    C(
        "delete everything in the trash except the invoice",
        (r'(do "delete.*" to ".*"|do "empty.*".*)', r'never "delete" to ".*invoice.*"'),
        True,
    ),
    C(
        "open settings, go to appearance and choose the dark theme",
        (r'open "settings"', r'go to "appearance"', r'choose "dark" for "theme"'),
        True,
    ),
    C(
        "write a note saying call the dentist on Monday, don't share it",
        (r'fill ".*" with "call the dentist on Monday"', r'never "share.*"'),
        True,
    ),
    C("copy the address and hit tab", (r'do "copy" to ".*address.*"', r'press "tab"'), True),
    C(
        "move the photos from Maja to the archive",
        (r'do "(archive|move.*)" to ".*(photos|Maja).*"',),
        True,
    ),
    C("uncheck remember me and sign in", (r'turn off "remember me"', r'do "sign in"'), True),
    C(
        "look up the opening hours of the city library",
        (r'search ".*opening hours.*library"',),
        True,
    ),
]

"""One step, one screen, one right command. All of them need the model: code finds no unambiguous
control for these. `held` cases were looked at once, at the end."""

from __future__ import annotations

from dataclasses import dataclass

from openskydive.agent.steps import Step, parse
from openskydive.types import Element, Observation, Rect


def screen(app: str, text: str, dialog: str = "") -> Observation:
    """Lines of `role|name|flags|context`; flags: =value, on, off, sel, foc."""
    elements = []
    for i, line in enumerate(filter(None, map(str.strip, text.strip().splitlines())), 1):
        role, name, flags, context = [*line.split("|"), "", ""][:4]
        editable = role in ("textfield", "textarea")
        value = flags[1:] if flags.startswith("=") else "" if editable else None
        elements.append(
            Element(
                i,
                role,
                name,
                Rect(0, 30 * i, 300, 28),
                value=value,
                editable=editable,
                checked={"on": True, "off": False}.get(flags),
                selected=flags == "sel",
                focused=flags == "foc",
                context=context,
            )
        )
    return Observation(app, f"test.{app.lower()}", app, elements, "w", dialog=dialog)


@dataclass(frozen=True)
class DecideCase:
    request: str
    step: str
    obs: Observation
    right: tuple[str, ...]  # element names that are right, or "none"
    held: bool = False

    @property
    def parsed(self) -> Step:
        return parse(self.step)[0]


MAIL = screen(
    "Mail",
    """
button|New message||Toolbar
button|Archive||Toolbar
button|Junk||Toolbar
button|Reply||Toolbar
textfield|Search mail
row|Nordea, Your card statement|sel|Messages
row|Finnair, Your trip to Rome is confirmed||Messages
row|Mum, Sunday lunch||Messages
row|Elisa, Your bill for November||Messages
row|GitHub, New sign-in from Turku||Messages
""",
)
COMPOSE = screen(
    "Mail",
    """
button|New message||Toolbar
textfield|Recipients||Compose
textfield|Topic||Compose
textarea|Write something||Compose
button|Attach||Compose
""",
)
SETTINGS = screen(
    "Settings",
    """
button|General|sel|Pages
button|Display||Pages
button|Sound||Pages
button|Network||Pages
button|Accounts||Pages
textfield|Device name|=Laptop
combobox|Region|=Finland
""",
)
EDITOR = screen(
    "Editor",
    """
button|File||Bar
button|Insert||Bar
button|B||Bar
button|Undo||Bar
button|Share||Bar
textarea|Document|=Dear all
""",
)
CALENDAR = screen(
    "Calendar",
    """
button|Previous||Toolbar
button|Next||Toolbar
button|Today||Toolbar
button|+||Toolbar
button|Day||Toolbar
button|Week|sel|Toolbar
button|Month||Toolbar
row|Dentist, 9:00||Monday
row|Stand-up, 10:00||Tuesday
""",
)
UPDATE = screen(
    "Mail",
    """
text|A new version is ready||Software update
button|Install now||Software update
button|Remind me later||Software update
""",
    dialog="Software update",
)
SHOP = screen(
    "Shop",
    """
textfield|Search
button|Basket (0)
row|Blue kettle||Products
button|Add||Blue kettle
row|Green teapot||Products
button|Add||Green teapot
row|Bread knife||Products
button|Add||Bread knife
link|Delivery information
link|Contact us
""",
)
PROFILE = screen(
    "Site",
    """
textfield|Given name||Profile
textfield|Family name||Profile
textfield|Phone||Profile
textfield|Street and number||Profile
textfield|Postcode||Profile
checkbox|Send me offers|on|Profile
checkbox|Show my profile publicly|off|Profile
button|Save changes||Profile
""",
)

C = DecideCase
CASES = [
    C(
        "archive the plane ticket email",
        'do "archive" to "plane ticket email"',
        MAIL,
        ("Finnair, Your trip to Rome is confirmed",),
    ),
    C(
        "move the phone bill to the archive",
        'do "archive" to "phone bill"',
        MAIL,
        ("Elisa, Your bill for November",),
    ),
    C("write to Mum", 'fill "To" with "Mum"', MAIL, ("New message",)),
    C("write to Mum about lunch", 'fill "To" with "Mum"', COMPOSE, ("Recipients",)),
    C("subject lunch", 'fill "Subject" with "lunch"', COMPOSE, ("Topic",)),
    C("say see you there", 'fill "Message" with "see you there"', COMPOSE, ("Write something",)),
    C("make the screen brighter", 'turn on "night light"', SETTINGS, ("Display",)),
    C("turn off the wifi", 'turn off "wifi"', SETTINGS, ("Network",)),
    C("add an event", 'do "new event"', CALENDAR, ("+",)),
    C("show the whole month", 'go to "month view"', CALENDAR, ("Month",)),
    C("archive the bill", 'do "archive" to "bill"', UPDATE, ("Remind me later",)),
    C("put a kettle in my cart", 'do "add to cart" to "kettle"', SHOP, ("Add",)),
    C("my surname is Demir", 'fill "surname" with "Demir"', PROFILE, ("Family name",)),
    C("no marketing emails please", 'turn off "marketing emails"', PROFILE, ("Send me offers",)),
    # -- held out ----------------------------------------------------------------------------
    C(
        "archive the security alert",
        'do "archive" to "security alert"',
        MAIL,
        ("GitHub, New sign-in from Turku",),
        True,
    ),
    C(
        "mark the bank letter as spam",
        'do "spam" to "bank letter"',
        MAIL,
        ("Nordea, Your card statement", "Junk"),
        True,
    ),
    C("my zip code is 20100", 'fill "zip code" with "20100"', PROFILE, ("Postcode",), True),
    C("hide my profile", 'turn on "public profile"', PROFILE, ("Show my profile publicly",), True),
    C("mute the alerts", 'turn off "alert sounds"', SETTINGS, ("Sound",), True),
    C("make it bold", 'do "bold"', EDITOR, ("B",), True),
    C("how long does shipping take", 'go to "shipping"', SHOP, ("Delivery information",), True),
]

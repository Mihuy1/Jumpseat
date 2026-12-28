"""Labels from the app's own rules for a list of Requests, in one simulated browser window.

Reads a JSON list of Requests on stdin, writes [label, url] pairs. Run with the `src` to test and tests/agent
on PYTHONPATH. Offline: the desktop is pretend and no Action is carried out."""

import json
import sys

from fake import FakeDesktop, screen

from jumpseat.agent import instant
from jumpseat.agent.instant import repeat, text
from jumpseat.types import Address, AppRef, Area, Element, Kind, Rect

NAMES = ("Safari", "Slack", "Spotify", "Discord", "Terminal", "Notes", "Zoom", "Visual Studio Code")
NAMES += ("Calculator", "Firefox", "Mail")
CHROME = AppRef("Google Chrome", "com.google.Chrome", browser=True, names=("Chrome",))
APPS = [CHROME, ("Chrome", CHROME), ("default browser", CHROME)]
APPS += [AppRef(n, "test." + n, browser=n in ("Safari", "Firefox")) for n in NAMES]
TABS = [
    Element(i, "tab", title, Rect(130 * i, 10, 120, 24), selected=i == 1, handle=title)
    for i, title in enumerate(("Budget 2027", "Holiday plans"), 1)
]
CLOSERS = [
    Element(20 + t.id, "button", "Close", Rect(t.rect.x + 100, 14, 12, 12), closes=t.id) for t in TABS
]
BUTTONS = {30: "back", 31: "forward", 32: "refresh"}
TOOLBAR = [
    Element(i, "button", name.title() if i != 32 else "Reload", Rect(30 * (i - 29), 40, 24, 24))
    for i, name in BUTTONS.items()
]
WINDOW = screen(
    *TABS,
    *CLOSERS,
    *TOOLBAR,
    Element(50, "text", "Page", Rect(1, 100, 300, 400), page=True),
    app="Google Chrome",
    app_id=CHROME.app_id,
    window="Budget 2027",
    url="https://example.test/",
    address=Address.WEBSITE,
    tabs=tuple((t.name, t.rect) for t in TABS),
    hidden=(),
    areas=(Area("toolbar", tuple(BUTTONS)),),
)
PLACES = {0: "scroll_top", 50: "scroll_middle", 100: "scroll_bottom"}


def label(request):
    found = instant.find(request, WINDOW, FakeDesktop(WINDOW, apps=APPS))
    if found is None:
        kinds = [k for body in text.variants(request) if (k := repeat.recognize(body))]
        return (("scroll_more" if kinds[0].endswith("more") else "repeat") if kinds else "defer"), ""
    action = found.action
    if action.kind == Kind.SCROLL:
        return PLACES.get(action.percent) or "scroll_" + action.direction, ""
    if action.kind == Kind.KEY:
        return {"cmd+t": "new_tab", "cmd+w": "close_tab"}[action.text], ""
    if action.kind == Kind.CLICK:
        return BUTTONS.get(action.id, "tab"), ""
    return ("open_site", action.url) if action.url else ("open_app", "")


if __name__ == "__main__":
    json.dump([label(s) for s in json.load(sys.stdin)], sys.stdout)

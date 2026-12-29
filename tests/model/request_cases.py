"""Made-up requests on made-up screens. Each case is a small world: screens, and what leads where.

`wants` is everything that may be sent, in order. Websites are named by their domain, whatever page of them is opened."""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

from jumpseat.types import AppRef, Area, Element, Item, Observation, Rect

sys.path.insert(0, str(Path(__file__).parents[1] / "agent"))

from fake import plain


class Page:
    """Builds a Plain list observation area by area."""

    def __init__(self, app, window, url="", app_id="", dialog=""):
        self.about = {"app": app, "window": window, "url": url, "app_id": app_id or f"org.{app}",
                          "dialog": dialog, "window_key": f"{app}:1"}
        self.elements, self.areas = [], []
        self.web = False

    def _add(self, spec):
        role, name, more = (*spec, {})[:3]
        id = len(self.elements) + 1
        self.elements.append(Element(id, role, name, Rect(10, 24 * id, 200, 20),
                                     editable=role in ("textfield", "textarea"), page=self.web, **more))
        return id

    def area(self, name, *entries):
        """A tuple is one element, a list a group: [title, details, *parts]."""
        out = []
        for e in entries:
            if isinstance(e, list):
                title, details, *parts = e
                link = self._add(("link", title))
                texts = [self._add(("text", d)) for d in details]
                controls = [self._add(p) for p in parts]
                out.append(Item(title, (), link, tuple(texts + controls)))
            else:
                out.append(self._add(e))
        self.areas.append(Area(name, tuple(out)))
        return self

    def done(self):
        tabs = tuple((e.name, e.rect) for e in self.elements if e.role == "tab" and not e.page)
        return plain(Observation(elements=self.elements, areas=tuple(self.areas), tabs=tabs, **self.about))


def browser(title, url, *tabs):
    page = Page("Safari", title, url, "com.apple.Safari")
    page.area("toolbar", ("button", "Back"), ("button", "Reload"),
              ("textfield", "smart search field", {"value": url}), ("button", "New Tab"))
    page.area("tabs", *[("tab", t, {"selected": i == 0}) for i, t in enumerate((title, *tabs))])
    page.web = True
    return page


@dataclass
class Case:
    request: str
    first: Observation
    wants: list[tuple]
    then: dict = field(default_factory=dict)
    apps: tuple = ()
    status: tuple = ("done",)
    asks: bool = False  # a confirmation is expected


def page_of(title, app="Safari"):
    return browser(title, "https://example.org/x").area(
        "main content", ("text", title), ("text", "Some text about it"), ("link", "Read more")).done()


RECIPES = browser("Soup recipes - Spoonful", "https://spoonful.example/soup", "Weather - Yr").area(
    "sidebar", ("link", "Breakfast"), ("link", "Soups"), ("link", "Baking"),
).area(
    "main content", ("text", "Soups"),
    ["Smoky tomato soup", ["by Marja Koski", "35 min", "4.8 stars"], ("button", "Save recipe")],
    ["Ten-minute miso", ["by Kenji Mori", "10 min", "4.6 stars"], ("button", "Save recipe")],
    ["Grandma’s borscht", ["by Oksana Hrytsenko", "2 h", "4.9 stars"], ("button", "Save recipe")],
    ["Leek and potato", ["by Marja Koski", "40 min", "4.1 stars"], ("button", "Save recipe")]).done()
FORUM = browser("r/woodworking", "https://www.reddit.com/r/woodworking").area(
    "main content", ("button", "Sort by: Hot"), ("button", "Create post"),
    ["Finished my first dovetail box", ["u/oakley_b", "1.2k points", "214 comments"],
     ("button", "Upvote"), ("button", "Share")],
    ["Is this table saw worth 300?", ["u/shedlife", "88 points", "140 comments"],
     ("button", "Upvote"), ("button", "Share")],
    ["Walnut desk, finally done", ["u/planetplane", "3.4k points", "95 comments"],
     ("button", "Upvote"), ("button", "Share")]).done()
NEWS = browser("Kaleva News", "https://news.example/", "Gmail", "(2) Mastodon").area(
    "main content", ["Ferry strike ends after nine days", ["Transport", "2 hours ago"]],
    ["Rare owl nests in city hall roof", ["Nature", "4 hours ago"]],
    ["Chip maker opens plant in Oulu", ["Business", "5 hours ago"]]).done()
SHOP_START = browser("Lampwright", "https://lampwright.example/").area(
    "top bar", ("textfield", "Search products"), ("link", "Cart")).area(
    "main content", ["Brass desk lamp", ["79 €"]], ["Paper floor lamp", ["129 €"]]).done()
SHOP_TYPED = browser("Lampwright", "https://lampwright.example/").area(
    "top bar", ("textfield", "Search products", {"value": "green lamp"}), ("link", "Cart")).area(
    "main content", ["Brass desk lamp", ["79 €"]], ["Paper floor lamp", ["129 €"]]).done()
SHOP_FOUND = browser("green lamp - Lampwright", "https://lampwright.example/s?q=green+lamp").area(
    "top bar", ("textfield", "Search products", {"value": "green lamp"}), ("link", "Cart")).area(
    "main content", ("text", "2 results for green lamp"), ["Green banker’s lamp", ["99 €"]],
    ["Green clip lamp", ["25 €"]]).done()
MUSIC = Page("Spotify", "Home", app_id="com.spotify.client").area(
    "sidebar", ("link", "Home"), ("link", "Search"), ("button", "Create playlist"),
    ("row", "Running 2026"), ("row", "Rainy Sunday"), ("row", "Discover Weekly")).area(
    "main content", ["Hold the Girl", ["Album", "Rina Sawayama"], ("button", "Play")],
    ["Blue Weekend", ["Album", "Wolf Alice"], ("button", "Play")]).area(
    "toolbar", ("button", "Previous"), ("button", "Pause"), ("button", "Next"),
    ("button", "Shuffle")).done()
MUSIC_SEARCH = Page("Spotify", "Search", app_id="com.spotify.client").area(
    "main content", ("textfield", "What do you want to play?", {"focused": True}),
    ("button", "Podcasts"), ("button", "Pop")).done()
MUSIC_RESULTS = Page("Spotify", "Search: Björk", app_id="com.spotify.client").area(
    "main content", ("textfield", "What do you want to play?", {"value": "Björk", "focused": True}),
    ["Björk", ["Artist"]], ["Homogenic", ["Album", "Björk"]]).done()
CHAT = Page("Slack", "general - Potters", app_id="com.tinyspeck.slackmacgap").area(
    "sidebar", ("row", "general", {"selected": True}), ("row", "kiln-repairs"), ("row", "Ingrid Solheim"),
    ("row", "Tuomas Aho")).area(
    "main content", ("text", "Ingrid: the kiln is fixed"), ("textarea", "Message to general"),
    ("button", "Send now")).done()
CHAT_KILN = Page("Slack", "kiln-repairs - Potters", app_id="com.tinyspeck.slackmacgap").area(
    "main content", ("text", "Tuomas: element 3 is dead"), ("textarea", "Message to kiln-repairs"),
    ("button", "Send now")).done()
CHAT_TYPED = Page("Slack", "general - Potters", app_id="com.tinyspeck.slackmacgap").area(
    "sidebar", ("row", "general", {"selected": True}), ("row", "kiln-repairs"), ("row", "Ingrid Solheim")).area(
    "main content", ("text", "Ingrid: the kiln is fixed"), ("text", "You: thank you"),
    ("textarea", "Message to general", {"focused": True}), ("button", "Send now")).done()
FINDER = Page("Finder", "Downloads", app_id="com.apple.finder").area(
    "sidebar", ("row", "Desktop"), ("row", "Documents"), ("row", "Downloads", {"selected": True})).area(
    "main content", ("row", "ticket.pdf"), ("row", "boat.jpg")).done()
MAP = browser("Harbour map", "https://ferries.example/map").area(
    "main content", ("text", "Drag to move the map")).done()

SAFARI = "default browser", AppRef("Safari", "com.apple.Safari", browser=True)
SPOTIFY = AppRef("Spotify", "com.spotify.client")
MAIL, NOTES = AppRef("Mail", "com.apple.mail"), AppRef("Notes", "com.apple.Notes")

CASES = [
    Case("Open the borsht recipe", RECIPES, [("click", "Grandma’s borscht")],
         {("click", "Grandma’s borscht"): page_of("Grandma’s borscht")}),
    Case("click on the second recipe", RECIPES, [("click", "Ten-minute miso")],
         {("click", "Ten-minute miso"): page_of("Ten-minute miso")}),
    Case("save the recipe by Kenshi Mori", RECIPES, [("click", "Save recipe")],
         {("click", "Save recipe"): browser("Soup recipes - Spoonful", "https://spoonful.example/soup")
          .area("main content", ("text", "Saved Ten-minute miso to your recipes")).done()}),
    Case("open the post about the walnut desk", FORUM, [("click", "Walnut desk, finally done")],
         {("click", "Walnut desk, finally done"): page_of("Walnut desk, finally done")}),
    Case("Read me the one about the owl, open it", NEWS, [("click", "Rare owl nests in city hall roof")],
         {("click", "Rare owl nests in city hall roof"): page_of("Rare owl nests in city hall roof")}),
    Case("Open Gmail", NEWS, [("click", "Gmail")],
         {("click", "Gmail"): page_of("Gmail")}, (MAIL,)),
    Case("Can you open Wikipedia for me", FORUM, [("open", "wikipedia.org")],
         {("open", "wikipedia.org"): page_of("Wikipedia")}, (SAFARI, SAFARI[1], NOTES)),
    Case("open duolingo", FINDER, [("open", "duolingo.com")],
         {("open", "duolingo.com"): page_of("Duolingo")}, (SAFARI, SAFARI[1])),
    Case("open Spotify", NEWS, [("open", "Spotify")], {("open", "Spotify"): MUSIC}, (SPOTIFY, MAIL)),
    Case("search for green lamp", SHOP_START, [("set_text", "Search products", "green lamp"),
                                               ("key", "return")],
         {("set_text", "Search products", "green lamp"): SHOP_TYPED, ("key", "return"): SHOP_FOUND}),
    Case("skip this song", MUSIC, [("click", "Next")],
         {("click", "Next"): Page("Spotify", "Home - Delicious Things", app_id="com.spotify.client")
          .area("toolbar", ("text", "Delicious Things"), ("button", "Pause"), ("button", "Next")).done()}),
    Case("Go to search and look for Björk", MUSIC,
         [("click", "Search"), ("set_text", "What do you want to play?", "Björk"), ("key", "return")],
         {("click", "Search"): MUSIC_SEARCH, ("key", "return"): MUSIC_RESULTS}),
    Case("open the kiln repairs channel", CHAT, [("click", "kiln-repairs")],
         {("click", "kiln-repairs"): CHAT_KILN}),
    Case("send thank you to general", CHAT, [("set_text", "Message to general", "thank you"),
                                             ("key", "return")],
         {("key", "return"): CHAT_TYPED, ("click", "Send now"): CHAT_TYPED}, asks=True),
    Case("close this tab", RECIPES, [("key", "cmd+w")], {("key", "cmd+w"): NEWS}),
    Case("quit this app", MUSIC, [("key", "cmd+q")], {("key", "cmd+q"): FINDER}),
    Case("go to reddit and open the table saw post", NEWS,
         [("open", "reddit.com"), ("click", "Is this table saw worth 300?")],
         {("open", "reddit.com"): FORUM,
          ("click", "Is this table saw worth 300?"): page_of("Is this table saw worth 300?")}, (SAFARI, SAFARI[1])),
    Case("close this tab and then open the owl story", RECIPES,
         [("key", "cmd+w"), ("click", "Rare owl nests in city hall roof")],
         {("key", "cmd+w"): NEWS,
          ("click", "Rare owl nests in city hall roof"): page_of("Rare owl nests in city hall roof")}),
    Case("search for green lamp and open the clip one", SHOP_START,
         [("set_text", "Search products", "green lamp"), ("key", "return"), ("click", "Green clip lamp")],
         {("set_text", "Search products", "green lamp"): SHOP_TYPED, ("key", "return"): SHOP_FOUND,
          ("click", "Green clip lamp"): page_of("Green clip lamp")}),
    Case("open Spotify and play Blue Weekend", FINDER, [("open", "Spotify"), ("click", "Play")],
         {("open", "Spotify"): MUSIC, ("click", "Play"): Page(
             "Spotify", "Blue Weekend", app_id="com.spotify.client").area("toolbar", (
                 "text", "Now playing: Blue Weekend, Wolf Alice"), ("button", "Pause")).done()},
         (SPOTIFY,)),
    Case("click the red buoy on the map", MAP, [("click_at", 50, 60)],
         {("click_at", 50, 60): page_of("Red buoy, Hanko")}),
]


# Written after the prompt was settled on CASES, and never used to change it.
TRAINS = browser("Departures - Railboard", "https://railboard.example/helsinki", "Reddit").area(
    "top bar", ("link", "Arrivals"), ("link", "Departures"), ("button", "Language: English")).area(
    "main content", ["IC 27 to Kuopio", ["10:19", "Track 7", "On time"], ("button", "Follow")],
    ["S 45 to Oulu", ["10:52", "Track 9", "12 min late"], ("button", "Follow")],
    ["IC 961 to Turku", ["11:03", "Track 4", "On time"], ("button", "Follow")]).done()
FOLLOWED = browser("Departures - Railboard", "https://railboard.example/helsinki").area(
    "main content", ("text", "You follow S 45 to Oulu"), ["S 45 to Oulu", ["10:52", "Track 9"],
                                                          ("button", "Unfollow")]).done()
TODO = Page("Things", "Today", app_id="com.culturedcode.ThingsMac").area(
    "sidebar", ("row", "Inbox"), ("row", "Today", {"selected": True}), ("row", "Upcoming")).area(
    "main content", ("checkbox", "Water the fig tree", {"checked": False}),
    ("checkbox", "Renew passport", {"checked": False}), ("button", "New To-Do")).done()
TODO_TICKED = Page("Things", "Today", app_id="com.culturedcode.ThingsMac").area(
    "main content", ("checkbox", "Water the fig tree", {"checked": True}),
    ("checkbox", "Renew passport", {"checked": False}), ("button", "New To-Do")).done()
UPCOMING = Page("Things", "Upcoming", app_id="com.culturedcode.ThingsMac").area(
    "main content", ("text", "Tomorrow"), ("checkbox", "Call the plumber", {"checked": False})).done()
PHOTOS = Page("Photos", "Hiking trip", app_id="com.apple.Photos").area(
    "toolbar", ("button", "Share"), ("button", "Favourite"), ("button", "Delete")).area(
    "main content", ("text", "IMG_2210.jpg, 14 August")).done()
PHOTOS_GONE = Page("Photos", "Hiking trip", app_id="com.apple.Photos").area(
    "main content", ("text", "IMG_2211.jpg, 14 August"), ("text", "1 photo was deleted")).done()
WIKI = browser("Wikipedia", "https://www.wikipedia.org/").area(
    "main content", ("textfield", "Search Wikipedia", {"focused": True}), ("button", "Search"),
    ("link", "English"), ("link", "Suomi"), ("link", "Deutsch")).done()
WIKI_FI = page_of("Wikipedia, vapaa tietosanakirja")
THINGS = AppRef("Things", "com.culturedcode.ThingsMac")

HELD_OUT = [
    Case("follow the train to Olu", TRAINS, [("click", "Follow")], {("click", "Follow"): FOLLOWED}),
    Case("open the last train", TRAINS, [("click", "IC 961 to Turku")],
         {("click", "IC 961 to Turku"): page_of("IC 961 to Turku")}),
    Case("tick off the fig tree", TODO, [("click", "Water the fig tree")],
         {("click", "Water the fig tree"): TODO_TICKED}),
    Case("delete this photo", PHOTOS, [("click", "Delete")], {("click", "Delete"): PHOTOS_GONE},
         asks=True),
    Case("go to reddit", TRAINS, [("click", "Reddit")], {("click", "Reddit"): FORUM}, (MAIL,)),
    Case("Could you open Things please", TRAINS, [("open", "Things")], {("open", "Things"): TODO},
         (THINGS, NOTES)),
    Case("open Things and show me what's upcoming", TRAINS, [("open", "Things"), ("click", "Upcoming")],
         {("open", "Things"): TODO, ("click", "Upcoming"): UPCOMING}, (THINGS,)),
    Case("open wikipedia and pick Finnish", TODO, [("open", "wikipedia.org"), ("click", "Suomi")],
         {("open", "wikipedia.org"): WIKI, ("click", "Suomi"): WIKI_FI}, (SAFARI, SAFARI[1], THINGS)),
    Case("scroll down", FORUM, [("scroll", "down")], {("scroll", "down"): browser(
        "r/woodworking", "https://www.reddit.com/r/woodworking").area(
        "main content", ["My first chair", ["u/pinepal", "12 points"]]).done()}),
    Case("close this browser", FORUM, [("key", "cmd+q")], {("key", "cmd+q"): FINDER}),
]

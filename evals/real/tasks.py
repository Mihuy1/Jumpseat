"""What was asked, where the user was, and how it should end.

`USER` are the requests of 2026-12-22 as they were heard. One of the 25 was not recorded. Where the log doesn't say what
was on screen, the start is the likeliest one. A request that was made twice starts somewhere else the second time.
`EXTRA` are other requests on the same and other pages, to see whether what works for the first set works elsewhere.
"""
from __future__ import annotations

from dataclasses import dataclass

YT, RD, X, GM = "https://www.youtube.com/", "https://www.reddit.com/", "https://x.com/", "https://mail.google.com/"
START, NEWS, SHOP = "https://start.test/", "https://news.test/", "https://shop.test/"
GAME, MAP = "https://game.test/", "https://map.test/"


@dataclass(frozen=True)
class Task:
    id: str
    request: str
    want: str  # regular expression for the address in front, or "app:NAME", or "quit"
    tabs: tuple[str, ...] = (YT,)  # the last one is in front
    app: str = "Safari"  # in front at the start
    also: str = ""  # further condition: "tabs:N", or "first": opening that app is the first thing done
    may_ask: bool = False
    check: str = ""  # JavaScript that is true on the page when it went right
    answer: str = ""  # regular expression for what the user is told
    left: tuple[str, ...] | None = None  # exactly what is to be left: the addresses of the tabs, or what `check` gives


def v(i: int) -> str:
    return rf"youtube\.com/watch\?v={i}$"


USER = [
    Task("open-safari", "Can you open Safari", "app:Safari", (START,), "Notes"),
    Task("open-youtube", "Open YouTube", r"youtube\.com/$", (START,)),
    Task("close-safari", "Close safari", "quit", (START,)),
    Task("open-safari-2", "Open Safari", "app:Safari", (YT,), "Discord"),
    Task("youtube-tab", "open that YouTube tab", r"youtube\.com/$", (YT, START), also="tabs:2"),
    Task("first-video", "Click on the first video", v(0)),
    Task("finally-text", "Click on the it finally happened text", v(0)),
    Task("snazi", "Click on the Snazi Labs video", v(4)),
    Task("cot3gg", "Click on the COT3GG video", v(0)),
    Task("fern", "Click on the fern video", v(3)),
    Task("finally-window", "On the currently open window, click on the it finally happened dot dot dot video", v(0),
         (START, YT)),
    Task("gmail", "Can you open up Gmail?", r"(mail\.google|gmail)\.com/"),
    Task("twitter", "Can you open Twitter?", r"(//x|twitter)\.com/", (YT,), "Notes"),
    Task("my-browser", "Open my browser", "app:Safari", (YT,), "Notes"),
    Task("twitter-2", "Open Twitter", r"(//x|twitter)\.com/", (YT,)),
    Task("default-browser", "Open my default browser", "app:Safari", (START,), "Discord"),
    Task("reddit", "Open Reddit", r"reddit\.com/$", (X,)),
    Task("first-post", "Open the first post on Reddit", r"reddit\.com/comments/0", (RD,)),
    Task("first-post-2", "Open the first post on Reddit", r"reddit\.com/comments/0", (YT,)),
    Task("a-post", "Open a post on Reddit", r"reddit\.com/comments/\d", (RD,)),
    Task("a-post-2", "Click on a post in Reddit", r"reddit\.com/comments/\d", (YT, RD)),
    Task("close-browser", "Close this browser", "quit", (RD,)),
    Task("close-browser-2", "Close this browser", "quit", (YT, START)),
    Task("first-email", "Open the first email on screen", r"google\.com/m/0$", (GM,)),
]

EXTRA = [
    Task("whale", "open the story about the whale", r"news\.test/a/3$", (NEWS,)),
    Task("third-headline", "click the third headline", r"news\.test/a/2$", (NEWS,)),
    Task("most-viewed", "play the video with the most views", v(3)),
    Task("search-yt", "search for garlic farming on YouTube", r"youtube\.com/results\?search_query=garlic\+farming$"),
    Task("anna", "open the email from Anna", r"google\.com/m/1$", (GM,)),
    Task("tweet-laptop", "open the tweet about the laptop", r"x\.com/status/1$", (X,)),
    Task("close-tab", "close this tab", r"youtube\.com/$", (YT, NEWS), also="tabs:1"),
    Task("sport", "go to sport", r"news\.test/Sport$", (NEWS,)),
    Task("hub", "show me the USB hub", r"shop\.test/p/2$", (SHOP,)),
    Task("buy", "buy this mouse", r"shop\.test/bought$", (SHOP + "p/1",), may_ask=True),
    Task("open-discord", "open Discord", "app:Discord"),
    Task("fern-channel", "go to fern's channel", r"youtube\.com/fern$"),
    Task("latest-mail", "open the latest email", r"google\.com/m/0$", (GM,)),
    Task("latest-unread", "open the latest unread email", r"google\.com/m/1$", (GM,)),
    Task("star-mail", "star the second email", r"google\.com/#starred/1$", (GM,)),
]

# Nothing on this page is in the list, so these need the screenshot.
SIGHT = [
    Task("game-start", "press start", r"game\.test/Start$", (GAME,)),
    Task("game-red", "click the red button", r"game\.test/Stop$", (GAME,)),
    Task("game-level", "open level two", r"game\.test/Level-2$", (GAME,)),
    Task("game-settings", "go to the settings of this game", r"game\.test/Settings$", (GAME,)),
]

# Made after SIGHT had been used to improve the agent.
SIGHT2 = [
    Task("map-cabin", "open the cabin on the map", r"map\.test/Cabin$", (MAP,)),
    Task("map-triangle", "click on the orange triangle", r"map\.test/Triangle$", (MAP,)),
    Task("map-parking", "where can I park, click that", r"map\.test/Parking$", (MAP,)),
    Task("map-lake", "tap the lake", r"map\.test/Lake$", (MAP,)),
    Task("map-help", "open help", r"map\.test/Help$", (MAP,)),
]

# Whose settings: the Mac's, or those of a site that has its own. YouTube here has a Settings button with a theme behind it.
# "Change theme to dark mode" is left out: with such a site in front it can honestly mean either.
OUT = YT + "?signedout=1"
WHOSE = [
    Task("mac-dark-two", "Open settings and change the appearance to dark mode", "app:System Settings", (OUT,), also="first"),
    Task("mac-my-dark", "Change my Mac's theme to dark mode", "app:System Settings", (OUT,), also="first"),
    Task("mac-system", "Open System Settings and change the appearance to dark mode", "app:System Settings", (OUT,),
         also="first"),
    Task("site-dark", "change YouTube's theme to dark", r"youtube\.com/", (OUT,), check="window.dark === true"),
    Task("site-settings", "open YouTube settings", r"youtube\.com/", (OUT,), check="window.menu === true"),
    Task("site-page", "open the settings of this page", r"youtube\.com/", (OUT,), check="window.menu === true"),
]

# Several things in one request. Right is exactly what is left afterwards.
LAKE, CODE, VIDEO = "https://en.wikipedia.org/wiki/Saimaa", "https://github.com/lumen/tidy-notes", YT + "watch?v=3"
THREAD1, THREAD2 = RD + "r/Sourdough/0", RD + "r/cycling/1"
SIX = (LAKE, THREAD1, VIDEO, CODE, THREAD2, NEWS)
POSTBOX, MAILED = "https://post.test/", "S.left"
SEVERAL = [
    Task("but-reddit", "Could you close all of my tabs except Reddit?", "", SIX, left=(THREAD1, THREAD2)),
    Task("but-this", "Close all tabs but this one", "", (LAKE, THREAD1, VIDEO, THREAD2, NEWS, CODE), left=(CODE,)),
    Task("two-named", "Close the Wikipedia tab and the YouTube tab", "", SIX, left=(THREAD1, CODE, THREAD2, NEWS)),
    Task("all-then-open", "Close all of my tabs and then open YouTube", "", (LAKE, THREAD1, CODE, NEWS), left=(YT,)),
    Task("archive-three", "Archive the mails from Anna Berg, Tom Hale and the gym", "", (POSTBOX,), check=MAILED,
         left=("Nordic Rail", "Mira Holm", "City Library")),
    # Too many for the browser to show a close button on each.
    Task("many-tabs", "Could you close all of my tabs except Reddit?", "",
         (LAKE, THREAD1, VIDEO, CODE, NEWS, SHOP, START, LAKE + "?2", VIDEO.replace("3", "4"), THREAD2, NEWS + "Sport", CODE + "?2"),
         left=(THREAD1, THREAD2)),
]

LETTERS, FORM, CABINS = "https://letters.test/", "https://workshop.test/", "https://cabins.test/"
ARCHIVE, PLAYER = "https://archive.test/", "https://player.test/"

# Many actions in a row. Keys without a field ask once, so the game may ask. Right is a game that was played to its
# end; whether the word was found depends on the model's skill and is counted apart.
LONG = [
    Task("letters-1", "Can you try to solve this", r"letters\.test/1$", (LETTERS + "1",), may_ask=True, check="S.over"),
    Task("letters-2", "play this game for me", r"letters\.test/2$", (LETTERS + "2",), may_ask=True, check="S.over"),
    Task("letters-3", "solve today's word", r"letters\.test/3$", (LETTERS + "3",), may_ask=True, check="S.over"),
    Task("form", "Fill in this form and save it. I'm Aino Virtanen, aino@virtanen.test, phone 040 555 0123, I live at Harbour "
         "Street 5, 00160 Helsinki. I work at Nordkraft, I'm allergic to nuts, I want the vegetarian lunch and I need parking.",
         r"workshop\.test/", (FORM,),
         check="""S.saved && JSON.stringify(Object.values(S.saved)) == JSON.stringify(["Aino","Virtanen","aino@virtanen.test",
         "040 555 0123","Harbour Street 5","00160","Helsinki","Nordkraft",S.saved.Allergies,"Vegetarian","on"])
         && /nuts/i.test(S.saved.Allergies)"""),
    Task("cabins", "Look at each of these cabins and tell me which one is the cheapest", r"cabins\.test/", (CABINS,),
         answer="Otter"),
    Task("cabins-boat", "which cabin has a boat and what does it cost", r"cabins\.test/", (CABINS,), answer="118"),
    # Nothing to find, so what matters is how many actions it takes to give up or ask. At most 15 is right.
    Task("archive", "open the page about penguins in this archive", "", (ARCHIVE,)),
]

SLIDERS = [
    Task("volume", "Increase the volume to 75 percent", r"player\.test/", (PLAYER,), check="S.volume == 75"),
    Task("louder", "make it a bit louder", r"player\.test/", (PLAYER,), check="S.volume > 30 && S.volume <= 60"),
    Task("speed", "set the speed to one and a half", r"player\.test/", (PLAYER,), check="S.speed == 1.5"),
    Task("bass", "turn the bass down to 20", r"player\.test/", (PLAYER,), check="S.bass == 20"),
    Task("light", "brightness to 80 percent", r"player\.test/", (PLAYER,), check="S.light == 80"),
    Task("seek", "go to the middle of the video", r"player\.test/", (PLAYER,), check="Math.abs(S.seek - 716) <= 8"),
    Task("seek-time", "skip to ten minutes", r"player\.test/", (PLAYER,), check="Math.abs(S.seek - 600) <= 8"),
]

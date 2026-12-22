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
    also: str = ""  # further condition: "tabs:N"
    may_ask: bool = False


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

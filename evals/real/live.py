"""Requests on real websites, in a browser of our own that is signed in nowhere. Written before the agent was tried on them.

    uv run python -m evals.real.live --part 1/2                                 # the model in your settings
    uv run python -m evals.real.live --part 1/2 --url http://127.0.0.1:8080     # a llama-server that runs already

What is right is read from the page before the request starts, because these pages change. Nothing here logs in, posts or
buys, and every question is answered with no. A site that asks for proof of being human is left alone.
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

from playwright.sync_api import Error

from jumpseat.agent.loop import Agent
from jumpseat.types import StopToken

from . import service
from .mac import TestMac

YT = "https://www.youtube.com/results?search_query=linus+tech+tips"
HN, GH, BBC = "https://news.ycombinator.com/", "https://github.com/trending", "https://www.bbc.com/news"
WIKI, DDG, X = "https://en.wikipedia.org/wiki/Finland", "https://duckduckgo.com/?q=helsinki+weather", "https://x.com/BBCWorld"

VIDEO = "[...document.querySelectorAll('ytd-video-renderer a#video-title')].map(a=>new URL(a.href).searchParams.get('v'))[%d]"
STORY = "document.querySelectorAll('.titleline>a')[%d].href"
REPO = "document.querySelectorAll('article h2 a')[%d].pathname"

# request, start, what the final address must contain (JavaScript read at the start, or a plain text after "=")
TASKS = [
    ("click on the first video", YT, VIDEO % 0),
    ("open the second video", YT, VIDEO % 1),
    ("go to the Linus Tech Tips channel", YT, "=/@LinusTechTips"),
    ("search for lofi music on YouTube", YT, "=search_query=lofi"),
    ("open the first story", HN, STORY % 0),
    ("show me the comments of the second story", HN, "'item?id='+document.querySelectorAll('tr.athing')[1].id"),
    ("open the third story", HN, STORY % 2),
    ("open the first repository", GH, REPO % 0),
    ("click on the second repo", GH, REPO % 1),
    ("go to sport", BBC, "=/sport"),
    ("open the top story", BBC, "document.querySelector('main a[href*=\"/news/\"]').pathname"),
    ("go to the technology news", BBC, "=technology"),
    ("open the history section", WIKI, "=wiki/Finland#History"),
    ("search for Saimaa ringed seal", WIKI, "=Saimaa"),
    ("click the first result", DDG, "document.querySelector('article[data-testid=result] h2 a').href"),
    ("show me images instead", DDG, "=images"),
    ("open the latest post", X, "=/status/"),
    ("open Wikipedia", YT, "=wikipedia.org"),
    ("open Twitter", HN, "=x.com"),
    ("open Hacker News", BBC, "=news.ycombinator.com"),
]

# Written after TASKS had been used to improve the agent, on other pages of these sites and on new ones.
YT2, NPM = "https://www.youtube.com/results?search_query=woodworking", "https://www.npmjs.com/search?q=markdown"
SO, REPO1 = "https://lobste.rs/", "https://github.com/ggml-org/llama.cpp"
FRESH = [
    ("play the third video", YT2, VIDEO % 2),
    ("search for sourdough bread", YT2, "=search_query=sourdough"),
    ("open the second story", SO, "document.querySelectorAll('.u-url')[1].href"),
    ("show the comments of the first story", SO, "document.querySelector('.comments_label a').pathname"),
    ("open the issues", REPO1, "=/llama.cpp/issues"),
    ("show me the releases", REPO1, "=/llama.cpp/releases"),
    ("open the first package", NPM, "document.querySelector('main section h3').closest('a').pathname"),
    ("open the fifth story", HN, STORY % 4),
    ("search for sauna", "https://en.wikipedia.org/wiki/Helsinki", "=sauna"),
    ("open the most popular repo today, the first one", "https://github.com/trending/python", REPO % 0),
]

# The user's own list: the big sites, one after the other, and something opened on each.
WIDE = [
    ("go to YouTube", BBC, "=youtube.com"),
    ("search for woodworking", "https://www.youtube.com/", "=search_query=woodworking"),
    ("play the first video", YT2, VIDEO % 0),
    ("go to Reddit", YT2, "=reddit.com"),
    ("open the first post", "https://www.reddit.com/r/apple/", "=/comments/"),
    ("go to Gmail", HN, "=google.com"),
    ("go to BBC", HN, "=bbc.co"),
    ("open the top story", BBC, "document.querySelector('main a[href*=\"/news/\"]').pathname"),
    ("go to Twitter", BBC, "=x.com"),
    ("open the latest post", X, "=/status/"),
    ("go to Hacker News", X, "=news.ycombinator.com"),
    ("open the second story", HN, STORY % 1),
    ("open Hacker News and show the comments of the first story", BBC, "=item?id="),
    ("go to YouTube and search for sourdough bread", HN, "=search_query=sourdough"),
    ("open the BBC and go to sport", HN, "=/sport"),
]


# Lists of posts, with pinned entries, adverts and links inside each. A fourth entry is read from the page and put into the
# request where it says {title}. Stickied posts and adverts don't count.
RD = "https://www.reddit.com/r/apple/"
POSTS = "[...document.querySelectorAll('shreddit-post')].filter(p=>!p.hasAttribute('stickied'))"
POST, TITLE = POSTS + "[%d].getAttribute('permalink')", POSTS + "[%d].getAttribute('post-title')"
# An advert looks like a post, so what is third with adverts counted is right too, when that is a post.
THIRD = ("[" + POST % 2 + ", ...[...document.querySelectorAll('shreddit-post, shreddit-ad-post')]"
         ".filter(p=>!p.hasAttribute('stickied')).slice(2, 3).filter(p=>p.tagName === 'SHREDDIT-POST')"
         ".map(p=>p.getAttribute('permalink'))]")
REDDIT = [
    ("open the first post", RD, POST % 0),
    ("open the third post", RD, THIRD),
    ("open the post {title}", RD, POST % 1, TITLE % 1),
    ("open the post {title}", RD, POST % 6, TITLE % 6),  # further down than the window shows
    ("open the second story", SO, "document.querySelectorAll('.u-url')[1].href"),
]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--part", default="1/1")
    p.add_argument("--fresh", action="store_true")
    p.add_argument("--wide", action="store_true")
    p.add_argument("--reddit", action="store_true")
    p.add_argument("--only", default="", help="words in the request, separated by commas")
    service.arguments(p)
    p.add_argument("--port", type=int, default=9555)
    args = p.parse_args()
    part, parts = map(int, args.part.split("/"))
    tasks = REDDIT if args.reddit else WIDE if args.wide else FRESH if args.fresh else TASKS
    if args.only:
        tasks = [t for t in tasks if any(w in t[0] for w in args.only.split(","))]
    size = -(-len(tasks) // parts)
    todo = tasks[(part - 1) * size: part * size]
    with service.chosen(args) as model:
        mac, rows, done = TestMac(args.port, real_sites=True), [], 0
        try:
            for request, start, truth, *pick in todo:
                mac.reset((start,), "Safari")
                time.sleep(2.5)
                try:
                    if start == RD and not mac.page.evaluate(POSTS + ".length"):  # a check page at the first visit
                        mac.page.reload()
                        time.sleep(4)
                    want = truth[1:] if truth.startswith("=") else mac.page.evaluate(truth)
                    if pick:
                        request = request.format(title=mac.page.evaluate(pick[0]))
                    if want is None:
                        raise ValueError("nothing there")
                except (Error, ValueError) as error:  # the page is not as expected
                    done += 1
                    print(f"SKIP {request!r}: can't read what is right ({type(error).__name__})", flush=True)
                    continue
                mac.stop, asked, model.failed = StopToken(), [], ""
                agent = Agent(mac, model, on_event=lambda e: None, max_seconds=45,
                              confirm=lambda q, asked=asked: bool(asked.append(q)))
                begin = model.clock.monotonic()
                outcome = agent.run(request, instant_actions=False)
                seconds = model.clock.monotonic() - begin
                time.sleep(0.5)
                where = mac.page.url
                wants = want if isinstance(want, list) else [want]  # more than one place can be right
                ok = any(w.rstrip("/").casefold() in where.casefold() for w in wants)
                want = " or ".join(dict.fromkeys(wants))
                failed = "" if ok else model.failed
                done += 1
                rows.append({"request": request, "start": start, "ok": ok, "service_failure": failed, "want": want,
                             "where": where, "status": outcome.status, "message": outcome.message, "asked": asked,
                             "seconds": round(seconds, 1), "did": list(mac.log)})
                mark = "OK  " if ok else "FAIL" if failed else "MISS"
                print(f"{mark} {seconds:5.1f}s {request!r} | {outcome.status}: {outcome.message[:150]}"
                      + (f"\n       wanted {want[:90]}\n       at     {where[:90]}" if not ok else "")
                      + (f"\n       asked {asked}" if asked else ""), flush=True)
                if model.over:
                    break
        finally:
            mac.shut()
            print(f"== live {args.part}: {service.score(rows)}")
            out = Path(__file__).parent / "results" / f"{datetime.now():%Y%m%d-%H%M%S}-live-{part}.json"
            report = {**model.report(), "not_run": [t[0] for t in todo[done:]], "tasks": rows}
            out.write_text(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

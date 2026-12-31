"""What the list says about things at the edge of the view and about headings, on made-up pages read as the app does. No model.

    uv run python -m evals.real.listed             # also --only card, --list
"""
from __future__ import annotations

import argparse
import time
from collections.abc import Callable
from dataclasses import dataclass

from jumpseat import listing

from .mac import TestMac

STYLE = """<style>body{margin:0;font:16px/1.5 sans-serif}header{height:60px}.row{display:flex;gap:16px}.card{position:relative;width:380px}
.photo{height:250px;background:#ccc}nav{position:absolute;left:0;top:60px;width:200px}nav a{display:block}main{margin-left:280px}h2,p{margin:8px 0}
.lead{width:600px}.lead .photo{height:1200px}.over::after{content:'';position:absolute;inset:0}</style>"""
TOLD = "<script>onclick=v=>{const a=v.target.closest('a');if(a){v.preventDefault();window.opened=a.getAttribute('href')}}</script>"


def cards(lead: str) -> str:
    """The first story with a photo that fills the view, so that its headline is just below, and two small ones beside it."""
    small = "".join(f"<div class=card><a href='/s{i}'><div class=photo role=img aria-label='Photo {i}'></div><h2>Story {i} of the "
                    f"day</h2><p>What story {i} is about</p></a></div>" for i in (2, 3))
    return f"<!doctype html><title>News</title>{STYLE}<header><a href='/'>Home</a></header><main><div class=row>{lead}{small}</div></main>{TOLD}"


PHOTO = "<div class=photo role=img aria-label='A fire in a house'></div>"
COVER = cards(f"<div class='card lead'>{PHOTO}<a class=over href='/s1'><h2>Lead story of the day</h2></a><p>What it is about</p></div>")
WHOLE = cards(f"<div class='card lead'><a href='/s1'>{PHOTO}<h2>Lead story of the day</h2></a></div>")
ONLY = cards(f"<div class='card lead'>{PHOTO}<a href='/s1'><h2>Lead story of the day</h2></a></div>")


def shorts(own: str = "") -> str:
    """A heading called like an entry of the menu beside it. `own`: a link over the whole block, called the same."""
    clips = "".join(f"<div class=card><h3><a href='/c{i}'>Clip {i}</a></h3></div>" for i in range(3))
    return (f"<!doctype html><title>Videos</title>{STYLE}<header><a href='/'>Home</a></header><nav><a href='/a'>Start</a>"
            f"<a href='/b'>Shorts</a></nav><main><div class=card>{own}<h2>Shorts</h2></div><div class=row>{clips}</div></main>")


@dataclass
class Case:
    name: str
    page: str
    check: Callable[[str, TestMac], str]  # what is wrong, by the list and the page


def lead(text: str, mac: TestMac) -> str:
    """The first story is there, before the others, and opens."""
    at, second = text.find("Lead story of the day"), text.find('"Story 2 of the day')
    if not 0 <= at < second:
        return "the lead story can't be clicked" if at < 0 or "## below" in text[:at] else "it is not in its place"
    found = next((e for e in mac.observe().elements if e.role == "link" and "Lead story" in e.name), None)
    if found is None:
        return "it has no number"
    if not found.rect.contains(*found.handle.point) or found.rect.h < 100:
        return "it isn't clicked on what can be seen of it"
    mac.click(found)
    time.sleep(0.3)
    opened = mac.page.evaluate("window.opened")
    return "" if opened == "/s1" else f"a click opened {opened}"


def absent(text: str, mac: TestMac) -> str:
    """Only the headline is a link, and nothing of it can be seen: clicking the photo would do nothing."""
    return "it is listed" if "Lead story" in text.partition("## below")[0] else ""


CASES = [
    Case("card-cover", COVER, lead),  # the link lies over the whole card, as on many news pages
    Case("card-whole", WHOLE, lead),
    Case("card-headline", ONLY, absent),
    Case("heading", shorts(), lambda t, m: "" if 'heading "Shorts"' in t else "the heading is missing"),
    Case("heading-once", shorts("<a href='/b' aria-label=Shorts style='position:absolute;inset:0'></a>"),
         lambda t, m: "" if 'heading "Shorts"' not in t else "the heading only repeats the link over it"),
]


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--only", default="")
    p.add_argument("--list", action="store_true")
    p.add_argument("--port", type=int, default=9779)
    args = p.parse_args()
    cases, right = [c for c in CASES if not args.only or c.name in args.only.split(",")], 0
    mac = TestMac(args.port)
    try:
        for case in cases:
            mac.page.set_content(case.page)
            time.sleep(0.5)
            text = listing.describe(mac.observe()).text
            if args.list:
                print(text)
            wrong = case.check(text, mac)
            right += not wrong
            print(f"{'MISS' if wrong else 'OK  '} {case.name:13} {wrong}", flush=True)
    finally:
        mac.shut()
        print(f"== {right}/{len(cases)}")


if __name__ == "__main__":
    main()

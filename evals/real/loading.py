"""Pages that come in parts, and what the browser says meanwhile. No model is asked.

    uv run python -m evals.real.loading signals            # what each sign says over time, in our test browser
    uv run python -m evals.real.loading signals --real     # the same on a few real pages
    uv run python -m evals.real.loading waits [--real]     # is the content there when the agent stops waiting, and when is that

The pages come from a small server on this Mac, because only a real, slow answer shows how a browser loads.
"""
from __future__ import annotations

import argparse
import json
import statistics
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit

from openskydive.agent import loop
from openskydive.agent.trace import Trace
from openskydive.desktop import macos_ax as ax
from openskydive.desktop import macos_read
from openskydive.types import Address, Observation, StopToken

from .mac import TestMac

HEAD = ("<!doctype html><html lang=en><title>zen - Results</title><header><a href='#c'>Skip to main content</a>"
        "<form role=search><input aria-label=Search value=zen><button type=button>Clear</button></form>"
        "<button>Share</button><button>Apps</button></header>" + "<!-- -->" * 200)
RESULTS = "<main id=c>" + "".join(f"<h3><a href='/r{i}'>Result {i} about zen</a></h3><p>What result {i} says</p>"
                                  for i in range(1, 9)) + "</main>"
LATE = "<script>setTimeout(()=>document.body.insertAdjacentHTML('beforeend',%s),%d)</script>"
FETCH = "<script>fetch('/part?s=%s').then(r=>r.text()).then(t=>document.body.insertAdjacentHTML('beforeend',t))</script>"
RESTLESS = ("<p id=clock>0</p><div id=ad></div><script>let n=0;setInterval(()=>{clock.textContent=++n;"
            "ad.innerHTML='<a href=/ad>Advert '+(n>>2)+'</a>'.repeat(1+(n>>2)%4)},120)</script>")
START = ("<!doctype html><title>Start</title><h1>Start</h1><a id=go href='%s'>Go there</a>"
         "<button onclick=\"document.body.append(' pressed')\">Just a button</button>")

# Name, address, seconds until the content is there (None: it never all comes).
PAGES = [("at once", "/page?how=now", 0)]
PAGES += [(f"{how} {s} s", f"/page?how={how}&s={s}", s) for how in ("answer", "fetch", "timer", "nothing") for s in (0.3, 1, 3)]
PAGES += [("never ends, content there", "/page?how=hang", 0), ("never ends, header only", "/page?how=headonly", None),
          ("clock and advert", "/page?how=restless", 0), ("clock, answer 1 s", "/page?how=restless-answer&s=1", 1)]
REAL = ["https://www.google.com/search?q=zen+browser", "https://duckduckgo.com/?q=helsinki+weather", "https://www.youtube.com/",
        "https://en.wikipedia.org/wiki/Finland", "https://www.bbc.com/news", "https://news.ycombinator.com/",
        "https://github.com/trending", "https://www.reddit.com/r/apple/", "https://x.com/BBCWorld", "https://www.twitch.tv/",
        "https://www.nytimes.com/", "https://www.theverge.com/", "https://example.com/"]


class Pages(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_) -> None:
        pass

    def do_GET(self) -> None:
        parts = urlsplit(self.path)
        q = {k: v[0] for k, v in parse_qs(parts.query).items()}
        how, s = q.get("how", ""), float(q.get("s", 0))
        if how == "nothing" or parts.path == "/part":
            time.sleep(s)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        try:
            for piece in self._pieces(parts.path, how, s, q):
                self.wfile.write(f"{len(piece.encode()):x}\r\n{piece}\r\n".encode())
                self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
        except OSError:
            pass  # the browser left

    def _pieces(self, path: str, how: str, s: float, q: dict):
        if path == "/start":
            yield START % q["to"].replace("'", "")
        elif path == "/part":
            yield RESULTS
        elif path == "/hang":
            yield " "
            time.sleep(40)
        elif path != "/page":
            yield HEAD
        elif how == "answer":
            yield HEAD
            time.sleep(s)
            yield RESULTS
        elif how == "headonly":
            yield HEAD
            time.sleep(40)
        elif how == "hang":
            yield HEAD + RESULTS + "<img src=/hang alt=''>"
        elif how.startswith("restless"):
            yield HEAD + RESTLESS
            time.sleep(s)
            yield RESULTS
        elif how == "fetch":
            yield HEAD + FETCH % s
        elif how == "timer":
            yield HEAD + LATE % (json.dumps(RESULTS), s * 1000)
        else:
            yield HEAD + RESULTS


class LoadingMac(TestMac):
    """Does not wait for the page itself, as the real one doesn't."""

    def _settle(self) -> None:
        pass

    def _go(self, url: str) -> None:
        self.page.evaluate("u=>{setTimeout(()=>{location.href=u},0)}", url)


def serve() -> str:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Pages)
    server.handle_error = lambda *_: None  # the browser left
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_port}"


class Listener:
    """Notifications of an app, with the time each came."""

    NAMES = ("AXLoadComplete", "AXLayoutComplete", "AXLayoutChanged", "AXElementBusyChanged", "AXTitleChanged")

    def __init__(self, pid: int) -> None:
        self.came: list[tuple[float, str]] = []
        threading.Thread(target=self._run, args=(pid,), daemon=True).start()
        time.sleep(0.3)

    def _run(self, pid: int) -> None:
        import ApplicationServices as AS
        import CoreFoundation as CF
        import objc

        @objc.callbackFor(AS.AXObserverCreate)
        def heard(observer, element, name, _):
            self.came.append((time.monotonic(), str(name)))

        _, self._observer = AS.AXObserverCreate(pid, heard, None)
        self.errors = {n: AS.AXObserverAddNotification(self._observer, ax.app_element(pid), n, None) for n in self.NAMES}
        CF.CFRunLoopAddSource(CF.CFRunLoopGetCurrent(), AS.AXObserverGetRunLoopSource(self._observer), CF.kCFRunLoopDefaultMode)
        CF.CFRunLoopRun()


def page_of(mac: TestMac):
    found, _ = macos_read.find_pages(mac._front().window, time.monotonic() + 0.5)
    return max(found, key=lambda p: p.visible.w * p.visible.h).ref if found else None


def in_page(obs: Observation) -> int:
    return sum(e.page for e in obs.elements)


def signals(mac: LoadingMac, name: str, url: str, seconds: float) -> None:
    heard = Listener(mac.pid)
    start = time.monotonic()
    mac._go(url)
    last = None
    print(f"\n{name}")
    while (now := time.monotonic() - start) < seconds:
        obs = mac.observe()
        ref = page_of(mac)
        _, said = ax.get_many(ref, ["AXLoaded", "AXLoadingProgress", "AXElementBusy"]) if ref is not None else (0, {})
        button = next((e.name for e in obs.elements if not e.page and e.name in ("Reload", "Stop")), "-")
        address = obs.url.removeprefix("https://").removeprefix("http://")[:34]
        shown = (address, said.get("AXLoaded"), said.get("AXLoadingProgress"), said.get("AXElementBusy"), button, in_page(obs))
        if shown != last:
            print(f"  {now:5.2f}  loaded={shown[1]!s:5} progress={shown[2]!s:5.5} busy={shown[3]!s:5} {button:6} "
                  f"things={shown[5]:3} {address}", flush=True)
            last = shown
        time.sleep(0.05)
    told: dict[str, list[float]] = {}
    for at, what in heard.came:
        told.setdefault(what, []).append(round(at - start, 2))
    print("  heard:", {k: v[:6] for k, v in told.items()})


def waits(mac: LoadingMac, pages: list, times: int) -> None:
    """Each page without and with the wait for a new page, taking turns."""
    coming = loop._coming
    for name, url, _ in pages:
        real = url.startswith("https:")
        took, had = {False: [], True: []}, {False: [], True: []}
        for i in range(2 * times):
            new = i % 4 in (1, 2)
            loop._coming = coming if new else lambda *_: False
            mac.reset((mac.base + "/start?" + urlencode({"to": url}),), "Safari")
            mac.stop = StopToken()
            agent = loop.Agent(mac, SimpleNamespace(), on_event=lambda e: None, confirm=lambda q: False)
            agent._trace, agent._silent = Trace(None), ""  # what `run` sets
            before = agent._observe()
            link = next(e for e in before.elements if e.name == "Go there")
            began = time.monotonic()
            mac.click(link)
            after = agent._settle(before, False)
            if after.address is Address.UNREADABLE:  # as `_act` does
                empty, after = after, agent._observe()
                after = agent._settle(empty, False)
            took[new].append(time.monotonic() - began)
            if real:  # against what is there in the end
                time.sleep(4)
                had[new].append((in_page(after), in_page(mac.observe())))
            else:
                had[new].append(any("Result 8" in e.name for e in after.elements))
        print(f"{name[:44]:44} " + " | ".join(
            f"{'new' if new else 'old'} {' '.join(f'{a}/{b}' for a, b in had[new]) if real else f'{sum(had[new])}/{times}'}"
            f"  {statistics.median(took[new]):.1f} s, longest {max(took[new]):.1f}" for new in (False, True)), flush=True)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=["signals", "waits"])
    p.add_argument("--real", action="store_true")
    p.add_argument("--only", default="")
    p.add_argument("--times", type=int, default=3)
    p.add_argument("--port", type=int, default=9777)
    args = p.parse_args()
    base, mac = serve(), LoadingMac(args.port, real_sites=True)
    mac.base = base
    pages = [(u, u, 0) for u in REAL] if args.real else [(n, base + path, s) for n, path, s in PAGES]
    pages = [p for p in pages if args.only in p[0]]
    try:
        if args.what == "waits":
            waits(mac, pages, args.times)
            return
        for name, url, s in pages:
            mac.reset((base + "/start?to=/x",), "Safari")
            signals(mac, name, url, 8 if args.real else 4.5 if s is None or s >= 3 else 2.5)
    finally:
        mac.shut()


if __name__ == "__main__":
    main()

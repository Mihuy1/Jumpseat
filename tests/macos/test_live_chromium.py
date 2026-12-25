"""How the backend deals with a Chromium page, in a separate browser with a throwaway profile."""
from __future__ import annotations

import http.server
import json
import subprocess
import threading
import time

import pytest

pytestmark = pytest.mark.live

PAGE = """<!doctype html><title>Jumpseat page</title><meta charset=utf-8>
<style>body{font:15px sans-serif;margin:16px;height:3000px}.card{margin:6px 0}</style>
<h1>Orders</h1><p>Two <b>open</b> orders today</p>
<label for=who>Customer</label> <input id=who><br>
<input id=query type=search placeholder="Find orders" value="old text"><br>
<label>Secret <input id=pw type=password value=hunter2></label><br>
<div id=note contenteditable aria-label=Message role=textbox aria-multiline=true
 style="border:1px solid;width:300px;height:50px"></div>
<label><input type=checkbox id=gift> Gift wrap</label>
<select id=size aria-label=Size><option>Small<option>Large</select>
<div class=card>Tom <button onclick="say('delete Tom')">Delete</button></div>
<div class=card>Anna <button onclick="say('delete Anna')">Delete</button></div>
<div id=tile style="width:140px" onclick="say('tile')">Clickable tile</div>
<a href="#there" onclick="say('link')">Read more</a>
<div style="position:absolute;top:2500px"><button>Far below</button></div>
<script>
const say = what => fetch('/log', {method: 'POST', body: JSON.stringify(what)});
who.oninput = () => say('who=' + who.value);
query.oninput = () => say('find=' + query.value);
note.oninput = () => say('note=' + note.innerText);
gift.onchange = () => say('gift=' + gift.checked);
let t; onscroll = () => { clearTimeout(t); t = setTimeout(() => say('scroll=' + scrollY), 150) };
</script>"""


@pytest.fixture(scope="module")
def page(tmp_path_factory, start_guarded):
    from playwright.sync_api import sync_playwright

    log: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(PAGE.encode() if self.path == "/" else b"")

        def do_POST(self):
            log.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with sync_playwright() as p:
        binary = p.chromium.executable_path
    folder = tmp_path_factory.mktemp("chromium")

    def launch():
        return subprocess.Popen(
            [
                binary, f"--user-data-dir={folder}", "--no-first-run", "--use-mock-keychain",
                "--no-default-browser-check", "--disable-sync", "--disable-extensions",
                "--window-position=15,60", "--window-size=620,700",
                f"http://127.0.0.1:{server.server_port}/",
            ],
            cwd=folder, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    with start_guarded(launch) as desktop:
        desktop.log = log
        yield desktop
    server.shutdown()


def wait_for(log, entry, seconds=2):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if entry in log:
            return
        time.sleep(0.03)
    raise AssertionError(f"{entry!r} not in {log[-5:]}")


def settle(desktop):
    """The page's tree reaches the accessibility side a moment after the page changes."""
    time.sleep(0.4)
    return desktop.observe()


def test_tree_appears_and_is_well_named(page):
    started = time.perf_counter()
    seen = page.observe()
    first = time.perf_counter() - started
    end = time.monotonic() + 5
    while time.monotonic() < end and "Customer" not in [e.name for e in seen.elements]:
        time.sleep(0.2)
        seen = page.observe()
    started = time.perf_counter()
    seen = page.observe()
    again = time.perf_counter() - started
    print(f"\nchromium observe: first {first * 1000:.0f} ms, then {again * 1000:.0f} ms, "
          f"{len(seen.elements)} elements, window {seen.window!r}")
    for e in seen.elements:
        print("  ", e.role, repr(e.name), e.value, repr(e.context))
    names = [(e.role, e.name) for e in seen.elements]
    for expected in [
        ("textfield", "Customer"), ("textfield", "Find orders"), ("textarea", "Message"),
        ("checkbox", "Gift wrap"), ("combobox", "Size"), ("link", "Read more"),
        ("button", "Clickable tile"), ("text", "Two open orders today"),
    ]:
        assert names.count(expected) == 1, expected
    assert ("button", "Far below") not in names
    customer = next(e for e in seen.elements if e.name == "Customer")
    assert customer.context == ""  # not the page title again
    assert seen.dialog == ""
    assert [e.context for e in seen.elements if e.name == "Delete"] == ["Tom", "Anna"]
    secret = next(e for e in seen.elements if e.name.startswith("Secret"))
    assert secret.secure and secret.value is None
    assert seen.url.startswith("http://127.0.0.1")


def test_presses(page):
    page.click(page.find("Delete", context="Anna"))
    wait_for(page.log, "delete Anna")
    page.click(page.find("Clickable tile"))
    wait_for(page.log, "tile")
    page.click(page.find("Read more"))
    wait_for(page.log, "link")
    page.click(page.find("Gift wrap"))
    wait_for(page.log, "gift=true")
    settle(page)
    assert page.find("Gift wrap").checked


def test_typing_fires_input_events(page):
    page.set_text(page.find("Customer"), "Zoë Müller 👋 and a longer name")
    wait_for(page.log, "who=Zoë Müller 👋 and a longer name")
    page.set_text(page.find("Find orders"), "new")
    wait_for(page.log, "find=new")
    page.set_text(page.find("Message"), "first line\nsecond")
    wait_for(page.log, "note=first line\nsecond")
    settle(page)
    page.set_text(page.find("Message"), "short")
    wait_for(page.log, "note=short")


def test_native_select_menu(page):
    settle(page)
    page.click(page.find("Size"))
    time.sleep(0.6)
    options = page.observe().elements
    print("\nselect menu:", [(e.role, e.name) for e in options])
    page.click(next(e for e in options if e.name == "Large"))
    settle(page)
    assert page.find("Size").value == "Large"


def test_scrolling(page):
    page.scroll("down")
    end = time.monotonic() + 2
    while time.monotonic() < end and not any(str(x).startswith("scroll=") for x in page.log):
        time.sleep(0.05)
    offsets = [float(x[7:]) for x in page.log if str(x).startswith("scroll=")]
    print("\nscrolled to", offsets)
    assert offsets and offsets[-1] > 200

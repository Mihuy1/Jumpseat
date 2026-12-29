"""Privacy, safety, local failure, dry-run, and trace hygiene for on-demand screenshots (#16)."""
from __future__ import annotations

import base64
import io
import json
from dataclasses import replace

import pytest
from fake import FakeDesktop, Watched, call, changed_screen, click, el, finish, plain, run, screen
from PIL import Image

from jumpseat.desktop import base
from jumpseat.model.client import Garbled, encode_png
from jumpseat.never import Never
from jumpseat.types import Address, Area, Capture, DesktopError, Element, Observation, Rect

NEVER = Never(sites=("login.mybank.example",), file="~/config.toml", tab_words=("Netbank", "OP"))
SECRET = ("mybank", "my bank", "netbank")
RED, GREEN, GREY = (255, 0, 0), (0, 255, 0), (128, 128, 128)


def know(text: str) -> dict:
    return call("answer", asked_to_know=True, content=text)


def tab(id: int, name: str, x: float, w: float = 100, **more) -> Element:
    return Element(id, "tab", name, Rect(x, 10, w, 30), **more)


def browser_window(*tabs: Element, page: tuple[Element, ...] = (), **more) -> Observation:
    first = replace(tabs[0], selected=True)
    elements = [first, *tabs[1:], Element(90, "link", "Read more", Rect(20, 200, 80, 20), page=True), *page]
    more.setdefault("tabs", tuple((t.name, t.rect) for t in tabs))
    return plain(Observation(
        "Chrome",
        "com.google.Chrome",
        **{
            "window": "News",
            "elements": elements,
            "window_key": "1:1",
            "url": "https://news.example/",
            "address": Address.WEBSITE,
            "areas": (
                Area("main content", tuple(e.id for e in elements if e.page)),
                Area("tabs", tuple(t.id for t in tabs)),
            ),
            **more,
        },
    ))


NEWS, PHOTOS = tab(1, "News", 100), tab(4, "Photoshop tips", 400)
BANK, WORD = tab(2, "(1) MyBank – Log in", 200), tab(3, "Netbank | Welcome", 300)
BROWSER = browser_window(NEWS, BANK, WORD, PHOTOS)

PAGE = screen(el(1, "button", "Next"), el(2, "text", "Chart"), window="Report")
NEXT_PAGE = screen(el(1, "button", "Done"), el(2, "text", "Page 2"), window="Report 2")
HIDDEN = [el(1, "button", "HIDDEN balance 1,234"), el(2, "textfield", "HIDDEN field", focused=True)]
BLOCKED_PLACES = {
    "site": {"window": "HIDDEN Bank", "url": "https://login.mybank.example/HIDDEN",
             "address": Address.WEBSITE, "dialog": "HIDDEN dialog"},
    "app": {"app": "Discord", "app_id": "com.hnc.Discord", "window": "HIDDEN chat"},
    "unreadable": {"window": "HIDDEN maybe", "address": Address.UNREADABLE},
}


class PaintedDesktop(FakeDesktop):
    """Paints every tab red on a green background at 1:1 scale (width <= OVERVIEW_WIDTH so PNG is not resized)."""

    def capture(self, alone: bool = False) -> Capture:
        assert alone is True
        image = Image.new("RGB", (800, 400), GREEN)
        for _name, rect in self.now.tabs or ():
            x, y = int(rect.x + 50), int(rect.y + 20)
            image.paste(RED, (x, y, int(x + rect.w), int(y + rect.h)))
        self.captures += 1
        self.capture_alone.append(alone)
        self.image = image
        return Capture(image, (-50, -20), 1)


def image_urls(messages: list[dict]) -> list[str]:
    urls = []
    for message in messages:
        content = message["content"]
        if isinstance(content, list):
            for part in content:
                if part.get("type") == "image_url":
                    urls.append(part["image_url"]["url"])
    return urls


def decode_data_url(url: str) -> Image.Image:
    prefix = "data:image/png;base64,"
    assert url.startswith(prefix)
    return Image.open(io.BytesIO(base64.b64decode(url.removeprefix(prefix))))


def trace_records(runs) -> list[dict]:
    path = next(runs.glob("*.jsonl"))
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.fixture(autouse=True)
def impatient(monkeypatch):
    monkeypatch.setattr(base, "PAGE_PATIENCE", 0.05)


# --- Privacy: alone=True, Blocked-tab masking, and mid-capture shifts ---


def test_screenshot_masks_hidden_blocked_tabs_and_preserves_original_image(runs):
    group = ("group MyBank stuff - 1 Tab", Rect(520, 15, 60, 20))
    desktop = PaintedDesktop(replace(BROWSER, tabs=(*BROWSER.tabs, group)))
    model = Watched(call("screenshot"), know("It is green."))

    result = run(desktop, model=model, never=NEVER, host="api.example.com", request="what color is the page?")

    assert result.outcome.status == "done"
    assert result.outcome.only_answered is True
    assert desktop.captures == 1
    assert desktop.capture_alone == [True]

    [url] = image_urls(model.all_messages[1])
    sent_image = decode_data_url(url)
    assert sent_image.size == (800, 400)

    def sent_pixel(sx: float, sy: float) -> tuple[int, int, int]:
        return sent_image.getpixel((int(sx + 50), int(sy + 20)))

    # Hidden Blocked tabs and tab group are masked grey.
    for _name, (x, y, w, h) in (BROWSER.tabs[1], BROWSER.tabs[2], group):
        for px, py in ((x, y), (x + w - 1, y), (x + w / 2, y + h / 2), (x, y + h - 1), (x + w - 1, y + h - 1)):
            assert sent_pixel(px, py) == GREY

    # Non-blocked tabs and page content remain visible.
    assert sent_pixel(150, 25) == sent_pixel(450, 25) == RED
    assert sent_pixel(150, 100) == GREEN
    # Original capture image was not mutated in place.
    assert desktop.image.getpixel((300, 45)) == RED

    logs = "".join(f.read_text() for f in runs.glob("*.jsonl")).replace("“login.mybank.example”", "")
    for word in SECRET:
        assert word not in model.given.casefold()
        assert word not in logs.casefold()


@pytest.mark.parametrize("when", ["before", "during"])
@pytest.mark.parametrize("place", ["site", "app", "unreadable", "other_window"])
def test_screenshot_withholds_image_and_reobserves_on_mid_capture_window_change(runs, when, place):
    never = Never(("Discord",), ("mybank.example",), "~/config.toml")
    other = (screen(*HIDDEN, **BLOCKED_PLACES[place]) if place in BLOCKED_PLACES
             else replace(NEXT_PAGE, window_key="Safari:2"))
    desktop = FakeDesktop(PAGE)

    def capture(alone: bool = False) -> Capture:
        assert alone is True
        desktop.captures += 1
        if when == "during":
            desktop.now = other
        return Capture(Image.new("RGB", (200, 100), RED), (0, 0), 1)

    def ask_screenshot() -> dict:
        if when == "before":
            desktop.now = other
        return call("screenshot")

    desktop.capture = capture
    model = Watched(ask_screenshot, finish())

    result = run(desktop, model=model, never=never, host="api.example.com", request="what is on screen?")

    assert desktop.captures == (1 if when == "during" else 0)
    assert len(model.all_messages) == 2
    assert not image_urls(model.all_messages[0])
    assert not image_urls(model.all_messages[1])
    assert "The screen changed before it could be done" in model.prompts[1]
    assert "HIDDEN" not in model.given
    logs = "".join(f.read_text() for f in runs.glob("*.jsonl"))
    assert "HIDDEN" not in logs
    decisions = [r for r in trace_records(runs) if r["kind"] == "decision"]
    assert [d["screenshot"] for d in decisions] == [False, False]
    assert result.sent == []


@pytest.mark.parametrize("when", ["before", "during"])
def test_screenshot_withholds_image_and_reobserves_on_mid_capture_blocked_tab_shift(runs, when):
    desktop = PaintedDesktop(BROWSER)
    moved = browser_window(NEWS, replace(BANK, rect=Rect(260, 10, 100, 30)), WORD, PHOTOS)
    take = desktop.capture

    def capture(alone: bool = False) -> Capture:
        pic = take(alone)
        if when == "during":
            desktop.now = moved
        return pic

    def ask_screenshot() -> dict:
        if when == "before":
            desktop.now = moved
        return call("screenshot")

    desktop.capture = capture
    model = Watched(ask_screenshot, finish())

    run(desktop, model=model, never=NEVER, host="api.example.com", request="describe this")

    assert len(model.all_messages) == 2
    assert not image_urls(model.all_messages[1])
    assert "The screen changed before it could be done" in model.prompts[1]
    decisions = [r for r in trace_records(runs) if r["kind"] == "decision"]
    assert [d["screenshot"] for d in decisions] == [False, False]


@pytest.mark.parametrize("when", ["before", "during"])
@pytest.mark.parametrize(
    "sensitive",
    [
        screen(el(1, "button", "Next"), el(2, "text", "Chart"), window="Report", secure_input=True),
        screen(el(1, "textfield", "Password", secure=True, focused=True), el(2, "text", "Chart"), window="Report"),
    ],
    ids=["secure_input", "focused_password"],
)
def test_screenshot_withholds_image_when_password_state_appears_mid_capture(when, sensitive):
    desktop = FakeDesktop(PAGE)

    def capture(alone: bool = False) -> Capture:
        assert alone is True
        desktop.captures += 1
        if when == "during":
            desktop.now = sensitive
        return Capture(Image.new("RGB", (200, 100), RED), (0, 0), 1)

    def ask_screenshot() -> dict:
        if when == "before":
            desktop.now = sensitive
        return call("screenshot")

    desktop.capture = capture
    model = Watched(ask_screenshot, finish())

    run(desktop, model=model, host="api.example.com", request="what is on screen?")

    assert desktop.captures == (1 if when == "during" else 0)
    assert len(model.all_messages) == 2
    assert not image_urls(model.all_messages[1])
    assert "The screen changed before it could be done" in model.prompts[1]


@pytest.mark.parametrize("sensitive", [
    screen(el(1, "button", "Next"), el(2, "text", "Chart"), window="Report", secure_input=True),
    screen(el(1, "textfield", "Password", secure=True, focused=True), el(2, "text", "Chart"), window="Report"),
    replace(PAGE, app="Terminal", app_id="com.apple.Terminal"),
], ids=["secure_input", "focused_password", "blocked"])
def test_screenshot_is_not_sent_when_the_window_becomes_sensitive_after_capture(runs, sensitive):
    desktop = FakeDesktop(PAGE)
    observe, after_capture = desktop.observe, []

    def later():
        if desktop.captures:
            after_capture.append(1)
            if len(after_capture) == 2:  # the check after the capture still sees the old screen
                desktop.now = sensitive
        return observe()

    desktop.observe = later
    model = Watched(call("screenshot"), finish())

    run(desktop, model=model, host="api.example.com", request="what is on screen?")

    assert desktop.captures == 1
    assert len(model.all_messages) == 2
    assert not image_urls(model.all_messages[1])
    assert "you did not get to see it" in model.prompts[1]
    records = trace_records(runs)
    if any(r["kind"] == "concealed" for r in records):
        assert any(r["kind"] == "result" and "text" not in r for r in records)
    else:
        assert [r["screenshot"] for r in records if r["kind"] == "decision"] == [False, False]
        assert any(r["kind"] == "result" and "you did not get to see it" in r.get("text", "") for r in records)


# --- Safety refusals: Blocked windows, active secure_input, focused password fields ---


@pytest.mark.parametrize(
    "place, never",
    [
        ({"app": "Terminal", "app_id": "com.apple.Terminal"}, Never()),
        ({"app": "1Password", "app_id": "com.1password.1password"}, Never()),
        ({"app": "SecurityAgent", "app_id": "com.apple.SecurityAgent"}, Never()),
        ({"app": "System Settings", "app_id": "com.apple.systempreferences", "window": "Privacy & Security"}, Never()),
        ({"app": "Jumpseat", "app_id": "x.jumpseat"}, Never()),
        ({"dialog": "“Zoom” would like to access the microphone."}, Never()),
        ({"url": "https://vault.bitwarden.com/#/vault"}, Never()),
        ({"address": Address.OTHER, "addresses": ("chrome://password-manager/passwords",)}, Never()),
        (BLOCKED_PLACES["app"], Never(("Discord",), ("mybank.example",), "~/config.toml")),
        (BLOCKED_PLACES["site"], Never(("Discord",), ("mybank.example",), "~/config.toml")),
        (BLOCKED_PLACES["unreadable"], Never(("Discord",), ("mybank.example",), "~/config.toml")),
    ],
)
def test_screenshot_refused_on_blocked_windows(runs, place, never):
    desktop = FakeDesktop(screen(*HIDDEN, **place))
    model = Watched(call("screenshot"), know("Should not be called"))

    result = run(desktop, model=model, never=never, mode="nothing", host="api.example.com")

    assert result.outcome.status == "refused"
    assert desktop.captures == 0
    assert len(model.all_messages) == 1
    assert "HIDDEN" not in model.given
    assert "HIDDEN" not in "".join(f.read_text() for f in runs.glob("*.jsonl"))


@pytest.mark.parametrize(
    "obs, expected",
    [
        (screen(el(1, "textfield", "Name"), secure_input=True), "password is being entered"),
        (screen(el(1, "textfield", "Password", secure=True, focused=True)), "password field"),
    ],
    ids=["secure_input", "focused_password"],
)
def test_screenshot_refused_on_secure_input_or_focused_password_field(runs, obs, expected):
    desktop = FakeDesktop(obs)
    model = Watched(call("screenshot"), know("Should not be called"))

    result = run(desktop, model=model, mode="nothing", host="api.example.com", request="describe the screen")

    assert result.outcome.status == "refused"
    assert expected in result.outcome.message.lower()
    assert desktop.captures == 0
    assert len(model.all_messages) == 1
    assert any(r["kind"] == "concealed" for r in trace_records(runs))


def test_screenshot_allowed_when_password_field_is_not_focused():
    obs = screen(el(1, "textfield", "Password", secure=True, focused=False), el(2, "text", "Logo"))
    desktop = FakeDesktop(obs)
    model = Watched(call("screenshot"), know("Blue logo."))

    result = run(desktop, model=model, host="api.example.com", request="what color is the logo?")

    assert result.outcome.status == "done"
    assert result.outcome.answer == "Blue logo."
    assert desktop.captures == 1


# --- Approval mode: never prompts in "Approve some" mode ---


def test_screenshot_never_prompts_in_approve_some_mode():
    serious = screen(
        el(1, "button", "Delete permanently"),
        el(2, "button", "Send"),
        window="Report — Edited",
        dialog="Delete this photo?",
    )
    desktop = FakeDesktop(serious)
    model = Watched(call("screenshot"), know("A delete confirmation dialog."))

    result = run(desktop, model=model, mode="some", allow=False, host="api.example.com", request="what is shown?")

    assert result.asked == []
    assert result.outcome.status == "done"
    assert result.outcome.answer == "A delete confirmation dialog."
    assert desktop.captures == 1


# --- Local failure on DesktopError: immediate failure, zero additional model calls ---


@pytest.mark.parametrize(
    "error_text, expected",
    [
        ("Screen Recording permission is required to capture the window.", "Screen Recording permission is required to capture the window."),
        ("display is unavailable", "Display is unavailable"),
        ("", "Could not take a screenshot."),
    ],
)
def test_screenshot_capture_desktop_error_fails_locally_with_zero_extra_model_calls(error_text, expected):
    desktop = FakeDesktop(PAGE)

    def fail_capture(alone: bool = False) -> Capture:
        raise DesktopError(error_text)

    desktop.capture = fail_capture
    model = Watched(call("screenshot"), know("Should not be called"))

    result = run(desktop, model=model, host="api.example.com", request="what color is the chart?")

    assert result.outcome.status == "failed"
    assert expected in result.outcome.message
    assert result.outcome.message[0].isupper()
    assert len(model.all_messages) == 1
    assert result.outcome.steps == 0


def test_screenshot_capture_error_is_not_masked_when_reobserve_also_fails():
    desktop = FakeDesktop(PAGE)
    observe = desktop.observe
    failed = False

    def fail_capture(alone: bool = False) -> Capture:
        nonlocal failed
        failed = True
        raise DesktopError("Screen Recording permission is missing.")

    def fragile_observe():
        if failed:
            raise DesktopError("accessibility unavailable")
        return observe()

    desktop.capture = fail_capture
    desktop.observe = fragile_observe
    model = Watched(call("screenshot"), know("Should not be called"))

    result = run(desktop, model=model, host="api.example.com", request="what is shown?")

    assert result.outcome.status == "failed"
    assert "Screen Recording permission is missing." in result.outcome.message
    assert "accessibility unavailable" not in result.outcome.message
    assert len(model.all_messages) == 1


def test_window_that_goes_away_during_capture_is_looked_at_again_instead_of_failing():
    desktop = FakeDesktop(PAGE)

    def gone(alone: bool = False) -> Capture:
        desktop.now = replace(NEXT_PAGE, window_key="Safari:2")
        raise DesktopError("the window went away")

    desktop.capture = gone
    model = Watched(call("screenshot"), know("Page 2."))

    result = run(desktop, model=model, host="api.example.com", request="what is shown?")

    assert result.outcome.answer == "Page 2."
    assert not image_urls(model.all_messages[1])
    assert "The screen changed before it could be done" in model.prompts[1]


def test_screenshot_capture_error_after_earlier_action_preserves_what_was_done():
    desktop = FakeDesktop(PAGE, {("click", "Next"): NEXT_PAGE})

    def fail_capture(alone: bool = False) -> Capture:
        raise DesktopError("Screen Recording permission is missing.")

    desktop.capture = fail_capture
    model = Watched(click(1), call("screenshot"), know("Should not be called"))

    result = run(desktop, model=model, host="api.example.com", request="click next and inspect")

    assert result.outcome.status == "failed"
    assert result.outcome.steps == 1
    assert "Clicked “Next”" in result.outcome.message
    assert "Then I had to stop." in result.outcome.message
    assert "Screen Recording permission is missing." in result.outcome.message
    assert len(model.all_messages) == 2


@pytest.mark.parametrize(
    "tabs, elements",
    [
        (None, BROWSER.elements),
        ((("MyBank", Rect(float("nan"), 10, 100, 30)),), []),
    ],
    ids=["missing_tabs", "nan_tab_rect"],
)
def test_screenshot_unverifiable_blocked_tabs_fails_locally_with_zero_extra_model_calls(tabs, elements):
    desktop = PaintedDesktop(changed_screen(BROWSER, tabs=tabs, elements=elements, areas=()))
    model = Watched(call("screenshot"), know("Should not be called"))

    result = run(desktop, model=model, never=NEVER, host="api.example.com", request="what is on screen?")

    assert result.outcome.status == "failed"
    lowered = result.outcome.message.lower()
    assert "off limits" in lowered
    assert "so i took none" in lowered
    assert "choose from the list" not in lowered
    assert desktop.captures == 0
    assert len(model.all_messages) == 1


# --- Dry-run mode ---


def test_screenshot_dry_run_stops_before_capturing_and_reports_planned_action():
    desktop = FakeDesktop(PAGE)
    model = Watched(call("screenshot"), know("Should not be called"))

    result = run(desktop, model=model, dry_run=True, host="api.example.com", request="what color is the chart?")

    assert result.outcome.status == "unverified"
    assert "Dry run" in result.outcome.message
    assert "Take a screenshot" in result.outcome.message
    assert desktop.captures == 0
    assert len(model.all_messages) == 1
    assert not image_urls(model.all_messages[0])


def test_screenshot_dry_run_still_refuses_blocked_or_secure_screen():
    desktop = FakeDesktop(screen(el(1, "textfield", "Password", secure=True, focused=True)))
    model = Watched(call("screenshot"))

    result = run(desktop, model=model, dry_run=True, host="api.example.com")

    assert result.outcome.status == "refused"
    assert desktop.captures == 0


# --- Decision trace hygiene ---


def test_decision_trace_records_screenshot_without_base64_payload(runs):
    desktop = FakeDesktop(PAGE, {("click", "Next"): NEXT_PAGE})
    img = Image.new("RGB", (320, 200), color=(40, 180, 90))
    desktop.capture_image = img
    encoded_b64 = encode_png(img).removeprefix("data:image/png;base64,")
    model = Watched(call("screenshot"), click(1), know("Green chart."))

    result = run(desktop, model=model, host="api.example.com", request="inspect and click next")

    assert result.outcome.status == "done"
    raw_trace = next(runs.glob("*.jsonl")).read_text(encoding="utf-8")
    assert "data:image/png;base64," not in raw_trace
    assert encoded_b64 not in raw_trace

    decisions = [r for r in trace_records(runs) if r["kind"] == "decision"]
    assert len(decisions) == 3
    assert [d["screenshot"] for d in decisions] == [False, True, False]


def test_decision_trace_records_screenshot_on_garbled_retry_without_base64(runs):
    desktop = FakeDesktop(PAGE)
    img = Image.new("RGB", (200, 100), color=(10, 20, 200))
    desktop.capture_image = img
    encoded_b64 = encode_png(img).removeprefix("data:image/png;base64,")

    class FlakyOnce(Watched):
        def __init__(self, *answers):
            super().__init__(*answers)
            self.calls = 0

        def complete(self, messages, schema, stop=None, **how):
            self.calls += 1
            if self.calls == 2:
                raise Garbled("cut off")
            return super().complete(messages, schema, stop, **how)

    model = FlakyOnce(call("screenshot"), know("Blue."))
    result = run(desktop, model=model, host="api.example.com", request="what color?")

    assert result.outcome.status == "done"
    raw_trace = next(runs.glob("*.jsonl")).read_text(encoding="utf-8")
    assert "data:image/png;base64," not in raw_trace
    assert encoded_b64 not in raw_trace

    decisions = [r for r in trace_records(runs) if r["kind"] == "decision"]
    assert len(decisions) == 3
    assert [d["screenshot"] for d in decisions] == [False, True, True]
    assert len(image_urls(model.all_messages[-1])) == 1  # the second try sees it too

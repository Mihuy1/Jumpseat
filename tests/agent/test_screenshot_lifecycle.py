"""Multi-step screenshot lifecycle: repeat guard and stale-capture invalidation (#17)."""
from __future__ import annotations

import base64
import io
from dataclasses import replace

import pytest
from fake import FakeDesktop, Watched, call, click, el, run, screen
from PIL import Image

from jumpseat.types import Address

PAGE = screen(el(1, "button", "Next"), el(2, "text", "Chart"), window="Report")
PAGE_WITH_URL = screen(
    el(1, "button", "Next"),
    el(2, "text", "Chart"),
    window="Report",
    url="https://example.com/page-1",
    address=Address.WEBSITE,
)


def know(text: str) -> dict:
    return call("answer", asked_to_know=True, content=text)


def image_urls(messages: list[dict]) -> list[str]:
    urls = []
    for message in messages:
        content = message["content"]
        if isinstance(content, list):
            for part in content:
                if part.get("type") == "image_url":
                    urls.append(part["image_url"]["url"])
    return urls


def center_rgb(url: str) -> tuple[int, int, int]:
    prefix = "data:image/png;base64,"
    assert url.startswith(prefix)
    img = Image.open(io.BytesIO(base64.b64decode(url.removeprefix(prefix)))).convert("RGB")
    return img.getpixel((img.width // 2, img.height // 2))


def test_consecutive_screenshot_on_unchanged_screen_is_prevented_by_repeat_guard():
    desktop = FakeDesktop(PAGE)
    model = Watched(call("screenshot"), call("screenshot"), call("screenshot"))

    result = run(desktop, request="what is on the screen?", model=model, host="api.example.com")

    assert desktop.captures == 1
    assert len(model.all_messages) == 3
    assert image_urls(model.all_messages[0]) == []
    assert len(image_urls(model.all_messages[1])) == 1
    assert image_urls(model.all_messages[2]) == []
    assert "not repeated" in model.prompts[2].lower()
    assert result.outcome.status == "unverified"
    assert "Nothing changed" in result.outcome.message


def test_model_can_answer_after_repeat_guard_blocks_second_screenshot():
    desktop = FakeDesktop(PAGE)
    model = Watched(call("screenshot"), call("screenshot"), know("It is a bar chart."))

    result = run(desktop, request="what chart is shown?", model=model, host="api.example.com")

    assert desktop.captures == 1
    assert len(model.all_messages) == 3
    assert len(image_urls(model.all_messages[1])) == 1
    assert image_urls(model.all_messages[2]) == []
    assert "not repeated" in model.prompts[2].lower()
    assert (result.outcome.status, result.outcome.message, result.outcome.answer) == (
        "done",
        "",
        "It is a bar chart.",
    )
    assert result.outcome.only_answered is True
    assert result.outcome.steps == 0


def test_fresh_screenshot_allowed_after_scrolling():
    top = screen(el(1, "text", "Top chart"), el(2, "button", "Details"), window="Report")
    bottom = screen(el(1, "text", "Bottom chart"), el(2, "button", "Export"), window="Report")
    images = [
        Image.new("RGB", (200, 120), color=(220, 30, 30)),
        Image.new("RGB", (200, 120), color=(30, 80, 220)),
    ]

    desktop = FakeDesktop(top, {("scroll", "down"): bottom})
    original_capture = desktop.capture

    def capture(alone=False):
        desktop.capture_image = images[desktop.captures]
        return original_capture(alone=alone)

    desktop.capture = capture
    model = Watched(
        call("screenshot"),
        call("scroll", direction="down"),
        call("screenshot"),
        know("Top is red, bottom is blue."),
    )

    result = run(desktop, request="compare both charts", model=model, host="api.example.com")

    assert result.outcome.status == "done"
    assert result.outcome.answer == "Top is red, bottom is blue."
    assert result.outcome.steps == 1
    assert desktop.captures == 2
    assert len(model.all_messages) == 4
    assert image_urls(model.all_messages[0]) == []
    assert center_rgb(image_urls(model.all_messages[1])[0]) == (220, 30, 30)
    assert image_urls(model.all_messages[2]) == []
    assert center_rgb(image_urls(model.all_messages[3])[0]) == (30, 80, 220)


def test_fresh_screenshot_allowed_after_navigating_to_another_image():
    photo1 = screen(
        el(1, "button", "Next"),
        el(2, "text", "Photo 1"),
        window="Gallery - Photo 1",
        url="https://photos.example/1",
        address=Address.WEBSITE,
    )
    photo2 = screen(
        el(1, "button", "Previous"),
        el(2, "text", "Photo 2"),
        window="Gallery - Photo 2",
        url="https://photos.example/2",
        address=Address.WEBSITE,
    )
    images = [
        Image.new("RGB", (200, 120), color=(220, 30, 30)),
        Image.new("RGB", (200, 120), color=(30, 200, 60)),
    ]

    desktop = FakeDesktop(photo1, {("click", "Next"): photo2})
    original_capture = desktop.capture

    def capture(alone=False):
        desktop.capture_image = images[desktop.captures]
        return original_capture(alone=alone)

    desktop.capture = capture
    model = Watched(
        call("screenshot"),
        click(1),
        call("screenshot"),
        know("Photo 1 is red, photo 2 is green."),
    )

    result = run(desktop, request="check both photos", model=model, host="api.example.com")

    assert result.outcome.status == "done"
    assert result.outcome.answer == "Photo 1 is red, photo 2 is green."
    assert result.outcome.steps == 1
    assert desktop.captures == 2
    assert len(model.all_messages) == 4
    assert image_urls(model.all_messages[0]) == []
    assert center_rgb(image_urls(model.all_messages[1])[0]) == (220, 30, 30)
    assert image_urls(model.all_messages[2]) == []
    assert center_rgb(image_urls(model.all_messages[3])[0]) == (30, 200, 60)


def test_pause_before_next_decision_discards_pending_screenshot_and_allows_fresh_capture():
    images = [
        Image.new("RGB", (200, 120), color=(220, 30, 30)),
        Image.new("RGB", (200, 120), color=(30, 80, 220)),
    ]
    desktop = FakeDesktop(PAGE)
    original_capture = desktop.capture

    def capture(alone=False):
        desktop.capture_image = images[desktop.captures]
        captured = original_capture(alone=alone)
        if desktop.captures == 1:
            desktop.stop.pause(0.03)
        return captured

    desktop.capture = capture
    model = Watched(call("screenshot"), call("screenshot"), know("It is blue now."))

    result = run(desktop, request="what color is it?", model=model, host="api.example.com")

    assert "paused" in [e.kind for e in result.events]
    assert result.outcome.status == "done"
    assert result.outcome.answer == "It is blue now."
    assert desktop.captures == 2
    assert len(model.all_messages) == 3
    assert image_urls(model.all_messages[0]) == []
    # Pre-pause red screenshot must be discarded before Turn 2.
    assert image_urls(model.all_messages[1]) == []
    assert "you did not get to see it" in model.prompts[1]
    # Fresh post-pause blue screenshot is attached on Turn 3.
    assert center_rgb(image_urls(model.all_messages[2])[0]) == (30, 80, 220)


def test_pauses_while_deciding_on_a_screenshot_allow_another_each_time():
    """The decision is thrown away, and the image with it. That is no going in circles."""
    desktop = FakeDesktop(PAGE)

    def paused():
        desktop.stop.pause(0.03)
        return know("Thrown away.")

    model = Watched(*[call("screenshot"), paused] * 3, call("screenshot"), know("It is blue."))

    result = run(desktop, request="what color is it?", model=model, host="api.example.com")

    assert result.outcome.answer == "It is blue."
    assert desktop.captures == 4
    assert [len(image_urls(m)) for m in model.all_messages] == [0, 1] * 4
    assert "you did not get to see it" in model.prompts[2]
    assert "you may be going in circles" not in model.prompts[-1]


def test_pause_drops_repeated_screenshot_warning_and_allows_another_capture():
    page_b = screen(el(1, "button", "Back"), el(2, "text", "Other"), window="Other")
    desktop = FakeDesktop(PAGE, {("click", "Next"): page_b, ("click", "Back"): PAGE})
    original_capture = desktop.capture

    def capture(alone=False):
        captured = original_capture(alone=alone)
        if desktop.captures == 2:
            desktop.stop.pause(0.03)
        return captured

    desktop.capture = capture
    model = Watched(
        call("screenshot"),
        click(1),
        click(1),
        call("screenshot"),
        call("screenshot"),
        know("Got it."),
    )

    result = run(desktop, request="check it again", model=model, host="api.example.com")

    assert result.outcome.status == "done"
    assert result.outcome.answer == "Got it."
    assert desktop.captures == 3
    assert "you did not get to see it" in model.prompts[4]
    assert "you may be going in circles" not in model.prompts[4]
    assert len(image_urls(model.all_messages[5])) == 1


@pytest.mark.parametrize(
    "changed_screen",
    [
        pytest.param(
            replace(PAGE_WITH_URL, app_id="com.apple.Notes"),
            id="different-app-id",
        ),
        pytest.param(
            replace(PAGE_WITH_URL, address=Address.UNREADABLE),
            id="different-address",
        ),
        pytest.param(
            screen(
                el(1, "text", "Other"),
                window="Report",
                window_key="Safari:2",
                url="https://example.com/page-1",
                address=Address.WEBSITE,
            ),
            id="different-window-key",
        ),
        pytest.param(
            screen(
                el(1, "text", "Page 2"),
                window="Report",
                url="https://example.com/page-2",
                address=Address.WEBSITE,
            ),
            id="different-url",
        ),
        pytest.param(
            screen(
                el(1, "text", "Report 2"),
                window="Report 2",
                url="https://example.com/page-1",
                address=Address.WEBSITE,
            ),
            id="different-window-title",
        ),
        pytest.param(
            screen(
                el(1, "button", "OK"),
                window="Report",
                url="https://example.com/page-1",
                address=Address.WEBSITE,
                dialog="Save changes?",
            ),
            id="dialog-opened",
        ),
    ],
)
def test_window_or_page_change_before_next_decision_discards_pending_screenshot(changed_screen):
    images = [
        Image.new("RGB", (200, 120), color=(220, 30, 30)),
        Image.new("RGB", (200, 120), color=(30, 200, 60)),
    ]
    desktop = FakeDesktop(PAGE_WITH_URL)
    original_capture = desktop.capture

    def capture(alone=False):
        desktop.capture_image = images[desktop.captures]
        return original_capture(alone=alone)

    original_observe, looks = desktop.observe, []

    def observe():
        if desktop.captures == 1:
            looks.append(1)
            if len(looks) == 2:  # the check right after the capture still sees the old screen
                desktop.now = changed_screen
        return original_observe()

    desktop.capture, desktop.observe = capture, observe
    model = Watched(call("screenshot"), call("screenshot"), know("Green on the new screen."))

    result = run(desktop, request="what color is it?", model=model, host="api.example.com")

    assert result.outcome.status == "done"
    assert result.outcome.answer == "Green on the new screen."
    assert desktop.captures == 2
    assert len(model.all_messages) == 3
    assert image_urls(model.all_messages[0]) == []
    # Stale red screenshot must NOT be sent paired with the changed Screen list.
    assert image_urls(model.all_messages[1]) == []
    assert "you did not get to see it" in model.prompts[1]
    # Fresh green screenshot of the new window/page is attached on Turn 3.
    assert center_rgb(image_urls(model.all_messages[2])[0]) == (30, 200, 60)

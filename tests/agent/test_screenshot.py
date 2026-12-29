"""On-demand screenshot tool for cloud models: schema, prompt, one-shot attachment, and outcome."""
from __future__ import annotations

import base64
import io
import json

import pytest
from fake import FakeDesktop, Watched, call, click, el, run, screen
from PIL import Image

from jumpseat.agent import prompt
from jumpseat.model.client import OVERVIEW_WIDTH

PAGE = screen(el(1, "button", "Next"), el(2, "text", "Chart"), window="Report")
NEXT_PAGE = screen(el(1, "button", "Done"), el(2, "text", "Page 2"), window="Report 2")
TERMINAL = screen(app="Terminal", app_id="com.apple.Terminal")


def know(text: str) -> dict:
    return call("answer", asked_to_know=True, content=text)


def tool_names(schema: dict) -> set[str]:
    return {branch["properties"]["tool_name"]["const"] for branch in schema["properties"]["tool_call"]["anyOf"]}


def screenshot_branch(schema: dict) -> dict:
    for branch in schema["properties"]["tool_call"]["anyOf"]:
        if branch["properties"]["tool_name"]["const"] == "inspect_screen":
            return branch
    raise AssertionError("screenshot tool missing from schema")


def has_image(messages: list[dict]) -> bool:
    for message in messages:
        content = message["content"]
        if isinstance(content, list) and any(part.get("type") == "image_url" for part in content):
            return True
    return False


def decode_data_url(url: str) -> Image.Image:
    prefix = "data:image/png;base64,"
    assert url.startswith(prefix)
    raw = base64.b64decode(url.removeprefix(prefix))
    return Image.open(io.BytesIO(raw))


def test_screenshot_schema_is_cloud_only_and_omitted_on_blocked_windows():
    cloud = run(FakeDesktop(PAGE), know("Red"), host="api.example.com")
    assert "inspect_screen" in tool_names(cloud.model.schemas[0])
    assert screenshot_branch(cloud.model.schemas[0]) == {
        "type": "object",
        "properties": {"tool_name": {"const": "inspect_screen"}},
        "required": ["tool_name"],
        "additionalProperties": False,
    }

    for draws in (False, True):
        local = run(FakeDesktop(PAGE), know("Red"), host="", draws=draws)
        assert not {"screenshot", "inspect_screen"} & tool_names(local.model.schemas[0])
        assert "inspect_screen" not in local.model.messages[0]["content"]  # the schema is also in its prompt

    blocked = run(FakeDesktop(TERMINAL), know("Blocked"), host="api.example.com")
    assert "inspect_screen" not in tool_names(blocked.model.schemas[0])


@pytest.mark.parametrize("draws", [False, True])
def test_cloud_prompt_guides_screenshot_for_visual_inspection_and_sight_for_clicking(draws):
    cloud_sys = prompt.messages("what color is the chart?", [], "screen", draws=draws, cloud=True)[0]["content"]
    assert "inspect_screen clicks nothing" in cloud_sys
    for word in ("photo", "chart", "diagram", "color", "layout"):
        assert word in cloud_sys
    assert "click_by_sight finds one thing on a screenshot and clicks it" in cloud_sys
    assert (prompt.SCREENSHOT_MARKS in cloud_sys) is draws

    local_sys = prompt.messages("what color is the chart?", [], "screen", draws=draws, cloud=False)[0]["content"]
    assert "inspect_screen" not in local_sys
    assert prompt.SCREENSHOT_MARKS not in local_sys


def test_visual_question_captures_alone_attaches_resized_png_and_finishes_with_no_actions():
    desktop = FakeDesktop(PAGE)
    desktop.capture_image = Image.new("RGB", (2560, 1440), color=(220, 40, 40))
    model = Watched(call("screenshot"), know("It is a red chart."))

    result = run(desktop, request="what color is the chart?", model=model, host="api.example.com")
    outcome = result.outcome

    assert (outcome.status, outcome.message, outcome.answer) == ("done", "", "It is a red chart.")
    assert outcome.only_answered is True
    assert outcome.steps == 0
    assert desktop.captures == 1
    assert desktop.capture_alone == [True]
    assert not desktop.sent
    statuses = [e.text for e in result.events if e.kind == "status"]
    assert "Taking a screenshot" in statuses
    assert not any("by sight" in s for s in statuses)

    # Turn 1 had no image; turn 2 had the resized PNG alongside the Screen list.
    assert len(model.all_messages) == 2
    assert not has_image(model.all_messages[0])
    assert has_image(model.all_messages[1])

    turn2_last = model.all_messages[1][-1]["content"]
    assert isinstance(turn2_last, list)
    image_parts = [p for p in turn2_last if p.get("type") == "image_url"]
    text_parts = [p for p in turn2_last if p.get("type") == "text"]
    assert len(image_parts) == 1 and len(text_parts) == 1
    assert "Open app: Safari" in text_parts[0]["text"]
    assert "Chart" in text_parts[0]["text"]

    decoded = decode_data_url(image_parts[0]["image_url"]["url"])
    assert decoded.size == (OVERVIEW_WIDTH, 720)
    assert decoded.convert("RGB").getpixel((decoded.width // 2, decoded.height // 2)) == (220, 40, 40)


def test_a_mark_on_words_only_the_screenshot_shows_does_not_spoil_the_answer():
    """The app runs cloud models with drawing, and they mark what they read in a chart."""
    pears = {"shape": "box", "on": {"id": 2, "words": "Pears", "area": ""}, "to": {"id": 0, "words": ""}, "label": ""}
    answer = call("answer", asked_to_know=True, asked_to_show=True, content="Pears, in purple.", marks=[pears])

    outcome = run(FakeDesktop(PAGE), call("screenshot"), answer, draws=True, host="api.example.com").outcome

    assert (outcome.status, outcome.message, outcome.answer) == ("done", "", "Pears, in purple.")
    assert outcome.only_answered


def test_mark_only_answer_with_unfindable_mark_after_screenshot_is_unverified():
    pears = {"shape": "box", "on": {"id": 2, "words": "Pears", "area": ""}, "to": {"id": 0, "words": ""}, "label": ""}
    answer = call("answer", asked_to_know=False, asked_to_show=True, content="", marks=[pears])

    outcome = run(FakeDesktop(PAGE), call("screenshot"), answer, draws=True, host="api.example.com").outcome

    assert outcome.status == "unverified"
    assert "drew nothing" in outcome.message


def test_unfindable_mark_on_later_non_screenshot_turn_is_still_unverified():
    pears = {"shape": "box", "on": {"id": 2, "words": "Pears", "area": ""}, "to": {"id": 0, "words": ""}, "label": ""}
    answer = call("answer", asked_to_know=True, asked_to_show=True, content="Page 2.", marks=[pears])
    desktop = FakeDesktop(PAGE, {("click", "Next"): NEXT_PAGE})

    outcome = run(desktop, call("screenshot"), click(1), answer, draws=True, host="api.example.com").outcome

    assert outcome.status == "unverified"
    assert "drew nothing" in outcome.message


def test_image_is_dropped_after_single_turn_while_text_history_remains():
    desktop = FakeDesktop(PAGE, {("click", "Next"): NEXT_PAGE})
    model = Watched(call("screenshot"), click(1), know("Done after looking."))

    result = run(desktop, request="check the chart then click next", model=model, host="api.example.com")

    assert result.outcome.status == "done"
    assert result.outcome.steps == 1
    assert len(model.all_messages) == 3

    assert not has_image(model.all_messages[0])
    assert has_image(model.all_messages[1])
    assert not has_image(model.all_messages[2])

    # Turn 3 history retains the text record of the screenshot call and its tool output.
    turn3_history = model.all_messages[2][2:-1]
    assert any(
        m["role"] == "assistant" and json.loads(m["content"])["tool_call"] == {"tool_name": "screenshot"}
        for m in turn3_history
    )
    assert any(
        m["role"] == "user" and "<tool_output>" in m["content"] and "screenshot" in m["content"].lower()
        for m in turn3_history
    )
    assert "data:image/png;base64," not in json.dumps(model.all_messages[2])

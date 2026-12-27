import json

import pytest

from jumpseat.agent import prompt


def action(tool="click", **fields):
    return json.dumps({
        "thought": "One step remains.",
        "tool_call": {"tool_name": tool, **fields},
        "request_complete": False,
    }, ensure_ascii=False)


@pytest.mark.parametrize("draws", [False, True])
def test_inline_schema_is_local_only(draws):
    local = prompt.messages("request", [], "screen", draws=draws)[0]["content"]
    cloud = prompt.messages("request", [], "screen", draws=draws, cloud=True)[0]["content"]
    rules, embedded = local.split("\n<output_format>\n")
    assert json.loads(embedded.removesuffix("\n</output_format>")) == prompt.schema(
        draws=draws, cloud=draws, screenshot=False
    )
    assert rules == (prompt.RULES + prompt.SCROLLING + prompt.IN_VIEW + prompt.DRAWING if draws else prompt.RULES)
    assert prompt.SCREENSHOT in cloud
    assert (prompt.SCREENSHOT_MARKS in cloud) is draws
    cloud_base = (cloud.replace(prompt.SCROLL_DESTINATIONS, "").replace(prompt.SCREENSHOT, "")
                  .replace(prompt.SCREENSHOT_MARKS, "").replace(prompt.SPECIAL, "")
                  .replace("Use click for listed controls unless a specialized action fits.",
                           'Use click for anything in the list, also when the user says "open".'))
    assert cloud_base == (rules if draws else rules + prompt.SCROLLING + prompt.IN_VIEW)
    assert cloud.count('"Scroll to the bottom" means scroll_to with percent 100') == 1
    assert '"Scroll to the top" means scroll_to with percent 0' in cloud
    assert "Use scroll only for relative movement." in cloud


def test_cloud_history_charges_wrappers_and_keeps_recent_turns():
    turns = [(action(id=i, element="Row"), f"Clicked row {i}") for i in range(120)]
    local = prompt.messages("request", turns, "screen" * 3000, before="prior ")
    cloud = prompt.messages("request", turns, "screen" * 3000, before="prior ", cloud=True)
    history = cloud[2:-1]
    assert sum(len(message["content"]) for message in history) <= prompt.HISTORY
    assert 0 < len(history) < len(turns) * 3
    assert len(history) % 3 == 0
    assert history[-3:] == local[-4:-1]
    assert cloud[1] == local[1] == {"role": "user", "content": "prior request"}
    assert cloud[-1] == local[-1]
    assert "screen" * 3000 in cloud[-1]["content"]


def test_cloud_compacts_oversized_recent_nested_actions_and_results():
    older = (action(id=1, element="Start"), "Saved the first change")
    targets = [{"id": i, "title": 'Row ☃ "\\' * 40} for i in range(900)]
    latest = (
        action("click_all", targets=targets),
        "Applied seven changes. " + "details " * 3000 + "Error: permission denied.",
    )
    turns = [older, latest]
    cloud = prompt.messages("request", turns, "screen", cloud=True)
    assert cloud == prompt.messages("request", turns, "screen", cloud=True)
    history = cloud[2:-1]
    assert sum(len(message["content"]) for message in history) <= prompt.HISTORY
    assert history[1]["content"] == older[0]
    assert older[1] in history[2]["content"]
    compact = json.loads(history[4]["content"])
    assert compact["tool_call"]["tool_name"] == "click_all"
    assert compact["tool_call"]["targets"][0]["id"] == 0
    assert len(compact["tool_call"]["targets"]) < len(targets)
    assert compact["request_complete"] is False
    assert compact["history_compacted"] is True
    assert "Applied seven changes." in history[5]["content"]
    assert "Error: permission denied." in history[5]["content"]


def test_cloud_preserves_a_turn_at_the_exact_rendered_limit():
    answer = action(id=1, element="Start")
    empty = prompt.messages("request", [(answer, "")], "screen", cloud=True)[2:-1]
    result = "x" * (14_000 - sum(len(message["content"]) for message in empty))
    turns = [(answer, result)]
    history = prompt.messages("request", turns, "screen", cloud=True)[2:-1]
    assert sum(len(message["content"]) for message in history) == 14_000
    assert history[1]["content"] == answer
    assert history[2]["content"] == f"<tool_output>\n{result}\n</tool_output>"


def test_history_excerpt_when_only_the_omission_marker_fits():
    assert prompt._excerpt("x" * 100, len(prompt.OMITTED)) == prompt.OMITTED


def test_drawing_prompt_requires_marks_on_page_questions():
    cloud_draws = prompt.messages("request", [], "screen", draws=True, cloud=True)[0]["content"]
    local_draws = prompt.messages("request", [], "screen", draws=True, cloud=False)[0]["content"]
    for text in (cloud_draws, local_draws):
        assert "do NOT treat it as optional" in text
        assert "ALWAYS include marks and set asked_to_show to true" in text
        assert "Questions answered by the page" in text
        assert "You MUST BOTH give a short answer in content (asked_to_know: true) AND draw marks" in text
        assert "Do not leave marks empty just because the user did not say" in text
        assert "mark X, do NOT click X" in text
        assert "is no such request: then asked_to_show is false and marks is empty" not in text
        assert "never scroll first" in text
        assert "Never say in content what you marked or that you did" in text


@pytest.mark.parametrize("draws", [False, True])
def test_cloud_prompt_guides_web_search_without_opening_for_simple_facts(draws):
    cloud = prompt.messages("request", [], "screen", draws=draws, cloud=True)[0]["content"]
    assert "answer simple, timeless facts directly without opening anything" in cloud
    assert "search the web" in cloud
    assert "Google search URL or use the browser search bar" in cloud
    assert "instead of guessing or saying you lack access" in cloud


def test_plain_local_prompt_excludes_in_view_and_drawing():
    local = prompt.messages("request", [], "screen", draws=False, cloud=False)[0]["content"]
    assert prompt.IN_VIEW not in local
    assert prompt.DRAWING not in local
    assert "search the web" not in local
    assert "ALWAYS include marks" not in local

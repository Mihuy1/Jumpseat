import hashlib
import json
import re
from dataclasses import replace

import pytest
from fake import FakeDesktop, call, click, el, finish, run, screen

from jumpseat.agent import prompt
from jumpseat.types import DesktopError, InvalidKeyCombo, Kind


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
        draws=draws, local_drawing_prompt=draws
    )
    assert rules == (prompt.RULES + prompt.SCROLLING + prompt.IN_VIEW + prompt.DRAWING if draws else prompt.RULES)
    assert cloud.replace(prompt.IMAGES, "").startswith(prompt.CLOUD_RULES)
    assert (prompt.SCREENSHOT_MARKS in cloud) is draws
    assert "output_format" not in cloud


# Holo was trained and measured with these. A change here needs a new measurement, not only a new number.
LOCAL = {
    "SYSTEM": "d966f76ba930e1b83d851d08c318da8827e81a8c4e1b76b53f1d43b1c2c3edba",
    "SYSTEM_LOCAL_DRAWS": "ac9855e80678fca31d0aa922faadad9987a188199db7af3f47df463f73ad99f2",
}


@pytest.mark.parametrize("name", LOCAL)
def test_local_prompts_stay_as_they_were_measured(name):
    assert hashlib.sha256(getattr(prompt, name).encode()).hexdigest() == LOCAL[name]


RENAMED = {"look": "click_by_sight", "screenshot": "inspect_screen", "type": "type_in_field",
           "type_keys": "type_without_field", "scroll_to": "scroll_to_percent"}


def tool_names(shape):
    return {t["properties"]["tool_name"]["const"] for t in shape["properties"]["tool_call"]["anyOf"]}


def test_cloud_tools_have_their_new_names_only():
    cloud, local = tool_names(prompt.schema(cloud=True, draws=True)), tool_names(
        prompt.schema(draws=True, local_drawing_prompt=True))
    assert not RENAMED.keys() & cloud and set(RENAMED.values()) <= cloud
    assert not set(RENAMED.values()) & local and RENAMED.keys() - {"screenshot"} <= local
    for system in (prompt.SYSTEM_CLOUD, prompt.SYSTEM_DRAWS):
        assert all(name in system for name in cloud - {"ask"})
        assert not re.search(r"\b(use|with|by) (look|screenshot|type|type_keys|scroll_to)\b", system)


@pytest.mark.parametrize("old, fields", [
    ("look", {"target": "Play"}), ("screenshot", {}), ("type_keys", {"text": "crane", "submit": True}),
    ("type", {"id": 2, "text": "cats", "submit": True, "existing": "add"}), ("scroll_to", {"percent": 40, "id": 0}),
])
def test_cloud_still_understands_the_old_names(old, fields):
    new = action(RENAMED[old], **fields)
    assert prompt.parse(action(old, **fields), cloud=True) == prompt.parse(new, cloud=True)
    with pytest.raises(ValueError):
        prompt.parse(new)


def test_cloud_tools_without_a_target_are_left_out():
    ids = frozenset({1, 2, 3})
    group = {"click_all", "close_tabs", "type_in_field"}
    assert group <= tool_names(prompt.schema(ids, cloud=True))  # not known: all of them
    assert not group & tool_names(prompt.schema(ids, cloud=True, targets={}))
    for kind, name in ((Kind.CLICK_ALL, "click_all"), (Kind.CLOSE_TABS, "close_tabs"), (Kind.TYPE, "type_in_field")):
        assert group & tool_names(prompt.schema(ids, cloud=True, targets={kind: ids})) == {name}
    assert prompt.schema(ids, targets={}) == prompt.schema(ids)  # local models always get the same
    assert prompt.schema(ids, targets={Kind.TYPE: frozenset({2})}) == prompt.schema(ids)


@pytest.mark.parametrize("draws, blocked", [(False, False), (True, False), (True, True)])
def test_cloud_finish_and_answer_schema(draws, blocked):
    schema = prompt.schema(draws=draws, blocked=blocked, cloud=True)
    branches = schema["properties"]["tool_call"]["anyOf"]
    answer, = [branch for branch in branches if branch["properties"]["tool_name"]["const"] == "answer"]
    finish, = [branch for branch in branches if branch["properties"]["tool_name"]["const"] == "finish"]
    fields = {"tool_name": {"const": "answer"}, "content": prompt.ANSWER}
    if draws and not blocked:
        fields["marks"] = prompt.MARKS
    assert answer == {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}
    assert finish == {"type": "object", "properties": {"tool_name": {"const": "finish"}},
                      "required": ["tool_name"], "additionalProperties": False}
    without_finish = tool_names(prompt.schema(draws=draws, blocked=blocked, cloud=True, can_finish=False))
    assert "finish" not in without_finish and {"answer", "ask"} <= without_finish


def test_a_blocked_window_on_the_first_decision_offers_no_finish():
    shape = prompt.schema(frozenset(), blocked=True, cloud=True, can_finish=False)
    assert tool_names(shape) == {"open", "ask", "answer"}
    first = prompt.messages("request", [], "screen", cloud=True, listed=False, can_finish=False)
    assert first[-1]["content"] == "<observation>\nscreen\n</observation>"  # no reminder before there is a tool output


def test_local_completion_keeps_legacy_answer():
    local = prompt.messages("request", [(action(id=1), "Clicked")], "screen", draws=True)
    assert "use answer now" in local[-1]["content"] and "use finish" not in local[-1]["content"]
    assert '"asked_to_know"' in local[0]["content"] and '"asked_to_show"' in local[0]["content"]
    with pytest.raises(ValueError):
        prompt.parse(action("finish"))


def test_double_click_schema_allows_sight_and_listed_ids_cloud_only():
    def tools(shape):
        return {t["properties"]["tool_name"]["const"]: t for t in shape["properties"]["tool_call"]["anyOf"]}

    assert "double_click" not in tools(prompt.schema(ids=frozenset({1})))
    assert "double_click" not in tools(prompt.schema(blocked=True, cloud=True))
    assert tools(prompt.schema(frozenset({1, 3}), cloud=True))["double_click"]["properties"]["id"] == {
        "enum": [0, 1, 3]
    }
    assert tools(prompt.schema(frozenset(), cloud=True))["double_click"]["properties"]["id"] == {"enum": [0]}
    assert tools(prompt.schema(frozenset(range(1, 150)), cloud=True))["double_click"]["properties"]["id"] == {
        "type": "integer", "minimum": 0
    }


def tool_ids(shape):
    """What each tool allows as the id of its one target, or of each of several."""
    fields = {t["properties"]["tool_name"]["const"]: t["properties"] for t in shape["properties"]["tool_call"]["anyOf"]}
    return {name: f["id"] if "id" in f else f["targets"]["items"]["properties"]["id"]
            for name, f in fields.items() if "id" in f or "targets" in f}


def tabbed(count, **more):
    """Tabs 1, 2, … with the close buttons 101, 102, …, and 200, a Close button of the page."""
    tabs, closers = frozenset(range(1, count + 1)), frozenset(range(101, count + 101))
    return tool_ids(prompt.schema(tabs | closers | {200}, cloud=True, **{
        "targets": {Kind.CLOSE_TABS: tabs}, "tab_closers": closers, **more}))


def test_tabs_are_closed_by_their_own_ids_only():
    offered = tabbed(2, texts=frozenset({300}))
    assert offered["close_tabs"] == {"enum": [1, 2]}
    assert offered["click"] == {"enum": [1, 2, 200, 300]}
    assert offered["double_click"] == {"enum": [0, 1, 2, 200, 300]}


@pytest.mark.parametrize("count, close_allowed, double_allowed", [
    (31, {"enum": [*range(1, 32)]}, {"enum": [0, *range(1, 32), 200]}),
    (32, {"enum": [*range(1, 33)]}, {"type": "integer", "minimum": 0}),
    (33, {"type": "integer"}, {"type": "integer", "minimum": 0}),
])
def test_many_tabs_are_not_listed_in_the_schema_once_more(count, close_allowed, double_allowed):
    offered = tabbed(count)
    assert offered["close_tabs"] == close_allowed
    assert offered["click"] == {"enum": [*range(1, count + 1), 200]}  # without the close buttons all the same
    assert offered["double_click"] == double_allowed


def test_close_buttons_stay_clickable_without_close_tabs():
    offered = tabbed(2, targets={})
    assert "close_tabs" not in offered
    assert offered["click"] == {"enum": [1, 2, 101, 102, 200]}
    assert offered["double_click"] == {"enum": [0, 1, 2, 101, 102, 200]}
    only_closers = tool_ids(prompt.schema(frozenset({101, 102}), cloud=True,
                                          targets={Kind.CLOSE_TABS: frozenset({1})}, tab_closers=frozenset({101, 102})))
    assert "click" not in only_closers and only_closers["double_click"] == {"enum": [0]}
    local = tool_ids(prompt.schema(frozenset({1, 101}), local_drawing_prompt=True, tab_closers=frozenset({101})))
    assert local["click"] == {"enum": [1, 101]}


@pytest.mark.parametrize("id", [-1, True, 2.0, "2", None])
def test_double_click_requires_an_integer_id(id):
    with pytest.raises(ValueError):
        prompt.parse(action("double_click", element="Podcasts", id=id))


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
    assert "use finish" in cloud[-1]["content"]
    assert "only facts or marks remain, use answer" in cloud[-1]["content"]
    assert "use answer now" in local[-1]["content"]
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
    assert "ALWAYS include marks and set asked_to_show to true" in local_draws
    assert "never scroll first" in local_draws
    assert "You MUST BOTH give a short answer in content (asked_to_know: true) AND draw marks" in local_draws
    assert "mark X, do NOT click X" in local_draws
    assert "Never say in content what you marked or that you did" in local_draws
    assert "give BOTH a short answer in content and marks" in cloud_draws
    assert "mark it without clicking it" in cloud_draws
    assert "Leave content empty" in cloud_draws
    assert "Marks bring their targets into view" in cloud_draws
    assert "Never put a completion claim" in cloud_draws
    assert "asked_to_show" not in cloud_draws and "asked_to_know" not in cloud_draws


@pytest.mark.parametrize("draws", [False, True])
def test_cloud_prompt_guides_web_search_without_opening_for_simple_facts(draws):
    cloud = prompt.messages("request", [], "screen", draws=draws, cloud=True)[0]["content"]
    assert "answer simple, timeless facts directly without opening anything" in cloud
    assert "use search_web and answer from what you find" in cloud
    assert "never open a search address yourself" in cloud
    assert "instead of guessing or saying you lack access" in cloud


def test_plain_local_prompt_excludes_in_view_and_drawing():
    local = prompt.messages("request", [], "screen", draws=False, cloud=False)[0]["content"]
    assert prompt.IN_VIEW not in local
    assert prompt.DRAWING not in local
    assert "search the web" not in local
    assert "ALWAYS include marks" not in local


@pytest.mark.parametrize("cloud", [False, True])
def test_what_code_tells_the_model_names_the_tools_it_has(cloud):
    field = el(1, "textfield", "Search", editable=True)
    desktop = FakeDesktop(screen(field))

    def key(combo):
        raise InvalidKeyCombo("unrecognized shortcut 'word'")

    desktop.key = key
    r = run(desktop, click(1), call("press_keys", keys="word"), finish(), host="model.test" if cloud else "")
    assert ("to write in it, use type_in_field" in r.model.prompts[1]) is cloud
    assert "to write in it, use type" in r.model.prompts[1]
    assert "unrecognized shortcut 'word'" in r.model.prompts[2]
    told = "For a word, use type_in_field or type_without_field\n" if cloud else "For a word, use type\n"
    assert told in r.model.prompts[2]
    assert desktop.sent == [("click", "Search")]
    spotlight = replace(screen(field), app_id="com.apple.Spotlight")
    assert ("Use type_in_field on the numbered" in prompt.observation(spotlight, "", cloud=cloud)) is cloud


@pytest.mark.parametrize("cloud", [False, True])
@pytest.mark.parametrize("diagnostic", ["unknown key 'word' in 'word'", "reworded diagnostic."])
def test_invalid_key_combo_formats_typing_advice_from_error_type(cloud, diagnostic):
    field = el(1, "textfield", "Search", editable=True)
    desktop = FakeDesktop(screen(field))

    def key(combo):
        raise InvalidKeyCombo(diagnostic)

    desktop.key = key
    r = run(desktop, call("press_keys", keys="word"), finish(), host="model.test" if cloud else "")
    advice = "For a word, use type_in_field or type_without_field" if cloud else "For a word, use type"
    expected = f"Not possible, nothing was done: {diagnostic.rstrip('. ')}. {advice}\n"
    assert expected in r.model.prompts[1]
    assert desktop.sent == []


@pytest.mark.parametrize("cloud", [False, True])
def test_unrelated_desktop_error_with_old_phrase_is_unchanged(cloud):
    field = el(1, "textfield", "Search", editable=True)
    desktop = FakeDesktop(screen(field))
    original = "the app reported: For a word, use type"

    def key(combo):
        raise DesktopError(original)

    desktop.key = key
    r = run(desktop, call("press_keys", keys="word"), finish(), host="model.test" if cloud else "")
    assert f"Not possible, nothing was done: {original}\n" in r.model.prompts[1]
    assert "type_in_field or type_without_field" not in r.model.prompts[1]
    assert desktop.sent == []


def test_only_the_cloud_prompt_with_a_list_explains_image_lines():
    for draws in (False, True):
        def system(cloud, listed, draws=draws):
            return prompt.messages("hi", [], "list", draws=draws, cloud=cloud, listed=listed)[0]["content"]

        assert prompt.IMAGES in system(True, True) and prompt.IMAGES not in system(True, False)
        assert system(False, True) == system(False, False) and prompt.IMAGES not in system(False, True)

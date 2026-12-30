"""Cloud models write a Note with every Decision; Holo keeps `thought` as before."""
from __future__ import annotations

import json

import pytest
from fake import FakeDesktop, Watched, call, click, el, run, screen

from jumpseat.agent import prompt


def _noted(action: dict, note: str) -> dict:
    return action | {"note": note}


def test_cloud_notes_stay_in_later_decisions_and_run_log_but_not_in_panel(tmp_path):
    first = screen(el(1, "button", "Next"), window="Page 1")
    second = screen(el(2, "button", "More"), window="Page 2")
    third = screen(el(3, "text", "Done"), window="Page 3")
    desktop = FakeDesktop(first, {("click", "Next"): second, ("click", "More"): third})
    notes = [
        "Page 1 shows price 11.24 c/kWh. Opening page 2.",
        "Page 2 loaded and shows 15.00 c/kWh. Opening page 3.",
        "Page 3 confirmed. Answering with both prices.",
    ]
    model = Watched(
        _noted(click(1), notes[0]),
        _noted(click(2), notes[1]),
        _noted(call("answer", content="11.24 and 15.00 c/kWh."), notes[2]),
    )

    result = run(desktop, model=model, host="api.example.com", request="compare the prices", tmp=tmp_path)

    assert result.outcome.status == "done"
    assert result.outcome.answer == "11.24 and 15.00 c/kWh."

    # Cloud schema starts with note (at most 400 chars) and has no thought.
    for shape in model.schemas:
        assert next(iter(shape["properties"])) == "note"
        assert shape["properties"]["note"] == {"type": "string", "maxLength": 400}
        assert shape["required"][0] == "note"
        assert "thought" not in json.dumps(shape).lower()

    # Earlier Notes appear in later Decisions, and no cloud instruction mentions thought (including after SEVERAL turns).
    assert notes[0] in model.prompts[1]
    assert notes[0] in model.prompts[2] and notes[1] in model.prompts[2]
    for msgs in model.all_messages:
        system = msgs[0]["content"]
        assert "read_page" in system and "tool outputs" in system and "notes" in system.lower()
        for msg in msgs:
            assert "thought" not in str(msg["content"]).lower()

    # Notes are in the run log and never shown in the panel.
    log_path = next(tmp_path.glob("*.jsonl"))
    decisions = [json.loads(line) for line in log_path.read_text().splitlines()
                 if json.loads(line)["kind"] == "decision"]
    assert [json.loads(d["answer"])["note"] for d in decisions] == notes
    panel_text = " ".join([result.outcome.message, result.outcome.answer] + [e.text for e in result.events])
    for note in notes:
        assert note not in panel_text


@pytest.mark.parametrize("draws", [False, True])
@pytest.mark.parametrize("plain_list", [False, True])
def test_all_cloud_variants_share_note_wording_and_drop_thought(draws, plain_list):
    turns = [(json.dumps({"note": f"Step {i}.", "tool_call": click(1), "request_complete": False}), "Clicked")
             for i in range(prompt.SEVERAL + 1)]
    msgs = prompt.messages("check it", turns, "screen", draws=draws, cloud=True, plain_list=plain_list)
    assert "Start every decision with note" in msgs[0]["content"]
    assert "thought" not in msgs[0]["content"].lower()
    assert "thought" not in msgs[-1]["content"].lower()


def test_holo_keeps_thought_schema_and_longer_request_reminder():
    first = screen(el(1, "button", "Next"), window="Page 1")
    second = screen(el(2, "button", "More"), window="Page 2")
    third = screen(el(3, "text", "Done"), window="Page 3")
    desktop = FakeDesktop(first, {("click", "Next"): second, ("click", "More"): third})
    model = Watched(click(1), click(2), call("answer", asked_to_know=True, content="Done."))

    run(desktop, model=model, host="", request="do all steps")

    for shape in model.schemas:
        assert next(iter(shape["properties"])) == "thought"
        assert shape["properties"]["thought"] == {"type": "string", "maxLength": 200}
        assert "note" not in shape["properties"]
    assert prompt.TRACK in model.all_messages[2][-1]["content"]


def test_a_note_stays_whole_when_its_action_is_shortened():
    note = "Oomi costs 11.24 c/kWh. " + "x" * 370
    many = {"tool_name": "click_all", "targets": [{"title": f"Row {i} of the list", "id": i} for i in range(200)]}
    answer = json.dumps({"note": note, "tool_call": many, "request_complete": False})
    history = prompt.messages("compare", [(answer, "Clicked")] * 2, "screen", cloud=True)
    assert "history_compacted" in str(history) and str(history).count(note) == 2

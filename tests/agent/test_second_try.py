"""An answer that can't be used is asked for once more, with other settings."""
import json
from types import SimpleNamespace

import httpx
import pytest
from fake import FakeDesktop, call, el, finish, run, screen

from jumpseat.agent.loop import PATIENCE
from jumpseat.model.client import Garbled, Model
from jumpseat.settings import Cloud

SHOP = screen(el(1, "link", "Cart"), el(2, "link", "Help"))
MARK = {"shape": "circle", "on": {"id": 1, "words": "", "area": ""}, "to": {"id": 0, "words": ""}, "label": ""}


def lost():
    raise Garbled("The model took too long to decide.")


def test_the_second_try_thinks_a_little_has_time_and_still_draws():
    answer = call("answer", asked_to_know=True, content="Here.", marks=[MARK])
    r = run(FakeDesktop(SHOP), lost, answer, draws=True)
    assert r.outcome.status == "done" and len(r.outcome.drawing.marks) == 1
    assert r.model.how == [{"patience": PATIENCE}, {"thinking": "low"}]
    assert ["marks" in json.dumps(s) for s in r.model.schemas] == [True, True]


def test_an_answer_that_makes_no_sense_is_asked_for_in_the_same_way():
    r = run(FakeDesktop(SHOP), call("dance"), finish())
    assert r.model.how == [{"patience": PATIENCE}, {"thinking": "low"}]


def test_twice_in_a_row_ends_the_request():
    r = run(FakeDesktop(SHOP), lost, lost)
    assert r.outcome.status == "failed" and len(r.model.how) == 2 and not r.sent


@pytest.mark.parametrize("how, status, calls", [("pause", "done", 2), ("stop", "stopped", 1)])
def test_no_second_call_after_the_user_took_over(how, status, calls):
    desktop = FakeDesktop(SHOP)

    def taken_over():
        desktop.stop.pause(0.03) if how == "pause" else desktop.stop.stop()
        raise Garbled("The model took too long to decide.")

    r = run(desktop, taken_over, call("answer", asked_to_know=True, content="Yes."))
    assert r.outcome.status == status and len(r.model.how) == calls and not r.sent
    if how == "pause":  # afresh, as a first try, once the user is done
        assert r.model.how == [{"patience": PATIENCE}] * 2 and "paused" in [e.kind for e in r.events]


@pytest.mark.parametrize("sign_in, field, cut, second", [
    (False, "max_completion_tokens", True, 4000), (True, "max_output_tokens", True, 4000), (True, "max_output_tokens", False, 2000)])
def test_only_an_answer_that_was_cut_off_gets_more_room(monkeypatch, sign_in, field, cut, second):
    service, sent = Cloud("https://api.openai.com/v1", "gpt-6-luna", "medium"), []
    model = Model.chatgpt(service, SimpleNamespace(access_token=lambda: "")) if sign_in else Model.cloud(service, "")
    done = json.dumps({"note": "", "tool_call": finish(), "request_complete": False})

    async def post(body, *_, **__):
        sent.append(body[field])
        first = len(sent) == 1
        if first and not cut:
            lost()
        if first and sign_in:
            too_long = {"incomplete_details": {"reason": "max_output_tokens"}}
            model._parse_sse_event(json.dumps({"type": "response.incomplete", "response": too_long}), "action", "")
        choice = {"message": {"content": "{" if first else done}, "finish_reason": "length" if first else "stop"}
        return httpx.Response(200, json={"choices": [choice]})

    monkeypatch.setattr(model, "_post", post)
    run(FakeDesktop(SHOP), model=model, host=service.host)
    assert sent == [2000, second]

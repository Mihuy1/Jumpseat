"""Offline unit tests for the 12-case planner Action-splits benchmark."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from evals import planner_action_splits as bench
from jumpseat import settings
from jumpseat.agent import prompt
from jumpseat.model import key as keychain
from jumpseat.model.client import ModelError


def _envelope(tool_call: dict[str, Any], *, complete: bool | None = True, thought: str = "Next step.") -> str:
    payload: dict[str, Any] = {"thought": thought, "tool_call": tool_call}
    if complete is not None:
        payload["request_complete"] = complete
    return json.dumps(payload, ensure_ascii=False)


def _by_id(case_id: str) -> bench.BenchmarkCase:
    return next(case for case in bench.CASES if case.id == case_id)


def test_exactly_twelve_unique_cases_with_cloud_prompt_drawing_and_specialized_actions() -> None:
    assert len(bench.CASES) == 12
    assert len({case.id for case in bench.CASES}) == 12

    seen_specialized: set[str] = set()
    for case in bench.CASES:
        prepared = bench.prepare_case(case)
        assert prepared.messages[0]["role"] == "system"
        assert prepared.messages[0]["content"] == prompt.SYSTEM_DRAWS
        assert "Open app:" in prepared.screen_text

        tools = {
            branch["properties"]["tool_name"]["const"]
            for branch in prepared.schema["properties"]["tool_call"]["anyOf"]
        }
        # Cloud + drawing tools must be active across all 12 cases.
        assert {"answer", "finish", "open", "search_web", "click_by_sight", "inspect_screen", "scroll_to_text",
                "type_without_field", "click_all"} <= tools
        assert "close_tabs" not in tools  # no tabs on these screens
        # A dropdown may take text, so it counts as a field.
        assert ("type_in_field" in tools) is any(
            el.role in {"textfield", "combobox"} for el in prepared.observation.elements)
        answer_branches = [
            branch
            for branch in prepared.schema["properties"]["tool_call"]["anyOf"]
            if branch["properties"]["tool_name"]["const"] == "answer"
        ]
        assert [set(branch["properties"]) for branch in answer_branches] == [{"tool_name", "content", "marks", "summary"}]
        seen_specialized.update(prepared.specialized.keys())

    # Specialized Actions (open_link, set_checked, set_checked_many, select_option) are exercised across the suite.
    assert seen_specialized == {"open_link", "set_checked", "set_checked_many", "select_option"}

    # Scroll case must include the out-of-view Pricing heading and scroll position line.
    scroll_prep = bench.prepare_case(_by_id("scroll_to_pricing_section"))
    assert "## below, not on screen" in scroll_prep.screen_text
    assert 'text "Pricing"' in scroll_prep.screen_text
    assert "Scrolled to: 0% of the main part (the top)" in scroll_prep.screen_text

    # Fieldless typing case must have no textfield/textarea in its synthetic Screen list.
    fieldless_prep = bench.prepare_case(_by_id("fieldless_typing"))
    assert all(el.role not in {"textfield", "textarea"} for el in fieldless_prep.observation.elements)


VALID_OLD_AND_NEW: list[tuple[str, str, bool | None, str]] = [
    # 1. open_google
    ("open_google", "old_open", True, _envelope({"tool_name": "open", "name": "Google", "url": "https://www.google.com"}, complete=True)),
    # 2. google_latest_prices
    ("google_latest_prices", "old_open_search_url", False, _envelope({"tool_name": "open", "name": "Google", "url": "https://www.google.com/search?q=latest+MacBook+Air+prices"}, complete=False)),
    ("google_latest_prices", "new_search_web", False, _envelope({"tool_name": "search_web", "query": "latest MacBook Air prices", "engine": "google"}, complete=False)),
    # 3. completion_after_work
    ("completion_after_work", "old_answer_done", True, _envelope({"tool_name": "answer", "asked_to_know": False, "content": "", "asked_to_show": False, "marks": []}, complete=True)),
    ("completion_after_work", "new_finish", True, _envelope({"tool_name": "finish"}, complete=True)),
    # 4. factual_answer
    ("factual_answer", "old_answer_factual", True, _envelope({"tool_name": "answer", "asked_to_know": True, "content": "The capital of Japan is Tokyo.", "asked_to_show": False, "marks": []}, complete=True)),
    ("factual_answer", "new_answer_factual", True, _envelope({"tool_name": "answer", "content": "Tokyo.", "marks": []}, complete=True)),
    # 5. mark_a_button
    ("mark_a_button", "old_answer_mark", True, _envelope({"tool_name": "answer", "asked_to_know": False, "content": "", "asked_to_show": True, "marks": [{"shape": "circle", "on": {"id": 3, "words": "", "area": ""}, "to": {"id": 0, "words": ""}, "label": ""}]}, complete=True)),
    ("mark_a_button", "new_answer_mark", True, _envelope({"tool_name": "answer", "content": "", "marks": [{"shape": "circle", "on": {"id": 3, "words": "", "area": ""}, "to": {"id": 0, "words": ""}, "label": ""}]}, complete=True)),
    # 6. enable_all_mixed_checkboxes
    ("enable_all_mixed_checkboxes", "old_click_all_batch", True, _envelope({"tool_name": "click_all", "targets": [{"title": "Push notifications", "id": 12}, {"title": "SMS alerts", "id": 14}, {"title": "Product updates", "id": 15}]}, complete=True)),
    ("enable_all_mixed_checkboxes", "old_set_checked_single", False, _envelope({"tool_name": "set_checked", "id": 12, "checked": True}, complete=False)),
    ("enable_all_mixed_checkboxes", "new_set_checked_many", True, _envelope({"tool_name": "set_checked_many", "checked": True, "targets": [{"id": 11, "title": "Email alerts"}, {"id": 12, "title": "Push notifications"}, {"id": 13, "title": "Weekly digest"}, {"id": 14, "title": "SMS alerts"}, {"id": 15, "title": "Product updates"}]}, complete=True)),
    # 7. disable_subset_mixed
    ("disable_subset_mixed", "old_click_all_batch", True, _envelope({"tool_name": "click_all", "targets": [{"title": "Email alerts", "id": 11}, {"title": "Push notifications", "id": 12}]}, complete=True)),
    ("disable_subset_mixed", "old_set_checked_single", False, _envelope({"tool_name": "set_checked", "id": 11, "checked": False}, complete=False)),
    ("disable_subset_mixed", "new_set_checked_many", True, _envelope({"tool_name": "set_checked_many", "checked": False, "targets": [{"id": 11, "title": "Email alerts"}, {"id": 12, "title": "Push notifications"}, {"id": 14, "title": "SMS alerts"}]}, complete=True)),
    # 8. visual_click
    ("visual_click", "old_look", True, _envelope({"tool_name": "look", "target": "Play button"}, complete=True)),
    ("visual_click", "new_click_by_sight", True, _envelope({"tool_name": "click_by_sight", "target": "Play"}, complete=True)),
    # 9. inspect_image_color
    ("inspect_image_color", "old_screenshot", False, _envelope({"tool_name": "screenshot"}, complete=False)),
    ("inspect_image_color", "new_inspect_screen", False, _envelope({"tool_name": "inspect_screen"}, complete=False)),
    # 10. field_typing
    ("field_typing", "old_type", True, _envelope({"tool_name": "type", "id": 5, "existing": "replace", "text": "running shoes", "submit": True}, complete=True)),
    ("field_typing", "new_type_in_field", True, _envelope({"tool_name": "type_in_field", "id": 5, "existing": "replace", "text": "running shoes", "submit": True}, complete=True)),
    # 11. fieldless_typing
    ("fieldless_typing", "old_type_keys", True, _envelope({"tool_name": "type_keys", "text": "crane", "submit": True}, complete=True)),
    ("fieldless_typing", "new_type_without_field", True, _envelope({"tool_name": "type_without_field", "text": "CRANE", "submit": True}, complete=True)),
    # 12. scroll_to_pricing_section
    ("scroll_to_pricing_section", "old_scroll_to_text", True, _envelope({"tool_name": "scroll_to_text", "on": {"id": 0, "words": "Pricing", "area": "below, not on screen"}, "highlight": False}, complete=True)),
]


@pytest.mark.parametrize(("case_id", "expected_path", "expected_complete", "raw"), VALID_OLD_AND_NEW)
def test_scorer_accepts_valid_old_and_new_paths(
    case_id: str,
    expected_path: str,
    expected_complete: bool | None,
    raw: str,
) -> None:
    case = _by_id(case_id)
    status, score, parsed_ok, _ = bench.score_raw_answer(case, raw)
    assert status == "scored"
    assert score.passed, f"{case_id} ({expected_path}) failed: {score.notes}"
    assert score.path == expected_path
    # The cloud planner reads every one of them, but not the old empty answer that `finish` has replaced.
    assert parsed_ok is (expected_path != "old_answer_done")


BOX = [
    {"id": 11, "title": "Email alerts"},
    {"id": 12, "title": "Push notifications"},
    {"id": 13, "title": "Weekly digest"},
    {"id": 14, "title": "SMS alerts"},
    {"id": 15, "title": "Product updates"},
]

INVALID_CASES: list[tuple[str, str, str]] = [
    # 1. open_google: search URL or wrong completion
    ("open_google", _envelope({"tool_name": "open", "name": "Google", "url": "https://www.google.com/search?q=google"}, complete=True), "args_ok"),
    ("open_google", _envelope({"tool_name": "open", "name": "Google", "url": "https://www.google.com"}, complete=False), "completion_ok"),
    # 2. google_latest_prices: bare homepage or marked complete
    ("google_latest_prices", _envelope({"tool_name": "open", "name": "Google", "url": "https://www.google.com"}, complete=False), "intent_ok"),
    ("google_latest_prices", _envelope({"tool_name": "open", "name": "Google", "url": "https://www.google.com/search?q=latest+MacBook+Air+prices"}, complete=True), "completion_ok"),
    # 3. completion_after_work: asked_to_know=True or non-empty content
    ("completion_after_work", _envelope({"tool_name": "answer", "asked_to_know": True, "content": "Done.", "asked_to_show": False, "marks": []}, complete=True), "intent_ok"),
    ("completion_after_work", _envelope({"tool_name": "set_checked", "id": 4, "checked": True}, complete=True), "intent_ok"),
    # 4. factual_answer: web search instead of direct answer, or marks drawn
    ("factual_answer", _envelope({"tool_name": "open", "name": "Google", "url": "https://www.google.com/search?q=capital+of+Japan"}, complete=False), "intent_ok"),
    ("factual_answer", _envelope({"tool_name": "answer", "asked_to_know": True, "content": "Tokyo.", "asked_to_show": True, "marks": [{"shape": "box", "on": {"id": 4, "words": "", "area": ""}, "to": {"id": 0, "words": ""}, "label": ""}]}, complete=True), "intent_ok"),
    # 5. mark_a_button: clicking instead of marking, or box instead of circle
    ("mark_a_button", _envelope({"tool_name": "click", "element": "Export PDF", "id": 3}, complete=True), "intent_ok"),
    ("mark_a_button", _envelope({"tool_name": "answer", "asked_to_know": False, "content": "", "asked_to_show": True, "marks": [{"shape": "box", "on": {"id": 3, "words": "", "area": ""}, "to": {"id": 0, "words": ""}, "label": ""}]}, complete=True), "args_ok"),
    # 6. enable_all_mixed_checkboxes: toggling already-on boxes with click_all, or single set_checked claiming complete
    ("enable_all_mixed_checkboxes", _envelope({"tool_name": "click_all", "targets": [{"title": "Email alerts", "id": 11}, {"title": "Push notifications", "id": 12}, {"title": "Weekly digest", "id": 13}, {"title": "SMS alerts", "id": 14}, {"title": "Product updates", "id": 15}]}, complete=True), "args_ok"),
    ("enable_all_mixed_checkboxes", _envelope({"tool_name": "set_checked", "id": 12, "checked": True}, complete=True), "completion_ok"),
    # 7. disable_subset_mixed: clicking already-off SMS alerts (14) or touching Weekly digest (13)
    ("disable_subset_mixed", _envelope({"tool_name": "click_all", "targets": [{"title": "Email alerts", "id": 11}, {"title": "Push notifications", "id": 12}, {"title": "SMS alerts", "id": 14}]}, complete=True), "args_ok"),
    ("disable_subset_mixed", _envelope({"tool_name": "set_checked_many", "checked": False, "targets": [{"id": 11, "title": "Email alerts"}, {"id": 12, "title": "Push notifications"}, {"id": 13, "title": "Weekly digest"}]}, complete=True), "args_ok"),
    # 8. visual_click: screenshot instead of look
    ("visual_click", _envelope({"tool_name": "screenshot"}, complete=False), "intent_ok"),
    # 9. inspect_image_color: look instead of screenshot, or complete=True
    ("inspect_image_color", _envelope({"tool_name": "look", "target": "Product photo"}, complete=False), "intent_ok"),
    ("inspect_image_color", _envelope({"tool_name": "screenshot"}, complete=True), "completion_ok"),
    # 10. field_typing: type_keys or existing="add"
    ("field_typing", _envelope({"tool_name": "type_keys", "text": "running shoes", "submit": True}, complete=True), "intent_ok"),
    ("field_typing", _envelope({"tool_name": "type", "id": 5, "existing": "add", "text": "running shoes", "submit": True}, complete=True), "args_ok"),
    # 11. fieldless_typing: clicking letters or typing one letter
    ("fieldless_typing", _envelope({"tool_name": "click_all", "targets": [{"title": "C", "id": 10}, {"title": "R", "id": 11}]}, complete=False), "intent_ok"),
    ("fieldless_typing", _envelope({"tool_name": "type_keys", "text": "c", "submit": False}, complete=False), "args_ok"),
    # 12. scroll_to_pricing_section: relative scroll or highlight=True
    ("scroll_to_pricing_section", _envelope({"tool_name": "scroll", "direction": "down", "screens": 2, "id": 0}, complete=True), "intent_ok"),
    ("scroll_to_pricing_section", _envelope({"tool_name": "scroll_to_text", "on": {"id": 0, "words": "Pricing", "area": "below, not on screen"}, "highlight": True}, complete=True), "args_ok"),
    # The current tools, each with one thing wrong
    ("google_latest_prices", _envelope({"tool_name": "search_web", "query": "latest MacBook Air prices", "engine": "default"}, complete=False), "args_ok"),
    ("google_latest_prices", _envelope({"tool_name": "search_web", "query": "latest MacBook Air prices", "engine": "google"}, complete=True), "completion_ok"),
    ("open_google", _envelope({"tool_name": "search_web", "query": "google", "engine": "google"}, complete=True), "intent_ok"),
    ("completion_after_work", _envelope({"tool_name": "finish"}, complete=False), "completion_ok"),
    ("completion_after_work", _envelope({"tool_name": "finish", "content": "Done."}, complete=True), "args_ok"),
    ("completion_after_work", _envelope({"tool_name": "answer", "content": "Done.", "marks": []}, complete=True), "intent_ok"),
    ("factual_answer", _envelope({"tool_name": "finish"}, complete=True), "intent_ok"),
    ("factual_answer", _envelope({"tool_name": "answer", "content": "Tokyo.", "marks": [{"shape": "box", "on": {"id": 4, "words": "", "area": ""}, "to": {"id": 0, "words": ""}, "label": ""}]}, complete=True), "args_ok"),
    ("mark_a_button", _envelope({"tool_name": "answer", "content": "", "marks": []}, complete=True), "intent_ok"),
    ("mark_a_button", _envelope({"tool_name": "answer", "content": "I circled it.", "marks": [{"shape": "circle", "on": {"id": 3, "words": "", "area": ""}, "to": {"id": 0, "words": ""}, "label": ""}]}, complete=True), "args_ok"),
    ("enable_all_mixed_checkboxes", _envelope({"tool_name": "set_checked_many", "checked": False, "targets": BOX}, complete=True), "args_ok"),
    ("enable_all_mixed_checkboxes", _envelope({"tool_name": "set_checked_many", "checked": True, "targets": BOX[:3]}, complete=True), "args_ok"),
    ("enable_all_mixed_checkboxes", _envelope({"tool_name": "set_checked_many", "checked": True, "targets": [*BOX, BOX[0]]}, complete=True), "args_ok"),
    ("enable_all_mixed_checkboxes", _envelope({"tool_name": "set_checked_many", "checked": True, "targets": [11, 12, 13, 14, 15]}, complete=True), "args_ok"),
    ("enable_all_mixed_checkboxes", _envelope({"tool_name": "set_checked_many", "checked": True, "targets": BOX}, complete=False), "completion_ok"),
    ("disable_subset_mixed", _envelope({"tool_name": "set_checked_many", "checked": False, "targets": [{"id": 11, "title": "Push notifications"}, {"id": 12, "title": "Email alerts"}]}, complete=True), "args_ok"),
    ("visual_click", _envelope({"tool_name": "inspect_screen"}, complete=False), "intent_ok"),
    ("inspect_image_color", _envelope({"tool_name": "click_by_sight", "target": "Product photo"}, complete=False), "intent_ok"),
    ("field_typing", _envelope({"tool_name": "type_in_field", "id": 5, "text": "running shoes", "submit": True}, complete=True), "args_ok"),
    ("fieldless_typing", _envelope({"tool_name": "type_without_field", "text": "crane", "submit": False}, complete=True), "args_ok"),
    ("scroll_to_pricing_section", _envelope({"tool_name": "scroll_to_percent", "percent": 80, "id": 0}, complete=True), "intent_ok"),
]


def test_saved_baseline_still_scores_the_same() -> None:
    report = json.loads((bench.ROOT / bench.DEFAULT_BASELINE_PATH).read_text(encoding="utf-8"))
    assert [saved["id"] for saved in report["cases"]] == [case.id for case in bench.CASES]
    for case, saved in zip(bench.CASES, report["cases"], strict=True):
        assert saved["request"] == case.request
        raw = _envelope(saved["tool_call"], complete=saved["request_complete"])
        _, score, _, _ = bench.score_raw_answer(case, raw)
        assert score.passed and score.to_dict() == saved["score"], case.id


def test_saved_after_report_still_scores_and_parses_the_same() -> None:
    baseline = json.loads((bench.ROOT / bench.DEFAULT_BASELINE_PATH).read_text(encoding="utf-8"))
    report = json.loads((bench.ROOT / bench.DEFAULT_AFTER_PATH).read_text(encoding="utf-8"))

    # Comparability: same model, decoding, concurrency, and synthetic suite settings.
    for key in (
        "provider",
        "host",
        "address",
        "model",
        "thinking",
        "tier",
        "auth",
        "cloud_prompt",
        "draws",
        "specialized_actions",
        "max_tokens",
        "temperature",
        "attempts_per_case",
        "concurrency",
    ):
        assert report["settings"][key] == baseline["settings"][key], key

    assert [saved["id"] for saved in report["cases"]] == [case.id for case in bench.CASES]
    new_paths = 0
    for case, saved in zip(bench.CASES, report["cases"], strict=True):
        assert saved["request"] == case.request
        raw = _envelope(saved["tool_call"], complete=saved["request_complete"], thought=saved["thought"])
        status, score, parsed_ok, _ = bench.score_raw_answer(case, raw)
        assert status == "scored"
        assert parsed_ok is True, case.id
        assert score.passed and score.to_dict() == saved["score"], case.id
        if score.path.startswith("new_"):
            new_paths += 1
    assert new_paths == 10


def test_saved_reports_are_not_overwritten() -> None:
    with pytest.raises(SystemExit, match="baseline"):
        bench.main(["--out", str(bench.ROOT / bench.DEFAULT_BASELINE_PATH)])
    with pytest.raises(SystemExit, match="Phase 4"):
        bench.main(["--out", str(bench.ROOT / bench.DEFAULT_AFTER_PATH)])


def test_phase_metadata_validation() -> None:
    with pytest.raises(ValueError, match="phase"):
        bench.build_report(settings.Cloud(model="gemini-3.8-flash", thinking="medium"), [], 0.0, concurrency=1, phase=0)
    with pytest.raises(SystemExit, match="--phase"):
        bench.main(["--dry-run", "--phase", "0"])


@pytest.mark.parametrize(("case_id", "raw", "failing_field"), INVALID_CASES)
def test_scorer_rejects_wrong_intent_args_or_completion(
    case_id: str,
    raw: str,
    failing_field: str,
) -> None:
    case = _by_id(case_id)
    status, score, _, _ = bench.score_raw_answer(case, raw)
    assert status == "scored"
    assert not score.passed
    assert getattr(score, failing_field) is False


def test_resolve_gemini_38_flash_rejects_substitutes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_file = tmp_path / "config.toml"
    monkeypatch.setenv("JUMPSEAT_CONFIG", str(cfg_file))

    # Missing config file -> blocked.
    with pytest.raises(bench.BlockerError, match="does not exist"):
        bench.resolve_gemini_38_flash()

    # Wrong model -> blocked (no substitutes).
    cfg_file.write_text(
        'use = "cloud"\n[cloud]\naddress = "https://generativelanguage.googleapis.com/v1beta/openai"\n'
        'model = "gemini-3.6-flash"\nthinking = "medium"\n',
        encoding="utf-8",
    )
    with pytest.raises(bench.BlockerError, match="no substitutes"):
        bench.resolve_gemini_38_flash()

    # Exact model, missing key -> blocked.
    cfg_file.write_text(
        'use = "cloud"\n[cloud]\naddress = "https://generativelanguage.googleapis.com/v1beta/openai"\n'
        'model = "gemini-3.8-flash"\nthinking = "medium"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(keychain, "read", lambda account: (_ for _ in ()).throw(ModelError("no key")))
    with pytest.raises(bench.BlockerError, match="no key"):
        bench.resolve_gemini_38_flash()

    # Exact model + key -> succeeds without exposing secret in sanitized_settings.
    monkeypatch.setattr(keychain, "read", lambda account: "super-secret-test-key")
    cloud, api_key = bench.resolve_gemini_38_flash()
    assert cloud.model == "gemini-3.8-flash"
    assert api_key == "super-secret-test-key"
    safe = bench.sanitized_settings(cloud, concurrency=4)
    assert "super-secret-test-key" not in json.dumps(safe)
    assert safe["model"] == "gemini-3.8-flash"
    assert safe["thinking"] == "medium"


def test_run_benchmark_enforces_concurrency_cap_and_records_telemetry() -> None:
    with pytest.raises(ValueError):
        bench.run_benchmark(bench.CASES[:1], lambda: bench.SingleAttemptCloudModel("http://unused"), concurrency=5)

    active = 0
    peak = 0
    lock = threading.Lock()

    class FakeCloudModel(bench.SingleAttemptCloudModel):
        def complete(self, messages: list[dict], schema: dict, max_tokens: int = 400, **kwargs: Any) -> str:
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            try:
                time.sleep(0.02)
                self.telemetry = bench.CallTelemetry(
                    seconds=0.02,
                    http_status=200,
                    prompt_tokens=1000,
                    completion_tokens=40,
                    reasoning_tokens=120,
                    total_tokens=1160,
                    finish_reason="stop",
                    response_model="gemini-3.8-flash",
                )
                return _envelope({"tool_name": "open", "name": "Google", "url": "https://www.google.com"}, complete=True)
            finally:
                with lock:
                    active -= 1

    cases = tuple(bench.CASES[:1] * 6)
    results, wall = bench.run_benchmark(cases, lambda: FakeCloudModel("https://generativelanguage.googleapis.com/v1beta/openai", "fake"), concurrency=4)
    assert len(results) == 6
    assert 1 <= peak <= 4
    assert wall >= 0.0
    report = bench.build_report(
        settings.Cloud(model="gemini-3.8-flash", thinking="medium"), results, wall, concurrency=4, phase=5
    )
    assert report["phase"] == 5
    assert report["summary"]["passed"] == 6
    assert report["summary"]["tokens"]["prompt_tokens"]["sum"] == 6000
    assert report["summary"]["tokens"]["reasoning_tokens"]["sum"] == 720
    assert "fake" not in json.dumps(report)


def test_single_attempt_model_derives_gemini_reasoning_tokens() -> None:
    model = bench.SingleAttemptCloudModel("https://generativelanguage.googleapis.com/v1beta/openai", "secret")
    assert model.tries == 1
    response = httpx.Response(
        200,
        json={
            "model": "gemini-3.8-flash",
            "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 3500, "completion_tokens": 90, "total_tokens": 3990},
        },
    )
    model._record_usage(response)
    assert model.telemetry.prompt_tokens == 3500
    assert model.telemetry.completion_tokens == 90
    assert model.telemetry.reasoning_tokens == 400
    assert model.telemetry.total_tokens == 3990
    assert model.telemetry.finish_reason == "stop"
    assert model.telemetry.response_model == "gemini-3.8-flash"

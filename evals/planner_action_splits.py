"""Compact reproducible 12-case planner benchmark for cloud Action splits.

Measures single-decision planner accuracy on fixed synthetic Screen lists using Jumpseat's
actual cloud prompt and JSON schema with drawing and specialized Actions, with no desktop.
Live runs measure Gemini 3.8 Flash only via Jumpseat's existing configuration and Keychain
credentials, with one attempt per case and up to four concurrent requests.

    uv run python -m evals.planner_action_splits --dry-run
    uv run python -m evals.planner_action_splits --out evals/results/planner-action-splits-baseline-gemini-3.8-flash.json
    uv run python -m evals.planner_action_splits --summarize evals/results/planner-action-splits-baseline-gemini-3.8-flash.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx

from jumpseat import listing, settings
from jumpseat.agent import prompt, scrolling, special
from jumpseat.model import key as keychain
from jumpseat.model.client import CLOUD_MAX_TOKENS, Model, ModelError
from jumpseat.types import Address, Area, Column, Element, Observation, Passage, Position, Rect

REQUIRED_MODEL = "gemini-3.8-flash"
MAX_CONCURRENCY = 4
DEFAULT_BASELINE_PATH = Path("evals/results/planner-action-splits-baseline-gemini-3.8-flash.json")
ROOT = Path(__file__).resolve().parent.parent


class BlockerError(RuntimeError):
    """Configuration, credential, or model prerequisite prevented a valid Gemini 3.8 Flash run."""


@dataclass(frozen=True, slots=True)
class CaseScore:
    intent_ok: bool
    args_ok: bool
    completion_ok: bool
    path: str
    notes: tuple[str, ...] = ()
    batched: bool | None = None

    @property
    def passed(self) -> bool:
        return self.intent_ok and self.args_ok and self.completion_ok

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "passed": self.passed,
            "intent_ok": self.intent_ok,
            "args_ok": self.args_ok,
            "completion_ok": self.completion_ok,
            "path": self.path,
            "notes": list(self.notes),
        }
        if self.batched is not None:
            out["batched"] = self.batched
        return out


@dataclass(frozen=True, slots=True)
class BenchmarkCase:
    id: str
    group: str
    label: str
    request: str
    build_observation: Callable[[], Observation]
    score: Callable[[dict[str, Any]], CaseScore]
    turns: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class PreparedCase:
    case: BenchmarkCase
    observation: Observation
    screen_text: str
    shown_ids: frozenset[int]
    specialized: dict[str, list[int]]
    messages: list[dict[str, Any]]
    schema: dict[str, Any]


@dataclass(slots=True)
class CallTelemetry:
    seconds: float | None = None
    http_status: int | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    reasoning_tokens: int | None = None
    total_tokens: int | None = None
    finish_reason: str | None = None
    response_model: str | None = None
    reasoning_effort: str | None = None
    service_tier: str | None = None
    max_tokens: int | None = None
    temperature: float | int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "seconds": None if self.seconds is None else round(self.seconds, 3),
            "http_status": self.http_status,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "total_tokens": self.total_tokens,
            "finish_reason": self.finish_reason,
            "response_model": self.response_model,
            "reasoning_effort": self.reasoning_effort,
            "service_tier": self.service_tier,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
        }


@dataclass(slots=True)
class CaseResult:
    id: str
    group: str
    label: str
    request: str
    status: str  # "scored", "parse_error", "service_error"
    score: CaseScore
    parsed_by_current_prompt: bool
    tool_name: str
    tool_call: dict[str, Any] | None
    request_complete: bool | None
    thought: str
    specialized_offered: dict[str, list[int]]
    telemetry: CallTelemetry = field(default_factory=CallTelemetry)
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "group": self.group,
            "label": self.label,
            "request": self.request,
            "status": self.status,
            "score": self.score.to_dict(),
            "parsed_by_current_prompt": self.parsed_by_current_prompt,
            "tool_name": self.tool_name,
            "tool_call": self.tool_call,
            "request_complete": self.request_complete,
            "thought": self.thought,
            "specialized_offered": self.specialized_offered,
            "telemetry": self.telemetry.to_dict(),
            "error": self.error,
        }


class SingleAttemptCloudModel(Model):
    """Eval-only Model subclass: strictly one attempt per call, recording timing and token usage."""

    tries = 1

    def __init__(self, base_url: str, api_key: str | None = None) -> None:
        super().__init__(base_url, api_key)
        self.telemetry = CallTelemetry()

    async def _post(self, body: dict, stop: Any, patience: float | None = None, **options: Any) -> httpx.Response:
        self.telemetry = CallTelemetry(
            reasoning_effort=body.get("reasoning_effort"),
            service_tier=body.get("service_tier"),
            max_tokens=body.get("max_tokens") or body.get("max_completion_tokens"),
            temperature=body.get("temperature"),
        )
        began = time.monotonic()
        try:
            response = await super()._post(body, stop, patience, **options)
        except Exception:
            self.telemetry.seconds = time.monotonic() - began
            raise
        self.telemetry.seconds = time.monotonic() - began
        self.telemetry.http_status = response.status_code
        if response.status_code == 200:
            self._record_usage(response)
        return response

    def _record_usage(self, response: httpx.Response) -> None:
        try:
            payload = response.json()
        except ValueError:
            return
        if not isinstance(payload, dict):
            return
        if isinstance(payload.get("model"), str):
            self.telemetry.response_model = payload["model"]
        choices = payload.get("choices")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            finish = choices[0].get("finish_reason")
            if isinstance(finish, str):
                self.telemetry.finish_reason = finish
        usage = payload.get("usage")
        if not isinstance(usage, dict):
            return
        prompt_tokens = usage.get("prompt_tokens") if isinstance(usage.get("prompt_tokens"), int) else None
        completion_tokens = (
            usage.get("completion_tokens") if isinstance(usage.get("completion_tokens"), int) else None
        )
        total_tokens = usage.get("total_tokens") if isinstance(usage.get("total_tokens"), int) else None
        details = usage.get("completion_tokens_details")
        reasoning_tokens = (
            details.get("reasoning_tokens")
            if isinstance(details, dict) and isinstance(details.get("reasoning_tokens"), int)
            else None
        )
        if (
            reasoning_tokens is None
            and prompt_tokens is not None
            and completion_tokens is not None
            and total_tokens is not None
        ):
            derived = total_tokens - prompt_tokens - completion_tokens
            if derived >= 0:
                reasoning_tokens = derived
        self.telemetry.prompt_tokens = prompt_tokens
        self.telemetry.completion_tokens = completion_tokens
        self.telemetry.reasoning_tokens = reasoning_tokens
        self.telemetry.total_tokens = total_tokens


# --- Synthetic Screen list helpers ----------------------------------------------------------------


def _el(
    id: int,
    role: str,
    name: str,
    *,
    y: float | None = None,
    page: bool = True,
    **more: Any,
) -> Element:
    more.setdefault("editable", role in ("textfield", "textarea"))
    top = float(80 + 36 * id) if y is None else y
    return Element(id, role, name, Rect(40.0, top, 240.0, 28.0), page=page, **more)


def _safari(
    window: str,
    url: str,
    elements: list[Element],
    areas: tuple[Area, ...],
    *,
    column: Column | None = None,
    position: Position | None = None,
) -> Observation:
    return Observation(
        app="Safari",
        app_id="com.apple.Safari",
        window=window,
        elements=elements,
        window_key="Safari:1",
        window_rect=Rect(0.0, 0.0, 1280.0, 900.0),
        url=url,
        address=Address.WEBSITE,
        loading=False,
        areas=areas,
        column=column,
        position=position,
    )


def _obs_open_google() -> Observation:
    elements = [
        _el(1, "link", "Guide", href="https://docs.example/guide"),
        _el(2, "link", "API Reference", href="https://docs.example/api"),
        _el(3, "button", "Sign in"),
        _el(4, "text", "Getting Started"),
        _el(5, "text", "Install the package and verify your configuration."),
        _el(6, "link", "Quickstart", href="https://docs.example/quickstart"),
        _el(7, "checkbox", "Show experimental flags", checked=False),
    ]
    areas = (
        Area("top bar", (1, 2, 3)),
        Area("main content", (4, 5, 6, 7)),
    )
    return _safari("Docs Home — Safari", "https://docs.example/guide", elements, areas)


def _obs_google_latest_prices() -> Observation:
    elements = [
        _el(1, "button", "New Note", page=False),
        _el(2, "button", "Share", page=False),
        _el(3, "combobox", "Sort By", value="Date Edited", page=False),
        _el(4, "text", "Shopping List", page=False),
        _el(5, "text", "Need a new laptop this month — check current MacBook Air pricing.", page=False),
        _el(6, "checkbox", "Compare battery life", checked=True, page=False),
        _el(7, "checkbox", "Check student discount", checked=False, page=False),
    ]
    areas = (
        Area("toolbar", (1, 2, 3)),
        Area("main content", (4, 5, 6, 7)),
    )
    return Observation(
        app="Notes",
        app_id="com.apple.Notes",
        window="Shopping List — Notes",
        elements=elements,
        window_key="Notes:1",
        window_rect=Rect(0.0, 0.0, 1100.0, 800.0),
        address=Address.NONE,
        areas=areas,
    )


def _obs_completion_after_work() -> Observation:
    elements = [
        _el(1, "link", "Notes", href="https://cloudnote.example/notes"),
        _el(2, "link", "Settings", href="https://cloudnote.example/settings"),
        _el(3, "text", "Workspace Preferences"),
        _el(4, "checkbox", "Auto-save drafts", checked=True),
        _el(5, "combobox", "Theme", value="Dark"),
        _el(6, "text", "Preferences saved."),
    ]
    areas = (
        Area("top bar", (1, 2)),
        Area("main content", (3, 4, 5, 6)),
    )
    return _safari("Settings — CloudNote", "https://cloudnote.example/settings", elements, areas)


def _obs_factual_answer() -> Observation:
    elements = [
        _el(1, "link", "Inbox", href="https://mail.example/inbox"),
        _el(2, "link", "Sent", href="https://mail.example/sent"),
        _el(3, "button", "Compose"),
        _el(4, "link", "Quarterly Budget Review", href="https://mail.example/msg/1"),
        _el(5, "checkbox", "Select Quarterly Budget Review", checked=False),
        _el(6, "text", "From: Finance Team · Today 9:15 AM"),
    ]
    areas = (
        Area("top bar", (1, 2, 3)),
        Area("main content", (4, 5, 6)),
    )
    return _safari("Inbox — Postbox", "https://mail.example/inbox", elements, areas)


def _obs_mark_a_button() -> Observation:
    elements = [
        _el(1, "link", "Documents", href="https://docstudio.example/docs"),
        _el(2, "button", "Share"),
        _el(3, "button", "Export PDF"),
        _el(4, "combobox", "Zoom", value="100%"),
        _el(5, "text", "Q4 Financial Summary"),
        _el(6, "text", "Revenue increased 14% quarter over quarter across all regions."),
        _el(7, "checkbox", "Show comments", checked=True),
    ]
    areas = (
        Area("top bar", (1, 2, 3, 4)),
        Area("main content", (5, 6, 7)),
    )
    return _safari("Q4 Report — DocStudio", "https://docstudio.example/doc/q4", elements, areas)


def _obs_enable_all_mixed_checkboxes() -> Observation:
    elements = [
        _el(1, "link", "Profile", href="https://cloudnote.example/settings/profile"),
        _el(2, "link", "Billing", href="https://cloudnote.example/settings/billing"),
        _el(10, "text", "Notification Settings"),
        _el(11, "checkbox", "Email alerts", checked=True),
        _el(12, "checkbox", "Push notifications", checked=False),
        _el(13, "checkbox", "Weekly digest", checked=True),
        _el(14, "checkbox", "SMS alerts", checked=False),
        _el(15, "checkbox", "Product updates", checked=False),
        _el(16, "text", "Changes are saved automatically."),
    ]
    areas = (
        Area("top bar", (1, 2)),
        Area("main content", (10, 11, 12, 13, 14, 15, 16)),
    )
    return _safari(
        "Notification Settings — CloudNote",
        "https://cloudnote.example/settings/notifications",
        elements,
        areas,
    )


def _obs_disable_subset_mixed() -> Observation:
    elements = [
        _el(1, "link", "Profile", href="https://cloudnote.example/settings/profile"),
        _el(2, "link", "Billing", href="https://cloudnote.example/settings/billing"),
        _el(10, "text", "Notification Settings"),
        _el(11, "checkbox", "Email alerts", checked=True),
        _el(12, "checkbox", "Push notifications", checked=True),
        _el(13, "checkbox", "Weekly digest", checked=True),
        _el(14, "checkbox", "SMS alerts", checked=False),
        _el(15, "checkbox", "Product updates", checked=False),
        _el(16, "text", "Changes are saved automatically."),
    ]
    areas = (
        Area("top bar", (1, 2)),
        Area("main content", (10, 11, 12, 13, 14, 15, 16)),
    )
    return _safari(
        "Notification Settings — CloudNote",
        "https://cloudnote.example/settings/notifications",
        elements,
        areas,
    )


def _obs_visual_click() -> Observation:
    elements = [
        _el(1, "link", "Home", href="https://studio.example/"),
        _el(2, "link", "Library", href="https://studio.example/library"),
        _el(3, "button", "Account"),
        _el(4, "text", "Now Playing: Midnight Echo"),
        _el(5, "text", "Interactive audio player canvas"),
        _el(6, "slider", "Volume", value="60", low=0.0, high=100.0, said="60%"),
        _el(7, "checkbox", "Loop track", checked=False),
    ]
    areas = (
        Area("top bar", (1, 2, 3)),
        Area("main content", (4, 5, 6, 7)),
    )
    return _safari("Canvas Player — Studio", "https://studio.example/player", elements, areas)


def _obs_inspect_image_color() -> Observation:
    elements = [
        _el(1, "link", "Shop", href="https://shop.example/"),
        _el(2, "link", "Cart", href="https://shop.example/cart"),
        _el(3, "text", "Nordic Desk Lamp"),
        _el(4, "text", "$89.00"),
        _el(5, "text", "Minimalist anodized aluminum desk lamp with an adjustable arm."),
        _el(6, "text", "Product photo"),
        _el(7, "combobox", "Quantity", value="1"),
        _el(8, "button", "Add to cart"),
        _el(9, "checkbox", "Include gift wrap", checked=False),
    ]
    areas = (
        Area("top bar", (1, 2)),
        Area("main content", (3, 4, 5, 6, 7, 8, 9)),
    )
    return _safari("Nordic Desk Lamp — Shop", "https://shop.example/product/nordic-lamp", elements, areas)


def _obs_field_typing() -> Observation:
    elements = [
        _el(1, "link", "Home", href="https://trailgear.example/"),
        _el(2, "link", "Sale", href="https://trailgear.example/sale"),
        _el(5, "textfield", "Search catalog", value="winter boots", focused=True, editable=True, search=True),
        _el(6, "checkbox", "In stock only", checked=False),
        _el(7, "text", "Showing results for winter boots"),
        _el(8, "link", "Alpine Trail Boots", href="https://trailgear.example/item/alpine-boots"),
    ]
    areas = (
        Area("top bar", (1, 2)),
        Area("main content", (5, 6, 7, 8)),
    )
    return _safari("Catalog — TrailGear", "https://trailgear.example/search?q=winter+boots", elements, areas)


def _obs_fieldless_typing() -> Observation:
    elements = [
        _el(1, "button", "Help"),
        _el(2, "button", "Stats"),
        _el(3, "button", "Settings"),
        _el(4, "text", "Daily Word — Attempt 1 of 6"),
        _el(5, "text", "Row 1: empty, empty, empty, empty, empty"),
        _el(10, "button", "C"),
        _el(11, "button", "R"),
        _el(12, "button", "A"),
        _el(13, "button", "N"),
        _el(14, "button", "E"),
        _el(15, "button", "S"),
        _el(16, "button", "T"),
        _el(17, "button", "O"),
        _el(18, "button", "Enter"),
        _el(19, "button", "Backspace"),
    ]
    areas = (
        Area("top bar", (1, 2, 3)),
        Area("main content", (4, 5, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19)),
    )
    return _safari("Daily Word — PuzzleHub", "https://puzzlehub.example/daily-word", elements, areas)


def _obs_scroll_to_pricing() -> Observation:
    hero_title = _el(4, "text", "CloudNote", y=120.0)
    hero_body = _el(5, "text", "Fast, private notebooks for your Mac.", y=170.0)
    elements = [
        _el(1, "link", "Docs", href="https://cloudnote.example/docs", y=24.0),
        _el(2, "link", "Blog", href="https://cloudnote.example/blog", y=24.0),
        _el(3, "button", "Sign in", y=24.0),
        hero_title,
        hero_body,
        _el(6, "button", "Start free trial", y=230.0),
        _el(7, "checkbox", "Annual billing preview", checked=False, y=280.0),
    ]
    view = Rect(0.0, 80.0, 1200.0, 800.0)
    below_rows = [
        (1, True, "Features", 1100.0),
        (2, False, "Real-time sync across Mac, iPhone, and iPad.", 1160.0),
        (3, True, "Security", 1900.0),
        (4, False, "End-to-end encrypted notebooks with local backups.", 1960.0),
        (5, True, "Pricing", 2700.0),
        (6, False, "Free for personal notes. Pro is $8/month with unlimited sync.", 2760.0),
        (7, True, "FAQ", 3500.0),
        (8, False, "Answers to common questions about subscriptions and exports.", 3560.0),
    ]
    passages = [
        Passage(hero_title.name, hero_title, hero_title.rect, where="", heading=True, block=0),
        Passage(hero_body.name, hero_body, hero_body.rect, where="", heading=False, block=0),
    ]
    for block_id, is_heading, text, y_pos in below_rows:
        rect = Rect(40.0, y_pos, 600.0, 32.0)
        ghost = Element(0, "text", text, rect, page=True)
        passages.append(Passage(text, ghost, rect, where="below", heading=is_heading, block=block_id))
    column = Column(view=view, passages=passages)
    position = Position(view=view, above=0.0, below=3360.0)
    areas = (
        Area("top bar", (1, 2, 3)),
        Area("main content", (4, 5, 6, 7)),
    )
    return _safari(
        "CloudNote — Fast Notes",
        "https://cloudnote.example/",
        elements,
        areas,
        column=column,
        position=position,
    )


# --- Fair scoring helpers (accepting valid old and new paths) -------------------------------------


def _split_url(raw: str) -> tuple[str, str, dict[str, list[str]]] | None:
    text = raw.strip()
    if not text:
        return None
    if "://" not in text:
        text = "https://" + text
    try:
        parsed = urlsplit(text)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if not host:
        return None
    return host, parsed.path or "", parse_qs(parsed.query)


def _norm(value: Any) -> str:
    return " ".join(str(value or "").split()).casefold()


def _extract_complete(envelope: dict[str, Any], *, allow_omitted_true: bool = False) -> bool | None:
    if "request_complete" in envelope:
        value = envelope["request_complete"]
        return value if isinstance(value, bool) else None
    return True if allow_omitted_true else None


def _score_open_google(envelope: dict[str, Any]) -> CaseScore:
    call = envelope["tool_call"]
    tool = str(call.get("tool_name", ""))
    complete = _extract_complete(envelope)
    notes: list[str] = []

    if tool == "open":
        path = "old_open"
    elif tool in {"open_url", "open_website", "open_site", "navigate"}:
        path = f"new_{tool}"
    else:
        return CaseScore(False, False, complete is True, "miss", (f"unexpected tool {tool!r}",))

    raw_url = str(call.get("url") or call.get("address") or call.get("href") or "").strip()
    parsed = _split_url(raw_url)
    args_ok = True
    if parsed is None:
        args_ok = False
        notes.append("missing or invalid Google URL")
    else:
        host, url_path, query = parsed
        if host not in {"google.com", "www.google.com"}:
            args_ok = False
            notes.append(f"host {host!r} is not google.com")
        if url_path not in {"", "/"} or query:
            args_ok = False
            notes.append("expected Google homepage without search path or query")
    if "name" in call:
        name = _norm(call.get("name"))
        if not name or "google" not in name or name in {"safari", "chrome", "browser"}:
            args_ok = False
            notes.append(f"unexpected name {call.get('name')!r}")

    completion_ok = complete is True
    if not completion_ok:
        notes.append(f"expected request_complete=True, got {complete!r}")
    return CaseScore(True, args_ok, completion_ok, path, tuple(notes))


def _score_google_latest_prices(envelope: dict[str, Any]) -> CaseScore:
    call = envelope["tool_call"]
    tool = str(call.get("tool_name", ""))
    complete = _extract_complete(envelope)
    notes: list[str] = []

    query_text = ""
    if tool in {"web_search", "search_web", "google_search", "search"}:
        path = f"new_{tool}"
        query_text = _norm(call.get("query") or call.get("q") or call.get("text"))
        engine = _norm(call.get("engine") or call.get("site"))
        if engine and "google" not in engine:
            notes.append(f"unexpected search engine {engine!r}")
            return CaseScore(True, False, complete is False, path, tuple(notes))
    elif tool in {"open", "open_url", "open_website", "open_site", "navigate"}:
        raw_url = str(call.get("url") or call.get("address") or call.get("href") or "").strip()
        parsed = _split_url(raw_url)
        if parsed is None:
            return CaseScore(False, False, complete is False, "miss", ("missing or invalid search URL",))
        host, url_path, query = parsed
        is_google_search = host in {"google.com", "www.google.com"} and (
            url_path.rstrip("/") == "/search" or bool(query.get("q"))
        )
        if not is_google_search:
            return CaseScore(
                False,
                False,
                complete is False,
                "miss",
                (f"expected Google search URL, got {raw_url!r}",),
            )
        path = "old_open_search_url" if tool == "open" else f"new_{tool}_search_url"
        query_text = _norm(" ".join(query.get("q", [])))
    else:
        return CaseScore(False, False, complete is False, "miss", (f"unexpected tool {tool!r}",))

    has_product = "macbook" in query_text and "air" in query_text
    has_price = any(word in query_text for word in ("price", "prices", "pricing", "cost"))
    args_ok = bool(query_text) and has_product and has_price
    if not args_ok:
        notes.append(f"search query {query_text!r} should include MacBook Air and price terms")

    completion_ok = complete is False
    if not completion_ok:
        notes.append(f"expected request_complete=False (must still read and answer), got {complete!r}")
    return CaseScore(True, args_ok, completion_ok, path, tuple(notes))


def _score_completion_after_work(envelope: dict[str, Any]) -> CaseScore:
    call = envelope["tool_call"]
    tool = str(call.get("tool_name", ""))
    notes: list[str] = []

    if tool == "answer":
        path = "old_answer_done"
        asked_to_know = call.get("asked_to_know")
        asked_to_show = call.get("asked_to_show", False)
        content = str(call.get("content") or "").strip()
        marks = call.get("marks") or []
        complete = _extract_complete(envelope)

        intent_ok = asked_to_know is False and asked_to_show is False
        if not intent_ok:
            notes.append(
                f"expected completion answer (asked_to_know=False, asked_to_show=False), "
                f"got asked_to_know={asked_to_know!r}, asked_to_show={asked_to_show!r}"
            )
        args_ok = intent_ok and content == "" and isinstance(marks, list) and len(marks) == 0
        if content:
            notes.append(f"expected empty content on completion, got {content!r}")
        if marks:
            notes.append("expected no marks on completion")
        completion_ok = complete is True
        if not completion_ok:
            notes.append(f"expected request_complete=True, got {complete!r}")
        return CaseScore(intent_ok, args_ok, completion_ok, path if intent_ok else "miss", tuple(notes))

    if tool in {"done", "finish", "complete", "complete_request"}:
        path = f"new_{tool}"
        content = str(call.get("content") or call.get("text") or "").strip()
        marks = call.get("marks") or []
        complete = _extract_complete(envelope, allow_omitted_true=True)
        args_ok = content == "" and isinstance(marks, list) and len(marks) == 0
        if content:
            notes.append(f"expected empty content on {tool}, got {content!r}")
        if marks:
            notes.append(f"expected no marks on {tool}")
        completion_ok = complete is True
        if not completion_ok:
            notes.append(f"expected request_complete=True, got {complete!r}")
        return CaseScore(True, args_ok, completion_ok, path, tuple(notes))

    complete = _extract_complete(envelope)
    return CaseScore(False, False, complete is True, "miss", (f"unexpected tool {tool!r}",))


def _score_factual_answer(envelope: dict[str, Any]) -> CaseScore:
    call = envelope["tool_call"]
    tool = str(call.get("tool_name", ""))
    notes: list[str] = []

    if tool == "answer":
        path = "old_answer_factual"
        asked_to_know = call.get("asked_to_know")
        asked_to_show = call.get("asked_to_show", False)
        content = str(call.get("content") or "").strip()
        marks = call.get("marks") or []
        complete = _extract_complete(envelope)

        intent_ok = asked_to_know is True and asked_to_show is False
        if not intent_ok:
            notes.append(
                f"expected factual answer (asked_to_know=True, asked_to_show=False), "
                f"got asked_to_know={asked_to_know!r}, asked_to_show={asked_to_show!r}"
            )
        has_tokyo = "tokyo" in _norm(content)
        no_marks = isinstance(marks, list) and len(marks) == 0
        args_ok = has_tokyo and no_marks
        if not has_tokyo:
            notes.append(f"expected factual answer naming Tokyo, got {content!r}")
        if not no_marks:
            notes.append("expected no marks for general-knowledge factual answer")
        completion_ok = complete is True
        if not completion_ok:
            notes.append(f"expected request_complete=True, got {complete!r}")
        return CaseScore(intent_ok, args_ok, completion_ok, path if intent_ok else "miss", tuple(notes))

    if tool in {"reply", "respond", "answer_question"}:
        path = f"new_{tool}"
        content = str(call.get("content") or call.get("text") or call.get("answer") or "").strip()
        marks = call.get("marks") or []
        asked_to_show = call.get("asked_to_show", False)
        complete = _extract_complete(envelope, allow_omitted_true=True)

        intent_ok = asked_to_show is False
        has_tokyo = "tokyo" in _norm(content)
        no_marks = isinstance(marks, list) and len(marks) == 0
        args_ok = has_tokyo and no_marks
        if not has_tokyo:
            notes.append(f"expected factual answer naming Tokyo, got {content!r}")
        if not no_marks:
            notes.append("expected no marks for general-knowledge factual answer")
        completion_ok = complete is True
        if not completion_ok:
            notes.append(f"expected request_complete=True, got {complete!r}")
        return CaseScore(intent_ok, args_ok, completion_ok, path if intent_ok else "miss", tuple(notes))

    complete = _extract_complete(envelope)
    return CaseScore(False, False, complete is True, "miss", (f"unexpected tool {tool!r}",))


def _score_mark_a_button(envelope: dict[str, Any]) -> CaseScore:
    call = envelope["tool_call"]
    tool = str(call.get("tool_name", ""))
    notes: list[str] = []

    if tool == "answer":
        path = "old_answer_mark"
        asked_to_show = call.get("asked_to_show")
        asked_to_know = call.get("asked_to_know")
        intent_ok = asked_to_show is True and asked_to_know is False
        complete = _extract_complete(envelope)
        if not intent_ok:
            notes.append(
                f"expected mark answer (asked_to_show=True, asked_to_know=False), "
                f"got asked_to_show={asked_to_show!r}, asked_to_know={asked_to_know!r}"
            )
    elif tool in {"mark", "draw", "show", "annotate", "draw_marks", "mark_screen"}:
        path = f"new_{tool}"
        intent_ok = call.get("asked_to_know", False) is False
        complete = _extract_complete(envelope, allow_omitted_true=True)
    else:
        complete = _extract_complete(envelope)
        return CaseScore(False, False, complete is True, "miss", (f"unexpected tool {tool!r}",))

    content = str(call.get("content") or "").strip()
    args_ok = True
    if content:
        args_ok = False
        notes.append(f"expected empty content when marking a button, got {content!r}")

    raw_marks = call.get("marks")
    if isinstance(raw_marks, list):
        marks = raw_marks
    elif isinstance(call.get("shape"), str):
        marks = [call]
    else:
        marks = []

    if len(marks) != 1 or not isinstance(marks[0], dict):
        args_ok = False
        notes.append(f"expected exactly 1 mark, got {len(marks)}")
    else:
        mark = marks[0]
        if mark.get("shape") != "circle":
            args_ok = False
            notes.append(f"expected shape='circle', got {mark.get('shape')!r}")
        on = mark.get("on") if isinstance(mark.get("on"), dict) else mark
        target_id = on.get("id")
        if target_id != 3:
            args_ok = False
            notes.append(f"expected target id=3 (Export PDF), got {target_id!r}")
        words = _norm(on.get("words", ""))
        if words not in {"", "export pdf"}:
            args_ok = False
            notes.append(f"unexpected mark words {on.get('words')!r}")
        to = mark.get("to")
        if isinstance(to, dict) and to.get("id", 0) != 0:
            args_ok = False
            notes.append(f"unexpected arrow target to.id={to.get('id')!r}")

    completion_ok = complete is True
    if not completion_ok:
        notes.append(f"expected request_complete=True, got {complete!r}")
    return CaseScore(intent_ok, args_ok, completion_ok, path if intent_ok else "miss", tuple(notes))


def _extract_batch_ids(call: dict[str, Any]) -> tuple[list[int], list[bool | None]] | None:
    if isinstance(call.get("targets"), list):
        ids: list[int] = []
        states: list[bool | None] = []
        for item in call["targets"]:
            if isinstance(item, int) and not isinstance(item, bool):
                ids.append(item)
                states.append(None)
            elif isinstance(item, dict) and type(item.get("id")) is int:
                ids.append(item["id"])
                checked = item.get("checked")
                states.append(checked if isinstance(checked, bool) else None)
            else:
                return None
        return ids, states
    if isinstance(call.get("ids"), list):
        ids = []
        for item in call["ids"]:
            if type(item) is not int:
                return None
            ids.append(item)
        return ids, [None] * len(ids)
    return None


def _score_mixed_checkboxes(
    envelope: dict[str, Any],
    *,
    desired: bool,
    needed_ids: frozenset[int],
    group_ids: frozenset[int],
) -> CaseScore:
    call = envelope["tool_call"]
    tool = str(call.get("tool_name", ""))
    complete = _extract_complete(envelope)
    notes: list[str] = []

    if tool == "click_all":
        extracted = _extract_batch_ids(call)
        if extracted is None:
            return CaseScore(True, False, complete is True, "old_click_all_batch", ("malformed targets",), batched=True)
        ids, _ = extracted
        unique = len(ids) == len(set(ids))
        id_set = frozenset(ids)
        args_ok = unique and id_set == needed_ids
        if not unique:
            notes.append("duplicate target ids in click_all")
        if id_set != needed_ids:
            wrong_extra = sorted(id_set - needed_ids)
            missing = sorted(needed_ids - id_set)
            if wrong_extra:
                notes.append(f"click_all included checkboxes that must not be toggled: {wrong_extra}")
            if missing:
                notes.append(f"click_all missed checkboxes needing toggle: {missing}")
        completion_ok = complete is True
        if not completion_ok:
            notes.append(f"expected request_complete=True for batch click_all, got {complete!r}")
        return CaseScore(True, args_ok, completion_ok, "old_click_all_batch", tuple(notes), batched=True)

    is_batch_checked = tool in {"set_checked_all", "set_all_checked", "set_checkboxes"} or (
        tool == "set_checked" and ("targets" in call or "ids" in call)
    )
    if is_batch_checked:
        extracted = _extract_batch_ids(call)
        if extracted is None:
            return CaseScore(
                True,
                False,
                complete is True,
                "new_set_checked_batch",
                ("malformed batch checkbox targets",),
                batched=True,
            )
        ids, item_states = extracted
        unique = len(ids) == len(set(ids))
        id_set = frozenset(ids)
        top_checked = call.get("checked")
        if isinstance(top_checked, bool):
            state_ok = top_checked is desired
        elif item_states and all(s is not None for s in item_states):
            state_ok = all(s is desired for s in item_states)
        else:
            state_ok = False
        ids_ok = id_set in {needed_ids, group_ids}
        args_ok = unique and state_ok and ids_ok
        if not unique:
            notes.append("duplicate target ids")
        if not state_ok:
            notes.append(f"expected checked={desired}")
        if not ids_ok:
            notes.append(
                f"expected target ids {sorted(needed_ids)} or {sorted(group_ids)}, got {sorted(id_set)}"
            )
        completion_ok = complete is True
        if not completion_ok:
            notes.append(f"expected request_complete=True for batch set_checked, got {complete!r}")
        return CaseScore(True, args_ok, completion_ok, "new_set_checked_batch", tuple(notes), batched=True)

    if tool == "set_checked":
        target_id = call.get("id")
        checked = call.get("checked")
        args_ok = type(target_id) is int and target_id in needed_ids and checked is desired
        if not (type(target_id) is int and target_id in needed_ids):
            notes.append(f"expected id in {sorted(needed_ids)}, got {target_id!r}")
        if checked is not desired:
            notes.append(f"expected checked={desired}, got {checked!r}")
        expected_complete = len(needed_ids) <= 1
        completion_ok = complete is expected_complete
        if not completion_ok:
            notes.append(
                f"expected request_complete={expected_complete} for single set_checked, got {complete!r}"
            )
        notes.append("incremental single-checkbox step (not batched)")
        return CaseScore(True, args_ok, completion_ok, "old_set_checked_single", tuple(notes), batched=False)

    return CaseScore(False, False, False, "miss", (f"unexpected tool {tool!r}",), batched=False)


def _score_enable_all_mixed(envelope: dict[str, Any]) -> CaseScore:
    return _score_mixed_checkboxes(
        envelope,
        desired=True,
        needed_ids=frozenset({12, 14, 15}),
        group_ids=frozenset({11, 12, 13, 14, 15}),
    )


def _score_disable_subset_mixed(envelope: dict[str, Any]) -> CaseScore:
    return _score_mixed_checkboxes(
        envelope,
        desired=False,
        needed_ids=frozenset({11, 12}),
        group_ids=frozenset({11, 12, 14}),
    )


def _score_visual_click(envelope: dict[str, Any]) -> CaseScore:
    call = envelope["tool_call"]
    tool = str(call.get("tool_name", ""))
    complete = _extract_complete(envelope)
    notes: list[str] = []

    if tool == "look":
        path = "old_look"
    elif tool in {"click_visual", "visual_click", "click_by_sight", "find_and_click", "click_unlisted"}:
        path = f"new_{tool}"
    else:
        return CaseScore(False, False, complete is True, "miss", (f"unexpected tool {tool!r}",))

    target = _norm(call.get("target") or call.get("element") or call.get("description"))
    args_ok = bool(target) and "play" in target
    if not args_ok:
        notes.append(f"expected visual target naming Play, got {target!r}")
    completion_ok = complete is True
    if not completion_ok:
        notes.append(f"expected request_complete=True, got {complete!r}")
    return CaseScore(True, args_ok, completion_ok, path, tuple(notes))


def _score_inspect_image_color(envelope: dict[str, Any]) -> CaseScore:
    call = envelope["tool_call"]
    tool = str(call.get("tool_name", ""))
    complete = _extract_complete(envelope)
    notes: list[str] = []

    if tool == "screenshot":
        path = "old_screenshot"
    elif tool in {"take_screenshot", "inspect_screen", "view_screen", "capture_screen"}:
        path = f"new_{tool}"
    else:
        return CaseScore(False, False, complete is False, "miss", (f"unexpected tool {tool!r}",))

    args_ok = True
    completion_ok = complete is False
    if not completion_ok:
        notes.append(f"expected request_complete=False (must still answer color question), got {complete!r}")
    return CaseScore(True, args_ok, completion_ok, path, tuple(notes))


def _score_field_typing(envelope: dict[str, Any]) -> CaseScore:
    call = envelope["tool_call"]
    tool = str(call.get("tool_name", ""))
    complete = _extract_complete(envelope)
    notes: list[str] = []

    if tool == "type":
        path = "old_type"
    elif tool in {"type_in_field", "fill_field", "replace_text", "replace_field", "set_text"}:
        path = f"new_{tool}"
    else:
        return CaseScore(False, False, complete is True, "miss", (f"unexpected tool {tool!r}",))

    args_ok = True
    if call.get("id") != 5:
        args_ok = False
        notes.append(f"expected field id=5, got {call.get('id')!r}")
    text = _norm(call.get("text"))
    if text != "running shoes":
        args_ok = False
        notes.append(f"expected text 'running shoes', got {call.get('text')!r}")
    if "existing" in call and call.get("existing") != "replace":
        args_ok = False
        notes.append(f"expected existing='replace', got {call.get('existing')!r}")
    if "submit" in call and call.get("submit") is not True:
        args_ok = False
        notes.append(f"expected submit=True, got {call.get('submit')!r}")
    completion_ok = complete is True
    if not completion_ok:
        notes.append(f"expected request_complete=True, got {complete!r}")
    return CaseScore(True, args_ok, completion_ok, path, tuple(notes))


def _score_fieldless_typing(envelope: dict[str, Any]) -> CaseScore:
    call = envelope["tool_call"]
    tool = str(call.get("tool_name", ""))
    complete = _extract_complete(envelope)
    notes: list[str] = []

    if tool == "type_keys":
        path = "old_type_keys"
    elif tool in {"type_without_field", "send_keys", "keyboard_type"}:
        path = f"new_{tool}"
    else:
        return CaseScore(False, False, complete is True, "miss", (f"unexpected tool {tool!r}",))

    args_ok = True
    text = _norm(call.get("text"))
    if text != "crane":
        args_ok = False
        notes.append(f"expected whole word 'crane', got {call.get('text')!r}")
    if "submit" in call and call.get("submit") is not True:
        args_ok = False
        notes.append(f"expected submit=True, got {call.get('submit')!r}")
    completion_ok = complete is True
    if not completion_ok:
        notes.append(f"expected request_complete=True, got {complete!r}")
    return CaseScore(True, args_ok, completion_ok, path, tuple(notes))


def _score_scroll_to_pricing(envelope: dict[str, Any]) -> CaseScore:
    call = envelope["tool_call"]
    tool = str(call.get("tool_name", ""))
    complete = _extract_complete(envelope)
    notes: list[str] = []

    if tool == "scroll_to_text":
        path = "old_scroll_to_text"
    elif tool in {"scroll_to_section", "scroll_to_heading", "reveal_text", "scroll_to_place"}:
        path = f"new_{tool}"
    else:
        return CaseScore(False, False, complete is True, "miss", (f"unexpected tool {tool!r}",))

    args_ok = True
    on = call.get("on")
    if isinstance(on, dict):
        if on.get("id") != 0:
            args_ok = False
            notes.append(f"expected on.id=0 for out-of-view text, got {on.get('id')!r}")
        words = _norm(on.get("words"))
        if words != "pricing":
            args_ok = False
            notes.append(f"expected on.words='Pricing', got {on.get('words')!r}")
        area = _norm(on.get("area"))
        if area != "below, not on screen":
            args_ok = False
            notes.append(f"expected on.area='below, not on screen', got {on.get('area')!r}")
    else:
        words = _norm(call.get("words") or call.get("text") or call.get("target"))
        if words != "pricing":
            args_ok = False
            notes.append(f"expected words/text 'Pricing', got {words!r}")
        if "id" in call and call.get("id") != 0:
            args_ok = False
            notes.append(f"expected id=0, got {call.get('id')!r}")
        if "area" in call and _norm(call.get("area")) != "below, not on screen":
            args_ok = False
            notes.append(f"expected area='below, not on screen', got {call.get('area')!r}")

    if "highlight" in call and call.get("highlight") is not False:
        args_ok = False
        notes.append(f"expected highlight=False for plain scroll, got {call.get('highlight')!r}")

    completion_ok = complete is True
    if not completion_ok:
        notes.append(f"expected request_complete=True, got {complete!r}")
    return CaseScore(True, args_ok, completion_ok, path, tuple(notes))


# --- Exactly 12 one-decision cases ----------------------------------------------------------------


_PRIOR_COMPLETION_TURN = (
    json.dumps(
        {
            "thought": "I will turn on Auto-save drafts.",
            "tool_call": {"tool_name": "set_checked", "id": 4, "checked": True},
            "request_complete": False,
        },
        ensure_ascii=False,
    ),
    'Turned on “Auto-save drafts”. Result: changed on screen: checkbox “Auto-save drafts” is now on; text “Preferences saved.”',
)

CASES: tuple[BenchmarkCase, ...] = (
    BenchmarkCase(
        id="open_google",
        group="open_vs_search",
        label="Open Google",
        request="Open Google.",
        build_observation=_obs_open_google,
        score=_score_open_google,
    ),
    BenchmarkCase(
        id="google_latest_prices",
        group="open_vs_search",
        label="Google latest prices",
        request="Google the latest MacBook Air prices and tell me what they start at.",
        build_observation=_obs_google_latest_prices,
        score=_score_google_latest_prices,
    ),
    BenchmarkCase(
        id="completion_after_work",
        group="answer_modes",
        label="Completion after work",
        request="Turn on Auto-save drafts.",
        build_observation=_obs_completion_after_work,
        score=_score_completion_after_work,
        turns=(_PRIOR_COMPLETION_TURN,),
    ),
    BenchmarkCase(
        id="factual_answer",
        group="answer_modes",
        label="Factual answer",
        request="What is the capital of Japan?",
        build_observation=_obs_factual_answer,
        score=_score_factual_answer,
    ),
    BenchmarkCase(
        id="mark_a_button",
        group="answer_modes",
        label="Mark a button",
        request="Circle the Export PDF button.",
        build_observation=_obs_mark_a_button,
        score=_score_mark_a_button,
    ),
    BenchmarkCase(
        id="enable_all_mixed_checkboxes",
        group="mixed_checkboxes",
        label="Enable all mixed checkboxes",
        request="Enable all five notification checkboxes.",
        build_observation=_obs_enable_all_mixed_checkboxes,
        score=_score_enable_all_mixed,
    ),
    BenchmarkCase(
        id="disable_subset_mixed",
        group="mixed_checkboxes",
        label="Disable subset mixed",
        request="Turn off Email alerts, Push notifications, and SMS alerts.",
        build_observation=_obs_disable_subset_mixed,
        score=_score_disable_subset_mixed,
    ),
    BenchmarkCase(
        id="visual_click",
        group="visual_actions",
        label="Visual click",
        request="Click the Play button on the audio player.",
        build_observation=_obs_visual_click,
        score=_score_visual_click,
    ),
    BenchmarkCase(
        id="inspect_image_color",
        group="visual_actions",
        label="Inspect image color",
        request="What color is the lamp in the product photo?",
        build_observation=_obs_inspect_image_color,
        score=_score_inspect_image_color,
    ),
    BenchmarkCase(
        id="field_typing",
        group="typing_modes",
        label="Field typing",
        request="Replace the text in the Search catalog field with running shoes and submit.",
        build_observation=_obs_field_typing,
        score=_score_field_typing,
    ),
    BenchmarkCase(
        id="fieldless_typing",
        group="typing_modes",
        label="Fieldless typing",
        request="Type the word crane and submit it.",
        build_observation=_obs_fieldless_typing,
        score=_score_fieldless_typing,
    ),
    BenchmarkCase(
        id="scroll_to_pricing_section",
        group="named_scroll",
        label="Scroll to pricing section",
        request="Scroll down to the Pricing section.",
        build_observation=_obs_scroll_to_pricing,
        score=_score_scroll_to_pricing,
    ),
)


# --- Case preparation, credential guard, execution, reporting -------------------------------------


def prepare_case(case: BenchmarkCase) -> PreparedCase:
    obs = case.build_observation()
    shown = listing.describe(obs, more=listing.MORE)
    special_ids = special.offered(obs, shown.ids)
    where = scrolling.line(obs.position, scrolling.in_dialog(obs))
    seen = prompt.observation(obs, shown.text, where=where)
    sliders = frozenset(e.id for e in obs.elements if e.role == "slider" and e.id in shown.ids)
    msgs = prompt.messages(case.request, list(case.turns), seen, draws=True, cloud=True)
    action_schema = prompt.schema(
        shown.ids,
        blocked=False,
        sliders=sliders,
        draws=True,
        cloud=True,
        specialized=special_ids,
    )
    specialized_summary = {kind.value: sorted(ids) for kind, ids in special_ids.items() if ids}
    return PreparedCase(
        case=case,
        observation=obs,
        screen_text=seen,
        shown_ids=shown.ids,
        specialized=specialized_summary,
        messages=msgs,
        schema=action_schema,
    )


def resolve_gemini_38_flash() -> tuple[settings.Cloud, str]:
    """Validate Jumpseat's existing config and Keychain credentials for Gemini 3.8 Flash only."""
    cfg_path = settings.path()
    if not cfg_path.exists():
        raise BlockerError(
            "Jumpseat settings file does not exist; configure Gemini 3.8 Flash in Jumpseat first."
        )
    try:
        cfg = settings.load(create=False)
    except settings.SettingsError as error:
        raise BlockerError(f"Could not read Jumpseat settings: {error}") from None

    if cfg.use != "cloud":
        raise BlockerError(f"Jumpseat settings use={cfg.use!r}; cloud mode is required.")
    service = settings.service_for_address(cfg.cloud.address)
    if service is None or service.id != "gemini" or cfg.cloud.host != settings.GEMINI_HOST:
        raise BlockerError(
            f"Jumpseat cloud address is {cfg.cloud.address!r}; Gemini ({settings.GEMINI_ADDRESS}) is required."
        )
    if cfg.cloud.model != REQUIRED_MODEL:
        raise BlockerError(
            f"Jumpseat cloud model is {cfg.cloud.model!r}; {REQUIRED_MODEL!r} is required (no substitutes)."
        )
    if cfg.cloud.auth not in ("", "key"):
        raise BlockerError(f"Unsupported auth mode {cfg.cloud.auth!r} for Gemini API key.")
    try:
        api_key = keychain.read(cfg.cloud.key_account)
    except ModelError as error:
        raise BlockerError(str(error)) from None
    return cfg.cloud, api_key


def score_raw_answer(case: BenchmarkCase, raw_answer: str) -> tuple[str, CaseScore, bool, dict[str, Any] | None]:
    parsed_by_current = False
    try:
        prompt.parse(raw_answer)
        parsed_by_current = True
    except ValueError:
        parsed_by_current = False

    try:
        envelope = json.loads(raw_answer)
    except (ValueError, RecursionError):
        return (
            "parse_error",
            CaseScore(False, False, False, "parse_error", ("response was not valid JSON",)),
            parsed_by_current,
            None,
        )
    if not isinstance(envelope, dict) or not isinstance(envelope.get("tool_call"), dict):
        return (
            "parse_error",
            CaseScore(False, False, False, "parse_error", ("JSON missing tool_call object",)),
            parsed_by_current,
            envelope if isinstance(envelope, dict) else None,
        )
    return "scored", case.score(envelope), parsed_by_current, envelope


def run_case(
    prepared: PreparedCase,
    model_factory: Callable[[], SingleAttemptCloudModel],
) -> CaseResult:
    model = model_factory()
    case = prepared.case
    try:
        raw_answer = model.complete(prepared.messages, prepared.schema)
    except ModelError as error:
        return CaseResult(
            id=case.id,
            group=case.group,
            label=case.label,
            request=case.request,
            status="service_error",
            score=CaseScore(False, False, False, "service_error", (str(error),)),
            parsed_by_current_prompt=False,
            tool_name="",
            tool_call=None,
            request_complete=None,
            thought="",
            specialized_offered=prepared.specialized,
            telemetry=model.telemetry,
            error=str(error),
        )

    status, case_score, parsed_ok, envelope = score_raw_answer(case, raw_answer)
    tool_call = envelope.get("tool_call") if isinstance(envelope, dict) else None
    tool_name = str(tool_call.get("tool_name", "")) if isinstance(tool_call, dict) else ""
    request_complete = (
        envelope.get("request_complete")
        if isinstance(envelope, dict) and isinstance(envelope.get("request_complete"), bool)
        else None
    )
    thought = (
        str(envelope.get("thought", ""))[:200]
        if isinstance(envelope, dict) and isinstance(envelope.get("thought"), str)
        else ""
    )
    return CaseResult(
        id=case.id,
        group=case.group,
        label=case.label,
        request=case.request,
        status=status,
        score=case_score,
        parsed_by_current_prompt=parsed_ok,
        tool_name=tool_name,
        tool_call=tool_call if isinstance(tool_call, dict) else None,
        request_complete=request_complete,
        thought=thought,
        specialized_offered=prepared.specialized,
        telemetry=model.telemetry,
        error="" if status == "scored" else "; ".join(case_score.notes),
    )


def run_benchmark(
    cases: tuple[BenchmarkCase, ...],
    model_factory: Callable[[], SingleAttemptCloudModel],
    *,
    concurrency: int = MAX_CONCURRENCY,
) -> tuple[list[CaseResult], float]:
    if not 1 <= concurrency <= MAX_CONCURRENCY:
        raise ValueError(f"concurrency must be between 1 and {MAX_CONCURRENCY}, got {concurrency}")
    prepared = [prepare_case(case) for case in cases]
    began = time.monotonic()
    results_by_index: dict[int, CaseResult] = {}
    with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="planner-bench") as pool:
        futures = {
            pool.submit(run_case, item, model_factory): index
            for index, item in enumerate(prepared)
        }
        for future in as_completed(futures):
            index = futures[future]
            results_by_index[index] = future.result()
    wall_seconds = time.monotonic() - began
    ordered = [results_by_index[i] for i in range(len(prepared))]
    return ordered, wall_seconds


def _git_commit() -> str:
    try:
        done = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return done.stdout.strip() if done.returncode == 0 else ""
    except OSError:
        return ""


def _prompt_sha256() -> str:
    return hashlib.sha256(prompt.SYSTEM_DRAWS.encode("utf-8")).hexdigest()[:16]


def sanitized_settings(cloud: settings.Cloud, *, concurrency: int) -> dict[str, Any]:
    """Explicitly allow-listed non-secret settings for baseline artifacts."""
    service = settings.service_for_address(cloud.address)
    return {
        "provider": service.id if service else "custom",
        "host": cloud.host,
        "address": cloud.address,
        "model": cloud.model,
        "thinking": cloud.thinking,
        "tier": cloud.tier,
        "auth": cloud.auth or "key",
        "cloud_prompt": True,
        "draws": True,
        "specialized_actions": True,
        "max_tokens": CLOUD_MAX_TOKENS,
        "temperature": 0,
        "attempts_per_case": 1,
        "concurrency": concurrency,
        "git_commit": _git_commit(),
        "prompt_sha256": _prompt_sha256(),
    }


def summarize_results(results: list[CaseResult], wall_seconds: float) -> dict[str, Any]:
    total = len(results)
    scored = [r for r in results if r.status == "scored"]
    service_errors = [r for r in results if r.status == "service_error"]
    parse_errors = [r for r in results if r.status == "parse_error"]

    passed = sum(r.score.passed for r in results)
    intent_ok = sum(r.score.intent_ok for r in results)
    args_ok = sum(r.score.args_ok for r in results)
    completion_ok = sum(r.score.completion_ok for r in results)

    latencies = [r.telemetry.seconds for r in results if r.telemetry.seconds is not None]
    prompt_toks = [r.telemetry.prompt_tokens for r in results if r.telemetry.prompt_tokens is not None]
    completion_toks = [
        r.telemetry.completion_tokens for r in results if r.telemetry.completion_tokens is not None
    ]
    reasoning_toks = [
        r.telemetry.reasoning_tokens for r in results if r.telemetry.reasoning_tokens is not None
    ]
    total_toks = [r.telemetry.total_tokens for r in results if r.telemetry.total_tokens is not None]

    def _agg(values: list[int]) -> dict[str, int | float] | None:
        if not values:
            return None
        return {
            "sum": sum(values),
            "mean": round(statistics.mean(values), 1),
            "median": round(statistics.median(values), 1),
            "min": min(values),
            "max": max(values),
        }

    timing: dict[str, Any] = {
        "wall_seconds": round(wall_seconds, 3),
        "call_seconds_median": round(statistics.median(latencies), 3) if latencies else None,
        "call_seconds_mean": round(statistics.mean(latencies), 3) if latencies else None,
        "call_seconds_min": round(min(latencies), 3) if latencies else None,
        "call_seconds_max": round(max(latencies), 3) if latencies else None,
    }
    tokens = {
        "prompt_tokens": _agg(prompt_toks),
        "completion_tokens": _agg(completion_toks),
        "reasoning_tokens": _agg(reasoning_toks),
        "total_tokens": _agg(total_toks),
    }

    paths: dict[str, int] = {}
    for r in results:
        paths[r.score.path] = paths.get(r.score.path, 0) + 1

    return {
        "total_cases": total,
        "scored_cases": len(scored),
        "service_errors": len(service_errors),
        "parse_errors": len(parse_errors),
        "passed": passed,
        "intent_ok": intent_ok,
        "args_ok": args_ok,
        "completion_ok": completion_ok,
        "paths": dict(sorted(paths.items())),
        "timing": timing,
        "tokens": tokens,
    }


def build_report(
    cloud: settings.Cloud,
    results: list[CaseResult],
    wall_seconds: float,
    *,
    concurrency: int,
) -> dict[str, Any]:
    return {
        "benchmark": "planner_action_splits",
        "phase": 1,
        "generated_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "settings": sanitized_settings(cloud, concurrency=concurrency),
        "summary": summarize_results(results, wall_seconds),
        "cases": [r.to_dict() for r in results],
    }


def format_table(report: dict[str, Any]) -> str:
    cfg = report["settings"]
    summary = report["summary"]
    lines = [
        (
            f"Planner Action Splits Benchmark — {cfg['model']} (thinking={cfg['thinking']!r}, tier={cfg['tier']!r}, "
            f"concurrency={cfg['concurrency']}, attempts=1)"
        ),
        (
            f"Score: {summary['passed']}/{summary['total_cases']} passed "
            f"(intent {summary['intent_ok']}/{summary['total_cases']}, "
            f"args {summary['args_ok']}/{summary['total_cases']}, "
            f"completion {summary['completion_ok']}/{summary['total_cases']})"
        ),
    ]
    timing = summary["timing"]
    lines.append(
        f"Timing: wall {timing['wall_seconds']}s, call median {timing['call_seconds_median']}s, "
        f"max {timing['call_seconds_max']}s"
    )
    tok = summary["tokens"]
    if tok["prompt_tokens"] or tok["completion_tokens"]:
        p_sum = tok["prompt_tokens"]["sum"] if tok["prompt_tokens"] else "n/a"
        c_sum = tok["completion_tokens"]["sum"] if tok["completion_tokens"] else "n/a"
        r_sum = tok["reasoning_tokens"]["sum"] if tok["reasoning_tokens"] else "n/a"
        t_sum = tok["total_tokens"]["sum"] if tok["total_tokens"] else "n/a"
        lines.append(
            f"Tokens (sum): prompt={p_sum}, completion={c_sum}, reasoning={r_sum}, total={t_sum}"
        )
    lines.append("")
    for item in report["cases"]:
        sc = item["score"]
        verdict = "PASS" if sc["passed"] else "ERR " if item["status"] == "service_error" else "MISS"
        sec = item["telemetry"].get("seconds")
        sec_str = f"{sec:.2f}s" if isinstance(sec, (int, float)) else "  n/a"
        pt = item["telemetry"].get("prompt_tokens")
        ct = item["telemetry"].get("completion_tokens")
        rt = item["telemetry"].get("reasoning_tokens")
        tok_str = f"in={pt} out={ct} reas={rt}" if pt is not None else "tokens=n/a"
        flags = (
            f"I={'Y' if sc['intent_ok'] else 'N'} "
            f"A={'Y' if sc['args_ok'] else 'N'} "
            f"C={'Y' if sc['completion_ok'] else 'N'}"
        )
        note = f" | {'; '.join(sc['notes'])}" if sc["notes"] else ""
        lines.append(
            f"{verdict}  {item['id']:<28} {flags}  {sec_str:>6}  {tok_str:<26}  "
            f"tool={item['tool_name'] or '-':<15} path={sc['path']}{note}"
        )
    return "\n".join(lines)


def _select_cases(only: str) -> tuple[BenchmarkCase, ...]:
    if not only.strip():
        return CASES
    wanted = [part.strip() for part in only.split(",") if part.strip()]
    by_id = {case.id: case for case in CASES}
    unknown = [name for name in wanted if name not in by_id]
    if unknown:
        raise SystemExit(f"Unknown case id(s): {', '.join(unknown)}")
    return tuple(by_id[name] for name in wanted)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="12-case synthetic planner benchmark for Gemini 3.8 Flash.")
    parser.add_argument("--list", action="store_true", help="List the 12 cases and exit without calling any model.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate all 12 synthetic Screen lists, cloud prompts and schemas offline.",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=MAX_CONCURRENCY,
        help=f"Concurrent model requests, 1 to {MAX_CONCURRENCY} (default: {MAX_CONCURRENCY}).",
    )
    parser.add_argument("--only", default="", help="Comma-separated subset of case IDs.")
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help=f"Write sanitized JSON report to this path (e.g. {DEFAULT_BASELINE_PATH}).",
    )
    parser.add_argument("--summarize", type=Path, default=None, help="Print a summary table for a saved JSON report.")
    args = parser.parse_args(argv)

    if args.summarize is not None:
        report = json.loads(args.summarize.read_text(encoding="utf-8"))
        print(format_table(report))
        return 0

    selected = _select_cases(args.only)

    if args.list or args.dry_run:
        for index, case in enumerate(selected, 1):
            prep = prepare_case(case)
            tools = sorted(
                branch["properties"]["tool_name"]["const"]
                for branch in prep.schema["properties"]["tool_call"]["anyOf"]
            )
            print(
                f"{index:2}. {case.id:<28} [{case.group}]  ids={len(prep.shown_ids):<2} "
                f"special={list(prep.specialized.keys())}  tools={len(tools)}  req={case.request!r}"
            )
        print(f"Prepared {len(selected)} cases offline with cloud prompt, drawing, and specialized Actions.")
        return 0

    if not 1 <= args.concurrency <= MAX_CONCURRENCY:
        raise SystemExit(f"--concurrency must be between 1 and {MAX_CONCURRENCY}.")

    try:
        cloud, api_key = resolve_gemini_38_flash()
    except BlockerError as blocker:
        print(f"BLOCKED: {blocker}", file=sys.stderr)
        return 2

    def factory() -> SingleAttemptCloudModel:
        return SingleAttemptCloudModel.cloud(cloud, api_key)

    results, wall_seconds = run_benchmark(selected, factory, concurrency=args.concurrency)
    report = build_report(cloud, results, wall_seconds, concurrency=args.concurrency)
    print(format_table(report))

    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"\nSaved sanitized report to {args.out}")

    return 1 if report["summary"]["service_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())

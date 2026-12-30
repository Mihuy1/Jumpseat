"""Reads recent non-concealed run logs for display in menus. No Qt here."""
from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .panel_text import clean

DEFAULT_LIMIT = 5
MAX_ACTIONS = 5
ACTION_LIMIT = 72
STAMP_FORMAT = "%Y%m%d-%H%M%S-%f"


@dataclass(frozen=True, slots=True)
class RecentRequest:
    request: str
    timestamp: datetime | None
    status: str
    actions: tuple[str, ...]
    answer: str
    message: str
    log_path: Path
    total_actions: int = 0
    instant: bool = False  # it was an Instant Action


def read_recent(folder: Path, limit: int = DEFAULT_LIMIT) -> list[RecentRequest]:
    """Newest-first summaries from JSONL traces in `folder`, omitting concealed runs."""
    if limit <= 0 or not folder.is_dir():
        return []
    candidates: list[tuple[datetime, str, Path]] = []
    try:
        paths = list(folder.glob("*.jsonl"))
    except OSError:
        return []
    for path in paths:
        if path.is_symlink() or not path.is_file():
            continue
        stamp = _timestamp_of(path)
        if stamp is None:
            continue
        candidates.append((stamp, path.name, path))
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)

    found: list[RecentRequest] = []
    for stamp, _, path in candidates:
        summary = _parse_trace(path, stamp)
        if summary is None:
            continue
        found.append(summary)
        if len(found) >= limit:
            break
    return found


def _timestamp_of(path: Path) -> datetime | None:
    try:
        return datetime.strptime(path.stem, STAMP_FORMAT)
    except ValueError:
        try:
            return datetime.fromtimestamp(path.stat().st_mtime)
        except (OSError, OverflowError, ValueError):
            return None


def _parse_trace(path: Path, stamp: datetime) -> RecentRequest | None:
    request = ""
    status = ""
    message = ""
    answer = ""
    instant = False
    actions: list[str] = []
    total_actions = 0

    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(record, dict):
                    continue
                kind = record.get("kind")
                if kind == "concealed":
                    return None
                if kind == "request":
                    raw = record.get("request")
                    if isinstance(raw, str):
                        request = _plain_line(raw)
                elif kind == "action":
                    raw = record.get("action")
                    if isinstance(raw, str):
                        cleaned = clean(raw, ACTION_LIMIT)
                        if cleaned:
                            total_actions += 1
                            if len(actions) < MAX_ACTIONS:
                                actions.append(cleaned)
                elif kind == "outcome":
                    raw_status = record.get("status")
                    # Without the actions, which have rows of their own. Older logs only have the message.
                    raw_message = record.get("reason")
                    if not isinstance(raw_message, str):
                        raw_message = record.get("message")
                    raw_answer = record.get("answer")
                    instant = record.get("instant") is True
                    if isinstance(raw_status, str):
                        status = _plain_line(raw_status)
                    if isinstance(raw_message, str):
                        message = _plain_line(raw_message)
                    if isinstance(raw_answer, str):
                        answer = _plain_text(raw_answer)
    except OSError:
        return None

    # A running trace can still be truncated and marked concealed by the agent.
    # Without the planning model it was only looked at. The Request runs again once there is one.
    if not request or not status or status == "needs_planner":
        return None
    return RecentRequest(
        request=request,
        timestamp=stamp,
        status=status,
        actions=tuple(actions),
        answer=answer,
        message=message,
        log_path=path,
        total_actions=total_actions,
        instant=instant,
    )


def _plain_line(text: str) -> str:
    """Single-line printable text without truncating (safe for pre-filling QLineEdit)."""
    text = " ".join(text.split())
    return "".join(c for c in text if unicodedata.category(c) not in {"Cc", "Cf", "Cs"})


def _plain_text(text: str) -> str:
    """Plain text for clipboard: keeps newlines/tabs, drops control and bidi chars."""
    text = "".join(
        c for c in text
        if c in ("\n", "\t") or unicodedata.category(c) not in {"Cc", "Cf", "Cs"}
    )
    return text.strip()

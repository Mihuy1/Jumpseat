"""One JSON object per line about everything that happened in a task, for debugging.

Traces hold whatever was on screen, so they stay in a local folder (see `runs_dir`), readable only by
the user, and never contain what is in or meant for a password field. When a password may be part
of the request, `conceal` keeps every word out: what the user said, what the model made of it, the
prompts and the messages all repeat it.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from ..types import Element, Observation

SECRET = re.compile(r"\bpass(word|code|phrase)|\bpin( code)?\b", re.IGNORECASE)
HIDDEN = "<hidden>"
FACTS = {"kind", "status", "verdict", "rule", "list"}  # words of our own, safe in a concealed trace


def runs_dir() -> Path:
    if value := os.environ.get("JUMPSEAT_RUNS"):
        return Path(value)
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Jumpseat/runs"
    return Path("runs")


class Trace:
    def __init__(self, folder: Path | None) -> None:
        self.path: Path | None = None
        self._file = None
        self.concealed = False
        self._start = time.monotonic()
        if folder is None:
            return
        try:
            folder.mkdir(parents=True, exist_ok=True)
            self.path = folder / f"{datetime.now():%Y%m%d-%H%M%S-%f}.jsonl"
            self._file = open(  # noqa: SIM115
                self.path,
                "x",
                encoding="utf-8",
                opener=lambda p, flags: os.open(p, flags, 0o600),
            )
        except OSError:  # a read-only folder must not keep the assistant from working
            self.path = None

    def check_legacy_summary(self, answer: str) -> None:
        """A service may ignore the schema. Check before logging even a rejected Decision."""
        if self.concealed or ('"summary"' not in answer and r"\u" not in answer):
            return
        try:
            summary = json.loads(answer)["tool_call"]["summary"]
        except (ValueError, KeyError, TypeError):
            return
        if isinstance(summary, str) and SECRET.search(summary):
            self.conceal()

    def conceal(self) -> None:
        """From here on only what happened and when, and nothing of what was written so far."""
        if self.concealed:
            return
        self.concealed = True
        if self._file is not None:
            self._file.seek(0)
            self._file.truncate()
            self.write("concealed")

    def write(self, kind: str, **data: Any) -> None:
        if self._file is None:
            return
        record = {"t": round(time.monotonic() - self._start, 3), "kind": kind, **data}
        if self.concealed:
            record = {k: v for k, v in record.items() if k in FACTS or isinstance(v, (int, float))}
        json.dump(record, self._file, ensure_ascii=False, default=str)
        self._file.write("\n")
        self._file.flush()

    def close(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None


def screen(obs: Observation) -> dict[str, Any]:
    return {
        "app": obs.app,
        "window": obs.window,
        "dialog": obs.dialog,
        "url": obs.url,
        "truncated": obs.truncated,
        "elements": [element(e) for e in obs.elements],
    }


def element(e: Element) -> dict[str, Any]:
    shown = {
        "id": e.id,
        "role": e.role,
        "name": e.name,
        "context": e.context,
        "rect": [round(v) for v in e.rect],
    }
    if e.value is not None:
        shown["value"] = HIDDEN if e.secure else e.value
    if e.role == "checkbox" and e.checked is None:
        shown["checked"] = None
    for flag in ("checked", "selected", "focused", "secure"):
        if getattr(e, flag):
            shown[flag] = True
    if not e.enabled:
        shown["enabled"] = False
    return shown

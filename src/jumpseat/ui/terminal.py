"""Runs one typed request from the terminal, without the panel."""
from __future__ import annotations

import select
import signal
import sys
import time
from collections.abc import Callable
from typing import Any

from ..types import Event, Outcome, StopToken
from .confirmation import TIMEOUT
from .panel_text import clean
from .state import ONLY_ANSWERED, told_answer
from .takeover import PAUSE, STOP, TakeoverGate

WORDS = {"done": "Done", "unverified": "Please check", "failed": "Couldn’t do it",
         "refused": "Not allowed", "stopped": "Stopped", "needs_user": "Needs you"}
SHOWN = {"status", "action"}


class UserError(Exception):
    """Something the user can fix. The message says what."""


def print_event(event: Event) -> None:
    if event.kind == "paused":
        print("  Paused until you stop using the mouse and keyboard", flush=True)
    elif event.kind in SHOWN and event.text:
        print(f"  {clean(event.text, 400)}", flush=True)


def ask(question: str, stop: StopToken, timeout: float = TIMEOUT, stream: Any = None) -> bool:
    """Only the whole word "yes" allows. Return alone, silence and a missing terminal mean no."""
    stream = stream or sys.stdin
    print(f"\n  {clean(question, 700)}")
    if not stream.isatty():
        print("  No terminal to answer in, so: no.")
        return False
    _drop_typed_ahead(stream)
    print(f"  Type yes to allow. Anything else, or {timeout:.0f} seconds, means no: ",
          end="", flush=True)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and not stop.stopped:
        if select.select([stream], [], [], 0.1)[0]:
            return stream.readline().strip().lower() == "yes" and not stop.stopped
    print("no")
    return False


def _drop_typed_ahead(stream: Any) -> None:
    """Keys pressed before the question appeared can't be an answer to it."""
    try:
        import termios

        termios.tcflush(stream, termios.TCIFLUSH)
    except (ImportError, OSError, ValueError):
        pass


def run(
    goal: str,
    *,
    desktop: Any,
    server: Any,
    make_agent: Callable[..., Any],
    make_watcher: Callable[..., Any],
    wait: float = 0.0,
) -> Outcome:
    gate = TakeoverGate()
    desktop.stop = StopToken()

    def takeover(source: str) -> None:
        meaning = gate.meaning(source)
        if meaning == STOP:
            desktop.stop.stop(source)
        elif meaning == PAUSE:
            desktop.stop.pause()

    def confirm(question: str) -> bool:
        gate.wait_for_user()
        try:
            return ask(question, desktop.stop)
        finally:
            gate.answered()

    before = signal.signal(signal.SIGINT, lambda *_: desktop.stop.stop("ctrl-c"))
    watcher = None
    try:
        print("Getting ready", flush=True)
        watcher = make_watcher(lambda down: None, takeover)
        try:
            watcher.start()
        except RuntimeError as error:
            raise UserError(f"Could not watch for Esc and the mouse: {error}") from error
        if wait:
            print(f"Starting in {wait:g} seconds. Switch to the app you mean.", flush=True)
            until = time.monotonic() + wait
            while time.monotonic() < until and not desktop.stop.stopped:
                time.sleep(0.05)
        print("Working. Press Esc to stop. Using the mouse or keyboard pauses.", flush=True)
        gate.start()
        outcome = make_agent(desktop, None, print_event, confirm).run(goal)
        if outcome.status != "needs_planner":
            return outcome
        if desktop.stop.stopped:
            return Outcome("stopped", "")
        print("This Request needs the planning model. Starting it now.", flush=True)
        model = server.start()
        if desktop.stop.stopped:
            return Outcome("stopped", "")
        return make_agent(desktop, model, print_event, confirm).run(goal, instant_actions=False)
    finally:
        gate.finish()
        signal.signal(signal.SIGINT, before)
        if watcher:
            watcher.stop()
        server.stop()


def describe(outcome: Outcome) -> str:
    word = ONLY_ANSWERED if outcome.only_answered else WORDS.get(outcome.status, outcome.status)
    message = "" if outcome.status == "stopped" else clean(outcome.message, 600)
    told = f"{word}{': ' + message if message else ''}"
    return "\n".join(filter(None, [told, clean(told_answer(outcome), 700)]))

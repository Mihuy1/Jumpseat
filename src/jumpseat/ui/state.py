"""What the panel shows, as plain data. No Qt here: `reduce` is the whole behaviour."""
from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from ..types import Event, Outcome


class Mode(StrEnum):
    LOADING = "loading"
    READY = "ready"
    LISTENING = "listening"
    HEARING = "hearing"  # speech is being turned into text
    STARTING = "starting"  # the request is in: not yet known whether a model has to think about it
    THINKING = "thinking"
    ACTING = "acting"
    PAUSED = "paused"  # the user is using the mouse or keyboard
    CONFIRM = "confirm"
    ASKING = "asking"  # the task ended with a question for the user
    DONE = "done"
    CHECK = "check"  # finished, but nobody could verify it
    FAILED = "failed"
    STOPPED = "stopped"


RUNNING = {Mode.STARTING, Mode.THINKING, Mode.ACTING, Mode.PAUSED, Mode.CONFIRM}
RESULTS = {Mode.DONE, Mode.CHECK, Mode.FAILED, Mode.STOPPED, Mode.ASKING}
SMALL = {Mode.LISTENING, Mode.HEARING, Mode.STARTING, Mode.THINKING, Mode.ACTING, Mode.PAUSED, Mode.STOPPED}  # a sign without words

TITLES = {
    Mode.LOADING: "Getting ready",
    Mode.READY: "Ready",
    Mode.LISTENING: "Listening",
    Mode.HEARING: "One moment",
    Mode.STARTING: "One moment",
    Mode.THINKING: "Thinking",
    Mode.ACTING: "Working",
    Mode.PAUSED: "Paused",
    Mode.CONFIRM: "Needs you",
    Mode.ASKING: "Needs you",
    Mode.DONE: "Done",
    Mode.CHECK: "Please check",
    Mode.FAILED: "Couldn’t do it",
    Mode.STOPPED: "Stopped",
}
ONLY_ANSWERED = "Answer, no actions"
READING = 14  # characters a second, unhurried


@dataclass(frozen=True, slots=True)
class PanelState:
    mode: Mode = Mode.LOADING
    title: str = TITLES[Mode.LOADING]
    heard: str = ""  # the request, as understood
    detail: str = ""  # the current step, the question, or how it ended
    answer: str = ""  # to a question of the user, in the model's words
    typing: bool = False  # the text field is open
    draft: str = ""  # initial text for the typing field (e.g. Run again…)
    stopping: bool = False
    deadline: float = 0.0  # clock time at which a confirmation turns into "no"
    timeout: float = 0.0
    can_retry: bool = False  # starting up failed
    queued: bool = False  # a request is waiting to start; set by the controller
    news: bool = False  # the app was just started, so getting ready and being ready are said; set by the controller
    speech_progress: int | None = None  # percent, or -1 while the total is unknown
    speech_error: str = ""
    instant: bool = False  # it is an Instant Action

    @property
    def running(self) -> bool:
        return self.mode in RUNNING

    @property
    def can_stop(self) -> bool:
        active = self.running or self.mode in {Mode.LISTENING, Mode.HEARING}
        return self.queued or (active and not self.stopping)

    @property
    def hidden(self) -> bool:
        """Nothing is on the screen."""
        return False

    @property
    def small(self) -> bool:
        """Only a sign, no words."""
        if self.typing:
            return False
        return (self.mode in SMALL or (self.mode is Mode.LOADING and not self.news)
                or (self.mode is Mode.DONE and not self.answer))

    @property
    def lingers(self) -> float | None:
        """Seconds until it gives way to Ready. None: stays."""
        if self.can_retry or self.hidden:
            return None
        if self.small:
            return 1.2 if self.mode in RESULTS else None
        read = 3 + len(self.detail + self.answer) / READING
        match self.mode:
            case Mode.DONE:
                return max(6.0, read)
            case Mode.CHECK | Mode.FAILED:  # comes unexpectedly, and matters
                return max(10.0, 2 * read)
        return None


def show(state: PanelState, mode: Mode, detail: str = "", heard: str | None = None) -> PanelState:
    return replace(
        state,
        mode=mode,
        title=TITLES[mode],
        detail=sentence(detail),
        answer="",
        heard=state.heard if heard is None else heard,
        stopping=False,
        deadline=0.0,
        timeout=0.0,
        can_retry=False,
        instant=False,
    )


def ready(state: PanelState, hint: str = "") -> PanelState:
    return show(state, Mode.READY, hint, heard="")


def broken(state: PanelState, message: str) -> PanelState:
    return replace(
        show(state, Mode.FAILED, message, heard=""), title="Couldn’t start", can_retry=True
    )


def started(state: PanelState, goal: str) -> PanelState:
    return replace(show(state, Mode.STARTING, heard=goal), typing=False, draft="")


def needs_planner(state: PanelState, goal: str, problem: str) -> PanelState:
    """Not an Instant Action, and there is nobody else to ask."""
    message = f"That needs the planning model, which isn’t available, so nothing was done. {problem}"
    return replace(show(state, Mode.FAILED, message, heard=goal), can_retry=True)


def confirm(state: PanelState, question: str, now: float, timeout: float) -> PanelState:
    return replace(
        show(state, Mode.CONFIRM, question), deadline=now + timeout, timeout=timeout, typing=False
    )


def stopping(state: PanelState) -> PanelState:
    if not state.running:
        return state
    return replace(show(state, Mode.THINKING), title="Stopping", stopping=True)


def reduce(state: PanelState, event: Event) -> PanelState:
    """Progress from the agent. The end of a task comes from `finished`, not from events."""
    if not state.running or state.stopping:
        return state
    match event.kind:
        case "status":
            return show(state, Mode.THINKING, event.text)
        case "instant":
            return replace(show(state, Mode.ACTING), instant=True)
        case "action":
            return replace(show(state, Mode.ACTING, event.text), instant=state.instant)
        case "paused" if state.mode is not Mode.CONFIRM:
            return show(state, Mode.PAUSED, "Goes on when you stop using the mouse and keyboard")
    return state


def finished(state: PanelState, outcome: Outcome) -> PanelState:
    mode = {
        "done": Mode.DONE,
        "unverified": Mode.CHECK,
        "stopped": Mode.STOPPED,
        "needs_user": Mode.ASKING,
    }.get(outcome.status, Mode.FAILED)
    state = replace(show(state, mode), instant=outcome.instant)
    # Recent requests keeps the action history. A zero-step message can explain a blocked window.
    if mode is Mode.DONE and outcome.answer and (outcome.steps or outcome.drawing):
        return replace(state, answer=outcome.answer)
    # "stopped" messages are internal reasons such as "esc"; the title already says it.
    result = replace(show(state, mode, "" if mode is Mode.STOPPED else outcome.message), instant=outcome.instant)
    if outcome.status == "refused":
        result = replace(result, title="Not allowed")
    if outcome.only_answered:
        result = replace(result, title=ONLY_ANSWERED)
    return replace(result, answer=told_answer(outcome))


def told_answer(outcome: Outcome) -> str:
    """Marked, so that it can't pass for what was done. When there is only an answer, the title does that."""
    text = outcome.answer
    return f"Answer: {text}" if text and not outcome.only_answered else text


def sentence(text: str) -> str:
    """Capital first letter; the rest is left alone because it may quote the screen."""
    text = " ".join(text.split())
    return text[:1].upper() + text[1:]


def seconds_left(state: PanelState, now: float) -> int:
    return max(0, int(state.deadline - now + 0.999))

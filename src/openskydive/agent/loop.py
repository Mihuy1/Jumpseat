"""The task loop: for each step, check, act, wait for the screen to settle, check again.

Every action goes through `_act`, which holds the five rules of docs/decisions.md, entry 11: judge the
effects, stop on an unproven basis, never send twice, ask, and right before sending look again and
compare everything the action depends on.
"""

from __future__ import annotations

import re
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field, replace
from pathlib import Path

from PIL import ImageChops, ImageStat

from ..desktop.base import Desktop
from ..model.client import Model, ModelError
from ..types import (
    Action,
    AppRef,
    Capture,
    DesktopError,
    Element,
    Event,
    Kind,
    Observation,
    Outcome,
    Rect,
    StaleTarget,
    Stopped,
    Uncertain,
)
from . import goal, router
from .checks import (
    Place,
    Record,
    Status,
    carried_out,
    changes,
    evaluate,
    evidence,
    is_command,
    mark_of,
    opens_item,
    pending,
    place,
    places,
    signature,
    still_at,
)
from .decide import NotOffered, decide, worth_clicking
from .effects import (
    BULK,
    COMMITTING,
    RECIPIENTS,
    basis,
    deed,
    dialog_text,
    effects,
    find_again,
    recipients,
)
from .items import (
    COMMANDS,
    acts_on,
    chosen,
    items_named,
    needs_item,
    reaches_others,
    wants_all,
)
from .match import (
    GENERIC,
    OPENING,
    TITLE,
    alike,
    applied_to,
    coverage,
    fit,
    is_place,
    is_toggle,
    key_words,
    label,
    mark_asked,
    matches,
    own_card,
    own_row,
    stem,
    words,
)
from .revise import revise
from .safety import (
    ALLOW,
    CONFIRM,
    REFUSE,
    Policy,
    Verdict,
    describe,
    in_security_settings,
    open_target,
)
from .steps import CHOOSE, DO, FILL, GO, NEVER, OPEN, PRESS, SEARCH, TOGGLE, Step
from .trace import Trace, element, runs_dir, screen

FORM_STEPS = {FILL, CHOOSE, TOGGLE}
# Asking for one of these is asking for the form it opens to be saved.
MAKES_A_FORM = ("new", "rename", "schedule", "book")
# What a place that things can be moved to is called in a form.
CONTAINERS = {"list", "folder", "group", "category", "project", "album", "calendar", "section",
              "board", "collection", "notebook", "location"}
SAVING = {"save", "update", "change", "add", "apply", "done", "edit", "confirm", "set"}
SECRET = {"password", "passcode", "passphrase", "passwd", "cvv", "cvc", "otp"}


class _End(Exception):
    """Ends the task from wherever it is."""

    def __init__(self, status: str, message: str) -> None:
        self.status, self.message = status, message


@dataclass(slots=True)
class _Finished:
    """A step that was gone through, kept because later ones may build on it."""

    step: Step
    records: list[Record] = field(default_factory=list)
    doubtful: bool = False
    fields: frozenset[str] = frozenset()  # those on screen before it
    place: Place | None = None  # where it led, for "go to X" and "open X"

    @property
    def stands_alone(self) -> bool:
        """ "archive X": whether it worked says nothing about "delete Y"."""
        verb = (words(self.step.text) or [""])[0]
        leads_on = verb in OPENING or verb in {"reply", "forward", "rename", "edit", "change"}
        return self.step.kind == DO and bool(self.step.target) and not leads_on


class Agent:
    POLL = 0.1  # seconds between observations while settling
    SETTLE = 3.0  # longest wait for an effect that should come
    QUICK = 1.0  # longest wait for an effect that may not come, such as selecting a row
    OPENING = 10.0  # apps and pages start slowly
    FILLING = 4.0  # longest wait for the content of an app that was just opened
    STEADY = 0.8  # content that stays the same this long is taken to be complete
    MAX_PER_STEP = 8

    def __init__(
        self,
        desktop: Desktop,
        model: Model,
        *,
        on_event: Callable[[Event], None],
        confirm: Callable[[str], bool],
        dry_run: bool = False,
        max_steps: int = 25,
        max_seconds: float = 180,
    ) -> None:
        self.desktop, self.model = desktop, model
        self.on_event, self.confirm = on_event, confirm
        self.dry_run, self.max_steps, self.max_seconds = dry_run, max_steps, max_seconds
        self.runs: Path | None = runs_dir()

    # -- one task ---------------------------------------------------------------------------

    def run(self, goal: str) -> Outcome:
        self._start = time.monotonic()
        self._waited = 0.0  # for the user's answers
        self._sent = 0
        self._stale = 0
        self._done: list[Step] = []
        self._basis: list[_Finished] = []  # what the next consequential action builds on
        self._log: list[Record] = []  # everything sent since the task began
        self._forms: set[str] = set()  # forms that are open because the user asked for one
        self._apps: dict[str, AppRef] = {}
        self._opened = False  # an app was opened and nothing has been done in it yet
        self._used: list[str] = []  # words of the controls that were clicked
        self._doubts: list[str] = []
        self._stop = self.desktop.stop
        self._pool = ThreadPoolExecutor(1, thread_name_prefix="model")
        self._trace = Trace(self.runs)
        try:
            outcome = self._run(goal)
        except _End as end:
            outcome = Outcome(end.status, end.message)
        except Stopped as e:
            outcome = Outcome("stopped", str(e) or "stopped")
        except (ModelError, DesktopError, Uncertain) as e:
            outcome = Outcome("failed", str(e))
        finally:
            self._pool.shutdown(wait=False, cancel_futures=True)
        outcome.steps, outcome.seconds = self._sent, round(time.monotonic() - self._start, 2)
        self._trace.write(
            "outcome",
            status=outcome.status,
            message=outcome.message,
            steps=outcome.steps,
            seconds=outcome.seconds,
        )
        self._trace.close()
        kind = {
            "done": "done",
            "unverified": "done",
            "stopped": "stopped",
            "needs_user": "ask",
        }.get(outcome.status, "failed")
        self.on_event(Event(kind, outcome.message, {"status": outcome.status}))
        return outcome

    def _run(self, request: str) -> Outcome:
        self._stop.check()
        self._emit("status", "Looking at the screen")
        self.obs = self.desktop.observe()
        self._first = self.obs
        self._app = self.obs.app_id
        if SECRET & set(words(request)) or _secret_focus(self.obs):
            self._trace.conceal()
        meant = revise(request)
        if not meant.text:
            raise _End("stopped", "You took that back, so I did nothing.")
        request = meant.text
        self._steps = steps = self._plan(request, meant.sure)
        self.policy = Policy(request, steps)
        todo = [s for s in steps if s.kind != NEVER]
        for i, step in enumerate(todo):
            if step.kind not in FORM_STEPS:
                self._save_form(todo[i:])
            self._run_step(step, todo[i + 1] if i + 1 < len(todo) else None)
            self._done.append(step)
        self._save_form([])
        return self._summary(steps, todo)

    def _plan(self, request: str, sure: bool = True) -> list[Step]:
        if _secret_focus(self.obs) and re.match(
            r"\W*(please )?(type|enter|write)\b", request, re.IGNORECASE
        ):
            raise _End("refused", "A password field has the cursor. Please fill it in yourself.")
        steps = router.route(request, self.obs, self.desktop.menu_items()) if sure else None
        raw = ""
        if steps is None:
            self._emit("status", "Working out the steps")
            try:
                steps, raw = self._ask_model(lambda: goal.translate(request, self.model, self.obs))
            except ValueError as e:
                raise _End("needs_user", f"{e} Can you say it differently?") from e
        secret = any(
            s.kind in (FILL, DO) and SECRET & set(words(f"{s.target} {s.text if s.kind == DO else ''}"))
            for s in steps
        )
        if secret:
            self._trace.conceal()
        self._trace.write("plan", request=request, raw=raw, steps=[str(s) for s in steps])
        if secret:
            raise _End("refused", "I don't type or change passwords. Please do that yourself.")
        self._emit("plan", _plan_text(steps), steps=[s.plain for s in steps])
        for s in steps:
            if who := goal.unclear(s):
                raise _End("needs_user", f"Who do you mean by “{who}”?")
        if not sure and not self.dry_run:
            self._which_version(steps)
        return steps

    def _which_version(self, steps: list[Step]) -> None:
        """The user corrected something while speaking, and code couldn't tell what it replaces."""
        plan = _plan_text(steps)
        question = f"You corrected yourself. Do you want me to {plan}? (I'm not sure I got it right.)"
        if not self._answer(question):
            raise _End("needs_user", "I did nothing. Please say the whole request once more.")

    def _summary(self, steps: list[Step], todo: list[Step]) -> Outcome:
        if self.dry_run:
            return Outcome("unverified", "Dry run: nothing was sent.")
        for i, step in enumerate(todo):
            later = [s for s in todo[i + 1 :] if (s.kind, s.target) == (step.kind, step.target)]
            if step.kind in ("fill", "toggle") and not later and self._undone(step):
                self._doubts.append(f"{step.plain} (it no longer looks that way)")
        if missed := self._missed(steps):
            self._doubts.append(f"what you said about “{missed}”")
        kept_open = self.obs.dialog and any(e.context in self._forms for e in self.obs.elements)
        if kept_open and len(todo) == len(steps):
            self._doubts.append(f"that this took effect: “{self.obs.dialog[:60]}” is still open")
        what = "; ".join(s.plain for s in todo)
        kept = "".join(f" I left “{s.plain}” alone." for s in steps if s.kind == NEVER)
        if (button := self._save_button()) and not self._doubts:
            kept += f" I haven't pressed “{label(button)}”."
        if self._doubts:
            return Outcome(
                "unverified",
                f"I went through: {what}.{kept} I couldn't confirm: {'; '.join(self._doubts)}.",
            )
        return Outcome("done", f"Done: {what}.{kept}")

    def _missed(self, steps: list[Step], rows: tuple[str, ...] = ()) -> str:
        """Something on screen that the user mentioned and no step mentions."""
        planned = [
            w
            for s in steps
            for w in words(f"{s.text} {s.target} {' '.join(s.path)}")
            if s.kind != NEVER
        ]
        left_out = {stem(w) for s in steps if s.kind == NEVER for w in words(s.plain)}
        planned += [*self._used, *words(" ".join(rows))]
        shown = {
            w
            for e in self._first.elements
            if e.role in {"row", "checkbox", "button"}
            for w in words(e.name)
        }
        for w in words(goal.prohibitions(self.policy.request)[0]):
            if (
                len(w) > 3
                and w not in GENERIC
                and w in shown
                and stem(w) not in left_out
                and not any(alike(w, p) for p in planned)
            ):
                return w
        return ""

    def _save_form(self, following: list[Step]) -> None:
        """A name typed into a dialog changes nothing until the dialog is saved. When the user asked
        for the new thing that the form is for, its save button is pressed, once and after asking,
        unless a later step does so. One that sends or pays, and any other form, is left alone."""
        button = self._save_button()
        if self.dry_run:
            return
        if button is None:
            self._keep_name(following)
            return
        asked = button.context in self._forms or goal.changes_something(self.policy.request)
        if not asked or any(
            s.kind == DO and (router.is_command(s, button.name) or COMMITTING & set(words(s.text)))
            for s in following
        ):
            return
        press = Action(Kind.CLICK)
        if any(f.risky for f in effects(press, self.obs, button)):
            return
        if self.policy.check(press, self.obs, button).level != REFUSE:
            self._forms.discard(button.context)
            self._run_step(Step(DO, text=button.name), None)

    def _keep_name(self, following: list[Step]) -> None:
        """A name that is edited in place, as Finder does it, is kept by Return."""
        made = [f.step for f in self._basis if f.step.kind == DO and _makes_a_form(f.step)]
        filled = [f for f in self._basis if f.step.kind == FILL]
        if not made or not filled or any(s.kind == PRESS for s in following[:1]):
            return
        field = self.obs.focused
        named = {"name", "title"} & set(words(filled[-1].step.target))
        inline = (
            field is not None
            and field.role == "textfield"
            and not field.name
            and field.value == filled[-1].step.text
        )
        if not (named and inline) or self.obs.dialog:
            return
        self._run_step(Step(PRESS, "return"), None)
        if (now := self.obs.focused) and now.editable and (now.key, now.value) == (
            field.key,
            field.value,
        ):
            self._doubts.append(f"that the name “{field.value}” was kept")

    def _save_button(self) -> Element | None:
        """The one save button, still unused, of the form that this task filled in."""
        filled = {
            e.context
            for f in self._basis
            if f.step.kind in (FILL, CHOOSE)
            for e in self._filled_in(f)
            if e.context
        }
        pressed = {r.element.key for r in self._log if r.element is not None}
        # Rename opens a dialog whose own button is called Rename.
        verbs = COMMITTING | {w for s in self._done if s.kind == DO for w in words(s.text)[:1]}
        buttons = [
            e
            for e in self.obs.elements
            if e.role == "button"
            and e.enabled
            and e.context in filled
            and e.key not in pressed
            and (verbs & set(words(e.name)) or words(e.name)[:2] == ["keep", "changes"])
            and not {"draft", "as"} & set(words(e.name))
        ]
        return buttons[0] if len(buttons) == 1 else None

    def _filled_in(self, f: _Finished) -> list[Element]:
        used = {r.element.key for r in f.records if r.element is not None and not r.failed}
        if f.step.kind == FILL:
            named = router.field_elements(f.step.target, self.obs)
            return named or [e for e in self.obs.elements if e.editable and e.key in used]
        boxes = [e for e in self.obs.elements if e.role == "combobox"]
        return [e for e in boxes if matches(f.step.target, e.name)]

    def _undone(self, step: Step) -> bool:
        """A finished step whose field or switch is on screen and now shows something else."""
        find = router.toggle_elements if step.kind == "toggle" else router.field_elements
        return (
            len(find(step.target, self.obs)) == 1 and evaluate(step, self.obs) == Status.UNSATISFIED
        )

    # -- one step ---------------------------------------------------------------------------

    def _run_step(self, step: Step, after: Step | None) -> None:
        before, sent, doubts = self.obs, len(self._log), len(self._doubts)
        records = self._step(step, after)
        finished = _Finished(
            step, records, len(self._doubts) > doubts, frozenset(_fields(before))
        )
        if step.kind == GO or (step.kind == DO and opens_item(step)):
            finished.place = place(step, self.obs, records)
        committed = any(r.deed for r in self._log[sent:]) and step.kind not in FORM_STEPS
        if committed and not finished.doubtful:
            self._basis = []  # sent, saved or deleted: the next step starts afresh
        self._basis.append(finished)
        if step.kind == DO and _makes_a_form(step):
            new = _fields(self.obs).items() - _fields(before).items()
            self._forms |= {context for _, context in new} - {""}
        moved = before.app_id != self.obs.app_id
        self._opened = step.kind == OPEN or moved or (self._opened and len(self._log) == sent)

    def _step(self, step: Step, after: Step | None) -> list[Record]:
        records: list[Record] = []
        seen: Counter = Counter()
        errors: list[str] = []
        self._origin = self.obs
        step = self._in_other_words(step)
        app = self._which_app(step.target) if step.kind == OPEN else None
        while True:
            self._stop.check()
            if step.kind in (FILL, SEARCH) and _secret_focus(self.obs):
                self._trace.conceal()  # what was to be typed may be meant for that field
            status = evaluate(step, self.obs, records, app)
            self._trace.write("check", step=str(step), status=status)
            if status == Status.SATISFIED:
                return records
            if records and (self.dry_run or self._over(step, records, status)):
                return records
            if self._typing_does_it(step, after, records):
                return records
            self._limits(step, records, errors)
            state = signature(self.obs)
            seen[state] += 1
            if seen[state] > 3:
                raise _End("failed", f"I'm going in circles trying to {step.plain}.")
            leaving = step.kind == GO and in_security_settings(self.obs)
            if step.kind != OPEN and self.policy.blocked(self.obs, leaving):
                raise _End("refused", self.policy.blocked(self.obs))
            if not records and (self._moved_by_editing(step) or self._marked_each(step)):
                return records
            action, target = self._next(step, records, errors)
            if action is None:
                self._doubts.append(step.plain)
                return records
            if action.kind == Kind.ASK:
                raise _End("needs_user", action.text)
            try:
                record = self._act(step, action, target, records)
            except StaleTarget as e:
                self._stale += 1
                self._trace.write("stale", error=str(e))
                if self._stale > 6:
                    raise _End("failed", f"The screen keeps changing under me: {e}.") from e
                self._look_again()
                continue
            except DesktopError as e:  # nothing was sent, so another way is safe
                errors.append(str(e))
                self._trace.write("error", error=str(e))
                self._emit("result", f"That didn't work: {e}")
                records.append(Record(step, action, target, failed=True))
                self._look_again()
                if step.kind == OPEN:  # not an app, but perhaps something on the screen
                    if places(step.target, self.obs):
                        step, records, app = Step(GO, step.target), [], None
                    elif items_named(step.target, self.obs):  # such as a document
                        step, records, app = Step(DO, step.target, "open"), [], None
                continue
            records.append(record)

    def _in_other_words(self, step: Step) -> Step:
        """The same step for this screen: "go to X" for an app called X, "update" for the button
        that saves what was just filled in."""
        if step.kind == GO and not places(step.target, self.obs):
            app = self._which_app(step.target)
            if app and words(app.name) == [w for w in words(step.target) if w not in {"my", "the"}]:
                return Step(OPEN, app.name)
        if step.kind == DO and not step.target and SAVING & set(words(step.text)[:1]):
            button = self._save_button()
            if button and not router.commands(step, self.obs):
                return Step(DO, text=button.name)
        return step

    def _moved_by_editing(self, step: Step) -> bool:
        """ "Move X to the work list" where the app has no such command, but lets X be edited and
        the list chosen there."""
        if step.kind != DO or not step.target or words(step.text)[:2] != ["move", "to"]:
            return False
        if router.commands(step, self.obs) or any(
            is_command(step, m[-1]) for m in self.desktop.menu_items()
        ):
            return False
        edit = Step(DO, step.target, "edit")
        found = router.resolve(edit, self.obs, [], [])
        if found is None or found[1] is None or found[1].role == "row" or self.dry_run:
            return False
        self._run_step(edit, None)
        place = words(step.text)[2:]
        kind = place.pop() if len(place) > 1 and place[-1] in CONTAINERS else ""
        boxes = [
            e for e in self.obs.elements
            if e.role == "combobox" and e.enabled and CONTAINERS & set(words(e.name))
        ]
        boxes = [e for e in boxes if kind in words(e.name)] or boxes
        if len(boxes) != 1:
            raise _End("needs_user", f"I couldn't find where to {step.plain}, so I changed nothing.")
        self._run_step(Step(CHOOSE, boxes[0].name, " ".join(place)), None)
        self._forms.add(boxes[0].context)
        if self._save_button() is None:
            self._doubts.append(step.plain)
        self._save_form([])
        return True

    def _marked_each(self, step: Step) -> bool:
        """ "Tick everything on errands except the pharmacy one": one mark after the other. Only for
        marks, which are easy to take back, and only when the whole list is in view."""
        if step.kind != DO or not mark_asked(step.text) or not wants_all(step):
            return False
        about = " ".join(w for w in key_words(step.target) if w not in BULK | {"list"})
        if about and len(here := [e for e in places(about, self.obs) if is_place(e)]) == 1:
            self._run_step(Step(GO, here[0].name), None)
            about = ""
        rows = [e for e in self.obs.elements if e.role == "row" and not is_place(e)]
        lists = {e.list for e in rows}
        info = self.obs.lists.get(next(iter(lists), ""))
        if len(lists) != 1 or info is None or info.unseen != 0:
            raise _End("needs_user", "I can't see the whole list, so I can't be sure of doing all of it.")
        rows = [e for e in rows if not about or fit(about, e.name) >= TITLE]
        spared = [s for s in self._steps if s.kind == NEVER and s.target]
        for rule in spared:
            if not any(matches(rule.target, e.name) for e in rows):
                raise _End("needs_user", f"I can't tell which one “{rule.target}” is, so I left them all.")
        rows = [e for e in rows if not any(matches(s.target, e.name) for s in spared)]
        each = [Step(DO, e.name, step.text) for e in rows]
        if not each or any(wants_all(s) or not mark_of(s, self.obs) for s in each):
            raise _End("needs_user", f"I couldn't find how to {step.plain}, so I left them all.")
        for s in each:
            self._run_step(s, None)
        return True

    def _typing_does_it(self, step: Step, after: Step | None, records: list[Record]) -> bool:
        """Some apps have no Rename command: the item is opened and its title field edited, which
        is the next step. It is checked there."""
        if (
            after is None
            or after.kind != FILL
            or step.kind != DO
            or not step.target
            or words(step.text)[:1] not in (["rename"], ["edit"], ["change"])
        ):
            return False
        items = items_named(step.target, self.obs)
        return (
            len(items) == 1
            and chosen(items[0], self.obs, records)
            and not router.commands(step, self.obs)
            and len(router.field_elements(after.target, self.obs)) == 1
        )

    def _over(self, step: Step, records: list[Record], status: Status) -> bool:
        """The command was sent but its effect can't be shown. Never send it twice."""
        last = records[-1]
        if last.failed:
            return False
        if last.action.kind == Kind.TYPE and step.kind == FILL and status != Status.SATISFIED:
            now = find_again(last.element, self.obs, self.obs) if last.element else None
            shows = f" (it shows “{now.value[:60]}”)" if now and now.value else ""
            self._doubts.append(step.plain + shows)
            return True
        by_sight = last.action.point is not None and last.element is None
        if step.kind == FILL and by_sight and last.action.kind == Kind.CLICK:
            return False  # that click only gave the field focus
        if not carried_out(step, records) and not (by_sight and step.kind != FILL):
            return False
        if status == Status.UNSATISFIED and pending(step, self.obs):
            return False  # the app asks whether it should
        if status == Status.UNKNOWN or by_sight:
            self._doubts.append(step.plain)
            return True
        if last.uncertain:
            raise _End(
                "unverified",
                f"I tried to {step.plain}, but can't tell whether it worked. "
                "Please check before trying again.",
            )
        if last.element is not None and is_toggle(last.element) and last.element.checked is None:
            return False  # a mixed switch had to be used once to find out what it does
        if step.kind == "toggle" or (
            step.kind == "choose"
            and last.element is not None
            and matches(step.text, last.element.name)
        ):
            raise _End("failed", f"I used the switch, but it still isn't right: {step.plain}.")
        return False

    def _limits(self, step: Step, records: list[Record], errors: list[str]) -> None:
        if self._sent >= self.max_steps or len(records) >= self.MAX_PER_STEP:
            why = f" ({errors[-1]})" if errors else ""
            raise _End("failed", f"I couldn't {step.plain}{why}.")
        self._in_time()

    def _in_time(self) -> None:
        """The time the user takes to answer a question is not counted."""
        if time.monotonic() - self._start - self._waited > self.max_seconds:
            raise _End("failed", "I ran out of time.")

    def _next(
        self, step: Step, records: list[Record], errors: list[str]
    ) -> tuple[Action | None, Element | None]:
        menus = self.desktop.menu_items() if step.kind in ("do", "go", "choose", "menu") else []
        obvious = router.resolve(step, self.obs, menus, records)
        if not obvious and self._opened:
            obvious = self._await_content(step, records)
            menus = self.desktop.menu_items() if menus else menus
        if obvious and not self._tried(obvious, records) and self._allowed(*obvious):
            return obvious
        if step.kind in ("press", "scroll", "menu") or (step.kind == FILL and not step.target):
            raise _End(
                "failed", f"I couldn't {step.plain}" + (f": {errors[-1]}." if errors else ".")
            )
        if step.kind == OPEN:
            why = errors[-1] if errors else "it did not come to the front"
            raise _End("failed", f"I couldn't open {step.target}: {why}.")
        if carried_out(step, records) and pending(step, self.obs):
            raise _End(
                "needs_user",
                f"The app asks: “{dialog_text(self.obs)[:160]}” That is yours to answer.",
            )
        self._which_one(step)
        self._emit("status", f"Working on: {step.plain}")
        begun = time.monotonic()
        obs, done = self.obs, list(self._done)
        try:
            d = self._ask_model(
                lambda: decide(step, obs, menus, records, done, self.policy, self.model)
            )
        except NotOffered as e:
            self._trace.write("rejected", error=str(e))
            raise _End("failed", f"I couldn't {step.plain}: {e}.") from e
        self._trace.write(
            "decide",
            step=str(step),
            screen=screen(obs),
            prompt=d.prompt,
            raw=d.raw,
            seconds=round(time.monotonic() - begun, 3),
        )
        if (
            d.action is not None
            and d.action.kind == Kind.LOOK
            and any(r.action.point or r.failed and r.action.kind == Kind.LOOK for r in records)
        ):
            raise _End("failed", f"I couldn't find how to {step.plain}.")
        return d.action, d.element

    def _await_content(
        self, step: Step, records: list[Record]
    ) -> tuple[Action, Element | None] | None:
        """An app is in front before its content is there. Neither the model nor sight should judge
        a window that is still empty."""
        self._opened = False
        self._emit("status", "Waiting for the app to be ready")
        begun = since = time.monotonic()
        last = signature(self.obs)
        while (now := time.monotonic()) - begun < self.FILLING:
            usable = any(e.role != "text" and e.enabled for e in self.obs.elements)
            if usable and now - since > self.STEADY:
                break
            self._stop.wait(self.POLL)
            self.obs = self.desktop.observe()
            if signature(self.obs) != last:
                last, since = signature(self.obs), time.monotonic()
            if self.obs.app_id != self._app:
                self._wait_for_app("")
            menus = self.desktop.menu_items() if step.kind in ("do", "choose") else []
            if found := router.resolve(step, self.obs, menus, records):
                return found
        return None

    def _which_one(self, step: Step) -> None:
        if step.kind == GO:
            items = [e for e in places(step.target, self.obs) if e.role == "row"]
        elif step.kind == DO and step.target:
            items = [e for e in items_named(step.target, self.obs) if e.role == "row"]
        else:
            return
        if len(items) > 1:
            names = " or ".join(f"“{e.name}”" for e in items[:3])
            raise _End("needs_user", f"Which one do you mean: {names}?")

    def _tried(self, choice: tuple[Action, Element | None], records: list[Record]) -> bool:
        action, target = choice
        for r in records:
            same = (
                target.key == r.element.key and target.rect == r.element.rect
                if target is not None and r.element is not None
                else target is r.element
            )
            settled = target is not None and is_toggle(target) and target.checked is not None
            if settled and r.element is not None and r.element.checked is None:
                continue  # it was mixed then
            if same and replace(r.action, id=None, point=None) == replace(action, id=None):
                return True
        return False

    def _allowed(self, action: Action, target: Element | None) -> bool:
        """Prohibited shortcuts of our own making fall back to the model's other options, but an
        explicit request for something prohibited should end in a refusal, not in a detour."""
        verdict = self.policy.check(action, self.obs, target)
        if verdict.level == REFUSE:
            raise _End("refused", verdict.reason)
        return True

    # -- one action -------------------------------------------------------------------------

    def _act(
        self, step: Step, action: Action, target: Element | None, records: list[Record]
    ) -> Record:
        shot: Capture | None = None
        if action.kind == Kind.LOOK:
            action, target, shot = self._find(action)
            if target is not None and not self._plausible(step, target, records):
                raise DesktopError(f"I can't see “{action.text}”")
        app = None
        if action.kind == Kind.OPEN and "://" not in (name := open_target(action.text)):
            app = self._apps.get(name) or self.desktop.resolve_app(name)
        item = None
        if needs_item(step) and action.kind in (Kind.CLICK, Kind.MENU):
            action, item = self._aimed(step, action, target, records)
        opened = next((r.element for r in reversed(records) if not r.failed), None)

        def judge(e: Element | None) -> Verdict:
            row = item and next((o for o in self.obs.elements if o.key == item.key), item)
            return self.policy.judge(step, action, self.obs, e, app, row, opened)

        verdict = judge(target)
        what = describe(action, self.obs, target)
        if item is not None and item.name not in what:  # an app that doesn't report a selection
            what += f" for “{item.name}”"
        self._trace.write(
            "action",
            step=str(step),
            action=what,
            verdict=verdict.level,
            reason=verdict.reason,
            target=element(target) if target else None,
        )
        if verdict.level == REFUSE:
            raise _End("refused", verdict.reason)
        does = effects(action, self.obs, target, app)
        record = Record(
            step,
            action,
            target,
            tuple(filter(None, [own_card(target, self.obs)])) if target else (),
            tuple(r.name for r in applied_to(target, self.obs, action.within))
            or ((item.name,) if item else ()),
            dialog_text(self.obs),
            ambiguous=self._ambiguous(target),
            deed=deed(f for f in does if f.commits),
        )
        if self.dry_run:
            asking = " after asking you" if verdict.level == CONFIRM else ""
            self._highlight(action, target)
            self._emit("action", f"Would do{asking}: {what}")
            return record
        self._reconsider()
        if record.deed:
            self._well_founded(step, what, record)
            if "send" in record.deed and recipients(self.obs) == []:
                raise _End("needs_user", f"I can't see who this would go to, so I stopped: {what}.")
        elif action.kind == Kind.TYPE:
            self._still_there(what)
            if step.add and (target is None or target.value is None or self._cut_short(target)):
                raise _End(
                    "needs_user", f"I can't read all of what is there already, so I didn't {step.plain}."
                )
        self._not_again(record, what)
        depends_on = basis(action, self.obs, target, does)
        if verdict.level == CONFIRM:
            self._ask_user(what, verdict.reason)
        self._emit("action", what)
        self._highlight(action, target)  # the UI may hold this call and move its panel
        target = self._unchanged(action, target, depends_on, verdict, shot, judge)
        self._in_time()
        self._stop.check()
        before = self.obs
        self._log.append(record)
        try:
            self._send(replace(action, id=target.id if target else None), target, app, does)
        except Uncertain as e:
            record.uncertain = True
            self._trace.write("uncertain", error=str(e))
        except DesktopError:  # by contract nothing was sent
            self._log.remove(record)
            raise
        self._sent += 1
        self._used += words(target.name) if target else []
        self._settle(step, record, records, before)
        self._emit("result", record.text)
        self._trace.write(
            "result",
            changes=record.changes,
            evidence=record.evidence,
            uncertain=record.uncertain,
        )
        self._check_app(step, action, target, before)
        return record

    def _aimed(
        self, step: Step, action: Action, target: Element | None, records: list[Record]
    ) -> tuple[Action, Element | None]:
        """The row that the step's command would act on, and the proof that it is that row alone."""
        if target is None and action.kind != Kind.MENU:
            return action, None  # a spot nobody can identify; the question says so
        name = action.path[-1] if action.path else label(target)
        if reaches_others(target, name, step, self.obs, records):
            raise DesktopError(f"I can't be sure it would only reach “{step.target}”")
        if not is_command(step, name) or (target is not None and target.role not in COMMANDS):
            return action, None
        item = acts_on(step, target, self.obs, records)
        alone = item is not None and own_row(target, self.obs) is None
        return replace(action, within=item.list) if alone else action, item

    def _reconsider(self) -> None:
        """A form that took its time, or that opened although the app didn't confirm the click, is
        proof all the same once it is there."""
        for f in self._basis:
            makes = f.doubtful and f.step.kind == DO and _makes_a_form(f.step)
            if makes and _fields(self.obs).keys() - f.fields:
                f.doubtful = False
                self._doubts = [d for d in self._doubts if d != f.step.plain]

    def _still_there(self, what: str, sending: bool = False) -> None:
        """What is typed and sent belongs in the place that the last "go to" led to."""
        led = [f for f in self._basis if f.step.kind not in (*FORM_STEPS, SEARCH)][-1:]
        there = led[0].place if led else None
        if there is None:
            return
        seen = still_at(there, self.obs)
        if seen is False or (seen is None and sending):
            raise _End(
                "needs_user",
                f"I stopped before this: {what}. I can't see that “{led[0].step.target}” is "
                "still what is open.",
            )

    def _well_founded(self, step: Step, what: str, record: Record) -> None:
        """Sending, saving and deleting wait until everything they build on is proven, and still so:
        a recipient that was right a moment ago may have been changed since."""
        alone = _Finished(step).stands_alone
        if missed := self._missed(self._steps, record.rows):
            raise _End(
                "needs_user", f"I stopped before this: {what}. It leaves out what you said about “{missed}”."
            )
        who = goal.addressee(self.policy.request) if "send" in record.deed else ""
        planned = " ".join(f"{s.target} {s.text}" for s in self._steps)
        if who and not set(words(who)) & set(words(f"{planned} {what}")):
            raise _End("needs_user", f"I stopped before this: {what}. I can't see {who} there.")
        if not alone:
            self._still_there(what, sending=True)
        for i, f in enumerate(self._basis):
            later = [g.step for g in self._basis[i + 1 :]]
            if any((s.kind, s.target) == (f.step.kind, f.step.target) for s in later):
                continue
            holds = not f.doubtful or (alone and f.stands_alone)
            to_somebody = f.step.kind == FILL and RECIPIENTS & set(words(f.step.target))
            # A recipient that is no longer shown as such can't be checked, so it doesn't hold.
            if holds and f.step.kind in FORM_STEPS and (to_somebody or self._visible(f)):
                holds = evaluate(f.step, self.obs, f.records) == Status.SATISFIED
            if not holds:
                raise _End(
                    "needs_user",
                    f"I stopped before this: {what}. I couldn't confirm that I managed to "
                    f"{f.step.plain}.",
                )

    def _visible(self, f: _Finished) -> bool:
        find = router.toggle_elements if f.step.kind == TOGGLE else router.field_elements
        used = {r.element.key for r in f.records if r.element is not None}
        return bool(find(f.step.target, self.obs)) or any(e.key in used for e in self.obs.elements)

    def _not_again(self, new: Record, what: str) -> None:
        """Across the whole run and by any route: what may have been sent is not sent again."""
        for old in self._log:
            same = (
                new.deed & old.deed
                if new.deed and old.deed
                else _once(new) and _target(new) == _target(old)
            )
            unproven = old.uncertain or (not old.evidence and new.step == old.step and new.deed)
            if same and unproven and new.rows == old.rows and not self._pending_yes(new, old):
                raise _End(
                    "unverified",
                    f"I may already have done this, so I didn't do it again: {what}. Please check.",
                )

    def _pending_yes(self, new: Record, old: Record) -> bool:
        """Answering the app's own question about a command is not a second command."""
        return new.step == old.step and bool(new.dialog) and new.dialog != old.dialog

    def _unchanged(
        self,
        action: Action,
        target: Element | None,
        depends_on: dict[str, object],
        verdict: Verdict,
        shot: Capture | None,
        judge: Callable[[Element | None], Verdict],
    ) -> Element | None:
        """The last look. Whatever the action was decided on and approved for has to be the same;
        the target is handed back as it is on the screen now."""
        if action.kind == Kind.OPEN:
            return target
        before, self.obs = self.obs, self.desktop.observe()
        if action.point:
            now = self.desktop.element_at(*action.point)
            same = (now.key if now else None) == (target.key if target else None)
            if not same or (now is None and not self._looks_same(shot, action.point)):
                raise StaleTarget("something else is at that spot now")
        elif target is not None:
            now = find_again(target, before, self.obs)
            if now is None:
                raise StaleTarget(f"“{label(target)}” is gone or no longer the only one")
        else:
            now = None
        current = basis(action, self.obs, now, effects(action, self.obs, now))
        for part, value in depends_on.items():
            if current.get(part) != value:
                raise StaleTarget(f"the {part} changed")
        if now is not None and not now.enabled:
            raise StaleTarget(f"“{label(now)}” is disabled")
        if judge(now).level not in (ALLOW, verdict.level):
            raise StaleTarget("the screen changed")
        return now

    def _send(self, action: Action, target: Element | None, app: AppRef | None, does: list) -> None:
        d = self.desktop
        match action.kind:
            case Kind.CLICK if action.point:
                d.click_at(*action.point, action.count, self.obs.window_key)
            case Kind.CLICK:
                d.click(target, action.count)
            case Kind.TYPE if target is None:
                d.type_text(action.text)
            case Kind.TYPE:
                d.set_text(target, action.text)
            case Kind.KEY:
                d.key(action.text)
            case Kind.MENU:
                d.menu(action.path)
            case Kind.OPEN:
                d.open(app or open_target(action.text))
            case Kind.SCROLL:
                d.scroll(action.direction)
        if action.kind == Kind.TYPE and action.submit:
            try:
                self._submit(action, target, does)
            except DesktopError as e:  # the text did go in
                raise Uncertain(str(e)) from e

    def _submit(self, action: Action, target: Element | None, does: list) -> None:
        """Return, sent only while the field that was typed into still has the cursor and the text,
        and only if it would do what was judged before."""
        now = self.desktop.observe()
        focused = now.focused
        if focused is None and target is not None:
            return
        if target is not None and (
            focused.key != target.key or not (focused.value or "").startswith(action.text)
        ):
            return
        key = Action(Kind.KEY, text="return")
        verdict = self.policy.check(key, now, focused).level
        approved = effects(key, now) == [f for f in does if f.kind != "write"]
        self._stop.check()
        if verdict == ALLOW or (verdict == CONFIRM and approved):
            self._in_time()
            self.desktop.key("return")

    def _plausible(self, step: Step, hit: Element, records: list[Record]) -> bool:
        """The model points somewhere even when the thing isn't there. If the system knows what is
        at that spot, it must be something this step could have used."""
        if (
            hit.checked is not None
            and step.kind == "toggle"
            and not coverage(step.target, f"{hit.name} {hit.context}")
        ):
            return False
        return hit.role != "text" and (
            hit.editable or worth_clicking(hit, step, self.obs, records, self._done, self.policy)
        )

    def _find(self, action: Action) -> tuple[Action, Element | None, Capture]:
        self._emit("status", f"Looking for “{action.text}”")
        shot = self.desktop.capture()
        begun = time.monotonic()
        x, y = self._ask_model(lambda: self.model.point(shot, action.text))
        target = self.desktop.element_at(x, y)
        self._trace.write(
            "point",
            target=action.text,
            x=round(x),
            y=round(y),
            hit=element(target) if target else None,
            seconds=round(time.monotonic() - begun, 3),
        )
        return Action(Kind.CLICK, text=action.text, point=(x, y)), target, shot

    def _ask_user(self, what: str, reason: str) -> None:
        """A yes covers what the question names, and only as long as `_unchanged` finds it so."""
        if not self._answer(f"{what}? ({reason[0].upper()}{reason[1:]}.)"):
            raise _End("stopped", f"You didn't approve this, so I left it: {what}.")

    def _answer(self, question: str) -> bool:
        self._emit("confirm", question)
        begun = time.monotonic()
        approved = self.confirm(question)
        self._waited += time.monotonic() - begun
        self._trace.write("confirm", question=question, approved=approved)
        self._stop.check()
        return approved

    @staticmethod
    def _cut_short(field: Element) -> bool:
        """Desktops cut long texts and end them in "…". Adding to one would lose the rest."""
        return len(field.value or "") >= 2000 or (field.value or "").endswith("…")

    def _which_app(self, name: str) -> AppRef | None:
        """What the name means here. None for a site, or when there is no such app or several."""
        try:
            target = open_target(name)
            if "://" not in target:
                self._apps[target] = self.desktop.resolve_app(target)
                return self._apps[target]
        except (ValueError, DesktopError):
            pass
        return None

    def _looks_same(self, shot: Capture | None, point: tuple[float, float]) -> bool:
        if shot is None:
            return False
        now = self.desktop.capture()
        if (now.origin, now.image.size) != (shot.origin, shot.image.size):
            return False
        x, y = ((p - o) * shot.scale for p, o in zip(point, shot.origin, strict=True))
        r = 24 * shot.scale
        box = tuple(round(v) for v in (x - r, y - r, x + r, y + r))
        difference = ImageChops.difference(shot.image.crop(box), now.image.crop(box))
        return max(ImageStat.Stat(difference).mean) < 12

    # -- watching ---------------------------------------------------------------------------

    def _settle(
        self, step: Step, record: Record, records: list[Record], before: Observation
    ) -> None:
        """Waits until two observations agree, and for the expected effect while it can come. The
        action is out by now, so a screen that can't be read means uncertain, not failed."""
        begun = time.monotonic()
        start, last, seen = signature(before), None, None
        stateful = step.kind in ("fill", "toggle", "choose", "open", "search")
        app = self._apps.get(step.target) if step.kind == OPEN else None
        while True:
            self._stop.wait(self.POLL)
            waited = time.monotonic() - begun
            sent = carried_out(step, [*records, record])
            longest = self.OPENING if step.kind == OPEN else self.SETTLE if sent else self.QUICK
            try:
                obs = self.desktop.observe()
            except (DesktopError, Uncertain) as e:
                self._trace.write("unreadable", error=str(e))
                if waited > longest:
                    break
                continue
            now = signature(obs)
            record.changes = changes(before, obs)
            record.evidence = evidence(record, self._origin, before, obs)
            seen = obs
            if now == last:
                if evaluate(step, obs, [*records, record], app) == Status.SATISFIED:
                    break
                if step.kind == CHOOSE and _flipped(record, obs):
                    break  # a switch that stands for the option: nothing more will come
                # Something else may have changed first, so a command gets a little longer.
                enough = record.evidence or not sent or waited > self.SETTLE / 2
                if waited > longest or (now != start and not (sent and stateful) and enough):
                    break
            elif waited > longest + self.QUICK:
                break
            last = now
        if seen is None:
            record.uncertain = True
        else:
            self.obs = seen

    def _check_app(
        self, step: Step, action: Action, target: Element | None, before: Observation
    ) -> None:
        now = self.obs
        if now.app_id == self._app:
            return
        leads_away = (
            step.kind == OPEN
            or action.kind == Kind.OPEN
            or router.opens_item(step)
            or (target is not None and target.role == "link")
        )
        if leads_away:
            self._app = now.app_id
        else:
            self._wait_for_app(before.app)

    def _look_again(self) -> None:
        for tries in reversed(range(5)):
            self._stop.wait(self.POLL)
            try:
                self.obs = self.desktop.observe()
                break
            except DesktopError as e:
                if not tries:
                    raise _End("failed", f"I can't read the screen: {e}.") from e
        if self.obs.app_id != self._app:
            self._wait_for_app("")

    def _wait_for_app(self, name: str) -> None:
        """Something else came to the front. Give it a moment, but never act on it."""
        deadline = time.monotonic() + self.SETTLE
        while time.monotonic() < deadline:
            self._stop.wait(self.POLL)
            try:
                self.obs = self.desktop.observe()
            except DesktopError:
                continue
            if self.obs.app_id == self._app:
                return
        intruder = self.obs.app or "Another app"
        raise _End(
            "needs_user",
            f"{intruder} came to the front, so I stopped. "
            f"Bring {name or 'the app you were using'} back and ask again.",
        )

    # -- helpers ----------------------------------------------------------------------------

    def _ask_model(self, call: Callable):
        """Runs a model call so that a stop takes effect at once instead of after the answer."""
        future = self._pool.submit(call)
        while True:
            try:
                return future.result(0.03)
            except FutureTimeout:
                if future.done():  # the call itself timed out
                    raise
                self._stop.check()
                self._in_time()

    def _ambiguous(self, target: Element | None) -> bool:
        return (
            target is not None
            and sum(e.name == target.name and e.role != "text" for e in self.obs.elements) > 1
        )

    def _highlight(self, action: Action, target: Element | None) -> None:
        if target is not None:
            rect = target.rect
        elif action.point:
            rect = Rect(action.point[0] - 14, action.point[1] - 14, 28, 28)
        else:
            return
        data = {"rect": tuple(rect)}
        if action.point:
            data["point"] = action.point
        self._emit("highlight", target.name if target else action.text, **data)

    def _emit(self, kind: str, text: str = "", **data) -> None:
        self.on_event(Event(kind, text, data))


def _makes_a_form(step: Step) -> bool:
    return any(alike(w, v) for w in words(step.text)[:1] for v in MAKES_A_FORM)


def _fields(obs: Observation) -> dict[str, str]:
    """Every field on screen, with the group it is in."""
    return {e.key: e.context for e in obs.elements if e.editable}


def _secret_focus(obs: Observation) -> bool:
    return obs.secure_input or any(e.secure and e.focused for e in obs.elements)


def _flipped(r: Record, obs: Observation) -> bool:
    e = r.element
    return e is not None and any(
        o.key == e.key and None not in (o.checked, e.checked) and o.checked != e.checked
        for o in obs.elements
    )


def _once(r: Record) -> bool:
    """Using this twice does something twice, unlike selecting a row or setting a switch."""
    if r.element is None:
        return r.action.kind in (Kind.KEY, Kind.MENU)
    return r.element.role in {"button", "menuitem", "link"} and r.action.kind == Kind.CLICK


def _target(r: Record) -> tuple:
    return r.action.kind, r.action.path, r.action.text, r.element.key if r.element else None


def _plan_text(steps: list[Step]) -> str:
    text = ", then ".join(s.plain for s in steps if s.kind != NEVER)
    return text + "".join(f". I won't {s.plain}" for s in steps if s.kind == NEVER)

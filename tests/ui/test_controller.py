import threading
import time

import pytest

from jumpseat.types import Event, Outcome, Paused, StopToken
from jumpseat.ui.controller import target_of
from jumpseat.ui.menu import Menu


def speak(world, until, seconds=1.0):
    world.watcher.ptt(True)
    until(lambda: world.mode == "listening")
    world.now += seconds
    world.watcher.ptt(False)


def wait(until, seconds):
    end = time.monotonic() + seconds
    until(lambda: time.monotonic() >= end)


def works_until_stopped(desktop, on_event, confirm):
    while True:
        desktop.stop.wait(1)


def asks(world):
    def script(desktop, on_event, confirm):
        world.answers.append(confirm("Send the email?"))
        desktop.stop.check()
        return Outcome("done", "")

    return script


def test_speaking_runs_the_request(ready, until):
    speak(ready, until)
    until(lambda: ready.mode == "done")
    assert ready.controller._agent is None
    assert ready.goals == ["open Safari"]
    assert ready.recorder.calls == ["start", "stop"]


def test_automation_asks_between_requests_and_keeps_a_new_request_waiting(ready, until, caplog):
    started_first, finish_first, answer_permission = (threading.Event() for _ in range(3))
    asks = []

    def first(*_):
        started_first.set()
        finish_first.wait(3)
        return Outcome("done", "First")

    def request_ended():
        asks.append(ready.mode)
        if len(asks) > 1:
            raise RuntimeError("permission worker unavailable")
        worker = threading.Thread(target=lambda: answer_permission.wait(3), daemon=True)
        worker.start()
        return worker

    ready.desktop.request_ended = request_ended
    ready.script = first
    ready.controller.request("first")
    until(started_first.is_set)
    ready.script = lambda *_: Outcome("done", "Finished")
    ready.controller.request("second")
    finish_first.set()
    try:
        until(lambda: asks)
        assert asks == ["done"] and ready.goals == ["first", "second"]
        ready.controller.request("third")
        until(lambda: ready.controller.state.detail == "Waiting for macOS Automation")
        ready.now += 5
        ready.watcher.takeover("mouse")
        assert not ready.desktop.stop.paused and ready.goals == ["first", "second"]
    finally:
        answer_permission.set()
    until(lambda: len(asks) == 2)
    assert ready.mode == "done" and ready.goals == ["first", "second", "third"]
    assert "Could not ask for permission after the Request" in caplog.text


def test_silence_starts_nothing(ready, until):
    ready.transcriber.text = ""
    speak(ready, until)
    until(lambda: ready.mode == "failed")
    assert ready.goals == [] and "hear" in ready.controller.state.detail


def works_through_pauses(desktop, on_event, confirm):
    while True:
        try:
            desktop.stop.wait(1)
        except Paused:
            desktop.stop.wait_for_quiet()
            on_event(Event("status", "Looking"))


@pytest.mark.parametrize("source", ["mouse"])
def test_touching_something_pauses_before_the_ui_has_even_noticed(ready, until, source, monkeypatch):
    monkeypatch.setattr(StopToken.pause, "__defaults__", (0.2,))
    ready.script = works_through_pauses
    ready.controller.request("tidy up")
    ready.watcher.takeover(source)  # the Return that sent it
    assert not ready.desktop.stop.paused
    ready.now += 5
    ready.watcher.takeover(source)
    assert ready.desktop.stop.paused and not ready.desktop.stop.stopped
    until(lambda: ready.mode == "paused")
    assert ready.controller.state.can_stop
    until(lambda: ready.mode == "thinking")
    ready.watcher.takeover("esc")
    until(lambda: ready.mode == "stopped")


def test_the_switch_works_at_once_and_does_not_pause(ready, until):
    ready.script = works_through_pauses
    ready.controller.request("tidy up")
    until(lambda: ready.goals == ["tidy up"])  # it runs, so the agent is there
    ready.now += 5
    ready.watcher.takeover("mouse")  # on the way to the panel
    ready.controller.switch_approval()
    ready.watcher.takeover("mouse")  # the click itself, heard late
    assert ready.agent.mode == ready.controller.approve == "nothing"
    until(lambda: not ready.desktop.stop.paused, 1)
    ready.controller.stop_clicked()
    until(lambda: ready.mode == "stopped")
    ready.script = lambda *a: Outcome("done", "")
    ready.controller.request("again")
    until(lambda: ready.mode == "done")
    assert ready.modes == ["some", "nothing"]


def test_esc_stops_before_the_ui_has_even_noticed(ready, until):
    ready.script = works_until_stopped
    ready.controller.request("tidy up")
    ready.now += 5
    ready.watcher.takeover("esc")
    assert ready.desktop.stop.stopped  # no event loop has run in between
    until(lambda: ready.mode == "stopped")


def test_speaking_again_replaces_the_running_task(ready, until):
    ready.script = works_until_stopped
    ready.controller.request("tidy up")
    until(lambda: ready.goals == ["tidy up"])
    old = ready.desktop.stop
    ready.watcher.ptt(True)
    until(lambda: old.stopped)
    ready.script = lambda *a: Outcome("done", "")
    until(lambda: ready.mode == "listening")
    ready.now += 1
    ready.watcher.ptt(False)
    until(lambda: ready.mode == "done")
    assert ready.goals == ["tidy up", "open Safari"]
    assert ready.desktop.stop is not old


@pytest.mark.parametrize("allowed", [True])
def test_answer_reaches_the_agent(ready, until, allowed):
    ready.script = asks(ready)
    ready.controller.request("send it")
    until(lambda: ready.mode == "confirm")
    ready.watcher.takeover("mouse")  # on the way to the button
    ready.controller.answer(allowed)
    until(lambda: ready.mode == "done")
    assert ready.answers == [allowed]


def test_stop_during_a_question_means_no(ready, until):
    ready.script = asks(ready)
    ready.controller.request("send it")
    until(lambda: ready.mode == "confirm")
    ready.controller.stop_clicked()
    until(lambda: ready.mode == "stopped")
    assert ready.answers == [False]


ENDINGS = {"allow": lambda world: world.controller.answer(True),
           "deny": lambda world: world.controller.answer(False),
           "return": lambda world: world.watcher.press_return(),
           "esc": lambda world: world.watcher.takeover("esc"),
           "stop button": lambda world: world.controller.stop_clicked(),
           "timeout": lambda world: world.controller._expired(world.controller._confirmation),
           "speaking": lambda world: world.watcher.ptt(True),
           "quit": lambda world: world.controller.shut_down()}


@pytest.mark.parametrize("ending", ENDINGS)
def test_return_is_left_alone_once_a_question_is_over(ready, until, ending):
    ready.script = asks(ready)
    ready.controller.request("send it")
    until(lambda: ready.mode == "confirm")
    assert ready.watcher.asking
    ENDINGS[ending](ready)
    until(lambda: not ready.watcher.asking and ready.answers)
    assert not ready.watcher.press_return()
    assert ready.answers == [ending in ("allow", "return")]


def test_a_late_return_does_not_answer_the_next_question(ready, until):
    def script(desktop, on_event, confirm):
        for question in ("Send?", "Delete?"):
            ready.answers.append(confirm(question))
        return Outcome("done", "")

    ready.script = script
    ready.controller.request("tidy up")
    until(lambda: ready.mode == "confirm")
    first = ready.controller._confirmation
    ready.controller.answer(False)
    until(lambda: ready.controller.state.detail == "Delete?")
    ready.controller._on_returned(first)  # pressed for the first one, arriving now
    assert ready.mode == "confirm" and ready.watcher.asking and ready.answers == [False]
    ready.controller.answer(False)


def test_option_plus_letter_is_not_speech(ready, until):
    ready.watcher.ptt(True)
    until(lambda: ready.mode == "listening")
    ready.watcher.takeover("keyboard")
    until(lambda: ready.mode == "ready")
    ready.now += 1
    ready.watcher.ptt(False)
    until(lambda: "cancel" in ready.recorder.calls)
    assert ready.goals == [] and "stop" not in ready.recorder.calls


def test_esc_while_speech_is_turned_into_text(ready, until):
    begun, done = threading.Event(), threading.Event()

    def transcribe(pcm):
        begun.set()
        done.wait(3)
        return "open Safari"

    ready.transcriber.transcribe = transcribe
    ready.watcher.ptt(True)
    until(lambda: ready.mode == "listening")
    ready.now += 1
    ready.watcher.ptt(False)
    until(begun.is_set)
    assert ready.mode == "hearing"
    ready.watcher.takeover("keyboard")
    ready.watcher.takeover("esc")
    until(lambda: ready.mode == "ready")
    done.set()
    until(lambda: ready.recorder.calls[-1] == "cancel")
    assert ready.goals == [] and ready.mode == "ready"


CANCEL = {"esc": lambda world: world.watcher.takeover("esc"),
          "button": lambda world: world.controller.stop_clicked()}


@pytest.fixture
def stuck(ready, until):
    """A task that was stopped for a new request, "second", but takes a while to end."""
    end = threading.Event()

    def script(desktop, on_event, confirm):
        end.wait(3)
        desktop.stop.check()

    ready.script = script
    ready.controller.request("first")
    until(lambda: ready.goals == ["first"])
    ready.now += 5
    ready.controller.request("second")
    ready.end = end
    yield ready
    end.set()


@pytest.fixture
def loading(world, until):
    """The model is loading and "second" waits for it."""
    world.end = threading.Event()
    world.server.start = lambda: world.end.wait(3) and "http://fake"
    world.controller.load()
    until(lambda: hasattr(world.watcher, "takeover") and world.controller._voice_problem == "")
    world.controller.request("second")
    yield world
    world.end.set()


@pytest.mark.parametrize("how", CANCEL)
def test_a_request_waiting_for_the_old_task_can_be_cancelled(stuck, until, how):
    assert stuck.controller.state.can_stop
    CANCEL[how](stuck)
    assert not stuck.controller.state.can_stop and stuck.controller.state.heard == ""
    stuck.end.set()
    until(lambda: stuck.mode == "stopped")
    assert stuck.goals == ["first"]


@pytest.mark.parametrize("how", CANCEL)
def test_a_request_waiting_for_the_model_can_be_cancelled(loading, until, how):
    assert loading.controller.state.can_stop
    CANCEL[how](loading)
    assert loading.mode == "loading" and not loading.controller.state.can_stop
    loading.end.set()
    until(lambda: loading.mode == "ready")
    assert loading.goals == []


def test_esc_counts_even_when_the_old_task_ends_before_the_ui_hears_of_it(stuck, until):
    stuck.end.set()
    stuck.controller._task.join()  # its end is now waiting in the event queue, before the Esc
    press = threading.Thread(target=stuck.watcher.takeover, args=("esc",))
    press.start()
    press.join()
    until(lambda: stuck.mode == "stopped")
    assert stuck.goals == ["first"]


@pytest.mark.parametrize("waiting", ["stuck", "loading"])
@pytest.mark.parametrize("source", ["mouse", "keyboard"])
def test_mouse_and_typing_leave_a_waiting_request_alone(request, until, waiting, source):
    world = request.getfixturevalue(waiting)
    world.watcher.takeover(source)
    world.script = lambda *a: Outcome("done", "")
    world.end.set()
    until(lambda: world.mode == "done")
    assert world.goals[-1] == "second"


def test_a_waiting_request_survives_option_plus_letter_and_waits_for_it(loading, until):
    loading.watcher.ptt(True)
    loading.end.set()
    until(lambda: not loading.controller._loader)
    assert loading.mode == "listening" and loading.goals == []
    loading.watcher.takeover("keyboard")
    until(lambda: loading.mode == "done")
    assert loading.goals == ["second"]


def test_speaking_replaces_a_waiting_request(loading, until):
    speak(loading, until)
    loading.end.set()
    until(lambda: loading.mode == "done")
    assert loading.goals == ["open Safari"]


@pytest.mark.parametrize("slow", [False, True])
def test_microphone_problem_keeps_the_question(ready, until, slow):
    ready.script = asks(ready)
    failed = threading.Event()

    def start():
        if slow:
            failed.wait(3)
        raise RuntimeError("The microphone is blocked.")

    ready.recorder.start = start
    focused = []
    ready.controller.focus_answers.connect(lambda: focused.append(True))
    ready.controller.request("send it")
    until(lambda: ready.mode == "confirm")
    question = ready.controller.state

    ready.watcher.ptt(True)
    wait(until, 0.4)  # longer than a tap: this is when the question used to be thrown away
    failed.set()
    wait(until, 0.1)
    ready.now += 1
    ready.watcher.ptt(False)
    wait(until, 0.1)
    assert ready.controller.state == question and not ready.desktop.stop.stopped

    ready.now += 1
    for _ in range(2):
        ready.watcher.ptt(True)
        wait(until, 0.05)
        ready.now += 0.1
        ready.watcher.ptt(False)
    assert focused and ready.controller.state == question
    ready.controller.answer(True)
    until(lambda: ready.mode == "done")
    assert ready.answers == [True]


def test_letting_go_before_the_microphone_opened_keeps_the_question(ready, until):
    ready.script = asks(ready)
    opened = threading.Event()
    ready.recorder.start = lambda: opened.wait(3)
    ready.controller.request("send it")
    until(lambda: ready.mode == "confirm")
    ready.watcher.ptt(True)
    wait(until, 0.4)
    ready.now += 1
    ready.watcher.ptt(False)
    opened.set()
    wait(until, 0.1)
    assert ready.mode == "confirm" and ready.goals == ["send it"] and ready.answers == []


def test_speaking_during_a_question_replaces_the_task(ready, until):
    ready.script = asks(ready)
    ready.controller.request("send it")
    until(lambda: ready.mode == "confirm")
    ready.script = lambda *a: Outcome("done", "")
    speak(ready, until)
    until(lambda: ready.mode == "done")
    assert ready.answers == [False] and ready.goals == ["send it", "open Safari"]


@pytest.mark.parametrize("late", ["decision", "signal"])
def test_a_late_stop_does_not_reach_the_next_task(ready, until, late):
    """The watcher thread is held up, once before and once after it stopped the old task."""
    ready.script = works_until_stopped
    ready.controller.request("first")
    until(lambda: ready.goals == ["first"])
    ready.now += 5
    old, paused, go_on = ready.desktop.stop, threading.Event(), threading.Event()
    target, name = (ready.controller.gate, "meaning") if late == "decision" else (old, "stop")
    original = getattr(target, name)

    def held_up(source):
        result = original(source)
        if threading.current_thread() is watcher:
            paused.set()
            go_on.wait(3)
        return result

    setattr(target, name, held_up)
    watcher = threading.Thread(target=ready.watcher.takeover, args=("esc",))
    watcher.start()
    until(paused.is_set)
    ready.controller.request("second")
    until(lambda: ready.goals == ["first", "second"])
    go_on.set()
    watcher.join()
    wait(until, 0.05)
    assert old.stopped and not ready.desktop.stop.stopped and ready.mode == "starting"
    assert not ready.controller.state.stopping
    ready.controller.stop_clicked()
    until(lambda: ready.mode == "stopped")


def test_crash_in_the_agent_is_a_failed_task(ready, until):
    def crash(*_):
        raise ValueError("odd")

    ready.script = crash
    ready.controller.request("x")
    until(lambda: ready.mode == "failed")


def test_quitting_ends_a_waiting_task(ready, until):
    ready.script = asks(ready)
    ready.controller.request("send it")
    until(lambda: ready.mode == "confirm")
    assert ready.controller.shut_down()
    assert ready.answers == [False] and ready.server.stopped and ready.watcher.stopped


def test_highlight_targets():
    assert target_of(Event("highlight", data={"rect": (1, 2, 30, 40)})).width() == 30
    assert target_of(Event("highlight", data={"point": (50, 60)})).center().x() == 50
    assert target_of(Event("highlight")) is None


def test_pointer_signals_cover_finish_stop_pause_and_confirm(ready, until):
    moved, dimmed, finished, cleared = [], [], [], []
    ready.controller.pointer_moved.connect(lambda r, a, d: moved.append((r, a, d)))
    ready.controller.pointer_dimmed.connect(dimmed.append)
    ready.controller.pointer_finished.connect(lambda: finished.append(True))
    ready.controller.pointer_cleared.connect(lambda: cleared.append(True))

    def script(_desktop, on_event, confirm):
        on_event(Event("highlight", data={"rect": (10, 20, 40, 20), "action": "scroll", "direction": "up"}))
        allowed = confirm("Allow it?")
        return Outcome("done" if allowed else "stopped", "")

    ready.script = script
    ready.controller.request("scroll and confirm")
    until(lambda: ready.mode == "confirm")
    assert len(moved) == 1 and moved[0][1:] == ("scroll", "up")
    assert dimmed == [True]
    ready.controller.answer(True)
    until(lambda: ready.mode == "done")
    assert dimmed == [True, False]
    assert finished == [True] and cleared == []

    # Denied confirmation clears immediately instead of lingering.
    ready.controller.request("deny it")
    until(lambda: ready.mode == "confirm")
    ready.controller.answer(False)
    until(lambda: ready.mode == "stopped")
    assert len(cleared) >= 1

    # Agent-emitted Event("paused") dims on Pause and restores on resume; Stop clears immediately.
    dimmed.clear()
    cleared.clear()
    finished.clear()

    def pause_script(desktop, on_event, _confirm):
        on_event(Event("paused"))
        desktop.stop.wait(0.05)
        on_event(Event("status", "Continuing"))
        desktop.stop.wait(0.05)
        return Outcome("done", "")

    ready.script = pause_script
    ready.controller.request("pause and resume")
    until(lambda: ready.mode == "done")
    assert dimmed == [True, False]
    assert finished == [True] and cleared == []

    ready.controller.request("stop me")
    until(lambda: ready.controller.state.running)
    ready.controller.stop("esc")
    until(lambda: ready.mode == "stopped")
    assert len(cleared) >= 1


def test_after_a_failed_request_the_model_is_loaded_again(ready, until):
    """The key or the settings may have been corrected."""
    starts, start = [], ready.server.start
    ready.server.start = lambda: starts.append(1) or start()
    ready.script = lambda *a: Outcome("failed", "The key was refused.")
    ready.controller.request("open Safari")
    until(lambda: ready.mode == "failed")
    assert not starts
    ready.script = lambda *a: Outcome("done", "")
    for _ in range(2):
        ready.controller.request("open Safari")
        until(lambda: ready.mode == "done")
    assert len(starts) == 1 and len(ready.goals) == 3


def test_the_menu_reaches_what_the_hidden_panel_cannot(ready, until, monkeypatch, config):
    quits, opened = [], []
    monkeypatch.setattr("jumpseat.ui.native.open_text", opened.append)
    menu = Menu(ready.controller, lambda: quits.append(True))
    assert menu.modes["some"].isChecked() and not menu.stop.isVisible()
    menu.modes["nothing"].trigger()
    menu.modes["nothing"].trigger()
    assert ready.controller.approve == "nothing" and menu.modes["nothing"].isChecked()
    menu.type.trigger()
    assert ready.controller.state.typing
    ready.script = works_until_stopped
    ready.controller.request("tidy up")
    assert menu.stop.isVisible() and not menu.type.isEnabled()
    menu.stop.trigger()
    until(lambda: ready.mode == "stopped")
    menu.settings.trigger()
    menu.quit.trigger()
    assert quits and opened == [config]


def test_dismiss_keeps_voice_hint_on_always_visible_ready_panel(world, until):
    def fail_voice():
        raise RuntimeError("Microphone blocked")

    world.transcriber.load = fail_voice
    world.controller.load()
    until(lambda: world.mode == "ready" and world.controller._voice_problem)
    assert world.controller.state.detail == "Voice is off, typing works"
    world.controller.open_typing()
    assert world.controller.state.typing
    world.controller.close()
    assert world.mode == "ready" and not world.controller.state.typing
    assert world.controller.state.detail == "Voice is off, typing works"


def test_esc_closes_typing_during_loading_without_leaving_loading(loading, until):
    loading.controller.open_typing()
    assert loading.mode == "loading" and loading.controller.state.typing
    loading.watcher.takeover("esc")
    until(lambda: not loading.controller.state.typing)
    assert loading.mode == "loading"

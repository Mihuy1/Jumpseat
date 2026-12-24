import threading
import time
from dataclasses import replace

import pytest

from openskydive.app import ChosenModel
from openskydive.model import key, server
from openskydive.model.client import Model
from openskydive.types import Event, Outcome, Paused, StopToken
from openskydive.ui.controller import target_of
from openskydive.ui.menu import Menu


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


def test_silence_starts_nothing(ready, until):
    ready.transcriber.text = ""
    speak(ready, until)
    until(lambda: ready.mode == "failed")
    assert ready.goals == [] and "hear" in ready.controller.state.detail


def test_microphone_problem_is_shown_in_its_own_words(ready, until):
    ready.recorder.error = RuntimeError("The microphone is blocked.")
    ready.watcher.ptt(True)
    until(lambda: ready.mode == "failed")
    assert ready.controller.state.detail == "The microphone is blocked."
    ready.now += 1
    ready.watcher.ptt(False)  # the release afterwards must not start a transcription
    until(lambda: ready.controller._pressed_at < ready.now)
    assert "stop" not in ready.recorder.calls


def works_through_pauses(desktop, on_event, confirm):
    while True:
        try:
            desktop.stop.wait(1)
        except Paused:
            desktop.stop.wait_for_quiet()
            on_event(Event("status", "Looking"))


@pytest.mark.parametrize("source", ["mouse", "keyboard"])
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


@pytest.mark.parametrize("allowed", [True, False])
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


def test_a_tap_keeps_the_question_and_two_focus_it(ready, until):
    ready.script = asks(ready)
    focused = []
    ready.controller.focus_answers.connect(lambda: focused.append(True))
    ready.controller.request("send it")
    until(lambda: ready.mode == "confirm")
    for _ in range(2):
        ready.watcher.ptt(True)
        ready.now += 0.1
        ready.watcher.ptt(False)
    until(lambda: focused)
    assert ready.mode == "confirm" and not ready.desktop.stop.stopped


def test_double_tap_opens_the_text_field(ready, until):
    for _ in range(2):
        ready.watcher.ptt(True)
        ready.now += 0.1
        ready.watcher.ptt(False)
    until(lambda: ready.controller.state.typing)
    assert ready.goals == []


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


def test_request_before_the_model_is_ready_waits(world, until):
    gate = threading.Event()
    world.server.start = lambda: gate.wait(3) and "http://fake"
    world.controller.load()
    world.controller.request("open Mail")
    assert world.mode == "loading" and world.goals == []
    gate.set()
    until(lambda: world.mode == "done")
    assert world.goals == ["open Mail"]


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
    assert old.stopped and not ready.desktop.stop.stopped and ready.mode == "thinking"
    assert not ready.controller.state.stopping
    ready.controller.stop_clicked()
    until(lambda: ready.mode == "stopped")


def test_failed_start_can_be_tried_again(world, until):
    world.server.error = RuntimeError("No internet.\nlong log")
    world.controller.load()
    until(lambda: world.mode == "failed")
    assert world.controller.state.can_retry and world.controller.state.detail == "No internet."
    world.server.error = None
    world.controller.load()
    until(lambda: world.mode == "ready")


def test_cloud_is_ready_once_there_is_a_key(world, until, keychain, monkeypatch):
    """With the real choice of model, and without a local server."""
    def refuse(*args, **options):
        raise AssertionError("a local server was made")

    monkeypatch.setattr(server, "ModelServer", refuse)
    world.controller.parts = replace(world.controller.parts, server=ChosenModel)
    world.controller.request("open Safari")
    until(lambda: world.mode == "failed")
    assert world.controller.state.can_retry and "openskydive key" in world.controller.state.detail
    key.store("generativelanguage.googleapis.com", "a-key")
    world.controller.load()
    until(lambda: world.mode == "ready")
    world.controller.request("open Safari")
    until(lambda: world.mode == "done")
    assert world.goals == ["open Safari"] and isinstance(world.model, Model)


def test_a_mistake_in_the_settings_is_said_at_the_start(world, until, config):
    config.parent.mkdir()
    config.write_text('[cloud]\nmodle = "x"\n')
    world.controller.parts = replace(world.controller.parts, server=ChosenModel)
    world.controller.load()
    until(lambda: world.mode == "failed")
    assert "Line 2 of " in world.controller.state.detail and world.controller.state.can_retry


def test_missing_permission_is_said_at_the_start(world, until):
    world.permission = "Turn on Terminal in System Settings."
    world.controller.load()
    until(lambda: world.mode == "asking")
    assert world.controller.state.detail == world.permission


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


def test_after_the_start_it_says_ready_once_and_then_hides(ready, until):
    assert ready.controller.state.news and not ready.controller.state.hidden
    ready.controller._linger.timeout.emit()
    assert ready.controller.state.hidden
    ready.controller.request("open Mail")
    until(lambda: ready.mode == "done")
    ready.controller._linger.timeout.emit()
    assert ready.controller.state.hidden


def test_an_answer_waits_for_the_mouse_and_esc_takes_it_away(ready, until):
    ready.script = lambda *a: Outcome("done", "", answer="It is 4.")
    ready.controller.request("what is 2 plus 2")
    until(lambda: ready.mode == "done")
    ready.controller.being_read = lambda: True
    ready.controller._linger.timeout.emit()
    assert ready.mode == "done" and ready.controller._linger.isActive()
    ready.watcher.takeover("esc")
    until(lambda: ready.controller.state.hidden)


def test_a_failed_start_can_be_put_away_and_tried_from_the_menu(world, until):
    world.server.error = RuntimeError("No internet.")
    world.controller.load()
    until(lambda: world.mode == "failed")
    world.controller.close()
    menu = Menu(world.controller, lambda: None)
    assert world.controller.state.hidden and menu.retry.isVisible()
    world.server.error = None
    menu.retry.trigger()
    until(lambda: world.mode == "ready")
    assert not menu.retry.isVisible()


def test_the_menu_reaches_what_the_hidden_panel_cannot(ready, until, monkeypatch, config):
    quits, opened = [], []
    monkeypatch.setattr("openskydive.ui.native.open_text", opened.append)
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

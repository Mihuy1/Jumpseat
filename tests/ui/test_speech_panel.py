import threading
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QLabel, QProgressBar

from jumpseat import settings
from jumpseat.app import connect
from jumpseat.types import Outcome
from jumpseat.ui.controller import Controller
from jumpseat.ui.settings_window import SettingsWindow
from jumpseat.ui.setup_actions import SetupActions
from jumpseat.voice.audio import VoiceError
from jumpseat.voice.download import SpeechDownload


@pytest.fixture
def speech_panel(world):
    class Model:
        def __init__(self, speech):
            self.speech = speech

        def load(self):
            events.append(("load", self.speech.model))
            if load_errors:
                raise load_errors.pop(0)

        def transcribe(self, pcm):
            assert pcm == "sound"
            events.append(("transcribe", self.speech.model))
            assert finish_clip.wait(3)
            events.append(("heard", self.speech.model))
            return f"Use {self.speech.model}"

        def close(self):
            events.append(("close", self.speech.model))

    events, load_errors, recorders = [], [], []

    def recorder(on_level, on_full):
        recorders.append(world.recorder)
        return world.recorder

    finish_clip = threading.Event()
    finish_download = threading.Event()
    world.download_speech = lambda model, progress, cancel: None
    parts = replace(
        world.controller.parts,
        transcriber=Model,
        recorder=recorder,
        read_speech=lambda: settings.read_existing().speech,
        download_speech=lambda *args: world.download_speech(*args),
    )
    assert world.controller.shut_down()
    controller = world.controller = Controller(parts, clock=lambda: world.now)
    panel, pointer, drawing = connect(controller)
    world.events, world.finish_clip, world.finish_download = events, finish_clip, finish_download
    world.load_errors, world.recorders = load_errors, recorders
    try:
        yield world, panel
    finally:
        finish_clip.set()
        finish_download.set()
        panel.hide()
        pointer.clear(instant=True)
        drawing.close()


def progress_bar(panel):
    return next(
        (bar for bar in panel.findChildren(QProgressBar)
         if bar.isVisible() and bar.accessibleName() == "Speech model download progress"),
        None,
    )


def submit(panel, typed):
    panel.type_button.click()
    assert panel.field.isVisible()
    QTest.keyClicks(panel.field, typed)
    QTest.keyClick(panel.field, Qt.Key.Key_Return)


@pytest.mark.parametrize("at_startup", [True, False])
def test_speech_download_shows_progress_and_typed_requests_keep_working(speech_panel, until, at_startup):
    world, panel = speech_panel
    update = threading.Event()
    finish_request = threading.Event()
    old = settings.Speech().model
    wanted = old if at_startup else "parakeet-ultra"

    def download(model, progress, cancel):
        if model == wanted:
            progress(20, 100)
            assert update.wait(3)
            progress(60, 100)
            assert world.finish_download.wait(3)

    world.download_speech = download

    def run_request(*_):
        assert finish_request.wait(3)
        return Outcome("done", "Finished")

    world.script = run_request
    world.controller.load()
    try:
        until(lambda: world.mode == "ready")
        if not at_startup:
            until(lambda: world.events == [("load", old)])
            settings.save(settings.Settings(speech=settings.Speech(model=wanted)))
            world.controller.reload_settings()
        until(lambda: (bar := progress_bar(panel)) is not None and bar.value() == 20)
        world.watcher.ptt(True)
        world.now += 1
        world.watcher.ptt(False)
        assert world.recorder.calls == []
        assert progress_bar(panel).value() == 20
        assert any("Downloading Speech model" in label.text() for label in panel.findChildren(QLabel)
                   if label.isVisible())

        panel.type_button.click()
        QTest.keyClicks(panel.field, "Open")
        update.set()
        until(lambda: (bar := progress_bar(panel)) is not None and bar.value() == 60)
        assert panel.field.text() == "Open"
        QTest.keyClicks(panel.field, " Notes")
        QTest.keyClick(panel.field, Qt.Key.Key_Return)
        until(lambda: world.goals == ["Open Notes"])
        assert progress_bar(panel).value() == 60
        finish_request.set()
        until(lambda: world.mode == "done")
        assert world.goals == ["Open Notes"]
        assert ("load", wanted) not in world.events
        world.finish_download.set()
        until(lambda: not progress_bar(panel) and ("load", wanted) in world.events)
    finally:
        update.set()
        finish_request.set()


def retry_button(panel):
    return next((button for button in panel.findChildren(QAbstractButton)
                 if button.isVisible() and button.accessibleName() == "Retry Speech model"), None)


def shown(panel, text):
    return any(label.isVisible() and text in label.text() for label in panel.findChildren(QLabel))


def test_panel_retries_failed_speech_download_and_still_accepts_typed_requests(speech_panel, until):
    world, panel = speech_panel
    calls = []
    problem = "The Speech model could not be downloaded. Check the internet connection."

    def download(model, progress, cancel):
        calls.append(model)
        if len(calls) == 1:
            raise VoiceError(problem)
        progress(10, 100)
        assert world.finish_download.wait(3)

    world.download_speech = download
    world.controller.load()
    until(lambda: world.mode == "ready" and retry_button(panel))
    assert shown(panel, problem)
    submit(panel, "Open Mail")
    until(lambda: world.mode == "done")
    assert world.goals == ["Open Mail"] and len(calls) == 1

    world.controller.dismiss()
    retry_button(panel).click()
    until(lambda: (bar := progress_bar(panel)) is not None and bar.value() == 10)
    assert world.server.started == 1 and len(calls) == 2
    world.finish_download.set()
    until(lambda: world.events and not progress_bar(panel))
    assert retry_button(panel) is None


@pytest.mark.parametrize("apply_while_recording", [True, False])
def test_speech_apply_finishes_the_clip_before_closing_and_loading_models(
    speech_panel, until, apply_while_recording,
):
    world, panel = speech_panel
    old, new = settings.Speech().model, "parakeet-ultra"
    world.controller.load()
    until(lambda: world.mode == "ready" and panel.hint.text() == "Hold right Option")
    world.watcher.ptt(True)
    until(lambda: world.mode == "listening" and world.recorder.calls == ["start"])

    def release():
        world.now += 1
        world.watcher.ptt(False)
        until(lambda: ("transcribe", old) in world.events)

    if not apply_while_recording:
        release()
    settings.save(settings.Settings(speech=settings.Speech(model=new, languages=("fi",))))
    world.controller.reload_settings()
    # A main model reload processes its UI completion while the clip is still active.
    until(lambda: world.server.started == 2)
    assert ("close", old) not in world.events and ("load", new) not in world.events
    if apply_while_recording:
        release()
    world.finish_clip.set()
    until(lambda: world.mode == "done" and ("load", new) in world.events)
    assert world.events[:5] == [
        ("load", old), ("transcribe", old), ("heard", old), ("close", old), ("load", new),
    ]
    assert world.goals == [f"Use {old}"]

    world.watcher.ptt(True)
    until(lambda: world.mode == "listening")
    world.now += 1
    world.watcher.ptt(False)
    until(lambda: world.mode == "done")
    assert world.goals == [f"Use {old}", f"Use {new}"]


DEFAULT = settings.Speech().model
OTHER = "parakeet-ultra"
CLOUD = "gemini-3.6-flash"


def start(world, panel, until):
    world.finish_clip.set()
    world.controller.load()
    until(lambda: world.mode == "ready" and panel.hint.text() == "Hold right Option")


def apply(world, model=DEFAULT, **speech):
    settings.save(settings.Settings(speech=settings.Speech(model=model, **speech)))
    world.controller.reload_settings()


def panel_ready(state):
    return state.mode == "ready" and not state.detail and state.speech_progress is None


def hold(world, until):
    world.controller.dismiss()
    until(lambda: panel_ready(world.controller.state))
    world.watcher.ptt(True)
    until(lambda: world.mode == "listening" and world.recorder.calls[-1:] == ["start"])
    world.now += 1


def say(world, until):
    before = len(world.goals)
    hold(world, until)
    world.watcher.ptt(False)
    until(lambda: len(world.goals) > before and world.mode == "done")
    return world.goals[-1]


def test_speech_model_hot_swaps_between_local_and_cloud(speech_panel, until):
    world, panel = speech_panel
    downloads = []
    world.download_speech = lambda model, *_: downloads.append(model)
    start(world, panel, until)

    apply(world, CLOUD, use="cloud")
    until(lambda: ("load", CLOUD) in world.events)
    assert say(world, until) == f"Use {CLOUD}"
    assert downloads == [DEFAULT]  # nothing to download for Cloud

    apply(world)
    until(lambda: world.events.count(("load", DEFAULT)) == 2)
    assert say(world, until) == f"Use {DEFAULT}"
    assert downloads == [DEFAULT, DEFAULT]
    assert [event for event in world.events if event[0] in ("load", "close")] == [
        ("load", DEFAULT), ("close", DEFAULT), ("load", CLOUD), ("close", CLOUD), ("load", DEFAULT),
    ]
    assert len(world.recorders) == 1  # the microphone is not opened anew for each model


def test_voice_can_be_used_again_while_a_swap_waits_for_transcription(speech_panel, until):
    world, panel = speech_panel
    start(world, panel, until)
    world.finish_clip.clear()
    hold(world, until)
    world.watcher.ptt(False)
    until(lambda: ("transcribe", DEFAULT) in world.events)
    apply(world, OTHER)
    world.watcher.ptt(True)  # saying it again replaces the clip that is being transcribed
    assert world.mode == "listening"
    world.now += 1
    world.watcher.ptt(False)
    world.finish_clip.set()
    until(lambda: ("load", OTHER) in world.events and world.mode == "done")
    assert world.goals == [f"Use {DEFAULT}"]
    assert world.events.index(("close", DEFAULT)) > max(
        i for i, event in enumerate(world.events) if event == ("heard", DEFAULT))


def test_applying_an_unchanged_speech_model_does_not_reload_it(speech_panel, until):
    world, panel = speech_panel
    start(world, panel, until)
    apply(world)
    until(lambda: world.server.started == 2)
    assert say(world, until) == f"Use {DEFAULT}"
    assert [event for event in world.events if event[0] in ("load", "close")] == [("load", DEFAULT)]


@pytest.mark.parametrize("discard", ["esc", "tap"])
def test_discarding_a_recording_applies_the_waiting_speech_model(speech_panel, until, discard):
    world, panel = speech_panel
    start(world, panel, until)
    hold(world, until)
    apply(world, OTHER)
    assert ("load", OTHER) not in world.events
    if discard == "esc":
        world.watcher.takeover("esc")
    else:
        world.now -= 1  # released at once
        world.watcher.ptt(False)
    until(lambda: ("load", OTHER) in world.events)
    assert ("transcribe", DEFAULT) not in world.events and world.goals == []


def test_reverting_the_choice_before_the_clip_ends_keeps_the_loaded_model(speech_panel, until):
    world, panel = speech_panel
    start(world, panel, until)
    hold(world, until)
    apply(world, OTHER)
    apply(world)
    world.watcher.ptt(False)
    until(lambda: world.mode == "done")
    assert say(world, until) == f"Use {DEFAULT}"
    assert [event for event in world.events if event[0] in ("load", "close")] == [("load", DEFAULT)]


def test_a_choice_made_during_a_download_cancels_it_and_voice_stays_off(speech_panel, until):
    world, panel = speech_panel
    third = "moonshine-streaming-small"
    jobs = []

    def download(model, progress, cancel):
        if model != DEFAULT:
            jobs.append((model, cancel))
            progress(70, 100)
            until_cancelled_or_released(cancel)

    def until_cancelled_or_released(cancel):
        while not cancel.wait(0.005) and not world.finish_download.is_set():
            pass
        if cancel.is_set():
            raise VoiceError("Download cancelled.")

    world.download_speech = download
    start(world, panel, until)
    apply(world, OTHER)
    until(lambda: len(jobs) == 1)
    apply(world, third)
    until(lambda: len(jobs) == 2 and (bar := progress_bar(panel)) is not None and bar.value() == 70)
    assert jobs[0][1].is_set() and jobs[1][0] == third
    assert retry_button(panel) is None  # the cancelled one is no problem to report
    world.watcher.ptt(True)
    assert world.mode != "listening"
    world.watcher.ptt(False)

    apply(world, OTHER)  # and straight back to one whose download was cancelled
    apply(world, third)
    until(lambda: len(jobs) == 3)
    assert jobs[2][0] == third and not jobs[2][1].is_set()
    world.finish_download.set()
    until(lambda: world.events[-1] == ("load", third) and not progress_bar(panel))
    assert ("load", OTHER) not in world.events
    assert say(world, until) == f"Use {third}"


def test_the_apps_own_download_can_be_cancelled_from_settings_and_retried(speech_panel, until):
    world, panel = speech_panel
    jobs = []

    def download(model, progress, cancel):
        jobs.append(cancel)
        if len(jobs) == 1:
            assert cancel.wait(3)
            raise VoiceError("Download cancelled.")

    world.download_speech = download
    world.controller.load()
    until(lambda: len(jobs) == 1)
    world.controller.speech_download.cancel.set()  # what Cancel in Settings does
    until(lambda: retry_button(panel) is not None and world.mode == "ready")
    assert shown(panel, "cancelled") and world.events == []
    retry_button(panel).click()
    until(lambda: world.events == [("load", DEFAULT)])
    assert len(jobs) == 2


@pytest.fixture
def speech_settings(speech_panel, app):
    """The Speech tab, connected to the running app as in app.py."""
    world, _panel = speech_panel
    cached, fetched = set(), []

    def download(model, progress, cancel):
        fetched.append(model)
        progress(30, 100)
        while not world.finish_download.wait(0.005):
            if cancel.is_set():
                raise VoiceError("Download cancelled.")
        cached.add(model)

    controller = world.controller
    window = SettingsWindow(
        SetupActions(
            has_key=lambda host: False, save_key=lambda *_: None, delete_key=lambda host: False,
            test_cloud=lambda cloud: None, infer_speech_languages=lambda: ("en",),
            speech_model_cached=cached.__contains__, download_speech_model=download,
            remove_speech_model=cached.remove,
        ),
        on_applied=controller.reload_settings,
        on_speech_download=controller.adopt_speech_download,
        app_speech_download=lambda: controller.speech_download,
        resume_speech=controller.resume_speech,
    )
    window.show()
    window.select_tab("speech")
    app.processEvents()
    window.fetched = fetched
    yield window
    window.close()


def settings_button(window, name):
    return next((button for button in window.findChildren(QAbstractButton)
                 if button.isVisible() and button.accessibleName() == name), None)


def test_downloading_the_active_model_in_settings_turns_voice_back_on(
    speech_panel, speech_settings, until,
):
    world, panel = speech_panel
    window, name = speech_settings, "Download Parakeet Unified 0.6B"
    app_downloads = []

    def fail(model, progress, cancel):
        app_downloads.append(model)
        raise VoiceError("The download failed.")

    world.download_speech = fail
    world.controller.load()
    until(lambda: retry_button(panel) is not None and world.mode == "ready")

    settings_button(window, name).click()
    until(lambda: (bar := progress_bar(panel)) is not None and bar.value() == 30)
    assert retry_button(panel) is None  # so that the same file can't be fetched a second time
    settings_button(window, "Cancel").click()
    until(lambda: retry_button(panel) is not None and settings_button(window, name) is not None)
    assert world.events == []

    settings_button(window, name).click()
    window.close()
    world.finish_download.set()
    until(lambda: world.events == [("load", DEFAULT)] and panel_ready(world.controller.state))
    assert retry_button(panel) is None
    assert app_downloads == [DEFAULT] and window.fetched == [DEFAULT, DEFAULT]


def test_downloading_the_active_model_again_leaves_working_voice_alone(
    speech_panel, speech_settings, until,
):
    world, panel = speech_panel
    start(world, panel, until)
    settings_button(speech_settings, "Download Parakeet Unified 0.6B").click()  # its file was deleted
    world.finish_download.set()
    until(lambda: settings_button(speech_settings, "Download Parakeet Unified 0.6B") is None
          and settings_button(speech_settings, "Cancel") is None)
    assert world.events == [("load", DEFAULT)]
    assert say(world, until) == f"Use {DEFAULT}"


def test_a_removed_download_is_fetched_again_when_applied(speech_panel, speech_settings, until):
    world, panel = speech_panel
    window, app_downloads = speech_settings, []
    world.download_speech = lambda model, *_: app_downloads.append(model)
    start(world, panel, until)
    world.finish_download.set()
    settings_button(window, "Download Parakeet Ultra").click()
    until(lambda: settings_button(window, "Remove Parakeet Ultra") is not None)
    settings_button(window, "Remove Parakeet Ultra").click()
    next(button for button in window.findChildren(QAbstractButton)
         if button.text() == "Parakeet Ultra").click()
    window.apply_button.click()
    until(lambda: ("load", OTHER) in world.events)
    assert app_downloads == [DEFAULT, OTHER]


def test_a_speech_model_that_fails_to_close_does_not_block_the_next(speech_panel, until, monkeypatch):
    world, panel = speech_panel
    start(world, panel, until)

    def broken():
        raise RuntimeError("Closing failed.")

    monkeypatch.setattr(world.controller._transcriber, "close", broken)
    apply(world, OTHER)
    until(lambda: ("load", OTHER) in world.events and retry_button(panel) is None)
    assert say(world, until) == f"Use {OTHER}"


def test_quitting_unloads_the_speech_model(speech_panel, until):
    world, panel = speech_panel
    start(world, panel, until)
    assert world.controller.shut_down()
    assert world.events[-1] == ("close", DEFAULT)


def running_download(model=DEFAULT):
    """A transfer as Onboarding hands it over, which only ends when it is cancelled."""
    job = SpeechDownload(model)

    def transfer(model, report, cancel):
        report(40, 100)
        cancel.wait(3)

    threading.Thread(target=job.run, args=(transfer, lambda *_: None), daemon=True).start()
    return job


@pytest.mark.parametrize("loading", [True, False])
def test_quitting_cancels_a_speech_download_taken_over_from_setup(speech_panel, until, loading):
    world, panel = speech_panel
    job = running_download()
    world.controller.adopt_speech_download(job)
    if loading:
        world.controller.load()
        until(lambda: (bar := progress_bar(panel)) is not None and bar.value() == 40)
    assert world.controller.shut_down()
    assert job.cancel.is_set()


def test_setup_downloads_that_were_superseded_are_cancelled(speech_panel, until):
    world, panel = speech_panel
    first, unused = running_download(OTHER), running_download(OTHER)
    world.controller.adopt_speech_download(first)
    world.controller.adopt_speech_download(unused)
    assert first.cancel.is_set() and not unused.cancel.is_set()
    start(world, panel, until)  # the saved choice is another model
    assert unused.cancel.is_set()
    assert world.events == [("load", DEFAULT)]


def test_a_cancelled_setup_download_is_fetched_again(speech_panel, until):
    world, panel = speech_panel
    downloads = []
    world.download_speech = lambda model, *_: downloads.append(model)
    job = SpeechDownload(DEFAULT)
    job.cancel.set()
    job.run(lambda *_: None, lambda *_: None)
    world.controller.adopt_speech_download(job)
    start(world, panel, until)
    assert downloads == [DEFAULT]


def test_a_new_setup_download_recovers_a_failed_speech_model(speech_panel, until):
    world, panel = speech_panel
    downloads = []

    def download(model, progress, cancel):
        downloads.append(model)
        raise VoiceError("The download failed.")

    world.download_speech = download
    world.controller.load()
    until(lambda: retry_button(panel) is not None and world.mode == "ready")
    job = SpeechDownload(DEFAULT)
    job.run(lambda *_: None, lambda *_: None)
    world.controller.adopt_speech_download(job)
    world.controller.reload_settings()  # the saved choice itself is unchanged
    until(lambda: ("load", DEFAULT) in world.events and retry_button(panel) is None)
    assert downloads == [DEFAULT]


def test_a_speech_model_that_fails_to_load_is_closed_and_can_be_retried(speech_panel, until):
    world, panel = speech_panel
    world.load_errors.append(VoiceError("Not enough free memory."))
    world.controller.load()
    until(lambda: retry_button(panel) is not None and world.mode == "ready")
    assert shown(panel, "Not enough free memory.")
    assert world.events == [("load", DEFAULT), ("close", DEFAULT)]
    retry_button(panel).click()
    until(lambda: world.events[-1] == ("load", DEFAULT) and retry_button(panel) is None)


def test_unreadable_settings_at_startup_leave_typing_working(speech_panel, until, config):
    world, panel = speech_panel
    config.parent.mkdir()
    config.write_text("[speech\n")
    world.controller.load()
    until(lambda: retry_button(panel) is not None and world.mode == "ready")
    submit(panel, "Open Mail")
    until(lambda: world.goals == ["Open Mail"] and world.mode == "done")
    assert world.events == []
    world.controller.dismiss()
    config.write_text("")
    retry_button(panel).click()
    until(lambda: ("load", DEFAULT) in world.events)


def test_a_download_of_unknown_size_shows_a_busy_bar(speech_panel, until):
    world, panel = speech_panel

    def download(model, progress, cancel):
        progress(0, 0)
        assert world.finish_download.wait(3)

    world.download_speech = download
    world.controller.load()
    until(lambda: world.mode == "ready" and progress_bar(panel) is not None
          and shown(panel, "Downloading Speech model"))
    assert progress_bar(panel).maximum() == 0
    assert not shown(panel, "%")

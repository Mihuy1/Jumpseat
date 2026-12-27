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
from jumpseat.voice.audio import VoiceError


@pytest.fixture
def speech_panel(world):
    class Model:
        def __init__(self, speech):
            self.speech = speech

        def load(self):
            events.append(("load", self.speech.model))

        def transcribe(self, pcm):
            assert pcm == "sound"
            events.append(("transcribe", self.speech.model))
            assert finish_clip.wait(3)
            events.append(("heard", self.speech.model))
            return f"Use {self.speech.model}"

        def close(self):
            events.append(("close", self.speech.model))

    events = []
    finish_clip = threading.Event()
    finish_download = threading.Event()
    world.download_speech = lambda speech, progress: None
    parts = replace(
        world.controller.parts,
        transcriber=Model,
        read_speech=lambda: settings.read_existing().speech,
        download_speech=lambda speech, progress: world.download_speech(speech, progress),
    )
    assert world.controller.shut_down()
    controller = world.controller = Controller(parts, clock=lambda: world.now)
    panel, pointer, drawing = connect(controller)
    world.events, world.finish_clip, world.finish_download = events, finish_clip, finish_download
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

    def download(speech, progress):
        if speech.model == wanted:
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


@pytest.mark.parametrize("rate_limited", [False, True])
def test_panel_retries_failed_speech_download_and_still_accepts_typed_requests(
    speech_panel, until, rate_limited,
):
    world, panel = speech_panel
    calls = []
    problem = "The Speech model could not be downloaded. Check the internet connection."
    if rate_limited:
        problem = "Hugging Face rate-limited the Speech model download (429). Set HF_TOKEN or try later."

    def download(speech, progress):
        calls.append(speech.model)
        if len(calls) == 1:
            raise VoiceError(problem)
        progress(10, 100)
        assert world.finish_download.wait(3)

    def retry_button():
        return next((button for button in panel.findChildren(QAbstractButton)
                     if button.isVisible() and button.accessibleName() == "Retry Speech model"), None)

    world.download_speech = download
    world.controller.load()
    until(lambda: world.mode == "ready" and retry_button())
    assert any(label.isVisible() and problem in label.text() for label in panel.findChildren(QLabel))
    submit(panel, "Open Mail")
    until(lambda: world.mode == "done")
    assert world.goals == ["Open Mail"] and len(calls) == 1

    world.controller.dismiss()
    retry_button().click()
    until(lambda: (bar := progress_bar(panel)) is not None and bar.value() == 10)
    assert world.server.started == 1 and len(calls) == 2
    world.finish_download.set()
    until(lambda: world.events and not progress_bar(panel))
    assert retry_button() is None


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

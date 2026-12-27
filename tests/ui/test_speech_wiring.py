"""The production Parts and SetupActions hand the chosen Speech model to the runtime."""
import threading

import numpy as np
import pytest

from jumpseat import app as jumpseat
from jumpseat import settings
from jumpseat.ui.setup_actions import real_setup_actions
from jumpseat.voice import native
from jumpseat.voice.audio import RATE, VoiceError

MODEL = "moonshine-streaming-small"
FILES = ("handy-computer/moonshine-streaming-small-gguf", "moonshine-streaming-small-Q8_0.gguf")


def test_real_parts_read_download_run_and_unload_the_configured_model(config, monkeypatch):
    class Loaded:
        closed = False

        def session(self):
            class Session:
                def run(self, pcm, *, language=None):
                    return type("Result", (), {"text": f" Heard in {language}. "})()

                def close(self):
                    pass

            return Session()

        def close(self):
            self.closed = True

    loaded, fetched, progress = Loaded(), [], []
    monkeypatch.setattr("jumpseat.voice.languages.infer_languages", lambda: ("en",))
    monkeypatch.setattr(native, "load", lambda files: loaded if files == FILES else None)
    monkeypatch.setattr(
        native, "fetch", lambda files, on_progress: (fetched.append(files), on_progress(1, 2)),
    )
    parts = jumpseat.real_parts()
    speech = settings.Speech(model=MODEL)
    settings.save(settings.Settings(speech=speech))  # saved after start, as Apply does

    assert parts.read_speech() == speech
    parts.download_speech(speech, lambda done, total: progress.append((done, total)))
    assert fetched == [FILES] and progress == [(1, 2)]
    commands = parts.transcriber(speech)
    commands.load()
    assert commands.transcribe(np.ones(RATE, np.float32)) == "Heard in en"
    assert not loaded.closed
    commands.close()
    assert loaded.closed


def test_real_setup_actions_work_on_the_files_of_the_chosen_model(config, monkeypatch, tmp_path):
    present = {FILES}
    removed, downloads = [], []
    monkeypatch.setattr(native, "cached", lambda files: tmp_path if files in present else None)
    monkeypatch.setattr(native, "remove_cached", removed.append)
    monkeypatch.setattr(native, "download", lambda *args: downloads.append(args))
    actions = real_setup_actions()

    assert actions.speech_model_cached(MODEL)
    assert not actions.speech_model_cached("parakeet-ultra")
    report, cancel = (lambda done, total: None), threading.Event()
    actions.download_speech_model(MODEL, report, cancel)
    assert downloads == [(FILES, report, cancel)]

    settings.save(settings.Settings(speech=settings.Speech(model=MODEL)))
    with pytest.raises(VoiceError, match="Choose a different Speech model"):
        actions.remove_speech_model(MODEL)
    assert removed == []
    settings.save(settings.Settings(speech=settings.Speech("cloud", "gemini-3.6-flash")))
    actions.remove_speech_model(MODEL)
    assert removed == [FILES]

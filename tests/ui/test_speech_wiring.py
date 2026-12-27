"""The production Parts and SetupActions hand the chosen Speech model to the runtime."""
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from jumpseat import app as jumpseat
from jumpseat import settings
from jumpseat.ui.setup_actions import real_setup_actions
from jumpseat.voice import native
from jumpseat.voice.audio import RATE, VoiceError

MODEL = "moonshine-streaming-small"
FILES = ("handy-computer/moonshine-streaming-small-gguf", "moonshine-streaming-small-Q8_0.gguf")


def test_real_parts_use_the_speech_model_saved_after_the_start(config, monkeypatch):
    downloads, loaded = [], []
    session = SimpleNamespace(
        run=lambda pcm, *, language: SimpleNamespace(text=f" Heard in {language}. "), close=lambda: None,
    )
    monkeypatch.setattr("jumpseat.voice.languages.infer_languages", lambda: ("en",))
    monkeypatch.setattr(native, "download", lambda *args: downloads.append(args))
    monkeypatch.setattr(native, "load", lambda files: loaded.append(files) or SimpleNamespace(
        session=lambda: session, close=lambda: loaded.remove(files),
    ))
    parts = jumpseat.real_parts()
    speech = settings.Speech(model=MODEL)
    settings.save(settings.Settings(speech=speech))

    assert parts.read_speech() == speech
    report, cancel = (lambda done, total: None), threading.Event()
    parts.download_speech(MODEL, report, cancel)
    assert downloads == [(FILES, report, cancel)]
    commands = parts.transcriber(speech)
    assert commands.transcribe(np.ones(RATE, np.float32)) == "Heard in en"
    assert loaded == [FILES]
    commands.close()
    assert loaded == []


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

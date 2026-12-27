import sys
from types import SimpleNamespace

import numpy as np
import pytest

from jumpseat.settings import Speech
from jumpseat.voice.audio import RATE, VoiceError
from jumpseat.voice.speech import CHUNK, LocalSpeechModel
from jumpseat.voice.vad import PAD, SpeechTrimmer


class NativeModel:
    def __init__(self, answer):
        self.events = []
        self.answer = answer

    def load(self, files):
        self.events.append(("load", files))
        return self

    def session(self):
        def run(pcm, *, language=None):
            self.events.append(("run", len(pcm), language))
            return SimpleNamespace(text=self.answer(pcm))

        return SimpleNamespace(run=run, close=lambda: self.events.append(("close session",)))

    def close(self):
        self.events.append(("close model",))


def test_nothing_to_hear_never_reaches_the_model():
    native = NativeModel(lambda pcm: "unexpected")
    model = LocalSpeechModel(loader=native.load)
    assert model.transcribe(np.zeros(0)) == model.transcribe(np.ones(100)) == ""
    assert model.transcribe(np.zeros(RATE)) == ""
    assert native.events == []


def test_long_audio_goes_through_in_pieces():
    native = NativeModel(lambda pcm: " word ")
    model = LocalSpeechModel(loader=native.load)
    assert model.transcribe(np.ones(CHUNK * 5 // 2)) == "word word word"
    sizes = [size for kind, size, *_ in native.events[2:] if kind == "run"]
    assert max(sizes) <= CHUNK and sum(sizes) == CHUNK * 5 // 2


@pytest.mark.parametrize(
    "configured, inferred, hint",
    [
        (("ja",), ("en",), "ja"),
        (("ja", "en"), ("en",), None),
        (("fi",), ("en",), None),
        (None, ("ja",), "ja"),
        ((), ("ja",), None),
    ],
)
def test_configured_file_and_language_reach_the_native_session(configured, inferred, hint):
    native = NativeModel(lambda pcm: " hello ")
    speech = Speech(model="cohere-transcribe-2.0-nano", languages=configured)
    model = LocalSpeechModel(speech, inferred_languages=inferred, loader=native.load)

    model.load()
    assert model.transcribe(np.ones(RATE)) == "hello"
    assert native.events == [
        ("load", ("handy-computer/cohere-transcribe-2.0-nano-gguf",
                  "cohere-transcribe-2.0-nano-Q8_0.gguf")),
        ("run", RATE, hint),
    ]


def test_close_releases_the_session_and_model_and_can_be_called_twice():
    native = NativeModel(lambda pcm: "hello")
    model = LocalSpeechModel(loader=native.load)
    model.load()
    model.close()
    model.close()
    assert native.events[-2:] == [("close session",), ("close model",)]
    assert model.transcribe(np.ones(RATE)) == "hello"
    assert [event[0] for event in native.events].count("load") == 2


def test_failed_warmup_releases_both_native_resources():
    def failed(_):
        raise VoiceError("warmup failed")

    native = NativeModel(failed)
    model = LocalSpeechModel(loader=native.load)
    with pytest.raises(VoiceError, match="warmup failed"):
        model.load()
    assert native.events[-2:] == [("close session",), ("close model",)]


def test_only_runtime_errors_become_messages_for_the_user(monkeypatch):
    class TranscribeError(Exception):
        pass

    def fail(pcm):
        raise error

    monkeypatch.setitem(sys.modules, "transcribe_cpp", SimpleNamespace(TranscribeError=TranscribeError))
    speech = Speech(model="moonshine-streaming-small")  # no warm-up run
    model = LocalSpeechModel(speech, loader=NativeModel(fail).load)
    error = TranscribeError("decoder failed")
    with pytest.raises(VoiceError, match="could not be transcribed.*decoder failed"):
        model.transcribe(np.ones(RATE))
    error = ZeroDivisionError("a bug")
    with pytest.raises(ZeroDivisionError):
        model.transcribe(np.ones(RATE))


def test_listen_uses_the_configured_local_model(config, monkeypatch, capsys):
    from jumpseat import cli

    config.parent.mkdir()
    config.write_text('use = "cloud"\n[speech]\nmodel = "parakeet-ultra"\nlanguages = ["fi"]\n')
    native = NativeModel(lambda pcm: "Hei")
    monkeypatch.setattr("jumpseat.voice.native.load", native.load)
    monkeypatch.setattr("jumpseat.voice.audio.read_wav", lambda _: np.ones(RATE))
    monkeypatch.setattr(SpeechTrimmer, "trim", lambda self, pcm: pcm)

    assert cli.main(["listen", "test.wav"]) == 0
    assert capsys.readouterr().out == "Hei\n"
    assert native.events == [
        ("load", ("handy-computer/parakeet-ultra-gguf", "parakeet-ultra-Q8_0.gguf")),
        ("run", RATE, "fi"),
        ("close session",),
        ("close model",),
    ]


def test_trimming_keeps_pauses_and_a_margin(monkeypatch):
    t, pcm = SpeechTrimmer(), np.arange(100_000, dtype=np.float32)
    monkeypatch.setattr(t, "segments", lambda _: [(20_000, 30_000), (50_000, 60_000)])
    cut = t.trim(pcm)
    assert cut[0] == 20_000 - PAD and cut[-1] == 60_000 + PAD - 1
    monkeypatch.setattr(t, "segments", lambda _: [])
    assert len(t.trim(pcm)) == 0

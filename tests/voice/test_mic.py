from types import SimpleNamespace

import numpy as np
import pytest

from openskydive.voice import mic
from openskydive.voice.mic import MicError, Recorder


class PortAudioError(Exception):
    pass


class FakeAudio:
    """Stands in for sounddevice."""

    PortAudioError = PortAudioError

    def __init__(self, refuses=()):
        self.refuses, self.open = refuses, 0

    def query_devices(self, kind):
        return {"default_samplerate": 48000.0}

    def InputStream(self, samplerate, callback, **_):
        if samplerate in self.refuses:
            raise PortAudioError("no")
        self.rate, self.say = samplerate, callback

        def change(by):
            self.open += by

        return SimpleNamespace(start=lambda: change(1), stop=lambda: change(-1),
                               close=lambda: None)

    def speak(self, seconds, level=0.1):
        block = np.full((self.rate // 10, 1), level, np.float32)
        for _ in range(round(seconds * 10)):
            self.say(block, len(block), None, None)


def recorder(audio, **options):
    trimmer = SimpleNamespace(trim=lambda pcm: pcm)
    return Recorder(trimmer, audio=audio, check_permission=lambda: None, **options)


def test_records_between_start_and_stop():
    audio, levels = FakeAudio(), []
    r = recorder(audio, on_level=levels.append)
    r.start()
    audio.speak(1)
    assert len(r.stop()) == 16000
    assert audio.open == 0 and len(levels) == 10 and 0 < levels[0] <= 1


def test_falls_back_to_the_rate_the_device_has():
    audio = FakeAudio(refuses=(16000,))
    r = recorder(audio)
    r.start()
    audio.speak(1)
    assert len(r.stop()) == 16000


def test_long_recordings_stop_growing_and_say_so_once():
    audio, full = FakeAudio(), []
    r = recorder(audio, max_seconds=1, on_full=lambda: full.append(True))
    r.start()
    audio.speak(3)
    assert len(r.stop()) == 16000 and full == [True]


def test_cancel_and_stop_without_start_give_nothing():
    audio = FakeAudio()
    r = recorder(audio)
    assert len(r.stop()) == 0
    r.start()
    audio.speak(1)
    r.cancel()
    assert len(r.stop()) == 0 and audio.open == 0


def test_stream_is_closed_even_when_stopping_it_fails():
    audio, closed = FakeAudio(), []
    r = recorder(audio)
    r.start()

    def unplugged():
        raise PortAudioError("gone")

    r._stream.stop, r._stream.close = unplugged, lambda: closed.append(True)
    audio.speak(1)
    assert len(r.stop()) == 16000 and closed == [True]


def test_no_microphone_is_explained():
    with pytest.raises(MicError, match="No working microphone"):
        recorder(FakeAudio(refuses=(16000, 48000))).start()


@pytest.mark.parametrize("state, words", [("denied", "System Settings"),
                                          ("unknown", "Choose Allow")])
def test_missing_permission_is_explained(monkeypatch, state, words):
    asked = []
    monkeypatch.setattr(mic, "permission", lambda: state)
    monkeypatch.setattr(mic, "request_permission", lambda: asked.append(True))
    audio = FakeAudio()
    with pytest.raises(MicError, match=words):
        Recorder(SimpleNamespace(), audio=audio).start()
    assert audio.open == 0 and bool(asked) == (state == "unknown")

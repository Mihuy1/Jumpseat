from types import SimpleNamespace

import numpy as np

from openskydive.voice.stt import CHUNK, Transcriber, as_command, split
from openskydive.voice.vad import PAD, SpeechTrimmer


def transcriber(answer):
    t = Transcriber()
    t._session = SimpleNamespace(run=lambda pcm: SimpleNamespace(text=answer(pcm)))
    return t


def test_nothing_to_hear_never_reaches_the_model():
    def fail(pcm):
        raise AssertionError

    t = transcriber(fail)
    assert t.transcribe(np.zeros(0)) == t.transcribe(np.ones(100)) == ""
    assert t.transcribe(np.zeros(16000)) == ""


def test_long_audio_goes_through_in_pieces():
    sizes = []
    t = transcriber(lambda pcm: sizes.append(len(pcm)) or " word ")
    assert t.transcribe(np.ones(CHUNK * 5 // 2)) == "word word word"
    assert max(sizes) <= CHUNK and sum(sizes) == CHUNK * 5 // 2


def test_pieces_are_cut_in_a_pause():
    pcm = np.ones(200_000, np.float32)
    pcm[85_000:90_000] = 0
    first, *_ = split(pcm, 100_000)
    assert 85_000 <= len(first) <= 90_000


def test_final_full_stop_is_dropped():
    assert as_command("Open Safari. ") == "Open Safari"
    assert as_command("Is it on?") == "Is it on?"
    assert as_command("Wait...") == "Wait..."


def test_trimming_keeps_pauses_and_a_margin(monkeypatch):
    t, pcm = SpeechTrimmer(), np.arange(100_000, dtype=np.float32)
    monkeypatch.setattr(t, "segments", lambda _: [(20_000, 30_000), (50_000, 60_000)])
    cut = t.trim(pcm)
    assert cut[0] == 20_000 - PAD and cut[-1] == 60_000 + PAD - 1
    monkeypatch.setattr(t, "segments", lambda _: [])
    assert len(t.trim(pcm)) == 0

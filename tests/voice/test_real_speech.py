"""The real speech model on synthetic voices. Off by default: it needs macOS and 1 GB.

    JUMPSEAT_REAL_SPEECH=1 uv run pytest tests/voice/test_real_speech.py
"""
import os
import re
import subprocess

import numpy as np
import pytest

from jumpseat.voice.audio import read_wav
from jumpseat.voice.speech import LocalSpeechModel
from jumpseat.voice.vad import SpeechTrimmer

pytestmark = pytest.mark.skipif(not os.environ.get("JUMPSEAT_REAL_SPEECH"),
                                reason="set JUMPSEAT_REAL_SPEECH=1")


@pytest.fixture(scope="module")
def hear():
    trimmer, model = SpeechTrimmer(), LocalSpeechModel()
    yield lambda pcm: model.transcribe(trimmer.trim(pcm))
    model.close()


@pytest.mark.parametrize("voice", ["Samantha", "Daniel"])
@pytest.mark.parametrize("text", ["stop", "open safari", "scroll down", "type hello world"])
def test_commands(hear, tmp_path, voice, text):
    path = tmp_path / "said.wav"
    subprocess.run(["say", "-v", voice, "-o", str(path), "--data-format=LEI16@16000", text],
                   check=True)
    assert re.sub(r"[^a-z ]", "", hear(read_wav(path)).lower()) == text


def test_silence_and_noise_are_not_words(hear):
    noise = np.random.default_rng(0).normal(0, 0.05, 48000).astype(np.float32)
    assert hear(np.zeros(48000, np.float32)) == hear(noise) == ""

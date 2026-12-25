import wave

import numpy as np

from openskydive.voice.audio import RATE, read_wav


def tone(rate, seconds=0.5, hz=440):
    return 0.5 * np.sin(2 * np.pi * hz * np.arange(int(rate * seconds)) / rate)


def write(path, pcm, rate, width, channels=1):
    if width == 1:
        raw = (pcm * 127 + 128).astype(np.uint8).tobytes()
    else:
        ints = (pcm * (2 ** (8 * width - 1) - 1)).astype("<i4")
        raw = ints.view(np.uint8).reshape(-1, 4)[:, :width].tobytes()
    with wave.open(str(path), "wb") as f:
        f.setparams((channels, width, rate, 0, "NONE", ""))
        f.writeframes(raw)


def test_stereo_at_another_rate(tmp_path):
    write(tmp_path / "a.wav", np.repeat(tone(48000), 2), 48000, 2, channels=2)
    pcm = read_wav(tmp_path / "a.wav")
    assert pcm.dtype == np.float32
    assert np.allclose(pcm, tone(RATE), atol=0.02)

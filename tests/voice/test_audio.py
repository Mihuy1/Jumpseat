import wave

import numpy as np
import pytest

from openskydive.voice.audio import RATE, VoiceError, read_wav, resample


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


@pytest.mark.parametrize("width", [1, 2, 3, 4])
def test_every_sample_width_reads_the_same(tmp_path, width):
    write(tmp_path / "a.wav", tone(RATE), RATE, width)
    assert np.allclose(read_wav(tmp_path / "a.wav"), tone(RATE), atol=0.02)


def test_stereo_at_another_rate(tmp_path):
    write(tmp_path / "a.wav", np.repeat(tone(48000), 2), 48000, 2, channels=2)
    pcm = read_wav(tmp_path / "a.wav")
    assert pcm.dtype == np.float32
    assert np.allclose(pcm, tone(RATE), atol=0.02)


def test_resampling_drops_what_16_khz_cannot_hold():
    assert np.abs(resample(tone(48000, hz=12000), 48000)).max() < 0.01


def test_unreadable_files_say_what_to_do(tmp_path):
    with pytest.raises(VoiceError, match="no file"):
        read_wav(tmp_path / "missing.wav")
    (tmp_path / "text.wav").write_text("hello")
    with pytest.raises(VoiceError, match="afconvert"):
        read_wav(tmp_path / "text.wav")
    (tmp_path / "empty.wav").touch()
    with pytest.raises(VoiceError, match="empty file"):
        read_wav(tmp_path / "empty.wav")

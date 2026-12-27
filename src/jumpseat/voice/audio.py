"""Plain audio helpers: everything downstream wants float32 mono at 16 kHz."""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

RATE = 16_000
MIN_SAMPLES = RATE // 10


class VoiceError(Exception):
    """Something about audio or speech went wrong. The message is written for the user."""


def empty() -> np.ndarray:
    return np.zeros(0, np.float32)


def resample(pcm: np.ndarray, rate: int) -> np.ndarray:
    """Any rate to 16 kHz, band-limited by cutting the spectrum."""
    if rate == RATE or not len(pcm):
        return pcm.astype(np.float32, copy=False)
    size = max(1, round(len(pcm) * RATE / rate))
    spectrum = np.fft.rfft(pcm)
    kept = np.zeros(size // 2 + 1, spectrum.dtype)
    shared = min(len(kept), len(spectrum))
    kept[:shared] = spectrum[:shared]
    return (np.fft.irfft(kept, size) * (size / len(pcm))).astype(np.float32)


def read_wav(path: str | Path) -> np.ndarray:
    path = Path(path).expanduser()
    if not path.is_file():
        raise VoiceError(f"There is no file at {path}.")
    try:
        with wave.open(str(path)) as f:
            rate, channels, width = f.getframerate(), f.getnchannels(), f.getsampwidth()
            raw = f.readframes(f.getnframes())
    except (wave.Error, EOFError) as error:
        raise VoiceError(
            f"{path.name} is not a WAV file Jumpseat can read ({str(error) or 'empty file'}). "
            f"Convert it with: afconvert -f WAVE -d LEI16@16000 -c 1 {path.name} converted.wav"
        ) from error
    raw = raw[: len(raw) // (width * channels) * width * channels]
    if width == 1:  # 8-bit WAV is the only unsigned one
        pcm = (np.frombuffer(raw, np.uint8).astype(np.float32) - 128) / 128
    elif width == 3:
        padded = np.zeros((len(raw) // 3, 4), np.uint8)
        padded[:, 1:] = np.frombuffer(raw, np.uint8).reshape(-1, 3)
        pcm = padded.view("<i4")[:, 0].astype(np.float32) / 2**31
    else:
        pcm = np.frombuffer(raw, f"<i{width}").astype(np.float32) / 2 ** (8 * width - 1)
    return resample(pcm.reshape(-1, channels).mean(axis=1), rate)

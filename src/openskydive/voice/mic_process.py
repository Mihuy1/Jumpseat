"""Stands in for the `sounddevice` module, as far as `Recorder` uses it, but keeps the microphone in
another process (see `mic_helper.py`), which is replaced when it hangs."""
from __future__ import annotations

import json
import logging
import struct
import subprocess
import sys
import threading
from collections.abc import Callable
from queue import Empty, SimpleQueue
from typing import Any, BinaryIO

import numpy as np

log = logging.getLogger(__name__)

OPEN = 5.0  # seconds; waking a Bluetooth headset takes a while
CLOSE = 1.0  # normally 0.1


class MicProcess:
    class PortAudioError(Exception):
        pass

    def __init__(self, command: list[str] | None = None) -> None:
        self._command = command or [sys.executable, "-m", "openskydive.voice.mic_helper"]
        self._process: subprocess.Popen | None = None
        self._answers: SimpleQueue[tuple[bytes, bytes]] = SimpleQueue()
        self._callback: Callable[..., None] | None = None
        self._ensure()  # now, so that the first recording doesn't have to wait for it

    def InputStream(self, *, samplerate: int, channels: int, dtype: str,
                    callback: Callable[..., None]) -> _Stream:
        assert (channels, dtype) == (1, "float32")
        return _Stream(self, samplerate, callback)

    def query_devices(self, kind: str) -> dict[str, Any]:
        return {"default_samplerate": float(self.ask("rate", OPEN))}

    def ask(self, what: str, patience: float, **details: Any) -> str:
        """PortAudioError when it doesn't work or takes too long. After the latter, a new process is
        ready for the next time."""
        process = self._ensure()
        try:
            process.stdin.write(json.dumps({"do": what, **details}).encode() + b"\n")
            process.stdin.flush()
            kind, data = self._answers.get(timeout=patience)
        except (Empty, OSError):
            log.warning("The microphone hung at %r and was restarted", what)
            self.close()
            self._ensure()
            raise self.PortAudioError("The microphone did not answer.") from None
        if kind != b"k":
            raise self.PortAudioError(data.decode())
        return data.decode()

    def close(self) -> None:
        process, self._process = self._process, None
        if process is not None:
            process.kill()
            process.wait()
            process.stdin.close()

    def _ensure(self) -> subprocess.Popen:
        if self._process is None or self._process.poll() is not None:
            self.close()
            self._answers = SimpleQueue()
            self._process = subprocess.Popen(self._command, stdin=subprocess.PIPE,
                                             stdout=subprocess.PIPE, bufsize=0)
            threading.Thread(target=self._read, args=(self._process, self._answers), daemon=True,
                             name="microphone").start()
        return self._process

    def _read(self, process: subprocess.Popen, answers: SimpleQueue) -> None:
        with process.stdout as pipe:
            while head := _exactly(pipe, 5):
                data = _exactly(pipe, struct.unpack("<I", head[1:])[0])
                if head[:1] != b"a":
                    answers.put((head[:1], data))
                elif process is self._process and (callback := self._callback):
                    block = np.frombuffer(data, np.float32).reshape(-1, 1)
                    callback(block, len(block), None, None)
        answers.put((b"e", b"The microphone process ended."))


class _Stream:
    def __init__(self, mic: MicProcess, rate: int, callback: Callable[..., None]) -> None:
        self._mic, self._rate, self._callback = mic, rate, callback

    def start(self) -> None:
        self._mic._callback = self._callback
        self._mic.ask("start", OPEN, rate=self._rate)

    def stop(self) -> None:
        """What was recorded has arrived by now, also when this fails."""
        try:
            self._mic.ask("stop", CLOSE)
        finally:
            self._mic._callback = None

    def close(self) -> None:
        self._mic._callback = None


def _exactly(pipe: BinaryIO, size: int) -> bytes:
    """Nothing when the process has ended."""
    data = b""
    while len(data) < size:
        if not (more := pipe.read(size - len(data))):
            return b""
        data += more
    return data

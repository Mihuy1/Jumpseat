"""The microphone in a process of its own: python -m openskydive.voice.mic_helper

Turning the microphone off sometimes never returns (seen on macOS 27: AudioOutputUnitStop hung after
twelve good recordings). Nothing in the same process can recover from that; another process can be
killed. Only started by `mic_process.py`.

In, one JSON object per line: {"do": "start", "rate": 16000}, {"do": "stop"}, {"do": "rate"}.
Out: a kind (1 byte), a length (4 bytes, little endian) and that many bytes. The kinds are a: audio
(float32), k: done, with the answer if there is one, e: it didn't work, with the reason."""
from __future__ import annotations

import json
import os
import struct
import sys
import threading
from queue import SimpleQueue
from typing import Any


def main(audio: Any = None) -> None:
    out = os.fdopen(os.dup(1), "wb", buffering=0)
    os.dup2(2, 1)  # whatever a library prints must not end up between the messages
    commands: SimpleQueue[dict] = SimpleQueue()
    messages: SimpleQueue[tuple[bytes, bytes]] = SimpleQueue()

    def listen() -> None:
        for line in sys.stdin:
            commands.put(json.loads(line))
        os._exit(0)  # the app is gone; the microphone may not stay on, even if turning it off hangs

    def tell() -> None:
        while True:
            kind, data = messages.get()
            try:
                out.write(kind + struct.pack("<I", len(data)) + data)
            except OSError:
                os._exit(0)

    for job in (listen, tell):
        threading.Thread(target=job, daemon=True).start()
    if audio is None:
        try:
            import sounddevice as audio
        except OSError as error:
            messages.put((b"e", f"The audio system could not be opened ({error}).".encode()))
            commands.get()
            return
    stream = None
    while True:
        command = commands.get()
        answer = b""
        try:
            if command["do"] == "start":
                stream = audio.RawInputStream(
                    samplerate=command["rate"], channels=1, dtype="float32",
                    callback=lambda block, *_: messages.put((b"a", bytes(block))))
                stream.start()
            elif command["do"] == "stop" and stream is not None:
                old, stream = stream, None
                old.stop()
                old.close()
            elif command["do"] == "rate":
                answer = str(int(audio.query_devices(kind="input")["default_samplerate"])).encode()
        except (audio.PortAudioError, ValueError) as error:
            messages.put((b"e", str(error).encode()))
        else:
            messages.put((b"k", answer))


if __name__ == "__main__":
    main()

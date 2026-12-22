"""The microphone's own process, with a made-up audio module: no real microphone is opened."""
import sys
import textwrap
import time

import numpy as np
import pytest

from openskydive.voice.mic import MicError, Recorder
from openskydive.voice.mic_process import MicProcess

FAKE = textwrap.dedent("""
    import array, threading, time
    from openskydive.voice import mic_helper

    class Audio:
        class PortAudioError(Exception):
            pass

        def query_devices(self, kind):
            return {"default_samplerate": 48000.0}

        class RawInputStream:
            def __init__(self, samplerate, channels, dtype, callback):
                self.rate, self.callback, self.on = samplerate, callback, True

            def start(self):
                print("noise from a library")
                if REFUSES and (self.rate == 16000 or REFUSES == "all"):
                    raise Audio.PortAudioError("refused")
                self.callback(array.array("f", [0.5] * 1600).tobytes(), 1600, None, None)

            def stop(self):
                self.callback(array.array("f", [0.25] * 1600).tobytes(), 1600, None, None)
                if HANGS:
                    time.sleep(60)

            def close(self):
                pass

    mic_helper.main(Audio())
""")


class Whole:
    def trim(self, pcm):
        return pcm


@pytest.fixture
def make():
    made = []

    def make(refuses=None, hangs=False):
        code = f"REFUSES, HANGS = {refuses!r}, {hangs}\n{FAKE}"
        made.append(MicProcess([sys.executable, "-c", code]))
        return made[-1], Recorder(Whole(), audio=made[-1], check_permission=lambda: None)

    yield make
    for mic in made:
        mic.close()


def test_records_again_and_again_in_one_process(make):
    mic, recorder = make()
    process = mic._process
    for _ in range(3):
        recorder.start()
        pcm = recorder.stop()
        assert len(pcm) == 3200 and np.allclose(pcm[[0, -1]], [0.5, 0.25])
    assert mic._process is process


def test_a_microphone_that_never_turns_off_costs_nothing_that_was_said(make):
    mic, recorder = make(hangs=True)
    for _ in range(2):
        process = mic._process
        recorder.start()
        began = time.monotonic()
        assert len(recorder.stop()) == 3200
        assert time.monotonic() - began < 2
        assert process.poll() is not None and mic._process.poll() is None


def test_a_dead_process_is_replaced(make):
    mic, recorder = make()
    mic._process.kill()
    mic._process.wait()
    recorder.start()
    assert len(recorder.stop()) == 3200


def test_another_rate_when_16_khz_is_refused(make):
    recorder = make(refuses="16000")[1]
    recorder.start()
    assert 1000 < len(recorder.stop()) < 1200  # 3200 at 48 kHz


def test_no_microphone(make):
    with pytest.raises(MicError, match="No working microphone"):
        make(refuses="all")[1].start()


def test_ends_when_the_app_does(make):
    process = make(hangs=True)[0]._process
    process.stdin.close()
    assert process.wait(5) == 0

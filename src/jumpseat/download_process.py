"""A download in a process of its own, so that it can be stopped without touching any other.

Hugging Face's Xet transfer ignores what a progress callback raises, and can only be
interrupted together with every other transfer in its process."""
from __future__ import annotations

import contextlib
import multiprocessing
import os
import signal
import sys
import threading
from collections.abc import Callable
from multiprocessing.connection import Connection
from typing import Any


class Cancelled(Exception):
    """The download was cancelled, and its process is gone."""


class Ended(Exception):
    """The process ended without a result."""


def run[Result](
    target: Callable[..., Result], *args: Any, cancel: threading.Event,
    on_progress: Callable[[Any], None],
) -> Result:
    """What `target(report, *args)` returns in a spawned process.

    `report(value)` there calls `on_progress(value)` here. Setting `cancel` stops the process and
    raises Cancelled. `target` has to catch its own errors: the traceback of one that got out
    would print its message, which can hold a signed download address."""
    if cancel.is_set():
        raise Cancelled
    context = multiprocessing.get_context("spawn")
    receive, send = context.Pipe(duplex=False)
    process = context.Process(target=_run, args=(target, args, send), daemon=True)
    finished = False
    with receive, send:
        process.start()
        send.close()
        try:
            while not cancel.is_set():
                if not receive.poll(0.05):
                    continue
                try:
                    finished, value = receive.recv()
                except EOFError:
                    raise Ended from None
                if finished:
                    return value
                on_progress(value)
            raise Cancelled
        finally:
            grace = 1.0
            if not finished:
                if sys.platform == "win32":
                    grace = 0  # there is no Ctrl-C to send it, so it is killed at once
                else:  # lets Hugging Face stop the transfer and remove the partial file
                    with contextlib.suppress(ProcessLookupError):
                        os.kill(process.pid, signal.SIGINT)
            process.join(grace)
            if process.is_alive():
                process.kill()
                process.join()
            process.close()


def _run(target: Callable[..., Any], args: tuple[Any, ...], send: Connection) -> None:
    # A parent started in the background can pass on an ignored SIGINT, which is how `run` cancels.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    with send:
        try:
            send.send((True, target(lambda value: send.send((False, value)), *args)))
        except KeyboardInterrupt:
            return

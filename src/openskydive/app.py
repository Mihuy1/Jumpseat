"""Puts the real parts together and runs the floating app."""
from __future__ import annotations

import os
import signal
import socket
import sys
from typing import Any

from .ui.controller import Controller, Parts
from .ui.terminal import UserError


def make_desktop() -> Any:
    if sys.platform == "darwin":
        from .desktop.macos import MacDesktop

        return MacDesktop()
    raise UserError("OpenSkydive only works on macOS so far.")


def make_agent(desktop: Any, url: str, on_event: Any, confirm: Any, mode: str = "some",
               dry_run: bool = False) -> Any:
    from .agent.loop import Agent
    from .model.client import Model

    return Agent(desktop, Model(url), on_event=on_event, confirm=confirm, mode=mode,
                 dry_run=dry_run)


def make_server() -> Any:
    from .model.server import ModelServer

    return ModelServer()


def make_watcher(on_ptt: Any, on_takeover: Any) -> Any:
    from .desktop.hotkeys import InputWatcher

    return InputWatcher(on_ptt, on_takeover)


class SpokenCommands:
    """The transcriber, with the final full stop removed."""

    def __init__(self) -> None:
        from .voice.stt import Transcriber

        self._transcriber = Transcriber()

    def load(self) -> None:
        self._transcriber.load()

    def transcribe(self, pcm: Any) -> str:
        from .voice.stt import as_command

        return as_command(self._transcriber.transcribe(pcm))


def make_recorder(on_level: Any, on_full: Any) -> Any:
    from .voice.mic import Recorder
    from .voice.mic_process import MicProcess
    from .voice.vad import SpeechTrimmer

    trimmer = SpeechTrimmer()
    trimmer.load()
    return Recorder(trimmer, on_level=on_level, on_full=on_full, audio=MicProcess())


def loading_text() -> str:
    from .ui.doctor import missing_model_files

    if missing_model_files():
        return "Downloading the model, only this once"
    return "Starting the model"


def permission_problem() -> str:
    from .ui.doctor import check_permissions

    missing = [c for c in check_permissions() if not c.ok and c.required]
    return missing[0].fix if missing else ""


def real_parts(dry_run: bool = False) -> Parts:
    def agent(desktop: Any, url: str, on_event: Any, confirm: Any, mode: str) -> Any:
        return make_agent(desktop, url, on_event, confirm, mode, dry_run)

    return Parts(make_desktop, make_server, agent, SpokenCommands, make_recorder, make_watcher,
                 loading_text, permission_problem)


def run(parts: Parts | None = None, dry_run: bool = False) -> int:
    from .ui import native, single

    lock = single.acquire()
    if lock is None:
        print("OpenSkydive is already running.", file=sys.stderr)
        return 1
    native.before_app()
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtWidgets import QApplication

    app = QApplication(sys.argv[:1])
    native.after_app()
    app.setApplicationName("OpenSkydive")
    app.setQuitOnLastWindowClosed(False)
    app.styleHints().setTabFocusBehavior(Qt.TabFocusBehavior.TabFocusAllControls)

    controller = Controller(parts or real_parts(dry_run))
    panel, ring = connect(controller, QSettings("OpenSkydive", "OpenSkydive"))
    panel.quit_clicked.connect(app.quit)
    notifier = quit_on_signals(app)

    panel.render_state(controller.state)
    panel.show()
    controller.load()
    try:
        code = app.exec()
    finally:
        panel.hide()
        ring.clear()
        clean = controller.shut_down()
        lock.unlock()
        signal.set_wakeup_fd(-1)  # before the socket it points at is closed
        del notifier
    if not clean:
        # A thread is stuck in native code; the server is already stopped, so just leave.
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(code)
    return code


def connect(controller: Controller, settings: Any = None) -> tuple[Any, Any]:
    from .ui.panel import Panel
    from .ui.ring import Ring

    panel, ring = Panel(settings), Ring()
    controller.state_changed.connect(panel.render_state)
    controller.level_changed.connect(panel.indicator.set_level)
    controller.highlight.connect(panel.avoid)
    controller.highlight.connect(ring.point_at)
    controller.highlight_cleared.connect(ring.clear)
    controller.highlight_cleared.connect(panel.go_home)
    controller.focus_answers.connect(panel.focus_answers)
    panel.stop_clicked.connect(controller.stop_clicked)
    panel.answered.connect(controller.answer)
    panel.submitted.connect(controller.request)
    panel.typing_requested.connect(controller.open_typing)
    panel.typing_closed.connect(controller.close_typing)
    panel.retry_clicked.connect(controller.load)
    panel.approval_clicked.connect(controller.switch_approval)
    return panel, ring


def quit_on_signals(app: Any) -> Any:
    """Ctrl-C and `kill` end the app cleanly. Python only runs signal handlers between bytecodes,
    which an idle Qt loop never reaches, so the signal is turned into socket data Qt waits for."""
    from PySide6.QtCore import QSocketNotifier

    receiver, sender = socket.socketpair()
    receiver.setblocking(False)
    sender.setblocking(False)
    signal.set_wakeup_fd(sender.fileno())
    for name in ("SIGINT", "SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: None)
    notifier = QSocketNotifier(receiver.fileno(), QSocketNotifier.Type.Read)
    notifier.sockets = receiver, sender  # closed when the notifier goes
    notifier.activated.connect(app.quit)
    return notifier

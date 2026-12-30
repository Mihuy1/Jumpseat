"""Puts the real parts together and runs the floating app."""
from __future__ import annotations

import os
import signal
import socket
import sys
import threading
from dataclasses import replace
from typing import Any

from .never import Never
from .settings import Settings, SettingsError, Speech
from .settings import load as load_settings
from .settings import path as settings_path
from .settings import read_existing as read_existing_settings
from .settings import save as save_settings
from .ui.controller import Controller, Parts
from .ui.terminal import UserError


def make_desktop() -> Any:
    if sys.platform == "darwin":
        from .desktop.macos import MacDesktop

        return MacDesktop()
    raise UserError("Jumpseat only works on macOS so far.")


def make_agent(desktop: Any, model: Any, on_event: Any, confirm: Any, mode: str = "some",
               dry_run: bool = False, *, never: Never, memory: Any = None, draws: bool = False,
               host: str | None = None, screen_list: str = "plain") -> Any:
    from .agent.loop import Agent

    return Agent(desktop, model, on_event=on_event, confirm=confirm, mode=mode,
                 dry_run=dry_run, never=never, memory=memory, draws=draws, host=host, screen_list=screen_list)


class ChosenModel:
    """The model the settings name. They are read at every try, and so is the key, so that trying
    again is enough after a correction. A ModelServer exists only for the local model."""

    def __init__(self) -> None:
        self._server: Any = None
        self._server_files: Any = None
        self._settings: Settings | None = None
        self._settings_lock = threading.Lock()

    @property
    def never(self) -> Never:
        """What the user blocked, from the same reading of the settings as the model."""
        if self._settings is None:
            raise RuntimeError("the settings have not been read yet")
        return self._settings.never

    @property
    def host(self) -> str:
        """Of the cloud service the settings name, "" for the model on this Mac. Known before it is ready."""
        settings = self._settings
        return settings.cloud.host if settings and settings.use == "cloud" else ""

    @property
    def screen_list(self) -> str:
        return self._settings.screen_list if self._settings else Settings().screen_list

    @property
    def remember_seconds(self) -> int:
        return self._settings.remember_seconds if self._settings else Settings().remember_seconds

    @property
    def remember_requests(self) -> int:
        return self._settings.remember_requests if self._settings else Settings().remember_requests

    @property
    def remember_minutes(self) -> int:
        return self._settings.remember_minutes if self._settings else Settings().remember_minutes

    def reload_never(self) -> Never:
        """Re-reads `[never]` from settings so Blocked edits apply live without restarting."""
        with self._settings_lock:
            updated = load_settings()
            if self._settings is None:
                self._settings = updated
            else:
                self._settings = replace(
                    self._settings,
                    never=updated.never,
                    remember_seconds=updated.remember_seconds,
                    remember_requests=updated.remember_requests,
                    remember_minutes=updated.remember_minutes,
                )
            return self._settings.never

    def reload_memory(self) -> None:
        """Re-reads Memory settings so slider edits apply from the next Request without restarting."""
        with self._settings_lock:
            updated = load_settings()
            if self._settings is None:
                self._settings = updated
            else:
                self._settings = replace(
                    self._settings,
                    remember_seconds=updated.remember_seconds,
                    remember_requests=updated.remember_requests,
                    remember_minutes=updated.remember_minutes,
                )

    def start(self) -> Any:
        from .model.client import Model

        # Publish this snapshot before allowing a newer Blocked edit through. Never
        # hold the lock over a Keychain call, download or server startup.
        with self._settings_lock:
            settings = self._settings = load_settings()
        if settings.use == "cloud":
            if self._server is not None:
                self._server.stop()
                self._server = None
                self._server_files = None
            return Model.open_cloud(settings.cloud)
        from .model import server

        env_override = bool(
            os.environ.get("JUMPSEAT_MODEL_REPO") or os.environ.get("JUMPSEAT_MODEL")
        )
        wanted = server.configured_model_files(settings.local.model)
        if self._server is not None and self._server_files != wanted:
            self._server.stop()
            self._server = None
            self._server_files = None
        if self._server is None:
            if env_override or settings.local.model == "4b":
                self._server = server.ModelServer()
            else:
                self._server = server.ModelServer(settings.local.model)
            self._server_files = wanted
        return Model(self._server.start())

    def stop(self) -> None:
        if self._server is not None:
            self._server.stop()
            self._server = None
            self._server_files = None


def make_watcher(on_ptt: Any, on_takeover: Any, on_return: Any = None) -> Any:
    from .desktop.hotkeys import InputWatcher

    return InputWatcher(on_ptt, on_takeover, on_return)


class SpokenCommands:
    """Speech model output with the final full stop removed."""

    def __init__(
        self, inferred_languages: tuple[str, ...] | None = None, *, speech: Speech | None = None,
    ) -> None:
        from .voice.speech import open_speech_model

        self._speech_model = open_speech_model(
            speech if speech is not None else read_existing_settings().speech,
            inferred_languages=inferred_languages,
        )

    def load(self) -> None:
        self._speech_model.load()

    def transcribe(self, pcm: Any) -> str:
        from .voice.speech import as_command

        return as_command(self._speech_model.transcribe(pcm))

    def close(self) -> None:
        self._speech_model.close()


def make_recorder(on_level: Any, on_full: Any) -> Any:
    from .voice.mic import Recorder
    from .voice.mic_process import MicProcess
    from .voice.vad import SpeechTrimmer

    trimmer = SpeechTrimmer()
    trimmer.load()
    return Recorder(trimmer, on_level=on_level, on_full=on_full, audio=MicProcess())


def loading_text() -> str:
    from .ui.doctor import missing_model_files

    try:
        if load_settings().use == "cloud":
            return "Getting ready"
    except SettingsError:  # starting will say it
        return "Getting ready"
    if missing_model_files():
        return "Downloading the model, only this once"
    return "Starting the model"


def permission_problem() -> str:
    from .ui.doctor import check_permissions

    missing = [c for c in check_permissions() if not c.ok and c.required]
    return missing[0].fix if missing else ""


def real_parts(dry_run: bool = False) -> Parts:
    from .agent.memory import Memory
    from .ui.setup_actions import download_speech_model
    from .voice.languages import infer_languages

    chosen, memory = ChosenModel(), Memory()  # here, because every request gets a new agent
    languages = infer_languages()

    def agent(desktop: Any, model: Any, on_event: Any, confirm: Any, mode: str) -> Any:
        memory.seconds = chosen.remember_seconds
        memory.places = chosen.remember_requests
        memory.known = chosen.remember_minutes * 60
        return make_agent(desktop, model, on_event, confirm, mode, dry_run, never=chosen.never,
                          memory=memory, draws=bool(getattr(model, "host", "")),  # only tried with cloud models
                          screen_list=chosen.screen_list)

    def instant(desktop: Any, on_event: Any, confirm: Any, mode: str) -> Any:
        """An agent without a planning model, for while there is none. The settings are read here,
        as the model may not have got that far."""
        never = chosen.reload_never()
        memory.seconds = chosen.remember_seconds
        memory.places = chosen.remember_requests
        memory.known = chosen.remember_minutes * 60
        return make_agent(desktop, None, on_event, confirm, mode, dry_run, never=never,
                          memory=memory, host=chosen.host, screen_list=chosen.screen_list)

    return Parts(make_desktop, lambda: chosen, agent, lambda speech: SpokenCommands(languages, speech=speech),
                 make_recorder, make_watcher, loading_text, permission_problem,
                 read_speech=lambda: read_existing_settings().speech, download_speech=download_speech_model,
                 instant=instant)


def run(parts: Parts | None = None, dry_run: bool = False, *,
        setup_actions: Any = None) -> int:
    from .ui import native, single

    lock = single.acquire()
    if lock is None:
        print("Jumpseat is already running.", file=sys.stderr)
        return 1
    native.before_app()
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtWidgets import QApplication

    from .ui import theme
    from .ui.menu import Menu, tray
    from .ui.onboarding import OnboardingWindow
    from .ui.settings_window import SettingsWindow
    from .ui.setup_actions import real_setup_actions

    app = QApplication(sys.argv[:1])
    app.setApplicationName("Jumpseat")
    app.setApplicationDisplayName("Jumpseat")
    app.setWindowIcon(theme.app_icon())
    native.after_app()
    app.setQuitOnLastWindowClosed(False)
    app.styleHints().setTabFocusBehavior(Qt.TabFocusBehavior.TabFocusAllControls)

    def _read_approve() -> str | None:
        try:
            return read_existing_settings().approve
        except SettingsError:
            return None

    def _save_approve(mode: str) -> str:
        try:
            current = read_existing_settings()
            save_settings(replace(current, approve=mode))
            return ""
        except SettingsError as error:
            return str(error)

    actions = setup_actions if setup_actions is not None else real_setup_actions()
    controller = Controller(
        parts or real_parts(dry_run),
        read_approve=_read_approve,
        save_approve=_save_approve,
    )
    settings_window: SettingsWindow | None = None
    onboarding_window: OnboardingWindow | None = None

    def on_rerun_finished(_updated: Settings) -> None:
        controller.reload_settings()
        if settings_window is not None:
            settings_window.reload_from_disk()

    def open_onboarding_rerun() -> None:
        nonlocal onboarding_window
        if onboarding_window is None or onboarding_window.first_run:
            onboarding_window = OnboardingWindow(
                actions,
                first_run=False,
                on_finished=on_rerun_finished,
                on_speech_download=controller.adopt_speech_download,
                app_speech_download=lambda: controller.speech_download,
            )
            native.show_interactive(onboarding_window)
        else:
            onboarding_window.present()

    def open_settings() -> None:
        nonlocal settings_window
        if onboarding_window is not None and onboarding_window.first_run and onboarding_window.isVisible():
            native.show_interactive(onboarding_window)
            return
        if settings_window is None:
            settings_window = SettingsWindow(
                actions,
                on_applied=controller.reload_settings,
                on_never_changed=controller.reload_never,
                on_memory_changed=controller.reload_memory,
                current_approve=lambda: controller.approve,
                approve_unsaved=lambda: controller.approve_unsaved,
                on_approve_changed=lambda mode: controller.set_approval(mode, persist=False),
                on_run_setup=open_onboarding_rerun,
                on_speech_download=controller.adopt_speech_download,
                app_speech_download=lambda: controller.speech_download,
                resume_speech=controller.resume_speech,
            )
            controller.approval_changed.connect(
                lambda: settings_window is not None
                and settings_window.sync_approve(controller.approve)
            )
            controller.approval_save_failed.connect(
                lambda err: settings_window is not None
                and settings_window.show_approve_error(err)
            )
            native.show_interactive(settings_window)
        else:
            settings_window.present()

    panel, pointer, drawing = connect(controller, QSettings("Jumpseat", "Jumpseat"),
                                      open_settings=open_settings)

    def make_menu() -> Menu:
        return Menu(controller, app.quit, open_settings=open_settings,
                    open_log=actions.open_log, open_logs_folder=actions.open_logs)

    panel.menu = make_menu()
    panel.addAction(panel.menu.settings)
    # A menu of its own for the icon, as macOS turns that one into a native menu.
    icon_menu = make_menu()
    icon = None

    def start_app(_updated: Settings | None = None) -> None:
        nonlocal icon
        icon = tray(icon_menu)
        controller.load()

    notifier = quit_on_signals(app)

    if os.path.lexists(settings_path()):
        start_app()
    else:
        onboarding_window = OnboardingWindow(
            actions,
            first_run=True,
            on_finished=start_app,
            on_cancelled=app.quit,
            on_speech_download=controller.adopt_speech_download,
        )
        native.show_interactive(onboarding_window)

    try:
        code = app.exec()
    finally:
        if onboarding_window is not None:
            onboarding_window.dismiss_silently()
        if settings_window is not None:
            settings_window.close()
            settings_window.speech_form.discard_download()
        panel.hide()
        if icon is not None:
            icon.hide()
        pointer.clear(instant=True)
        drawing.close()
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


def connect(controller: Controller, settings: Any = None, *,
            open_settings: Any = None) -> tuple[Any, Any, Any]:
    from .ui.drawing import Drawings
    from .ui.panel import Panel
    from .ui.pointer import AssistantPointer

    panel, pointer, drawing = Panel(settings), AssistantPointer(), Drawings()
    controller.state_changed.connect(panel.render_state)
    controller.level_changed.connect(panel.pill.set_level)
    controller.highlight.connect(panel.avoid)
    controller.highlight_cleared.connect(panel.go_home)
    controller.pointer_moved.connect(pointer.point_at)
    controller.pointer_dimmed.connect(pointer.set_dimmed)
    controller.pointer_finished.connect(pointer.finish)
    controller.pointer_cleared.connect(pointer.clear)
    controller.draw.connect(lambda made: drawing.show(made, controller.desktop))
    controller.draw.connect(lambda made: panel.avoid(*drawing.covers))
    controller.drawing_cleared.connect(drawing.clear)
    drawing.cleared.connect(lambda why: panel.go_home())
    controller.focus_answers.connect(panel.focus_answers)
    panel.stop_clicked.connect(controller.stop_clicked)
    panel.answered.connect(controller.answer)
    panel.submitted.connect(controller.request)
    panel.typing_requested.connect(controller.open_typing)
    panel.close_clicked.connect(controller.close)
    panel.retry_clicked.connect(controller.load)
    panel.speech_retry_clicked.connect(controller.retry_speech)
    if open_settings is not None:
        panel.settings_requested.connect(open_settings)
    controller.being_read = panel.under_mouse
    return panel, pointer, drawing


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

"""Connects voice, agent, watcher and panel. Lives on the Qt main thread.

Other threads only emit the underscore signals, with one exception: `_on_takeover` sets stop tokens
directly on the watcher thread, so stopping and pausing never wait for the UI. `_on_return` runs there
too, and only reads.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

from PySide6.QtCore import QObject, QRectF, QTimer, Signal, Slot

from ..desktop.base import ask_after_request
from ..diagnostics import redacted
from ..never import Never
from ..settings import SettingsError, Speech
from ..types import Event, Outcome, Stopped, StopToken
from ..voice.audio import VoiceError
from ..voice.download import SpeechDownload
from . import state as states
from .confirmation import Confirmation
from .precapture import Precapture, Reading
from .state import RESULTS, Mode, PanelState
from .takeover import PAUSE, STOP, TakeoverGate
from .worker import Worker

log = logging.getLogger(__name__)

TAP = 0.25  # seconds; a shorter press of the talk key is a tap, not speech
DOUBLE_TAP = 0.45
HIGHLIGHT_PAUSE = 0.25  # time for the user to see the Assistant pointer, once the UI has shown it
INSTANT_PAUSE = 0.05  # for an Instant Action, or the next of a group, only the screen is waited for, to show the moved panel
CLEAR_TIMEOUT = 3.0  # the longest wait for the UI to move the panel off a target
NOT_CLEAR = "I stopped because I couldn’t check in time that my panel was out of the way."
POINT_SIZE = 36  # target box around a bare point


@dataclass(frozen=True)
class Parts:
    """How to make everything that touches the machine. Tests pass fakes."""

    desktop: Callable[[], Any]
    server: Callable[[], Any]  # start() returns the model, ready to use
    agent: Callable[..., Any]  # (desktop, model, on_event, confirm, mode)
    transcriber: Callable[[Speech], Any]
    recorder: Callable[..., Any]  # (on_level, on_full)
    watcher: Callable[..., Any]  # (on_ptt, on_takeover, on_return, on_click)
    loading_text: Callable[[], str] = lambda: "Starting the model"
    permission_problem: Callable[[], str] = lambda: ""
    read_speech: Callable[[], Speech] = Speech
    # (model ID, on_progress, cancel)
    download_speech: Callable[[str, Callable[[int, int], None], threading.Event], None] | None = None
    # (desktop, on_event, confirm, mode): an agent without a planning model, which only does Instant Actions
    instant: Callable[..., Any] | None = None
    never: Callable[[], Never] = Never  # what the user blocked, as it is now; called on any thread


@dataclass(frozen=True)
class Request:
    goal: str
    stop: StopToken = field(default_factory=StopToken)  # the task takes it over when it starts
    deferred: bool = False  # it is no Instant Action, so it waits for the planning model


class Controller(QObject):
    state_changed = Signal(object)
    level_changed = Signal(float)
    highlight = Signal(QRectF)
    highlight_cleared = Signal()
    pointer_moved = Signal(QRectF, str, str)  # target, action, direction
    pointer_dimmed = Signal(bool)
    pointer_finished = Signal()
    pointer_cleared = Signal()
    draw = Signal(object)  # a Drawing
    drawing_cleared = Signal(str)  # why
    focus_answers = Signal()
    approval_changed = Signal()
    approval_save_failed = Signal(str)

    _voice_loaded = Signal(str)  # an error message, or ""
    _voice_progress = Signal(int)
    _model_loaded = Signal(str)
    _watching = Signal()  # Esc works, so a waiting Request may be tried as an Instant Action
    _opened = Signal(int)  # clip; the microphone works
    _heard = Signal(int, str, str)  # clip, text, error
    _talk = Signal(bool)
    _touched = Signal(str)
    _clicked = Signal(float, float, float)  # x, y, when
    _stop_requested = Signal(object, str)  # the token of the request it is meant for, reason
    _paused = Signal(object)  # the token of the request it is meant for
    _full = Signal()
    _event = Signal(object)
    _aimed = Signal(object, object)  # a highlight event, and what to set once the panel has made room
    _asked = Signal(object)
    _returned = Signal(object)  # the Confirmation that was open when Return was pressed
    _ended = Signal(object)

    def __init__(
        self,
        parts: Parts,
        clock: Callable[[], float] = time.monotonic,
        *,
        approve: str = "some",
        read_approve: Callable[[], str | None] | None = None,
        save_approve: Callable[[str], str | None] | None = None,
    ) -> None:
        super().__init__()
        self.parts, self._clock = parts, clock
        self._read_approve = read_approve
        self._save_approve = save_approve
        self.state = PanelState()
        self.gate = TakeoverGate(clock)
        self.desktop: Any = None
        self._model: Any = None  # None: not ready
        self._failed = False  # the last request; the key or the settings may be corrected since
        self._server: Any = None
        self._watcher: Any = None
        self._transcriber: Any = None
        self._recorder: Any = None
        self._voice = Worker("voice")
        self._precapture = Precapture(clock, parts.never)
        self._loader: threading.Thread | None = None
        self._task: threading.Thread | None = None
        self._permission: threading.Thread | None = None
        self._confirmation: Confirmation | None = None
        self._next: Request | None = None  # waits for the previous one to end, or for the model
        self._running: Request | None = None
        self._planned = False  # the running task has a planning model
        self._agent: Any = None
        self._pointed_until = 0.0  # on the agent's clock, `time.monotonic`. Only the agent thread uses it
        self._warming: dict[str, threading.Thread] = {}
        initial = read_approve() if read_approve is not None else approve
        self._approve_loaded = initial in ("some", "nothing")
        self.approve_unsaved = False
        self._pending_approve_error = ""
        self.approve = (
            initial if self._approve_loaded
            else (approve if approve in ("some", "nothing") else "some")
        )
        self.being_read: Callable[[], bool] = lambda: False  # the mouse is over the panel
        self.on_panel: Callable[[float, float], bool] = lambda x, y: False  # whether that point of the screen is
        self._greeted = False  # being ready was said once
        self._speech_settings: Speech | None = None
        self._pending_speech: Speech | None = None
        self._pending_speech_download: SpeechDownload | None = None
        self._active_speech_download: SpeechDownload | None = None
        self._speech_progress: int | None = None
        self._voice_problem: str | None = None  # None: still loading
        self._model_problem = ""
        self._reload_pending = False
        self._quitting = False
        self._clip = 0
        self._recording = self._transcribing = self._mic_open = False
        self._pressed_at = self._tapped_at = -10.0

        self._linger = QTimer(self, singleShot=True)
        self._linger.timeout.connect(self._lingered)
        self._hold = QTimer(self, singleShot=True, interval=int(TAP * 1000))
        self._hold.timeout.connect(self._replace_question)
        for signal, slot in (
            (self._voice_loaded, self._on_voice_loaded),
            (self._voice_progress, self._on_voice_progress),
            (self._model_loaded, self._on_model_loaded),
            (self._watching, self._launch_next),
            (self._opened, self._on_opened),
            (self._heard, self._on_heard),
            (self._talk, self._on_talk),
            (self._touched, self._on_touched),
            (self._clicked, self._on_clicked),
            (self._stop_requested, self._on_stop_requested),
            (self._paused, self._on_paused),
            (self._full, self._on_full),
            (self._event, self._on_event),
            (self._aimed, self._on_aimed),
            (self._asked, self._on_asked),
            (self._returned, self._on_returned),
            (self._ended, self._on_ended),
        ):
            signal.connect(slot)

    # Starting and quitting

    def load(self) -> None:
        """Also tries again after a failure."""
        if self._loader:
            return
        if not self._task:  # an Instant Action goes on meanwhile, and is what is shown
            self._show(states.show(self.state, Mode.LOADING, self.parts.loading_text()))
        self._model_problem = ""
        if self._speech_settings is None:
            self._reload_speech()
        if self.desktop is None:
            # Here and not in the loader: macOS reveals the keyboard layout to the main thread only.
            try:
                self.desktop = self.parts.desktop()
            except Exception as error:
                log.info("The desktop is unavailable", exc_info=True)
                self._on_model_loaded(_explain(error))
                return
        self._loader = threading.Thread(target=self._load_model, name="load", daemon=True)
        self._loader.start()

    def reload_settings(self) -> None:
        """Apply changes to the Speech model and the model that runs Requests."""
        self._reload_speech()
        self.reload_model()

    @property
    def speech_download(self) -> SpeechDownload | None:
        """What the app downloads now or next, so that Settings can show and cancel the same one."""
        return self._pending_speech_download or self._active_speech_download

    def adopt_speech_download(self, download: SpeechDownload) -> None:
        """Keep a transfer from Onboarding or Settings for the next load of the saved Speech model."""
        self._cancel_pending_speech_download()
        if not download.failed:  # otherwise the app fetches it anew
            self._pending_speech_download = download

    def resume_speech(self, download: SpeechDownload) -> bool:
        """Take over a new download of the saved Speech model if voice is off or still waits for that model."""
        if self._quitting or not (self._voice_problem or self._pending_speech is not None):
            return False
        self.adopt_speech_download(download)
        self._reload_speech()
        return self.speech_download is download

    def _cancel_pending_speech_download(self) -> None:
        if self._pending_speech_download is not None:
            self._pending_speech_download.cancel.set()
            self._pending_speech_download = None

    def retry_speech(self) -> None:
        if self._voice_problem:
            self._reload_speech(retry=True)

    def _reload_speech(self, *, retry: bool = False) -> None:
        if self._quitting:
            return
        try:
            speech = self.parts.read_speech()
        except SettingsError as error:
            self._cancel_pending_speech_download()
            if self._speech_settings is None:
                self._on_voice_loaded(_explain(error))
            return
        download = self._pending_speech_download
        if download is not None and (speech.use != "local" or speech.model != download.model):
            self._cancel_pending_speech_download()
        replacing_failed_download = self._pending_speech_download is not None and self._voice_problem
        active = self._active_speech_download
        superseded = active is not None and active.cancel.is_set()
        if speech == self._speech_settings and not (retry or replacing_failed_download or superseded):
            self._pending_speech = None
            self._cancel_pending_speech_download()
            return
        self._pending_speech = speech
        if active is not None and (speech.use != "local" or speech.model != active.model):
            active.cancel.set()  # the new choice doesn't wait for a file nobody wants anymore
        self._start_pending_speech()

    def _start_pending_speech(self) -> bool:
        speech = self._pending_speech
        loading = self._speech_settings is not None and self._voice_problem is None
        if self._quitting or speech is None or loading or self._recording or self._transcribing:
            return False
        self._speech_settings, self._pending_speech = speech, None
        download, self._pending_speech_download = self._pending_speech_download, None
        fetch = None
        if download is None and speech.use == "local" and self.parts.download_speech is not None:
            download, fetch = SpeechDownload(speech.model), self.parts.download_speech
        self._active_speech_download = download
        self._voice_problem = None
        self._show_voice_status()
        self._voice.do(lambda: self._load_voice(speech, download, fetch))
        return True

    def _load_voice(self, speech: Speech, download: SpeechDownload | None,
                    fetch: Callable[..., None] | None) -> None:
        """Without `fetch`, the download already runs elsewhere and is only followed."""
        problem = ""

        def progress(done: int, total: int) -> None:
            self._voice_progress.emit(max(0, min(100, done * 100 // total)) if total else -1)

        try:
            self._close_voice()
            if download is not None:
                if fetch is not None:
                    download.run(fetch, progress)
                if not download.wait(progress) and not self._quitting:
                    raise VoiceError("The Speech model download was cancelled.")
            if self._quitting:
                return
            self._transcriber = self.parts.transcriber(speech)
            self._transcriber.load()
            if self._recorder is None:
                self._recorder = self.parts.recorder(self.level_changed.emit, self._full.emit)
        except Exception as error:
            log.info("Speech is unavailable", exc_info=True)
            problem = _explain(error)
            self._close_voice()
        self._voice_loaded.emit(problem)

    def _close_voice(self) -> None:
        transcriber, self._transcriber = self._transcriber, None
        if close := getattr(transcriber, "close", None):
            try:
                close()
            except Exception:  # the next model still loads, and whoever follows its download gets an end
                log.exception("Closing the Speech model failed")

    def _load_model(self) -> None:
        problem = ""
        try:
            # Before the server, which can take minutes: Esc has to work while a request waits.
            if self._watcher is None:
                watcher = self.parts.watcher(self._talk.emit, self._on_takeover, self._on_return, self._on_click)
                watcher.start()
                self._watcher = watcher
                self._watching.emit()
            if self._server is None:
                self._server = self.parts.server()
            self._use_model(self._server.start())
        except Exception as error:
            if not self._quitting:
                log.info("Starting failed", exc_info=True)
            problem = _explain(error)
        if not self._quitting:
            self._model_loaded.emit(problem)

    def _use_model(self, model: Any) -> threading.Thread | None:
        """Closes the one before it, if it can be closed, on a thread of its own: its connection may be slow to end."""
        old, self._model = self._model, model
        close = getattr(old, "close", None)
        if old is model or close is None:
            return None
        return _in_background("close-model", close)

    def _warm(self) -> None:
        """Gets the connections ready while the user speaks or types."""
        for name, part in (("model", None if self._loader else self._model), ("speech", self._transcriber)):
            busy = self._warming.get(name)
            if (warm := getattr(part, "warm", None)) and not (busy and busy.is_alive()):
                self._warming[name] = _in_background(f"warm-{name}", warm)

    @Slot(str)
    def _on_voice_loaded(self, problem: str) -> None:
        self._active_speech_download = None
        self._speech_progress = None
        self._voice_problem = problem
        if not self._start_pending_speech():
            self._show_voice_status()

    @Slot(int)
    def _on_voice_progress(self, progress: int) -> None:
        self._speech_progress = progress
        self._show_voice_status()

    def _show_voice_status(self) -> None:
        state = self.state
        if state.mode is Mode.READY:
            state = replace(state, detail=self._ready_hint())
        self._show(state, restart_linger=False)

    def reload_model(self) -> None:
        """Reloads settings and the active model live. Defers if a Request is running."""
        if self._quitting:
            return
        self._precapture.discard("settings_changed")
        if self._task or self._loader:
            self._reload_pending = True
            return
        self._reload_pending = False
        self._failed = False
        self._model_problem = ""
        if self.desktop is None:
            self.load()
            return
        self._loader = threading.Thread(target=self._load_model, name="reload-model", daemon=True)
        self._loader.start()

    def reload_never(self) -> None:
        """Reloads active `[never]` blocked rules live without restarting the model."""
        if self._quitting:
            return
        self._precapture.discard("settings_changed")
        server = self._server
        if server is not None and hasattr(server, "reload_never"):
            server.reload_never()

    def reload_memory(self) -> None:
        """Reloads cloud Memory settings live without restarting the model."""
        if self._quitting:
            return
        server = self._server
        if server is not None and hasattr(server, "reload_memory"):
            server.reload_memory()

    @property
    def reload_pending(self) -> bool:
        return self._reload_pending

    @Slot(str)
    def _on_model_loaded(self, problem: str) -> None:
        self._loader = None
        if self._reload_pending and not self._quitting:
            self.reload_model()
            return
        self._model_problem = problem
        if problem:
            self._use_model(None)
            if self._task or self._launch_next():  # an Instant Action: what comes of it is shown first
                return
            waiting, self._next = self._next, None
            if waiting and waiting.deferred:
                self._show(states.needs_planner(self.state, waiting.goal, problem))
            else:
                self._show(states.broken(self.state, problem))
            return
        if not self._approve_loaded and self._read_approve is not None:
            loaded = self._read_approve()
            if loaded in ("some", "nothing"):
                self._approve_loaded = True
                if loaded != self.approve:
                    self.approve = loaded
                    self.approval_changed.emit()
        if self._launch_next() or self._task or self.state.mode in {Mode.LISTENING, Mode.HEARING}:
            pass
        elif self.state.mode in RESULTS and not self.state.can_retry and (
            self.state.answer or self.state.mode in {Mode.CHECK, Mode.ASKING, Mode.FAILED}
        ):
            return  # Keep the last answer or problem readable across a live reload.
        elif missing := self.parts.permission_problem():
            self._show(states.show(self.state, Mode.ASKING, missing))
        else:
            self._idle()

    def shut_down(self, patience: float = 4.0) -> bool:
        """False when a thread is still busy, so the caller must not wait for it."""
        self._quitting = True
        self._cancel_pending_speech_download()
        if self._active_speech_download is not None:
            self._active_speech_download.cancel.set()
        self._next = None
        self._linger.stop()
        if self._watcher:
            self._watcher.ask(False)  # `_show` does nothing from here on
            self._watcher.stop()
        if self.desktop:
            self.desktop.stop.stop("quit")
        if self._confirmation:
            self._confirmation.answer(False)
        if self._recorder:
            self._voice.do(self._recorder.cancel)
        self._voice.do(self._close_voice)
        self._voice.finish()
        self._precapture.finish()
        # First, because it also ends a request the agent may be waiting for.
        if self._server:
            self._server.stop()
        deadline = time.monotonic() + patience
        threads = [t for t in (self._task, self._loader, self._voice.thread, self._precapture.thread) if t]
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        if self._server:  # the loader may have started it in the meantime
            self._server.stop()
        if self.desktop and hasattr(self.desktop, "close"):
            self.desktop.close()
        # Last, as no Request may be using it any more. One that still is keeps it.
        if not (self._task and self._task.is_alive()) and (closing := self._use_model(None)):
            closing.join(max(0.0, deadline - time.monotonic()))
            threads.append(closing)
        return not any(t.is_alive() for t in threads)

    # Voice

    @Slot(bool)
    def _on_talk(self, down: bool) -> None:
        if down:
            self._press()
        else:
            self._release()

    def _press(self) -> None:
        self._pressed_at = self._clock()
        if self._voice_problem != "":
            if self.state.small and self._speech_progress is None and not self.state.running:
                self._idle()
            return
        self._clip += 1
        clip = self._clip
        self._recording, self._mic_open = True, False
        self._transcribing = False
        self._voice.do(lambda: self._start_recording(clip))
        if self.state.mode is Mode.CONFIRM:
            self._hold.start()  # neither a tap nor a broken microphone may throw away the question
        else:
            self._listen()

    @Slot(int)
    def _on_opened(self, clip: int) -> None:
        if clip == self._clip:
            self._mic_open = True
            self._replace_question()

    def _replace_question(self) -> None:
        """Once the key was held long enough and the microphone turned out to work."""
        if (self._recording and self._mic_open and not self._hold.isActive()
                and self.state.mode is not Mode.LISTENING):
            self._listen()

    def _listen(self) -> None:
        self.stop("new request")
        self._read_ahead()
        self._show(replace(states.show(self.state, Mode.LISTENING, heard=""), typing=False))

    def _read_ahead(self) -> None:
        """The user begins a Request, so the Current window is read meanwhile. Not while another Request runs, as two
        readings at a time disturb each other, or waits: then it isn't known when this one's turn comes."""
        if self.desktop is not None and not (self._task or self._next or self._quitting):
            model = None if self._loader else self._model
            self._warm()
            self._precapture.begin(self.desktop, TAP + DOUBLE_TAP,  # no double tap takes longer
                                   cloud=bool(getattr(model, "host", "")))

    def _release(self) -> None:
        self._hold.stop()
        now = self._clock()
        if self.state.mode is Mode.CONFIRM or now - self._pressed_at < TAP:
            self._cancel_recording()
            if now - self._pressed_at >= TAP:
                return  # held during a question, but the microphone didn't open
            if now - self._tapped_at < DOUBLE_TAP:
                self._double_tap()
            self._tapped_at = now
        elif self._recording:
            self._finish_recording()

    def _double_tap(self) -> None:
        if self.state.mode is Mode.CONFIRM:
            self.focus_answers.emit()
        else:
            self.open_typing()

    def _finish_recording(self) -> None:
        self._recording, self._transcribing = False, True
        self._next = None  # what was just said replaces it
        self._show(states.show(self.state, Mode.HEARING))
        clip = self._clip
        self._voice.do(lambda: self._transcribe(clip))

    def _cancel_recording(self) -> None:
        if self._recording or self._transcribing:
            self._recording = self._transcribing = False
            self._clip += 1
            self._voice.do(self._recorder.cancel)
            self._start_pending_speech()
        if not self._launch_next() and self.state.mode in {Mode.LISTENING, Mode.HEARING}:
            self._idle()

    @Slot()
    def _on_full(self) -> None:
        if self._recording:
            self._finish_recording()

    def _start_recording(self, clip: int) -> None:
        if clip != self._clip:
            return
        try:
            self._recorder.start()
            self._opened.emit(clip)
        except Exception as error:
            log.info("Voice failed", exc_info=True)
            self._heard.emit(clip, "", _explain(error))

    def _transcribe(self, clip: int) -> None:
        try:
            text = self._transcriber.transcribe(self._recorder.stop())
            self._heard.emit(clip, text, "")
        except Exception as error:
            log.info("Voice failed", exc_info=True)
            self._heard.emit(clip, "", _explain(error))

    @Slot(int, str, str)
    def _on_heard(self, clip: int, text: str, problem: str) -> None:
        if clip != self._clip:
            return
        self._clip += 1  # one result per clip: after an error, nothing more is expected
        self._recording = self._transcribing = False
        if text:
            self.request(text)
        else:
            self._precapture.abandon("cancelled")
            if self.state.mode is not Mode.CONFIRM and not self._launch_next():
                self._show(states.show(self.state, Mode.FAILED, problem or "I didn’t hear anything.",
                                       heard=""))
        self._start_pending_speech()

    @Slot(str)
    def _on_touched(self, source: str) -> None:
        if source == "esc":
            self.drawing_cleared.emit("Esc")
        # Right Option plus a letter types a special character: not meant for us.
        if self._recording and source in {"esc", "keyboard"}:
            self._hold.stop()
            self._precapture.abandon("cancelled")
            self._cancel_recording()
        elif source == "esc" and self.state.mode is Mode.HEARING:
            self._precapture.abandon("cancelled")
            self._cancel_recording()
        elif source == "esc" and self.state.typing:
            self.close()
        elif source == "esc" and self.state.mode in RESULTS and not self.state.small:
            self.dismiss()

    def _on_click(self, x: float, y: float) -> None:
        """Watcher thread."""
        self._clicked.emit(x, y, self._clock())

    @Slot(float, float, float)
    def _on_clicked(self, x: float, y: float, when: float) -> None:
        """A click elsewhere may change the window without changing its title. Keys keep the reading, as they go to our
        panel while it is typed in, and another window or tab is noticed when the Request starts."""
        if not self.on_panel(x, y):
            self._precapture.discard("clicked", when)

    # Typing

    @property
    def can_retry(self) -> bool:
        """Starting failed, also when that is no longer shown."""
        return bool(self._model_problem) and not self._loader

    def open_typing(self, draft: str = "") -> None:
        if self.state.running:
            return
        self._read_ahead()
        base = self.state if self.state.mode is Mode.LOADING else states.ready(self.state)
        self._show(replace(base, typing=True, draft=draft))

    def close(self) -> None:
        """The panel's x, or Esc while typing."""
        self._precapture.abandon("closed")
        if self.state.mode is Mode.LOADING:
            self._show(replace(self.state, typing=False, draft=""))
        else:
            self.dismiss()

    # Running a request

    def request(self, goal: str) -> None:
        if self._failed:
            self._use_model(None)  # so that it is loaded again
            self._failed = False
        self._next = Request(goal)
        if self._task:
            self.stop("new request")
            self._show(replace(states.stopping(states.started(self.state, goal)), typing=False))
        elif not self._launch_next():
            self._precapture.take()  # too old by the time the model is ready
            waiting = states.show(self.state, Mode.LOADING, self.parts.loading_text(), heard=goal)
            self._show(replace(waiting, typing=False))
            if not self._loader:
                self.load()
        elif not self._model and not self._loader:
            self.load()  # as any Request after a failure, this one tries to start the model again

    def _launch_next(self) -> bool:
        """Starts the waiting request, unless there is none or it has to wait longer."""
        request = self._next
        if request and request.stop.stopped:  # the signal about that is still on its way
            request = self._next = None
        if not request or self._task or self._recording:
            return False
        model = None if self._loader else self._model
        if model is None and (request.deferred or not (self.parts.instant and self.desktop and self._watcher)
                              or self._quitting):
            return False
        # In this order, so that `_on_takeover` always finds the token in one of the two places.
        self.desktop.stop = request.stop
        permission = self._permission
        if permission is not None and not permission.is_alive():
            self._permission = permission = None
        self.gate.start()
        if permission is not None:
            self.gate.wait_for_user()
        self._next = None
        reading = self._precapture.take()
        self._greeted = self._greeted or model is not None  # if not, getting ready is still to be said
        self._running, self._planned = request, model is not None
        self.drawing_cleared.emit("new request")
        self._show(states.started(self.state, request.goal))
        self._task = threading.Thread(target=self._run, args=(request, model, permission, reading), name="agent",
                                      daemon=True)
        self._task.start()
        return True

    def _drop_next(self) -> None:
        if self._next:
            self._next = None
            self._idle()

    def _run(self, request: Request, model: Any, permission: threading.Thread | None,
             reading: Reading | None) -> None:
        try:
            if permission is not None:
                self._event.emit(Event("status", "Waiting for macOS Automation"))
                try:
                    while permission.is_alive():
                        request.stop.wait(0.1)
                    request.stop.check()
                finally:
                    self.gate.answered()
            if model is None:
                self._agent = self.parts.instant(self.desktop, self._forward, self._confirm, self.approve)
            else:
                self._agent = self.parts.agent(self.desktop, model, self._forward,
                                               self._confirm, self.approve)
            self._agent.pointer_left = self._pointer_left
            self._agent.mode = self.approve  # it may have been switched in the meantime
            ahead = self._precapture.collect(None if request.deferred else reading, request.stop)
            outcome = self._agent.run(request.goal, instant_actions=not request.deferred, precaptured=ahead.captured,
                                      precapture_wait=ahead.waited, precapture_miss=ahead.miss,
                                      precapture_rest=ahead.rest)
        except Stopped as stopped:
            outcome = Outcome("stopped", str(stopped))
        except Exception as error:
            log.exception("The task ended with an unexpected error")
            outcome = Outcome("failed", _explain(error))
        if request.stop.reason == NOT_CLEAR:  # not the user's own Stop, so the panel says why
            outcome = replace(outcome, status="unverified", reason=NOT_CLEAR)
        self._ended.emit(outcome)

    def _forward(self, event: Event) -> None:
        """Agent thread. Returns from a highlight once the UI has moved the panel off the target, or with a
        Stop or Pause that keeps the agent from going on."""
        if event.kind != "highlight" or not target_of(event):
            self._event.emit(event)
            return
        stop = self.desktop.stop
        clear = threading.Event()  # one for each highlight: a late one can't release a later Action
        self._aimed.emit(event, clear)
        give_up = time.monotonic() + CLEAR_TIMEOUT
        while not clear.wait(0.02):
            if stop.stopped or stop.paused:
                return
            if time.monotonic() >= give_up:
                log.warning("The UI did not move the panel within %.0f s", CLEAR_TIMEOUT)
                stop.stop(NOT_CLEAR)
                stop.check()
        brief = event.data.get("instant") or event.data.get("brief")
        self._pointed_until = time.monotonic() + (INSTANT_PAUSE if brief else HIGHLIGHT_PAUSE)

    def _pointer_left(self) -> float:
        """Agent thread, which checks the target meanwhile and waits for the rest itself."""
        return self._pointed_until - time.monotonic()

    def _confirm(self, question: str) -> bool:
        confirmation = Confirmation(question, clock=self._clock)
        self.gate.wait_for_user()
        self._asked.emit(confirmation)
        allowed = confirmation.wait(self.desktop.stop)
        self.gate.answered()
        return allowed

    @Slot(object, object)
    def _on_aimed(self, event: Event, clear: threading.Event) -> None:
        if self.state.running and not self.state.stopping:  # else the request is ending
            self._on_event(event)  # the panel is connected directly, so it has moved when this returns
            clear.set()

    @Slot(object)
    def _on_event(self, event: Event) -> None:
        if event.kind == "highlight":
            if (target := target_of(event)) and self.state.running and not self.state.stopping:
                action = str(event.data.get("action") or "click")
                direction = str(event.data.get("direction") or "down")
                self.highlight.emit(target)
                self.pointer_moved.emit(target, action, direction)
        else:
            self._show(states.reduce(self.state, event))

    @Slot(object)
    def _on_asked(self, confirmation: Confirmation) -> None:
        if not self.state.running or self.state.stopping:
            confirmation.answer(False)
            return
        self._confirmation = confirmation
        self._show(states.confirm(self.state, confirmation.question, self._clock(),
                                  confirmation.deadline - self._clock()))
        QTimer.singleShot(int(confirmation.timeout * 1000), lambda: self._expired(confirmation))

    def _on_return(self) -> bool:
        """Watcher thread, while the app in front waits for its key: only looks. True: the Return is
        the answer to this question, and the app doesn't get it."""
        confirmation = self._confirmation
        if (confirmation is None or self._quitting or self.desktop.stop.stopped
                or self._clock() >= confirmation.deadline):
            return False
        self._returned.emit(confirmation)
        return True

    @Slot(object)
    def _on_returned(self, confirmation: Confirmation) -> None:
        if self._confirmation is confirmation:  # not one that was asked after the key was pressed
            self.answer(True)

    def _expired(self, confirmation: Confirmation) -> None:
        if self._confirmation is confirmation:
            self.answer(False)

    def answer(self, allowed: bool) -> None:
        confirmation, self._confirmation = self._confirmation, None
        if confirmation:
            self._hold.stop()
            self._cancel_recording()
            if not allowed:
                self.pointer_cleared.emit()
            # The panel lets go of the keyboard before the agent is allowed to type.
            self._show(states.show(self.state, Mode.THINKING))
            confirmation.answer(allowed)

    # Stopping

    def _on_takeover(self, source: str) -> None:
        """Watcher thread. The next task can start at any point in here, so what to stop is looked
        up first. Only Esc cancels a waiting request: it hasn't touched anything yet."""
        waiting, running = self._next, self.desktop.stop
        if waiting and source == "esc":
            waiting.stop.stop(source)
            self._stop_requested.emit(waiting.stop, source)
        meaning = self.gate.meaning(source)
        if meaning == STOP:
            running.stop(source)
            self._stop_requested.emit(running, source)
        elif meaning == PAUSE:
            if running.pause():
                self._paused.emit(running)
        elif source != "mouse":
            self._touched.emit(source)

    @Slot(object)
    def _on_paused(self, token: StopToken) -> None:
        if token is self.desktop.stop:
            self._show(states.reduce(self.state, Event("paused")))

    def set_approval(self, mode: str, *, persist: bool = True, cut_pause: bool = False) -> None:
        if mode not in ("some", "nothing"):
            return
        self._approve_loaded = True
        if not persist:
            self.approve_unsaved = False
            self._pending_approve_error = ""
        if mode == self.approve:
            return
        self.approve = mode
        if self._agent:
            self._agent.mode = self.approve
        save_error = ""
        if persist and self._save_approve is not None:
            save_error = self._save_approve(self.approve) or ""
        self.approve_unsaved = bool(save_error)
        if not save_error:
            self._pending_approve_error = ""
        self.approval_changed.emit()
        if save_error:
            log.warning("Could not save approval mode: %s", save_error)
            self.approval_save_failed.emit(save_error)
            self._show_approve_save_error(save_error)
        if cut_pause and self._task:  # the click on our own panel/menu is no reason to pause
            self.gate.panel_used()
            self.desktop.stop.cut_pause_short()

    def _show_save_error(self, title: str, save_error: str) -> bool:
        safe = (
            self.state.mode in {Mode.READY, Mode.DONE, Mode.CHECK}
            and not self.state.typing
            and not self.state.can_retry
        )
        if not safe:
            return False
        notice = replace(
            states.show(
                self.state,
                Mode.CHECK,
                f"Changed for this session only — could not save config.toml: {save_error}",
                heard="",
            ),
            title=title,
        )
        self._show(notice)
        return True

    def _show_approve_save_error(self, save_error: str) -> None:
        if self._show_save_error("Approval mode not saved", save_error):
            self._pending_approve_error = ""
        else:
            self._pending_approve_error = save_error

    def switch_approval(self) -> None:
        self.set_approval("nothing" if self.approve == "some" else "some", cut_pause=True)

    @Slot(object, str)
    def _on_stop_requested(self, token: StopToken, reason: str) -> None:
        if self._next and token is self._next.stop:
            self._drop_next()
        elif token is self.desktop.stop:
            self.stop(reason)

    def stop(self, reason: str = "stop button") -> None:
        if self._task:
            self.desktop.stop.stop(reason)
            self.gate.finish()
            confirmation, self._confirmation = self._confirmation, None
            if confirmation:
                confirmation.answer(False)
            self.highlight_cleared.emit()
            self.pointer_cleared.emit()
            self._show(states.stopping(self.state))

    def stop_clicked(self) -> None:
        self._precapture.abandon("cancelled")
        self._drop_next()
        self._cancel_recording()
        self.stop()

    @Slot(object)
    def _on_ended(self, outcome: Outcome) -> None:
        if self._task:
            self._task.join()
        self._task = None
        dry_run = getattr(self._agent, "dry_run", False)
        self._agent = None  # release the screen, turns and previous request
        self._confirmation = None
        self._failed = self._planned and outcome.status == "failed"
        request, self._running = self._running, None
        waits = outcome.status == "needs_planner" and not self._next and not request.stop.stopped
        if waits:  # nothing newer was asked: this one goes on once the planning model is there
            self._next = replace(request, stop=StopToken(), deferred=True)
        self.gate.finish()
        self.highlight_cleared.emit()
        if self._quitting or outcome.status in ("stopped", "needs_planner"):
            self.pointer_cleared.emit()
        else:
            self.pointer_finished.emit()
        if self._quitting:
            return
        if self._reload_pending:
            if self.state.running and not self._next:
                self._show(states.finished(self.state, outcome))
                if outcome.drawing:
                    self.draw.emit(outcome.drawing)
            self.reload_model()
            if waits:
                self._idle()
            self._read_on()
            return
        if self._launch_next():
            return
        self._read_on()
        if outcome.status == "needs_planner":
            if not self.state.running:  # the user is already saying something new
                return
            if self._loader:
                self._idle()  # getting ready, with the Request
            elif self._model_problem:
                waiting, self._next = self._next, None
                if waiting:
                    self._show(states.needs_planner(self.state, waiting.goal, self._model_problem))
                else:  # Stop was pressed meanwhile
                    self._idle()
            elif self._next:
                self.load()
            else:
                self._idle()
            return
        if self.state.running:  # otherwise the user is already saying something new
            self._show(states.finished(self.state, outcome))
            if outcome.drawing:
                self.draw.emit(outcome.drawing)
        if (outcome.status in ("done", "unverified") and not dry_run and request and not request.stop.stopped
                and not (self._next or self._task or self._recording or self._transcribing or self.state.typing)):
            self._permission = ask_after_request(self.desktop)

    def _read_on(self) -> None:
        """A Request has ended, which may have been interrupted by the user saying the next one."""
        if self._recording:
            self._read_ahead()

    # Showing

    def _ready_hint(self) -> str:
        if self._speech_progress is not None:
            return ""
        return {None: "Loading Speech model", "": ""}.get(self._voice_problem, "Voice is off, typing works")

    def _idle(self) -> None:
        goal = self._next.goal if self._next else ""
        if self._model_problem:
            self._show(states.broken(self.state, self._model_problem))
        elif not self._model or self._loader:
            self._show(states.show(self.state, Mode.LOADING, self.parts.loading_text(), heard=goal))
        elif self._task:
            self._show(states.stopping(states.started(self.state, goal)))
        else:
            self._show(states.ready(self.state, self._ready_hint()))
            if self._pending_approve_error:
                self._show_approve_save_error(self._pending_approve_error)

    def _lingered(self) -> None:
        if not self.state.small and self.being_read():
            self._linger.start(1000)
            return
        self._idle()

    def dismiss(self) -> None:
        """Takes away what is shown, also what would stay. The menu can still start again after a failure."""
        self._greeted = True
        self._show(replace(states.ready(self.state, self._ready_hint()), typing=False, draft=""))

    def _show(self, state: PanelState, *, restart_linger: bool = True) -> None:
        state = replace(state, queued=self._next is not None, news=not self._greeted,
                        speech_progress=self._speech_progress, speech_error=self._voice_problem or "")
        if self._quitting or state == self.state:
            return
        was_dim = self.state.mode in {Mode.PAUSED, Mode.CONFIRM}
        now_dim = state.mode in {Mode.PAUSED, Mode.CONFIRM}
        asked, was_asked = state.mode is Mode.CONFIRM, self.state.mode is Mode.CONFIRM
        # The only place that switches Return: whatever ends a question changes what is shown.
        changed = asked != was_asked or (asked and state.deadline != self.state.deadline)
        if self._watcher and changed:
            self._watcher.ask(asked)
        self.state = state
        self.state_changed.emit(state)
        if was_dim != now_dim:
            self.pointer_dimmed.emit(now_dim)
        if restart_linger:
            if state.lingers and not state.typing:
                self._linger.start(int(state.lingers * 1000))
            else:
                self._linger.stop()


def target_of(event: Event) -> QRectF | None:
    """The spot a highlight event is about: `rect` (x, y, w, h) or `point` (x, y)."""
    if rect := event.data.get("rect"):
        return QRectF(*rect)
    if point := event.data.get("point"):
        half = POINT_SIZE / 2
        return QRectF(point[0] - half, point[1] - half, POINT_SIZE, POINT_SIZE)
    return None


def _in_background(name: str, job: Callable[[], Any]) -> threading.Thread:
    """For what only makes the next Request faster or tidies up: nobody waits for it, and a failure is only logged."""
    def run() -> None:
        try:
            job()
        except Exception as error:
            log.info("%s failed", name, exc_info=redacted(error))

    thread = threading.Thread(target=run, name=name, daemon=True)
    thread.start()
    return thread


def _explain(error: Exception) -> str:
    """First paragraph only: model errors carry a log excerpt after it."""
    if isinstance(error, ImportError):
        return f"A part of Jumpseat is missing ({error}). Run: uv sync"
    text = str(error).strip().split("\n")[0]
    return text or f"Something went wrong ({type(error).__name__})."

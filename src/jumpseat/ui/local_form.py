"""Reusable Local model selector and cancellable downloader for Settings (#6) and Onboarding (#8)."""
from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..diagnostics import redacted
from ..model.client import ModelError
from ..model.server import DownloadCancelled, DownloadProgress
from ..settings import Local
from . import theme
from .cloud_form import semantic_colors
from .doctor import Check, local_needed_gb
from .setup_actions import SetupActions
from .widgets import format_bytes

log = logging.getLogger(__name__)

MODEL_SPECS = {
    "4b": ("Holo 3.1 4B", "Recommended · ~4 GB download"),
    "9b": ("Holo 3.1 9B", "Higher accuracy · ~7 GB download"),
}


class _DownloadSignals(QObject):
    progress = Signal(int, object)  # (seq, DownloadProgress)
    finished = Signal(int, bool, bool, str)  # (seq, ok, cancelled, message)


class _ModelCard(QPushButton):
    """Selectable radio-card showing model name, approximate size, and download status."""

    def __init__(self, size: str, title: str, meta: str) -> None:
        super().__init__()
        self.size_id = size
        self.setCheckable(True)
        self.setObjectName("modelCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(title)
        self.setMinimumHeight(82)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(13, 11, 13, 11)
        layout.setSpacing(4)

        top = QHBoxLayout()
        top.setSpacing(8)
        self.title_label = QLabel(title)
        self.title_label.setFont(theme.font(13, QFont.Weight.DemiBold))
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.radio_dot = QLabel("")
        self.radio_dot.setObjectName("radioDot")
        self.radio_dot.setFixedSize(14, 14)
        self.radio_dot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        top.addWidget(self.title_label, 1)
        top.addWidget(self.radio_dot)
        layout.addLayout(top)

        self.meta_label = QLabel(meta)
        self.meta_label.setFont(theme.font(11.5))
        self.meta_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.meta_label)

        self.status_label = QLabel("Checking…")
        self.status_label.setFont(theme.font(11.5))
        self.status_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.status_label)
        self._theme = theme.current()
        self.toggled.connect(lambda _: self.sync_radio(self._theme))

    def sync_radio(self, t: theme.Theme) -> None:
        self._theme = t
        if self.isChecked():
            self.radio_dot.setStyleSheet(
                f"border: 1.5px solid {theme.css(t.accent)}; border-radius: 7px;"
                f" background: {theme.css(t.accent)};"
            )
        else:
            self.radio_dot.setStyleSheet(
                f"border: 1.5px solid {theme.css(t.border)}; border-radius: 7px;"
                f" background: transparent;"
            )


class LocalModelForm(QWidget):
    """Pick Holo 3.1 4B/9B, inspect readiness/memory, and run a cancellable download."""

    changed = Signal()
    download_state_changed = Signal(bool)

    def __init__(self, actions: SetupActions, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.actions = actions
        self._baseline = Local()
        self._loading = False
        self._closed = False
        self._disk_gb: float | None = None
        self._theme = theme.current()
        self._dl_seq = 0
        self._dl_cancel: threading.Event | None = None
        self._downloading = False
        self._missing_by_size: dict[str, list[str] | None] = {"4b": None, "9b": None}
        self._missing_problem: dict[str, str] = {}  # size -> type of the error
        self._memory_problem = ""
        self._server_check: Check | None = None
        self._free_gb: float | None = None
        self._badge_kind = "neutral"
        self._signals = _DownloadSignals()
        self._signals.progress.connect(self._on_download_progress)
        self._signals.finished.connect(self._on_download_finished)
        self._build()
        self.restyle()
        self.load_local(Local(), refresh=False)

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)

        # Model size radio cards
        cards_row = QHBoxLayout()
        cards_row.setSpacing(8)
        self.card_4b = _ModelCard("4b", *MODEL_SPECS["4b"])
        self.card_9b = _ModelCard("9b", *MODEL_SPECS["9b"])
        self.card_4b_status = self.card_4b.status_label
        self.card_9b_status = self.card_9b.status_label
        self._card_group = QButtonGroup(self)
        self._card_group.setExclusive(True)
        self._card_group.addButton(self.card_4b, 0)
        self._card_group.addButton(self.card_9b, 1)
        self.card_4b.setChecked(True)
        self._card_group.idClicked.connect(lambda _: self._on_size_changed())
        cards_row.addWidget(self.card_4b, 1)
        cards_row.addWidget(self.card_9b, 1)
        outer.addLayout(cards_row)

        # Status & download card
        self.status_card = QFrame()
        self.status_card.setObjectName("groupCard")
        card_layout = QVBoxLayout(self.status_card)
        card_layout.setContentsMargins(14, 11, 14, 11)
        card_layout.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(10)
        meta = QVBoxLayout()
        meta.setSpacing(2)
        self.status_title = QLabel("Status")
        self.status_title.setFont(theme.font(13, QFont.Weight.Medium))
        self.status_detail = QLabel("")
        self.status_detail.setTextFormat(Qt.TextFormat.PlainText)
        self.status_detail.setFont(theme.font(11.5))
        self.status_detail.setWordWrap(True)
        meta.addWidget(self.status_title)
        meta.addWidget(self.status_detail)
        head.addLayout(meta, 1)

        self.status_badge = QLabel("Checking")
        self.status_badge.setObjectName("statusBadge")
        self.status_badge.setFont(theme.font(11.5, QFont.Weight.Medium))
        head.addWidget(self.status_badge, 0, Qt.AlignmentFlag.AlignVCenter)

        self.download_button = QPushButton("Download & prepare")
        self.download_button.setObjectName("secondaryBtn")
        self.download_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.download_button.clicked.connect(lambda: self.start_download())
        head.addWidget(self.download_button, 0, Qt.AlignmentFlag.AlignVCenter)
        card_layout.addLayout(head)

        # Inline progress box (shown only during active download)
        self.progress_box = QWidget()
        prog_layout = QVBoxLayout(self.progress_box)
        prog_layout.setContentsMargins(0, 2, 0, 0)
        prog_layout.setSpacing(5)
        prog_head = QHBoxLayout()
        prog_head.setSpacing(8)
        self.progress_label = QLabel("Preparing download…")
        self.progress_label.setTextFormat(Qt.TextFormat.PlainText)
        self.progress_label.setFont(theme.font(11.5))
        self.progress_bytes = QLabel("")
        self.progress_bytes.setTextFormat(Qt.TextFormat.PlainText)
        self.progress_bytes.setFont(theme.font(11.5))
        self.cancel_download_button = QPushButton("Cancel")
        self.cancel_download_button.setObjectName("secondaryBtn")
        self.cancel_download_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_download_button.clicked.connect(self.cancel_download)
        prog_head.addWidget(self.progress_label, 1)
        prog_head.addWidget(self.progress_bytes)
        prog_head.addWidget(self.cancel_download_button)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setFixedHeight(7)
        prog_layout.addLayout(prog_head)
        prog_layout.addWidget(self.progress_bar)
        self.progress_box.hide()
        card_layout.addWidget(self.progress_box)

        self.download_message = QLabel("")
        self.download_message.setTextFormat(Qt.TextFormat.PlainText)
        self.download_message.setWordWrap(True)
        self.download_message.setFont(theme.font(11.5))
        self.download_message.hide()
        card_layout.addWidget(self.download_message)

        outer.addWidget(self.status_card)

        # Privacy callout
        self.privacy_card = QFrame()
        self.privacy_card.setObjectName("privacyCard")
        priv_layout = QHBoxLayout(self.privacy_card)
        priv_layout.setContentsMargins(12, 10, 12, 10)
        priv_layout.setSpacing(8)
        privacy = "Nothing leaves your Mac when using a local model. Speech also runs on this Mac."
        if os.environ.get("JUMPSEAT_SERVER_URL"):
            privacy = ("JUMPSEAT_SERVER_URL sends Requests and Current window data to the "
                       "configured server, which may be on another computer.")
        if os.environ.get("JUMPSEAT_MODEL_REPO") or os.environ.get("JUMPSEAT_MODEL"):
            privacy += " An environment setting overrides the model selection at startup."
        self.privacy_note = QLabel(privacy)
        self.privacy_note.setFont(theme.font(12))
        self.privacy_note.setWordWrap(True)
        priv_layout.addWidget(self.privacy_note, 1)
        outer.addWidget(self.privacy_card)
        outer.addStretch(1)

    # Public API

    def selected_model(self) -> str:
        return "9b" if self.card_9b.isChecked() else "4b"

    def draft_local(self) -> Local:
        return Local(model=self.selected_model())

    def load_local(self, local: Local, *, refresh: bool = True) -> None:
        """`refresh` starts llama-server for its version, so not while this form is out of view."""
        self._loading = True
        try:
            self._baseline = local
            if local.model == "9b":
                self.card_9b.setChecked(True)
            else:
                self.card_4b.setChecked(True)
            self.download_message.clear()
            self.download_message.hide()
        finally:
            self._loading = False
        if refresh:
            self.refresh_status()
        else:
            self._render_status()
        self.changed.emit()

    def mark_saved(self, local: Local) -> None:
        self._baseline = local
        self.changed.emit()

    def is_dirty(self) -> bool:
        return self.draft_local() != self._baseline

    def is_downloading(self) -> bool:
        return self._downloading

    def refresh_status(self) -> None:
        if self.actions.available_disk_gb is not None:
            self._disk_gb = self.actions.available_disk_gb()
        self._missing_problem.clear()
        for size in ("4b", "9b"):
            if self.actions.local_model_missing is None:
                self._missing_by_size[size] = None
            else:
                try:
                    self._missing_by_size[size] = list(self.actions.local_model_missing(size))
                except Exception as error:
                    log.warning("Checking the files of the %s model failed: %s", size,
                                type(error).__name__, exc_info=redacted(error))
                    self._missing_by_size[size] = None
                    self._missing_problem[size] = type(error).__name__
        if self.actions.check_local_server is None:
            self._server_check = None
        else:
            try:
                self._server_check = self.actions.check_local_server()
            except Exception as error:
                log.warning("Checking the model server failed: %s", type(error).__name__,
                            exc_info=redacted(error))
                self._server_check = Check("Model server", False, _first_line(error))
        self._free_gb, self._memory_problem = None, ""
        if self.actions.available_memory_gb is not None:
            try:
                self._free_gb = self.actions.available_memory_gb()
            except Exception as error:
                log.warning("Checking the available memory failed: %s", type(error).__name__,
                            exc_info=redacted(error))
                self._memory_problem = type(error).__name__
        self._render_status()

    def start_download(self, on_done: Callable[[bool, str], None] | None = None) -> None:
        if self._downloading or self.actions.download_local_model is None:
            return
        size = self.selected_model()
        self._dl_seq += 1
        seq = self._dl_seq
        cancel = threading.Event()
        self._dl_cancel = cancel
        self._downloading = True
        self._pending_on_done = on_done
        self.download_message.clear()
        self.download_message.hide()
        self.download_button.hide()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_label.setText(f"Preparing {MODEL_SPECS[size][0]}…")
        self.progress_bytes.setText("")
        self.progress_box.show()
        self._set_card_buttons_enabled(False)
        self._render_status()
        self.download_state_changed.emit(True)

        def on_progress(info: DownloadProgress) -> None:
            if not self._closed:
                self._signals.progress.emit(seq, info)

        def worker() -> None:
            try:
                self.actions.download_local_model(size, on_progress, cancel)
            except DownloadCancelled as error:
                if not self._closed:
                    self._signals.finished.emit(seq, False, True, _first_line(error))
                return
            except Exception as error:
                if not isinstance(error, ModelError):
                    log.warning("Downloading the local model failed: %s", type(error).__name__,
                                exc_info=redacted(error))
                if not self._closed:
                    self._signals.finished.emit(seq, False, False, _first_line(error))
                return
            if not self._closed:
                self._signals.finished.emit(seq, True, False, "")

        threading.Thread(target=worker, name="local-download", daemon=True).start()

    def cancel_download(self) -> bool:
        if not self._downloading or self._dl_cancel is None:
            return False
        self._dl_cancel.set()
        self.progress_label.setText("Cancelling download…")
        self.cancel_download_button.setEnabled(False)
        return True

    def closeEvent(self, event) -> None:
        self._closed = True
        if self._dl_cancel is not None:
            self._dl_cancel.set()
        super().closeEvent(event)

    def restyle(self) -> None:
        t = self._theme = theme.current()
        c = semantic_colors(t)
        self.setStyleSheet(
            f"QPushButton#modelCard {{ text-align: left; background: {c['group_bg']};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 10px; }}"
            f"QPushButton#modelCard:hover {{ background: {theme.css(t.hover)}; }}"
            f"QPushButton#modelCard:checked {{ background: {theme.css(t.surface)};"
            f" border: 1.5px solid {theme.css(t.accent)}; }}"
            f"QFrame#groupCard {{ background: {c['group_bg']};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 10px; }}"
            f"QFrame#privacyCard {{ background: {theme.css(t.raised)};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 9px; }}"
            f"QPushButton#secondaryBtn {{ background: {theme.css(t.raised)};"
            f" color: {theme.css(t.text)}; border: 1px solid {theme.css(t.border)};"
            f" border-radius: 7px; padding: 4px 11px; min-height: 22px; }}"
            f"QPushButton#secondaryBtn:hover {{ background: {theme.css(t.hover)}; }}"
            f"QPushButton#secondaryBtn:disabled {{ color: {theme.css(t.muted)}; }}"
            f"QProgressBar {{ background: {theme.css(t.raised)};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 3px; }}"
            f"QProgressBar::chunk {{ background: {theme.css(t.accent)}; border-radius: 2px; }}"
        )
        for card in (self.card_4b, self.card_9b):
            card.title_label.setStyleSheet(f"color: {theme.css(t.text)}; background: transparent;")
            card.meta_label.setStyleSheet(f"color: {theme.css(t.muted)}; background: transparent;")
            card.status_label.setStyleSheet(f"color: {theme.css(t.muted)}; background: transparent;")
            card.sync_radio(t)
        self.status_title.setStyleSheet(f"color: {theme.css(t.text)}; background: transparent;")
        self.status_detail.setStyleSheet(f"color: {theme.css(t.muted)}; background: transparent;")
        self.progress_label.setStyleSheet(f"color: {theme.css(t.text)}; background: transparent;")
        self.progress_bytes.setStyleSheet(f"color: {theme.css(t.muted)}; background: transparent;")
        self.privacy_note.setStyleSheet(f"color: {theme.css(t.text)}; background: transparent;")
        self.download_message.setStyleSheet(f"color: {theme.css(t.accent)}; background: transparent;")
        self._render_status()

    # Internals

    def _set_card_buttons_enabled(self, enabled: bool) -> None:
        self.card_4b.setEnabled(enabled)
        self.card_9b.setEnabled(enabled)
        self.cancel_download_button.setEnabled(not enabled)

    def _render_status(self) -> None:
        c = semantic_colors(self._theme)
        for size, label in (("4b", self.card_4b_status), ("9b", self.card_9b_status)):
            missing = self._missing_by_size[size]
            if missing is None:
                label.setText("Status unknown")
                label.setStyleSheet(f"color: {theme.css(self._theme.muted)}; background: transparent;")
            elif not missing:
                label.setText("Downloaded on this Mac")
                label.setStyleSheet(f"color: {c['ok']}; background: transparent;")
            else:
                label.setText("Not downloaded yet")
                label.setStyleSheet(f"color: {theme.css(self._theme.muted)}; background: transparent;")

        size = self.selected_model()
        missing = self._missing_by_size[size]
        needed = local_needed_gb(size)
        parts: list[str] = []
        if missing is None:
            problem = self._missing_problem.get(size)
            parts.append("Download status unavailable" + (f" ({problem})" if problem else ""))
        elif not missing:
            parts.append("Downloaded")
        else:
            parts.append("Not downloaded yet")

        if self._server_check is None:
            server_ok = True
        else:
            server_ok = self._server_check.ok
            parts.append("llama-server ready" if server_ok else self._server_check.detail)

        low_mem = False
        if self._memory_problem:
            parts.append(f"Memory status unavailable ({self._memory_problem})")
        if self._free_gb is not None:
            if self._free_gb < needed:
                low_mem = True
                parts.append(f"{self._free_gb:.1f} GB available (~{needed:.0f} GB needed)")
            else:
                parts.append(f"{self._free_gb:.1f} GB memory available")

        if self._disk_gb is not None:
            disk = f"{self._disk_gb:.1f} GB disk space free"
            if missing:
                disk += f" (~{needed:.0f} GB recommended)"
            parts.append(disk)
        self.status_detail.setText(" · ".join(parts))

        if self._downloading:
            self.status_badge.setText("Downloading…")
            self._badge_kind = "warn"
            self.download_button.hide()
        elif missing:
            self.status_badge.setText("Needs download")
            self._badge_kind = "warn"
            self.download_button.setVisible(self.actions.download_local_model is not None)
        elif missing is None:
            self.status_badge.setText("Status unknown")
            self._badge_kind = "warn"
            self.download_button.hide()
        elif low_mem or not server_ok:
            self.status_badge.setText("Low memory" if low_mem else "Needs setup")
            self._badge_kind = "warn"
            self.download_button.hide()
        else:
            self.status_badge.setText("Ready")
            self._badge_kind = "ok"
            self.download_button.hide()

        self._style_badge()

    def _style_badge(self) -> None:
        c = semantic_colors(self._theme)
        if self._badge_kind == "ok":
            fg, bg = c["ok"], c["ok_soft"]
        elif self._badge_kind == "warn":
            fg, bg = c["warn"], c["accent_soft"]
        else:
            fg, bg = theme.css(self._theme.muted), theme.css(self._theme.raised)
        self.status_badge.setStyleSheet(
            f"color: {fg}; background: {bg}; border-radius: 999px; padding: 2px 9px;"
        )

    def _on_size_changed(self) -> None:
        if self._loading:
            return
        self.download_message.clear()
        self.download_message.hide()
        self._render_status()
        self.changed.emit()

    @Slot(int, object)
    def _on_download_progress(self, seq: int, info: object) -> None:
        if seq != self._dl_seq or self._closed:
            return
        assert isinstance(info, DownloadProgress)
        self.progress_label.setText(f"Downloading {info.file} ({info.index}/{info.count})…")
        frac = info.fraction
        if frac is None:
            self.progress_bar.setRange(0, 0)
            self.progress_bytes.setText(format_bytes(info.done_bytes) if info.done_bytes else "")
        else:
            self.progress_bar.setRange(0, 100)
            pct = round(frac * 100)
            self.progress_bar.setValue(pct)
            self.progress_bytes.setText(
                f"{pct}% · {format_bytes(info.done_bytes)} / {format_bytes(info.total_bytes)}"
            )

    @Slot(int, bool, bool, str)
    def _on_download_finished(self, seq: int, ok: bool, cancelled: bool, message: str) -> None:
        if seq != self._dl_seq or self._closed:
            return
        if self._dl_cancel is not None and self._dl_cancel.is_set():
            ok, cancelled, message = False, True, "Download cancelled."
        self._downloading = False
        self._dl_cancel = None
        self.progress_box.hide()
        self._set_card_buttons_enabled(True)
        if not ok:
            self.download_message.setText(message or "Download cancelled." if cancelled else message)
            self.download_message.show()
        self.refresh_status()
        self.download_state_changed.emit(False)
        self.changed.emit()
        on_done = getattr(self, "_pending_on_done", None)
        self._pending_on_done = None
        if on_done is not None:
            on_done(ok, message)


def _first_line(error: Exception) -> str:
    return str(error).strip().split("\n")[0] or type(error).__name__

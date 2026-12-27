"""Reusable local Speech model selector for Settings and Onboarding."""
from __future__ import annotations

import threading
from collections.abc import Callable
from functools import partial
from html import escape

from iso639 import Lang
from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..settings import Speech
from ..voice.audio import VoiceError
from ..voice.catalog import (
    LOCAL_SPEECH_MODELS,
    HardwareFit,
    LocalSpeechModelSpec,
    rank_local_speech_models,
    speech_model_fit,
)
from ..voice.languages import normalize_languages
from . import theme
from .setup_actions import SetupActions
from .widgets import format_bytes

_RAM = {
    HardwareFit.UNKNOWN: "RAM fit unknown",
    HardwareFit.FITS: "RAM fits",
    HardwareFit.TIGHT: "RAM tight",
    HardwareFit.INSUFFICIENT: "Not enough RAM",
}
_DISK = {
    HardwareFit.UNKNOWN: "Disk fit unknown",
    HardwareFit.FITS: "Disk fits",
    HardwareFit.TIGHT: "Disk space tight",
    HardwareFit.INSUFFICIENT: "Not enough disk space",
}
_LANGUAGE_NAMES = {
    code: Lang(code).name for code in set().union(*(model.languages for model in LOCAL_SPEECH_MODELS))
}


class _TransferSignals(QObject):
    progress = Signal(object, object)  # Byte counts can exceed Qt's 32-bit int.
    finished = Signal(str)


def _label(text: str = "", *, muted: bool = False) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setFont(theme.font(12))
    if muted:
        label.setObjectName("speechDetail")
    return label


class _SpeechRow(QFrame):
    def __init__(self, spec: LocalSpeechModelSpec) -> None:
        super().__init__()
        self.spec = spec
        self.setObjectName("speechRow")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(5)

        top = QHBoxLayout()
        self.select = QRadioButton(spec.name)
        self.select.setFont(theme.font(13, QFont.Weight.DemiBold))
        top.addWidget(self.select, 1)
        self.state = _label(muted=True)
        top.addWidget(self.state)
        self.action = QPushButton("Download")
        self.action.setObjectName("speechButton")
        top.addWidget(self.action)
        layout.addLayout(top)

        coverage = _label(f"{spec.language_summary} · {format_bytes(spec.download_bytes)}", muted=True)
        names = ", ".join(sorted(_LANGUAGE_NAMES[code] for code in spec.languages))
        coverage.setToolTip(f"<p>{escape(names)}</p>")
        layout.addWidget(coverage)

        ratings = QHBoxLayout()
        for name, value in (("Speed", spec.speed), ("Accuracy", spec.accuracy)):
            ratings.addWidget(_label(name, muted=True))
            meter = QProgressBar()
            meter.setObjectName("speechRating")
            meter.setAccessibleName(f"{spec.name} {name}")
            meter.setRange(0, 5)
            meter.setValue(value)
            meter.setTextVisible(False)
            meter.setFixedSize(52, 6)
            meter.setToolTip(f"{name} {value}/5")
            ratings.addWidget(meter)
            ratings.addSpacing(8)
        ratings.addStretch()
        layout.addLayout(ratings)
        self.fit = _label(muted=True)
        layout.addWidget(self.fit)

        self.progress = QProgressBar()
        self.progress.setAccessibleName(f"{spec.name} download progress")
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(7)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.message = _label(muted=True)
        self.message.setWordWrap(True)
        self.message.hide()
        layout.addWidget(self.message)

    def show_message(self, message: str) -> None:
        self.message.setText(message)
        self.message.setVisible(bool(message))


class SpeechSelector(QWidget):
    """Edit a local Speech draft and manage the cached files independently of Apply."""

    changed = Signal()

    def __init__(self, actions: SetupActions, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._actions = actions
        self._saved: Speech | None = None
        self._inferred: tuple[str, ...] = ()
        self._override: tuple[str, ...] | None = None
        self._cached: dict[str, bool | None] = {model.id: None for model in LOCAL_SPEECH_MODELS}
        self._memory: float | None = None
        self._disk: float | None = None
        self._select_recommendation = True
        self._transfer: _SpeechRow | None = None
        self._cancel: threading.Event | None = None
        self._signals = _TransferSignals()
        self._signals.progress.connect(self._progress)
        self._signals.finished.connect(self._finished)
        self._refresh = QTimer(self, interval=2000)
        self._refresh.timeout.connect(self.refresh_status)

        self._build()
        self._ranked_models()[0].select.setChecked(True)
        self.restyle()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        page.setObjectName("speechPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(9)
        scroll.setWidget(page)
        root.addWidget(scroll)

        title = _label("Speech model")
        title.setFont(theme.font(17, QFont.Weight.DemiBold))
        layout.addWidget(title)
        layout.addWidget(_label("Spoken languages"))
        self._chips = QGridLayout()
        self._chips.setAlignment(Qt.AlignmentFlag.AlignLeft)
        layout.addLayout(self._chips)
        language_controls = QHBoxLayout()
        self._language_picker = QComboBox()
        self._language_picker.setAccessibleName("Add language")
        self._language_picker.setEditable(True)
        self._language_picker.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._language_picker.setToolTip("Choose a language or enter its ISO language code.")
        self._language_picker.lineEdit().setPlaceholderText("Add a language…")
        self._language_picker.lineEdit().returnPressed.connect(self._add_language)
        self._language_picker.activated.connect(self._add_language)
        language_controls.addWidget(self._language_picker, 1)
        self._reset = QPushButton("Use Mac languages")
        self._reset.setObjectName("speechButton")
        self._reset.clicked.connect(lambda: self._set_languages(None))
        language_controls.addWidget(self._reset)
        layout.addLayout(language_controls)

        layout.addWidget(_label("Speed and Accuracy ratings are approximate.", muted=True))
        self._partial = _label(muted=True)
        self._partial.setWordWrap(True)
        layout.addWidget(self._partial)
        self._recommended = _label("Recommended")
        self._other = _label("Other Speech models")
        for heading in (self._recommended, self._other):
            heading.setFont(theme.font(13, QFont.Weight.DemiBold))
        self._catalog = QVBoxLayout()
        self._catalog.setSpacing(6)
        layout.addLayout(self._catalog)
        layout.addStretch()

        self._choices = QButtonGroup(self)
        self._choices.idClicked.connect(lambda: self.changed.emit())
        self._rows: dict[str, _SpeechRow] = {}
        for spec in LOCAL_SPEECH_MODELS:
            row = self._rows[spec.id] = _SpeechRow(spec)
            self._choices.addButton(row.select)
            row.action.clicked.connect(partial(self._act_on, row))
            self._catalog.addWidget(row)
        self._order: tuple[QWidget, ...] = tuple(self._rows.values())

    def load_speech(self, speech: Speech | None) -> None:
        """Load a saved choice, or preselect a recommendation for first-run setup."""
        self._saved = speech
        self._override = speech.languages if speech is not None else None
        self._select_recommendation = speech is None or speech.use != "local"
        selected = self._ranked_models()[0] if self._select_recommendation else self._rows[speech.model]
        selected.select.setChecked(True)
        if self.isVisible():
            self._load_languages()

    def _load_languages(self) -> None:
        self._inferred = normalize_languages(self._measure(self._actions.infer_speech_languages) or ())
        self._render_languages()
        self.refresh_status()

    def mark_saved(self, speech: Speech) -> None:
        self._saved = speech
        if self.isVisible():
            self.refresh_status()

    def draft_speech(self) -> Speech:
        model = next(row.spec.id for row in self._rows.values() if row.select.isChecked())
        return Speech(model=model, languages=self._override)

    def is_dirty(self) -> bool:
        return self.draft_speech() != self._saved

    def _languages(self) -> tuple[str, ...]:
        return self._inferred if self._override is None else self._override

    def _render_languages(self) -> None:
        while self._chips.count():
            chip = self._chips.takeAt(0).widget()
            chip.hide()
            chip.deleteLater()
        selected = self._languages()
        for index, code in enumerate(selected):
            name = Lang(code).name
            chip = QPushButton()
            display = chip.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, 220)
            chip.setText(f"{display}  ×")
            if display != name:
                chip.setToolTip(name)
            chip.setObjectName("speechButton")
            chip.setAccessibleName(f"Remove {name}")
            chip.clicked.connect(partial(self._remove_language, code))
            self._chips.addWidget(chip, index // 2, index % 2, Qt.AlignmentFlag.AlignLeft)
            chip.show()

        self._reset.setEnabled(self._override is not None)
        self._language_picker.clear()
        for code, name in sorted(_LANGUAGE_NAMES.items(), key=lambda entry: entry[1]):
            if code not in selected:
                self._language_picker.addItem(name, code)
        self._language_picker.setCurrentIndex(-1)

    def _add_language(self) -> None:
        picker = self._language_picker
        text = picker.currentText().strip()
        match = picker.findText(text, Qt.MatchFlag.MatchFixedString)
        added = (picker.itemData(match),) if match >= 0 else normalize_languages((text,))
        if added and added[0] not in self._languages():
            self._set_languages((*self._languages(), added[0]))
            picker.setToolTip("Choose a language or enter its ISO language code.")
        elif text and not added:
            picker.setToolTip("Choose a language from the list or enter a valid ISO language code.")

    def _remove_language(self, code: str) -> None:
        self._set_languages(tuple(language for language in self._languages() if language != code))

    def _set_languages(self, languages: tuple[str, ...] | None) -> None:
        self._override = languages
        self._render_languages()
        self._render_catalog()
        self.changed.emit()

    def showEvent(self, event) -> None:
        self._load_languages()
        self._refresh.start()
        self.changed.emit()
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        self._refresh.stop()
        super().hideEvent(event)

    @staticmethod
    def _measure(reader: Callable | None, *args):
        if reader is not None:
            try:
                return reader(*args)
            except Exception:  # noqa: BLE001 - unavailable data has an explicit display state
                return None

    def refresh_status(self) -> None:
        self._memory = self._measure(self._actions.available_memory_gb)
        self._disk = self._measure(self._actions.available_disk_gb)
        self._cached = {
            model: self._measure(self._actions.speech_model_cached, model) for model in self._rows
        }
        self._render_catalog()
        if self._select_recommendation:
            self._ranked_models()[0].select.setChecked(True)
            self._select_recommendation = False

    def _ranked_models(self) -> tuple[_SpeechRow, ...]:
        ranked = rank_local_speech_models(
            self._languages(),
            available_memory_gb=self._memory,
            available_disk_gb=self._disk,
            cached_ids={model for model, cached in self._cached.items() if cached},
        )
        return tuple(self._rows[spec.id] for spec in ranked)

    def _render_catalog(self) -> None:
        ranked = self._ranked_models()
        wanted = set(self._languages())
        best = len(wanted & ranked[0].spec.languages)
        recommended = [row for row in ranked if len(wanted & row.spec.languages) == best]
        others = [row for row in ranked if row not in recommended]
        order = (self._recommended, *recommended)
        if others:
            order += (self._other, *others)
        if order != self._order:
            for widget in self._order:
                self._catalog.removeWidget(widget)
            for widget in order:
                self._catalog.addWidget(widget)
            self._other.setVisible(bool(others))
            self._order = order
        self._partial.setText("No Speech model covers every selected language. Closest matches are shown first.")
        self._partial.setVisible(best < len(wanted))

        for row in ranked:
            self._render_row(row)

    def _render_row(self, row: _SpeechRow) -> None:
        spec = row.spec
        cached = self._cached[spec.id]
        active = self._saved is not None and self._saved.use == "local" and self._saved.model == spec.id
        memory, disk = speech_model_fit(spec, self._memory, self._disk, cached=bool(cached))
        row.fit.setText(f"{_RAM[memory]} · {'No download needed' if cached else _DISK[disk]}")
        row.fit.setToolTip(
            f"About {spec.ram_gb:g} GB RAM needed"
            + (f" · {self._memory:.1f} GB available" if self._memory is not None else "")
            + (f"\n{self._disk:.1f} GB disk space free" if self._disk is not None else "")
        )
        status = {True: "Downloaded", False: "Not downloaded", None: "Download status unknown"}[cached]
        if row is self._transfer:
            status = "Cancelling…" if self._cancel.is_set() else "Downloading…"
        row.state.setText(f"Active · {status}" if active else status)

        if row is self._transfer:
            row.action.setText("Cancel")
            row.action.setAccessibleName("Cancel")
            row.action.setEnabled(not self._cancel.is_set())
            row.action.show()
            return

        action = "Remove" if cached else "Download"
        row.action.setText(action)
        row.action.setAccessibleName(f"{action} {spec.name}")
        row.action.setEnabled(self._transfer is None)
        row.action.setVisible(
            (not active and self._actions.remove_speech_model is not None) if cached
            else self._actions.download_speech_model is not None
        )

    def _act_on(self, row: _SpeechRow) -> None:
        if self._transfer is row:
            self.cancel_download()
        elif self._transfer is None:
            if self._cached.get(row.spec.id):
                self._remove_cached(row)
            else:
                self.start_download(row.spec.id)

    def _remove_cached(self, row: _SpeechRow) -> None:
        if self._saved and self._saved.use == "local" and self._saved.model == row.spec.id:
            return
        remove = self._actions.remove_speech_model
        if remove is None:
            return
        try:
            remove(row.spec.id)
            row.show_message("")
        except Exception:  # noqa: BLE001 - cache paths and library errors stay out of Settings
            row.show_message("Could not remove the cached Speech model. Try again.")
        self.refresh_status()

    def start_download(self, model: str | None = None) -> bool:
        model = model or self.draft_speech().model
        download = self._actions.download_speech_model
        if self._transfer is not None or download is None or self._cached.get(model):
            return False
        row = self._transfer = self._rows[model]
        cancel = self._cancel = threading.Event()
        signals = self._signals

        def run() -> None:
            message = ""
            try:
                download(model, signals.progress.emit, cancel)
            except VoiceError as error:
                message = str(error)
            except Exception:  # noqa: BLE001 - unexpected failures still release the controls
                message = "Could not download the Speech model. Try again."
            signals.finished.emit(message)

        row.progress.setRange(0, 0)
        row.progress.show()
        row.show_message("Preparing download…")
        self._render_catalog()
        threading.Thread(target=run, name="speech-download", daemon=True).start()
        return True

    def cancel_download(self) -> bool:
        if self._cancel is None:
            return False
        self._cancel.set()
        if self._transfer is not None:
            self._transfer.show_message("Cancelling download…")
            self._render_row(self._transfer)
        return True

    @Slot(object, object)
    def _progress(self, done: int, total: int) -> None:
        row = self._transfer
        if row is None or self._cancel.is_set():
            return
        row.progress.setRange(0, 100 if total else 0)
        if total:
            row.progress.setValue(min(100, round(100 * done / total)))
        row.show_message(f"{format_bytes(done)} / {format_bytes(total)}" if total else format_bytes(done))

    @Slot(str)
    def _finished(self, message: str) -> None:
        row = self._transfer
        if row is None:
            return
        if self._cancel.is_set():
            message = "Download cancelled."
        self._transfer = self._cancel = None
        row.progress.hide()
        row.show_message(message)
        self.refresh_status()

    def restyle(self) -> None:
        t = theme.current()
        self.setPalette(theme.palette(t))
        self.setStyleSheet(
            f"QWidget#speechPage {{ background: {theme.css(t.surface)}; }}"
            f"QFrame#speechRow {{ background: {theme.css(t.raised)};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 8px; }}"
            f"QLabel#speechDetail {{ color: {theme.css(t.muted)}; background: transparent; }}"
            f"QRadioButton {{ background: transparent; }}"
            f"QPushButton#speechButton {{ background: {theme.css(t.surface)};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 6px; padding: 4px 8px; }}"
            f"QPushButton#speechButton:hover {{ background: {theme.css(t.hover)}; }}"
            f"QPushButton#speechButton:disabled {{ color: {theme.css(t.muted)}; }}"
            f"QProgressBar {{ border: 0; border-radius: 3px; background: {theme.css(t.border)}; }}"
            f"QProgressBar::chunk {{ border-radius: 3px; background: {theme.css(t.accent)}; }}"
            + theme.scrollbar_qss(t)
        )

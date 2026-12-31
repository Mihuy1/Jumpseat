"""Reusable Speech model selector for Settings and Onboarding."""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from functools import partial
from html import escape

from iso639 import Lang
from PySide6.QtCore import QObject, QSignalBlocker, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ..diagnostics import redacted
from ..settings import GEMINI_HOST, Speech
from ..voice.audio import VoiceError
from ..voice.catalog import (
    LOCAL_SPEECH_MODELS,
    HardwareFit,
    LocalSpeechModelSpec,
    rank_local_speech_models,
    speech_model_fit,
)
from ..voice.download import SpeechDownload
from ..voice.gemini import GEMINI_SPEECH_MODELS, CloudSpeechModelSpec, gemini_speech_model_id
from ..voice.languages import normalize_languages
from . import theme
from .cloud_form import StyledComboBox, form_controls_qss, semantic_colors
from .doctor import Check
from .setup_actions import SetupActions
from .widgets import FlowLayout, format_bytes

log = logging.getLogger(__name__)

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


class _SpeechSignals(QObject):
    progress = Signal(object, object, object)  # Byte counts can exceed Qt's 32-bit int.
    finished = Signal(object, str)
    tested = Signal(int, object)


def _label(text: str = "", *, muted: bool = False) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setFont(theme.font(12))
    if muted:
        label.setObjectName("speechDetail")
    return label


def _button(text: str, role: str = "secondaryBtn") -> QPushButton:
    button = QPushButton(text)
    button.setObjectName(role)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setFont(theme.font(12, QFont.Weight.Medium))
    return button


_TEST_PROMPT = "Test the Gemini connection to continue."


class _SelectableSpeechRow(QFrame):
    def __init__(self, radio_text: str) -> None:
        super().__init__()
        self.setObjectName("speechRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._body = QVBoxLayout(self)
        self._body.setContentsMargins(12, 8, 12, 8)
        self._body.setSpacing(5)

        self._top = QHBoxLayout()
        self.select = QRadioButton(radio_text)
        self.select.setFont(theme.font(13, QFont.Weight.DemiBold))
        self.select.toggled.connect(self._highlight)
        self._top.addWidget(self.select)
        self._top.addStretch()
        self.state = _label(muted=True)
        self._top.addWidget(self.state)
        self._body.addLayout(self._top)

    def _add_ratings(self, model_name: str, speed: int, accuracy: int) -> None:
        ratings = QHBoxLayout()
        for name, value in (("Speed", speed), ("Accuracy", accuracy)):
            ratings.addWidget(_label(name, muted=True))
            meter = QProgressBar()
            meter.setObjectName("speechRating")
            meter.setAccessibleName(f"{model_name} {name}")
            meter.setRange(0, 5)
            meter.setValue(value)
            meter.setTextVisible(False)
            meter.setFixedSize(52, 6)
            meter.setToolTip(f"{name} {value}/5")
            ratings.addWidget(meter)
            ratings.addSpacing(8)
        ratings.addStretch()
        self._body.addLayout(ratings)

    def set_state(self, text: str, *, current: bool) -> None:
        self.state.setText(text)
        self.state.setVisible(bool(text))
        name = "speechCurrent" if current else "speechDetail"
        if self.state.objectName() != name:
            self.state.setObjectName(name)
            self.state.style().unpolish(self.state)
            self.state.style().polish(self.state)

    def _highlight(self, selected: bool) -> None:
        self.setProperty("selected", selected)
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def mouseReleaseEvent(self, event) -> None:
        if (event.button() == Qt.MouseButton.LeftButton
                and self.rect().contains(event.position().toPoint())):
            if not self.select.isChecked():
                self.select.click()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class _SpeechRow(_SelectableSpeechRow):
    def __init__(self, spec: LocalSpeechModelSpec) -> None:
        super().__init__(spec.name)
        self.spec = spec
        self.action = _button("Download")
        self._top.addWidget(self.action)

        coverage = _label(f"{spec.language_summary} · {format_bytes(spec.download_bytes)}", muted=True)
        names = ", ".join(sorted(_LANGUAGE_NAMES[code] for code in spec.languages))
        coverage.setToolTip(f"<p>{escape(names)}</p>")
        self._body.addWidget(coverage)

        self._add_ratings(spec.name, spec.speed, spec.accuracy)
        self.fit = _label(muted=True)
        self._body.addWidget(self.fit)

        self.progress = QProgressBar()
        self.progress.setAccessibleName(f"{spec.name} download progress")
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(7)
        self.progress.hide()
        self._body.addWidget(self.progress)
        self.message = _label(muted=True)
        self.message.setWordWrap(True)
        self.message.hide()
        self._body.addWidget(self.message)

    def show_message(self, message: str) -> None:
        self.message.setText(message)
        self.message.setVisible(bool(message))


class _CloudSpeechRow(_SelectableSpeechRow):
    def __init__(self, spec: CloudSpeechModelSpec) -> None:
        super().__init__(spec.name)
        self.spec = spec
        self.state.hide()
        summary = _label(spec.summary, muted=True)
        summary.setWordWrap(True)
        self._body.addWidget(summary)
        self._add_ratings(spec.name, spec.speed, spec.accuracy)

    def set_current(self, current: bool) -> None:
        self.set_state("Current" if current else "", current=current)


class _OtherCloudSpeechRow(_SelectableSpeechRow):
    def __init__(self) -> None:
        super().__init__("Other model…")
        self.state.hide()
        subtitle = _label("Use a different Gemini Speech model ID.", muted=True)
        subtitle.setWordWrap(True)
        self._body.addWidget(subtitle)
        self.custom_input = QLineEdit()
        self.custom_input.setAccessibleName("Gemini Speech model ID")
        self.custom_input.setPlaceholderText("Gemini Speech model ID")
        self.custom_input.hide()
        self._body.addWidget(self.custom_input)
        self.error_label = _label()
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        self._body.addWidget(self.error_label)

    def set_current(self, current: bool) -> None:
        self.set_state("Current" if current else "", current=current)


class SpeechSelector(QWidget):
    """Edit a Speech draft and manage downloads and Gemini credentials."""

    changed = Signal()
    key_changed = Signal(str)
    cloud_test_changed = Signal()
    test_state_changed = Signal(bool, str, bool)  # (running, message, ok)

    def __init__(
        self, actions: SetupActions, parent: QWidget | None = None, *,
        require_cloud_test: bool = False,
        app_download: Callable[[], SpeechDownload | None] | None = None,
        resume_speech: Callable[[SpeechDownload], bool] | None = None,
    ) -> None:
        super().__init__(parent)
        self._actions = actions
        self._app_download = app_download
        self._resume_speech = resume_speech
        self._require_cloud_test = require_cloud_test
        self._theme = theme.current()
        self._saved: Speech | None = None
        self._inferred: tuple[str, ...] = ()
        self._override: tuple[str, ...] | None = None
        self._cached: dict[str, bool | None] = {model.id: None for model in LOCAL_SPEECH_MODELS}
        self._memory: float | None = None
        self._unreadable: set[tuple] = set()  # what couldn't be read the last time
        self._disk: float | None = None
        self._select_recommendation = True
        self._picked = False  # until the user picks a model, the choice follows the languages
        self._transfer: _SpeechRow | None = None
        self._download: SpeechDownload | None = None
        self._owns_download = False  # False while following the app's own download
        self._key_present = False
        self._editing_key = False
        self._test_sequence = 0
        self._testing = False
        self._test_ok = False
        self._last_cloud_selection: tuple[bool, str] | None = None
        self._signals = _SpeechSignals()
        self._signals.progress.connect(self._progress)
        self._signals.finished.connect(self._finished)
        self._signals.tested.connect(self._test_finished)
        self._refresh = QTimer(self, interval=2000)
        self._refresh.timeout.connect(self.refresh_status)

        self._build()
        self._ranked_models()[0].select.setChecked(True)
        self.restyle()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        scroll = self._scroll = QScrollArea()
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

        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = _label("Speech model")
        title.setFont(theme.font(17, QFont.Weight.DemiBold))
        desc = _label("Choose what turns your spoken words into text for a Request.", muted=True)
        desc.setWordWrap(True)
        title_col.addWidget(title)
        title_col.addWidget(desc)
        layout.addLayout(title_col)
        layout.addWidget(self._build_use_switch())

        layout.addWidget(_label("Spoken languages"))
        chips = QWidget()
        self._chips = FlowLayout(chips)
        layout.addWidget(chips)
        self._language_picker = StyledComboBox()
        self._language_picker.setAccessibleName("Add language")
        self._language_picker.setEditable(True)
        self._language_picker.setInsertPolicy(StyledComboBox.InsertPolicy.NoInsert)
        self._language_picker.setToolTip("Choose a language or enter its ISO language code.")
        self._language_picker.lineEdit().setPlaceholderText("Add a language…")
        self._language_picker.lineEdit().returnPressed.connect(self._add_language)
        self._language_picker.activated.connect(self._add_language)
        layout.addWidget(self._language_picker)

        self._local_page = QWidget()
        local_layout = QVBoxLayout(self._local_page)
        local_layout.setContentsMargins(0, 0, 0, 0)
        local_layout.setSpacing(9)
        layout.addWidget(self._local_page)
        local_layout.addWidget(_label("Speed and Accuracy ratings are approximate.", muted=True))
        self._partial = _label(muted=True)
        self._partial.setWordWrap(True)
        local_layout.addWidget(self._partial)
        self._recommended = _label("Recommended")
        self._other = _label("Other Speech models")
        for heading in (self._recommended, self._other):
            heading.setFont(theme.font(13, QFont.Weight.DemiBold))
        self._catalog = QVBoxLayout()
        self._catalog.setSpacing(6)
        local_layout.addLayout(self._catalog)

        self._cloud_page = self._build_cloud()
        self._cloud_page.hide()
        layout.addWidget(self._cloud_page)
        layout.addStretch()

        self._choices = QButtonGroup(self)
        self._choices.idClicked.connect(self._pick)
        self._rows: dict[str, _SpeechRow] = {}
        for spec in LOCAL_SPEECH_MODELS:
            row = self._rows[spec.id] = _SpeechRow(spec)
            self._choices.addButton(row.select)
            row.action.clicked.connect(partial(self._act_on, row))
            self._catalog.addWidget(row)
        self._order: tuple[QWidget, ...] = tuple(self._rows.values())

    def _build_use_switch(self) -> QFrame:
        switch = QFrame()
        switch.setObjectName("useSwitch")
        layout = QHBoxLayout(switch)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(2)
        self._local_button = QPushButton("Local")
        self._cloud_button = QPushButton("Cloud")
        self._use_group = QButtonGroup(switch)
        for button in (self._local_button, self._cloud_button):
            button.setCheckable(True)
            button.setObjectName("useSegBtn")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            self._use_group.addButton(button)
            layout.addWidget(button, 1)
        self._local_button.setChecked(True)
        self._use_group.buttonToggled.connect(self._use_changed)
        return switch

    def _build_cloud(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)

        key_row = QHBoxLayout()
        self._key_status = _label(muted=True)
        self._key_status.setWordWrap(True)
        self._replace_key = _button("Replace key…")
        self._replace_key.clicked.connect(self._toggle_key_editor)
        key_row.addWidget(self._key_status, 1)
        key_row.addWidget(self._replace_key)
        layout.addLayout(key_row)

        self._key_editor = QWidget()
        edit_row = QHBoxLayout(self._key_editor)
        edit_row.setContentsMargins(0, 0, 0, 0)
        self._key_input = QLineEdit()
        self._key_input.setAccessibleName("Gemini API key")
        self._key_input.setPlaceholderText("Paste Gemini API key…")
        self._key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_input.returnPressed.connect(self._save_gemini_key)
        save = _button("Save key", "accentBtn")
        save.clicked.connect(self._save_gemini_key)
        edit_row.addWidget(self._key_input, 1)
        edit_row.addWidget(save)
        layout.addWidget(self._key_editor)

        layout.addWidget(_label("Speed and Accuracy ratings are approximate.", muted=True))

        cloud_catalog = QVBoxLayout()
        cloud_catalog.setSpacing(6)
        layout.addLayout(cloud_catalog)

        self._cloud_choices = QButtonGroup(self)
        self._cloud_choices.idClicked.connect(self._pick_cloud)
        self._cloud_rows: dict[str, _CloudSpeechRow] = {}

        recommended_specs = [spec for spec in GEMINI_SPEECH_MODELS if spec.recommended]
        other_specs = [spec for spec in GEMINI_SPEECH_MODELS if not spec.recommended]

        if recommended_specs:
            cloud_recommended = _label("Recommended")
            cloud_recommended.setFont(theme.font(13, QFont.Weight.DemiBold))
            cloud_catalog.addWidget(cloud_recommended)
            for spec in recommended_specs:
                row = self._cloud_rows[spec.id] = _CloudSpeechRow(spec)
                self._cloud_choices.addButton(row.select)
                cloud_catalog.addWidget(row)

        cloud_other = _label("Other Speech models")
        cloud_other.setFont(theme.font(13, QFont.Weight.DemiBold))
        cloud_catalog.addWidget(cloud_other)
        for spec in other_specs:
            row = self._cloud_rows[spec.id] = _CloudSpeechRow(spec)
            self._cloud_choices.addButton(row.select)
            cloud_catalog.addWidget(row)

        self._other_cloud_row = _OtherCloudSpeechRow()
        self._gemini_custom = self._other_cloud_row.custom_input
        self._model_error = self._other_cloud_row.error_label
        self._gemini_custom.textChanged.connect(lambda _: self._cloud_model_changed())
        self._cloud_choices.addButton(self._other_cloud_row.select)
        cloud_catalog.addWidget(self._other_cloud_row)

        self._test_bar = QFrame()
        self._test_bar.setObjectName("quietCard")
        test_row = QHBoxLayout(self._test_bar)
        test_row.setContentsMargins(13, 9, 13, 9)
        test_row.setSpacing(10)
        self._test_status = _label()
        self._test_status.setFont(theme.font(11.5))
        self._test_status.setWordWrap(True)
        self._test_button = _button("Test connection")
        self._test_button.setToolTip("Check access to the selected Gemini Speech model.")
        self._test_button.clicked.connect(self.test_connection)
        test_row.addWidget(self._test_status, 1)
        test_row.addWidget(self._test_button)
        self._test_bar.setVisible(self._require_cloud_test)
        layout.addWidget(self._test_bar)
        return page

    def is_cloud_mode(self) -> bool:
        return self._cloud_button.isChecked()

    def can_test_cloud(self) -> bool:
        return (
            self._cloud_button.isChecked()
            and self._actions.test_cloud_speech is not None
            and self._key_present
            and not self._editing_key
            and not self._testing
            and not self._cloud_model_error()
        )

    def load_speech(self, speech: Speech | None) -> None:
        """Load a saved choice, or preselect a recommendation for first-run setup."""
        self._scroll.verticalScrollBar().setValue(0)
        self._saved = speech
        self._override = speech.languages if speech is not None else None
        cloud = speech is not None and speech.use == "cloud"
        self._select_recommendation = speech is None or cloud
        self._picked = not self._select_recommendation
        selected = self._ranked_models()[0] if self._select_recommendation else self._rows[speech.model]
        selected.select.setChecked(True)
        model = speech.model if cloud else GEMINI_SPEECH_MODELS[0].id
        with QSignalBlocker(self._cloud_choices), QSignalBlocker(self._gemini_custom):
            if model in self._cloud_rows:
                self._cloud_rows[model].select.setChecked(True)
                self._gemini_custom.setText("")
            else:
                self._other_cloud_row.select.setChecked(True)
                self._gemini_custom.setText(model)
        with QSignalBlocker(self._use_group):
            (self._cloud_button if cloud else self._local_button).setChecked(True)
        self._clear_key_editor()
        if self.isVisible():
            self._load_languages()
        self._render_cloud_rows()
        self._sync_mode()
        self._cloud_model_changed(force_reset=True)

    def _load_languages(self) -> None:
        self._inferred = normalize_languages(self._measure(self._actions.infer_speech_languages) or ())
        self._render_languages()

    def mark_saved(self, speech: Speech) -> None:
        if speech.use == "local" and not self._is_active(speech.model):
            self._scroll.verticalScrollBar().setValue(0)
        self._saved = speech
        self._render_cloud_rows()
        if self.isVisible() and self._local_button.isChecked():
            self.refresh_status()

    def draft_speech(self) -> Speech:
        if self._cloud_button.isChecked():
            return Speech("cloud", self._gemini_model(), self._override)
        model = next(row.spec.id for row in self._rows.values() if row.select.isChecked())
        return Speech(model=model, languages=self._override)

    def is_dirty(self) -> bool:
        return self.draft_speech() != self._saved

    def validation_error(self) -> str:
        if self._local_button.isChecked():
            return ""
        error = self._cloud_model_error()
        if error or not self._require_cloud_test:
            return error
        if not self._key_present:
            return "Save a Gemini API key on the Speech step."
        if not self._test_ok or self._editing_key:
            return "Test the Gemini connection on the Speech step before continuing."
        return ""

    def _cloud_model_error(self) -> str:
        try:
            gemini_speech_model_id(self._gemini_model())
        except VoiceError as error:
            return str(error)
        return ""

    def _gemini_model(self) -> str:
        if self._other_cloud_row.select.isChecked():
            return self._gemini_custom.text().strip()
        for model_id, row in self._cloud_rows.items():
            if row.select.isChecked():
                return model_id
        return GEMINI_SPEECH_MODELS[0].id

    def _cloud_model_changed(self, *, force_reset: bool = False) -> None:
        custom_selected = self._other_cloud_row.select.isChecked()
        self._gemini_custom.setVisible(custom_selected)
        error = self._cloud_model_error() if self._cloud_button.isChecked() else ""
        self._model_error.setText(error)
        self._model_error.setVisible(bool(error) and custom_selected)
        selection = (custom_selected, self._gemini_model())
        if force_reset or selection != self._last_cloud_selection:
            self._last_cloud_selection = selection
            self._reset_cloud_test()
        self.changed.emit()

    def _pick_cloud(self) -> None:
        self._cloud_model_changed()
        if self._other_cloud_row.select.isChecked():
            self._gemini_custom.setFocus(Qt.FocusReason.OtherFocusReason)
            # The card grows for the input once the layout has run.
            QTimer.singleShot(0, self, lambda: self._scroll.ensureWidgetVisible(self._other_cloud_row))

    def _render_cloud_rows(self) -> None:
        saved_cloud = (
            self._saved.model
            if self._saved is not None and self._saved.use == "cloud"
            else None
        )
        for model_id, row in self._cloud_rows.items():
            row.set_current(saved_cloud == model_id)
        self._other_cloud_row.set_current(
            saved_cloud is not None and saved_cloud not in self._cloud_rows
        )

    def _use_changed(self, _button: QPushButton, checked: bool) -> None:
        if checked:
            self._clear_key_editor()
            self._sync_mode()
            self._cloud_model_changed(force_reset=True)

    def _sync_mode(self) -> None:
        cloud = self._cloud_button.isChecked()
        self._cloud_page.setVisible(cloud)
        self._local_page.setVisible(not cloud)
        self._refresh.stop()
        if cloud:
            self._render_cloud_rows()
        if self.isVisible():
            if cloud:
                self._refresh_gemini_key()
            else:
                self.refresh_status()
                self._refresh.start()

    def _refresh_gemini_key(self) -> None:
        present = self._measure(self._actions.has_key, GEMINI_HOST)
        if self._key_present != bool(present):
            self._reset_cloud_test()
        self._key_present = bool(present)
        if present is None:
            status = "Could not check the Gemini API key in macOS Keychain."
        elif present:
            status = "Saved in macOS Keychain · Gemini API key"
        else:
            status = "Save a Gemini API key in macOS Keychain to test the connection."
        self._key_status.setText(status)
        self._show_key_editor()

    def gemini_key_changed(self, host: str) -> None:
        if host == GEMINI_HOST:
            self._reset_cloud_test()
            if self.isVisible() and self._cloud_button.isChecked():
                self._refresh_gemini_key()
            self.cloud_test_changed.emit()

    def _show_key_editor(self) -> None:
        self._key_editor.setVisible(not self._key_present or self._editing_key)
        self._replace_key.setVisible(self._key_present)
        self._replace_key.setText("Cancel" if self._editing_key else "Replace key…")
        self._sync_test_button()

    def _clear_key_editor(self) -> None:
        self._editing_key = False
        self._key_input.clear()

    def _toggle_key_editor(self) -> None:
        self._editing_key = not self._editing_key
        self._key_input.clear()
        self._show_key_editor()
        if self._editing_key:
            self._key_input.setFocus()
        self.cloud_test_changed.emit()

    def _save_gemini_key(self) -> None:
        value = self._key_input.text().strip()
        if not value:
            self._key_status.setText("Enter a Gemini API key.")
            return
        try:
            self._actions.save_key(GEMINI_HOST, value)
        except Exception as error:
            log.warning("Saving the Gemini key failed: %s", type(error).__name__,
                        exc_info=redacted(error))
            self._key_status.setText("Could not save the Gemini API key in macOS Keychain.")
            return
        self._clear_key_editor()
        self._reset_cloud_test()
        self._refresh_gemini_key()
        self.key_changed.emit(GEMINI_HOST)
        self.cloud_test_changed.emit()

    def _sync_test_button(self) -> None:
        self._test_button.setEnabled(self.can_test_cloud())

    def _apply_test_status_style(self) -> None:
        c = semantic_colors(self._theme)
        message = self._test_status.text()
        if self._testing or not message or message == _TEST_PROMPT:
            color = theme.css(self._theme.muted)
        else:
            color = c["ok"] if self._test_ok else theme.css(self._theme.accent)
        self._test_status.setStyleSheet(f"color: {color}")

    def _set_test_status(self, message: str, *, running: bool, ok: bool) -> None:
        self._test_status.setText(message)
        self._apply_test_status_style()
        self.test_state_changed.emit(running, message, ok)

    def _reset_cloud_test(self) -> None:
        self._test_sequence += 1
        self._testing = False
        self._test_ok = False
        message = _TEST_PROMPT if self._require_cloud_test else ""
        self._set_test_status(message, running=False, ok=False)
        self._sync_test_button()

    def test_connection(self) -> None:
        test = self._actions.test_cloud_speech
        if test is None or not self.can_test_cloud():
            return
        self._test_sequence += 1
        sequence = self._test_sequence
        draft = self.draft_speech()
        signals = self._signals
        self._testing = True
        self._test_ok = False
        self._set_test_status("Checking…", running=True, ok=False)
        self._sync_test_button()
        self.cloud_test_changed.emit()

        def run() -> None:
            try:
                check = test(draft)
            except Exception as error:
                log.warning("Testing the cloud Speech model failed: %s", type(error).__name__,
                            exc_info=redacted(error))
                check = Check("Speech model connection", False, "Could not test the Gemini connection.")
            signals.tested.emit(sequence, check)

        threading.Thread(target=run, name="test-cloud-speech", daemon=True).start()

    @Slot(int, object)
    def _test_finished(self, sequence: int, check: Check) -> None:
        if sequence == self._test_sequence:
            self._testing = False
            self._test_ok = check.ok
            message = check.detail if check.ok or not check.fix else check.fix
            self._set_test_status(message, running=False, ok=check.ok)
            self._sync_test_button()
            self.cloud_test_changed.emit()

    def _languages(self) -> tuple[str, ...]:
        return self._inferred if self._override is None else self._override

    def _render_languages(self) -> None:
        while self._chips.count():
            chip = self._chips.takeAt(0).widget()
            chip.hide()
            chip.deleteLater()
        selected = self._languages()
        for code in selected:
            name = Lang(code).name
            chip = _button("", "languageChip")
            display = chip.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, 220)
            chip.setText(f"{display}  ×")
            if len(selected) == 1:
                chip.setToolTip("Removing the last language restores your Mac’s languages.")
            elif display != name:
                chip.setToolTip(name)
            chip.setAccessibleName(f"Remove {name}")
            chip.clicked.connect(partial(self._remove_language, code))
            self._chips.addWidget(chip)
            chip.show()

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

    def _set_languages(self, languages: tuple[str, ...]) -> None:
        self._override = languages or None
        self._render_languages()
        self._render_catalog()
        if not self._picked:
            self._ranked_models()[0].select.setChecked(True)
        self.changed.emit()

    def _pick(self) -> None:
        self._picked = True
        self.changed.emit()

    def showEvent(self, event) -> None:
        self._load_languages()
        self._sync_mode()
        self.changed.emit()
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        self._refresh.stop()
        self._clear_key_editor()
        if not (self._require_cloud_test and self._test_ok):
            self._reset_cloud_test()
        super().hideEvent(event)

    def _measure(self, reader: Callable | None, *args):
        """None when it can't be told. Logged once, as this is asked again every 2 s."""
        if reader is None:
            return None
        try:
            value = reader(*args)
        except Exception as error:
            if (reader, args) not in self._unreadable:
                self._unreadable.add((reader, args))
                log.warning("Reading the state of the Speech settings failed: %s", type(error).__name__,
                            exc_info=redacted(error))
            return None
        self._unreadable.discard((reader, args))
        return value

    def refresh_status(self) -> None:
        self._memory = self._measure(self._actions.available_memory_gb)
        self._disk = self._measure(self._actions.available_disk_gb)
        self._cached = {
            model: self._measure(self._actions.speech_model_cached, model) for model in self._rows
        }
        self._follow_app_download()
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
        current = [row for row in ranked if self._is_active(row.spec.id)]
        remaining = [row for row in ranked if row not in current]
        recommended = [row for row in remaining if len(wanted & row.spec.languages) == best]
        others = [row for row in remaining if row not in recommended]
        order = tuple(current)
        if recommended:
            order += (self._recommended, *recommended)
        if others:
            order += (self._other, *others)
        if order != self._order:
            for widget in self._order:
                self._catalog.removeWidget(widget)
            for widget in order:
                self._catalog.addWidget(widget)
            self._recommended.setVisible(bool(recommended))
            self._other.setVisible(bool(others))
            self._order = order
        self._partial.setText(
            "No Speech model covers every selected language. "
            + ("Closest matches appear under Recommended." if recommended
               else "Your current model is the closest match.")
        )
        self._partial.setVisible(best < len(wanted))

        for row in ranked:
            self._render_row(row)

    def _render_row(self, row: _SpeechRow) -> None:
        spec = row.spec
        cached = self._cached[spec.id]
        active = self._is_active(spec.id)
        memory, disk = speech_model_fit(spec, self._memory, self._disk, cached=bool(cached))
        row.fit.setText(f"{_RAM[memory]} · {'No download needed' if cached else _DISK[disk]}")
        row.fit.setToolTip(
            f"About {spec.ram_gb:g} GB RAM needed"
            + (f" · {self._memory:.1f} GB available" if self._memory is not None else "")
            + (f"\n{self._disk:.1f} GB disk space free" if self._disk is not None else "")
        )
        status = {True: "Downloaded", False: "Not downloaded", None: "Download status unknown"}[cached]
        if row is self._transfer:
            status = "Cancelling…" if self._download.cancel.is_set() else "Downloading…"
        row.set_state(f"Current · {status}" if active else status, current=active)

        if row is self._transfer:
            row.action.setText("Cancel")
            row.action.setAccessibleName("Cancel")
            row.action.setEnabled(not self._download.cancel.is_set())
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

    def _is_active(self, model: str) -> bool:
        return self._saved is not None and self._saved.use == "local" and self._saved.model == model

    def _act_on(self, row: _SpeechRow) -> None:
        if self._transfer is row:
            self.cancel_download()
        elif self._transfer is None:
            if self._cached.get(row.spec.id):
                self._remove_cached(row)
            else:
                self.start_download(row.spec.id)

    def _remove_cached(self, row: _SpeechRow) -> None:
        if self._is_active(row.spec.id):
            return
        remove = self._actions.remove_speech_model
        if remove is None:
            return
        try:
            remove(row.spec.id)
            if self.downloading() == row.spec.id:
                self.take_download()  # finished, but there is no file to hand over anymore
            row.show_message("")
        except Exception as error:
            log.warning("Removing a Speech model failed: %s", type(error).__name__,
                        exc_info=redacted(error))
            row.show_message("Could not remove the cached Speech model. Try again.")
        self.refresh_status()

    def start_download(self, model: str | None = None) -> bool:
        model = model or self.draft_speech().model
        download = self._actions.download_speech_model
        self._follow_app_download(model)
        if model not in self._rows or self._transfer is not None or download is None or self._cached.get(model):
            return False
        job = SpeechDownload(model)
        self._show_download(job, lambda progress: job.run(download, progress), owned=True)
        if self._is_active(model) and self._resume_speech is not None and self._resume_speech(job):
            self._owns_download = False  # still shown here, but the app turns voice on when it is done
        return True

    def _follow_app_download(self, model: str | None = None) -> None:
        """Show what the app is already downloading instead of offering to fetch it a second time."""
        job = self._app_download() if self._app_download is not None else None
        if (job is None or job.finished or self._transfer is not None or self._cached.get(job.model)
                or model not in (None, job.model)):
            return

        def follow(progress: Callable[[int, int], None]) -> str:
            try:
                job.wait(progress)
            except VoiceError as error:
                return str(error)
            return ""

        self._show_download(job, follow, owned=False)

    def _show_download(self, job: SpeechDownload, work: Callable[..., str], *, owned: bool) -> None:
        row = self._transfer = self._rows[job.model]
        self._download, self._owns_download = job, owned
        signals = self._signals

        def run() -> None:
            message = work(lambda done, total: signals.progress.emit(job, done, total))
            signals.finished.emit(job, message)

        row.progress.setRange(0, 0)
        row.progress.show()
        row.show_message("Preparing download…")
        self._render_catalog()
        threading.Thread(target=run, name="speech-download", daemon=True).start()

    def prepare_download(self) -> None:
        speech = self.draft_speech()
        if self._download is not None and (speech.use != "local" or self._download.model != speech.model):
            self.discard_download()
        if speech.use == "local":
            self.start_download(speech.model)

    def discard_download(self) -> None:
        """Cancel this form's own transfer. One of the app is only no longer shown."""
        if self._owns_download:
            self.cancel_download()
        self.take_download()

    def take_download(self) -> SpeechDownload | None:
        """Hand off this form's own transfer, if any, without cancelling it or showing it further."""
        job, self._download = self._download, None
        owned, self._owns_download = self._owns_download, False
        row, self._transfer = self._transfer, None
        if row is not None:
            row.progress.hide()
            row.show_message("")
            self._render_catalog()
        return job if owned else None

    def downloading(self) -> str | None:
        return self._download.model if self._download is not None else None

    def cancel_active(self) -> bool:
        if self._local_button.isChecked():
            return self.cancel_download()
        if self._editing_key:
            self._toggle_key_editor()
            return True
        return False

    def cancel_download(self) -> bool:
        if self._transfer is None:
            return False
        self._download.cancel.set()
        self._transfer.show_message("Cancelling download…")
        self._render_row(self._transfer)
        return True

    @Slot(object, object, object)
    def _progress(self, job: SpeechDownload, done: int, total: int) -> None:
        row = self._transfer
        if row is None or job is not self._download or job.cancel.is_set() or not (done or total):
            return
        row.progress.setRange(0, 100 if total else 0)
        if total:
            row.progress.setValue(min(100, round(100 * done / total)))
        row.show_message(f"{format_bytes(done)} / {format_bytes(total)}" if total else format_bytes(done))

    @Slot(object, str)
    def _finished(self, job: SpeechDownload, message: str) -> None:
        row = self._transfer
        if row is None or job is not self._download:
            return
        if job.cancel.is_set():
            message = "Download cancelled."
        self._transfer = None
        row.progress.hide()
        row.show_message(message)
        self.refresh_status()

    def restyle(self) -> None:
        t = self._theme = theme.current()
        c = semantic_colors(t)
        self.setPalette(theme.palette(t))
        self.setStyleSheet(
            f"QWidget#speechPage {{ background: {theme.css(t.surface)}; }}"
            f"QFrame#speechRow {{ background: {c['group_bg']};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 10px; }}"
            f"QFrame#speechRow:hover {{ background: {theme.css(t.hover)}; }}"
            f"QFrame#speechRow[selected=true] {{ background: {c['accent_soft']};"
            f" border-color: {theme.css(t.accent)}; }}"
            f"QFrame#quietCard {{ background: {theme.css(t.raised)};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 9px; }}"
            f"QLabel#speechCurrent {{ color: {theme.css(t.accent)}; font-weight: 600; }}"
            f"QLabel#speechDetail {{ color: {theme.css(t.muted)}; background: transparent; }}"
            f"QRadioButton {{ background: transparent; color: {theme.css(t.text)}; spacing: 7px; }}"
            f"QRadioButton::indicator {{ width: 12px; height: 12px; border-radius: 8px;"
            f" border: 2px solid {theme.css(t.muted)}; background: {theme.css(t.surface)}; }}"
            f"QRadioButton::indicator:checked {{ border-color: {theme.css(t.accent)};"
            f" background: {theme.css(t.accent)}; }}"
            f"QPushButton#languageChip {{ background: {theme.css(t.raised)}; color: {theme.css(t.text)};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 12px; padding: 4px 10px; }}"
            f"QPushButton#languageChip:hover {{ color: {theme.css(t.accent)};"
            f" background: {theme.css(t.hover)}; }}"
            f"QProgressBar {{ border: 0; border-radius: 3px; background: {theme.css(t.border)}; }}"
            f"QProgressBar::chunk {{ border-radius: 3px; background: {theme.css(t.accent)}; }}"
            + form_controls_qss(t)
            + theme.use_switch_qss(t)
            + theme.scrollbar_qss(t)
        )
        self._model_error.setStyleSheet(f"color: {theme.css(t.accent)}")
        self._apply_test_status_style()
        self._language_picker.restyle(t)

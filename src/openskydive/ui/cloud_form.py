"""Reusable cloud model picker form shared by Settings (#3/#4/#5) and Onboarding (#8)."""
from __future__ import annotations

import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..settings import (
    CLOUD_SERVICES,
    THINKING,
    Cloud,
    CloudService,
    service_by_id,
    service_for_address,
    validate_cloud,
)
from . import theme
from .doctor import Check
from .setup_actions import SetupActions

OTHER_MODEL = "__other__"
CUSTOM_SERVICE = "custom"
CUSTOM_LABEL = "Custom (OpenAI-compatible)…"
CUSTOM_MODEL_HINT = (
    "Enter the model ID served by this endpoint. Vision and structured JSON output are required."
)
OTHER_CAUTION = (
    "Untested model — make sure it supports vision (for screenshot clicking) "
    "and structured JSON output, then run Test connection."
)
THINKING_LABELS = {
    "": "Service default",
    "none": "None",
    "minimal": "Minimal",
    "low": "Low",
    "medium": "Medium",
    "high": "High",
    "xhigh": "Extra high",
}


class _EscLineEdit(QLineEdit):
    """QLineEdit that emits escaped() instead of letting Escape bubble out."""

    escaped = Signal()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.escaped.emit()
            event.accept()
            return
        super().keyPressEvent(event)


def semantic_colors(t: theme.Theme) -> dict[str, str]:
    """Warm harmonized derived tokens matching the Settings mockup in Light and Dark."""
    dark = t.surface.lightness() < 128
    if dark:
        return {
            "group_bg": "#262624",
            "toolbar_bg": "#252523",
            "input_bg": theme.css(t.surface),
            "divider": "rgba(244, 243, 239, 0.10)",
            "accent_soft": "rgba(255, 157, 71, 0.14)",
            "accent_ring": "rgba(255, 157, 71, 0.35)",
            "ok": "#6cd090",
            "ok_soft": "rgba(108, 208, 144, 0.14)",
            "warn": "#ffbe78",
        }
    return {
        "group_bg": "#f8f6f2",
        "toolbar_bg": "#f4f2ed",
        "input_bg": theme.css(t.surface),
        "divider": "rgba(28, 27, 25, 0.10)",
        "accent_soft": "rgba(184, 74, 0, 0.10)",
        "accent_ring": "rgba(184, 74, 0, 0.28)",
        "ok": "#1f6f3d",
        "ok_soft": "rgba(31, 111, 61, 0.10)",
        "warn": "#8a5200",
    }


class _TestSignals(QObject):
    finished = Signal(int, object)


class CloudModelForm(QWidget):
    """Cloud service, Keychain key editor, tested-model picker, thinking, and Gemini speed tier."""

    changed = Signal()
    key_changed = Signal(str)
    test_state_changed = Signal(bool, str, bool)  # (running, message, ok)

    def __init__(
        self,
        actions: SetupActions,
        *,
        allow_custom: bool = False,
        show_advanced: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.actions = actions
        self.allow_custom = allow_custom
        self.show_advanced = show_advanced
        self._baseline = Cloud()
        self._loading = False
        self._closed = False
        self._test_seq = 0
        self._testing = False
        self._key_present = False
        self._last_key_host = ""
        self._theme = theme.current()
        self._test_signals = _TestSignals(self)
        self._test_signals.finished.connect(self._on_test_finished)
        self._build()
        self.restyle()
        self.load_cloud(Cloud())

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(10)

        self.card = QFrame()
        self.card.setObjectName("groupCard")
        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(0)

        # Service row
        self.service_row = QWidget()
        svc_layout = QHBoxLayout(self.service_row)
        svc_layout.setContentsMargins(14, 11, 14, 11)
        svc_layout.setSpacing(14)
        svc_meta = _meta(
            "Service",
            "Receives your Request, Current window text, and occasional screenshots.",
        )
        self.service_title, self.service_hint = svc_meta[1], svc_meta[2]
        self.service_combo = QComboBox()
        self.service_combo.setAccessibleName("Cloud service")
        self.service_combo.setMinimumWidth(224)
        for svc in CLOUD_SERVICES:
            self.service_combo.addItem(svc.label, svc.id)
        if self.allow_custom:
            self.service_combo.insertSeparator(self.service_combo.count())
            self.service_combo.addItem(CUSTOM_LABEL, CUSTOM_SERVICE)
        self.service_combo.currentIndexChanged.connect(self._on_service_changed)
        svc_layout.addLayout(svc_meta[0], 1)
        svc_layout.addWidget(self.service_combo)
        card_layout.addWidget(self.service_row)
        card_layout.addWidget(_divider())

        # Custom OpenAI-compatible Base URL & trust warning (Settings only, allow_custom=True)
        self.custom_url_row = QWidget()
        url_outer = QVBoxLayout(self.custom_url_row)
        url_outer.setContentsMargins(14, 11, 14, 11)
        url_outer.setSpacing(8)
        url_head = QHBoxLayout()
        url_head.setSpacing(14)
        url_meta = _meta(
            "Base URL",
            "Use https:// (plain http:// is allowed only for localhost, 127.0.0.1, or [::1]).",
        )
        self.custom_url_title, self.custom_url_hint = url_meta[1], url_meta[2]
        self.custom_url_input = QLineEdit()
        self.custom_url_input.setObjectName("monoInput")
        self.custom_url_input.setPlaceholderText("https://example.com/v1")
        self.custom_url_input.setAccessibleName("Custom base URL")
        self.custom_url_input.setMinimumWidth(224)
        self.custom_url_input.textChanged.connect(self._on_custom_url_changed)
        url_head.addLayout(url_meta[0], 1)
        url_head.addWidget(self.custom_url_input)
        url_outer.addLayout(url_head)
        self.custom_url_error = QLabel("")
        self.custom_url_error.setTextFormat(Qt.TextFormat.PlainText)
        self.custom_url_error.setWordWrap(True)
        self.custom_url_error.setFont(theme.font(11.5))
        self.custom_url_error.hide()
        url_outer.addWidget(self.custom_url_error)
        self.custom_trust_warning = QLabel("")
        self.custom_trust_warning.setObjectName("cautionBanner")
        self.custom_trust_warning.setTextFormat(Qt.TextFormat.PlainText)
        self.custom_trust_warning.setWordWrap(True)
        self.custom_trust_warning.setFont(theme.font(11.5))
        url_outer.addWidget(self.custom_trust_warning)
        self.custom_url_divider = _divider()
        self.custom_url_row.hide()
        self.custom_url_divider.hide()
        card_layout.addWidget(self.custom_url_row)
        card_layout.addWidget(self.custom_url_divider)

        # Credentials row (per-host macOS Keychain)
        self.key_row = QWidget()
        key_outer = QVBoxLayout(self.key_row)
        key_outer.setContentsMargins(14, 11, 14, 11)
        key_outer.setSpacing(8)
        key_head = QHBoxLayout()
        key_head.setSpacing(10)
        key_meta = _meta("API key", "Stored in macOS Keychain for this host only.")
        self.key_title, self.key_status = key_meta[1], key_meta[2]
        self.key_status.setTextFormat(Qt.TextFormat.PlainText)
        self.add_key_button = QPushButton("Add key…")
        self.add_key_button.setObjectName("secondaryBtn")
        self.add_key_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_key_button.clicked.connect(self._open_key_editor)
        self.remove_key_button = QPushButton("Remove")
        self.remove_key_button.setObjectName("quietBtn")
        self.remove_key_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remove_key_button.clicked.connect(self._remove_key)
        key_head.addLayout(key_meta[0], 1)
        key_head.addWidget(self.remove_key_button)
        key_head.addWidget(self.add_key_button)
        key_outer.addLayout(key_head)

        self.key_editor = QWidget()
        edit_col = QVBoxLayout(self.key_editor)
        edit_col.setContentsMargins(0, 2, 0, 0)
        edit_col.setSpacing(6)
        edit_row = QHBoxLayout()
        edit_row.setSpacing(6)
        self.key_input = _EscLineEdit()
        self.key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_input.setPlaceholderText("Paste API key…")
        self.key_input.setAccessibleName("API key")
        self.key_input.returnPressed.connect(self._save_key)
        self.key_input.escaped.connect(self.cancel_inline_edit)
        self.save_key_button = QPushButton("Save")
        self.save_key_button.setObjectName("accentBtn")
        self.save_key_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_key_button.clicked.connect(self._save_key)
        self.cancel_key_button = QPushButton("Cancel")
        self.cancel_key_button.setObjectName("secondaryBtn")
        self.cancel_key_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_key_button.clicked.connect(self.cancel_inline_edit)
        edit_row.addWidget(self.key_input, 1)
        edit_row.addWidget(self.save_key_button)
        edit_row.addWidget(self.cancel_key_button)
        edit_col.addLayout(edit_row)
        self.key_error = QLabel("")
        self.key_error.setTextFormat(Qt.TextFormat.PlainText)
        self.key_error.setWordWrap(True)
        self.key_error.setFont(theme.font(11.5))
        self.key_error.hide()
        edit_col.addWidget(self.key_error)
        self.key_editor.hide()
        key_outer.addWidget(self.key_editor)
        card_layout.addWidget(self.key_row)
        card_layout.addWidget(_divider())

        # Model row (tested dropdown + "Other model…" reveal)
        self.model_row = QWidget()
        model_outer = QVBoxLayout(self.model_row)
        model_outer.setContentsMargins(14, 11, 14, 11)
        model_outer.setSpacing(8)
        model_head = QHBoxLayout()
        model_head.setSpacing(14)
        model_meta = _meta(
            "Model",
            "Vision support lets OpenSkydive click items apps don’t describe.",
        )
        self.model_title, self.model_hint = model_meta[1], model_meta[2]
        self.model_combo = QComboBox()
        self.model_combo.setAccessibleName("Model")
        self.model_combo.setMinimumWidth(224)
        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        self.custom_model_input = QLineEdit()
        self.custom_model_input.setObjectName("monoInput")
        self.custom_model_input.setPlaceholderText("e.g. my-vision-model")
        self.custom_model_input.setAccessibleName("Custom model ID")
        self.custom_model_input.setMinimumWidth(224)
        self.custom_model_input.textChanged.connect(self._on_draft_changed)
        self.custom_model_input.hide()
        model_head.addLayout(model_meta[0], 1)
        model_head.addWidget(self.model_combo)
        model_head.addWidget(self.custom_model_input)
        model_outer.addLayout(model_head)

        self.other_box = QFrame()
        self.other_box.setObjectName("otherBox")
        other_layout = QVBoxLayout(self.other_box)
        other_layout.setContentsMargins(10, 9, 10, 9)
        other_layout.setSpacing(6)
        other_label = QLabel("Model ID")
        other_label.setFont(theme.font(11.5, QFont.Weight.DemiBold))
        self.other_label = other_label
        self.other_input = QLineEdit()
        self.other_input.setObjectName("monoInput")
        self.other_input.setPlaceholderText("e.g. gemini-3.8-flash")
        self.other_input.setAccessibleName("Custom model ID")
        self.other_input.textChanged.connect(self._on_draft_changed)
        self.other_caution = QLabel(OTHER_CAUTION)
        self.other_caution.setObjectName("cautionBanner")
        self.other_caution.setWordWrap(True)
        self.other_caution.setFont(theme.font(11.5))
        other_layout.addWidget(other_label)
        other_layout.addWidget(self.other_input)
        other_layout.addWidget(self.other_caution)
        self.other_box.hide()
        model_outer.addWidget(self.other_box)
        card_layout.addWidget(self.model_row)

        # Thinking row
        self.thinking_divider = _divider()
        self.thinking_row = QWidget()
        think_layout = QHBoxLayout(self.thinking_row)
        think_layout.setContentsMargins(14, 11, 14, 11)
        think_layout.setSpacing(14)
        think_meta = _meta(
            "Thinking",
            "More thinking helps tricky Requests, with slightly longer waits.",
        )
        self.thinking_title, self.thinking_hint = think_meta[1], think_meta[2]
        self.thinking_combo = QComboBox()
        self.thinking_combo.setAccessibleName("Thinking level")
        self.thinking_combo.setMinimumWidth(152)
        for value in THINKING:
            self.thinking_combo.addItem(THINKING_LABELS[value], value)
        self.thinking_combo.currentIndexChanged.connect(self._on_draft_changed)
        think_layout.addLayout(think_meta[0], 1)
        think_layout.addWidget(self.thinking_combo)
        card_layout.addWidget(self.thinking_divider)
        card_layout.addWidget(self.thinking_row)

        # Speed tier row (Gemini only)
        self.tier_divider = _divider()
        self.tier_row = QWidget()
        tier_layout = QHBoxLayout(self.tier_row)
        tier_layout.setContentsMargins(14, 11, 14, 11)
        tier_layout.setSpacing(14)
        tier_meta = _meta(
            "Speed tier",
            "Faster when busy; about 1.8× cost on paid plans.",
        )
        self.tier_title, self.tier_hint = tier_meta[1], tier_meta[2]
        self.tier_group_frame = QFrame()
        self.tier_group_frame.setObjectName("segmented")
        seg_layout = QHBoxLayout(self.tier_group_frame)
        seg_layout.setContentsMargins(2, 2, 2, 2)
        seg_layout.setSpacing(2)
        self.standard_tier_button = QPushButton("Standard")
        self.standard_tier_button.setCheckable(True)
        self.standard_tier_button.setObjectName("segBtn")
        self.standard_tier_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.priority_tier_button = QPushButton("Priority")
        self.priority_tier_button.setCheckable(True)
        self.priority_tier_button.setObjectName("segBtn")
        self.priority_tier_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._tier_group = QButtonGroup(self)
        self._tier_group.setExclusive(True)
        self._tier_group.addButton(self.standard_tier_button, 0)
        self._tier_group.addButton(self.priority_tier_button, 1)
        self.standard_tier_button.setChecked(True)
        self._tier_group.idClicked.connect(lambda _: self._on_draft_changed())
        seg_layout.addWidget(self.standard_tier_button)
        seg_layout.addWidget(self.priority_tier_button)
        tier_layout.addLayout(tier_meta[0], 1)
        tier_layout.addWidget(self.tier_group_frame)
        card_layout.addWidget(self.tier_divider)
        card_layout.addWidget(self.tier_row)

        if not self.show_advanced:
            self.thinking_divider.hide()
            self.thinking_row.hide()
            self.tier_divider.hide()
            self.tier_row.hide()

        outer.addWidget(self.card)

        self.validation_label = QLabel("")
        self.validation_label.setTextFormat(Qt.TextFormat.PlainText)
        self.validation_label.setWordWrap(True)
        self.validation_label.setFont(theme.font(11.5))
        self.validation_label.hide()
        outer.addWidget(self.validation_label)

    # Public API

    def is_custom(self) -> bool:
        return self.allow_custom and self.service_combo.currentData() == CUSTOM_SERVICE

    def current_service(self) -> CloudService | None:
        if self.is_custom():
            return None
        service_id = str(self.service_combo.currentData() or CLOUD_SERVICES[0].id)
        return service_by_id(service_id) or CLOUD_SERVICES[0]

    def current_host(self) -> str:
        service = self.current_service()
        if service is not None:
            return service.host
        return _host_for_address(self.custom_url_input.text())

    def load_cloud(self, cloud: Cloud) -> None:
        self._loading = True
        try:
            self._baseline = cloud
            service = service_for_address(cloud.address)
            if service is None and self.allow_custom:
                self.service_combo.setCurrentIndex(self.service_combo.findData(CUSTOM_SERVICE))
                self.custom_url_input.setText(cloud.address)
                self.custom_model_input.setText(cloud.model)
                think_idx = self.thinking_combo.findData(cloud.thinking)
                self.thinking_combo.setCurrentIndex(max(0, think_idx))
                self.standard_tier_button.setChecked(True)
                self._sync_service_ui(None)
                self._update_custom_trust_warning()
            else:
                service = service or CLOUD_SERVICES[0]
                self.service_combo.setCurrentIndex(self.service_combo.findData(service.id))
                self._populate_models(service, selected=cloud.model)
                think_idx = self.thinking_combo.findData(cloud.thinking)
                self.thinking_combo.setCurrentIndex(max(0, think_idx))
                if cloud.tier == "priority":
                    self.priority_tier_button.setChecked(True)
                else:
                    self.standard_tier_button.setChecked(True)
                self._sync_service_ui(service)
            self.cancel_inline_edit()
            self.refresh_key_status()
        finally:
            self._loading = False
        self._update_validation()
        self.changed.emit()

    def mark_saved(self, cloud: Cloud) -> None:
        self._baseline = cloud
        self.changed.emit()

    def draft_cloud(self) -> Cloud:
        service = self.current_service()
        thinking = str(self.thinking_combo.currentData() or "")
        if service is None:
            return Cloud(
                address=self.custom_url_input.text().strip(),
                model=self.custom_model_input.text().strip(),
                thinking=thinking,
                tier="",
                auth="",
            )
        selected_model = self.model_combo.currentData()
        if selected_model == OTHER_MODEL:
            model_name = self.other_input.text().strip()
        else:
            model_name = str(selected_model or service.default_model)
        tier = "priority" if (service.has_tier and self.priority_tier_button.isChecked()) else ""
        # Preserve auth only when still on the baseline service (OAuth editing arrives in #4).
        auth = self._baseline.auth if service_for_address(self._baseline.address) == service else ""
        return Cloud(
            address=service.address,
            model=model_name,
            thinking=thinking,
            tier=tier,
            auth=auth,
        )

    def validation_error(self) -> str:
        draft = self.draft_cloud()
        errors = validate_cloud(draft)
        if not errors:
            return ""
        field, raw = next(iter(errors.items()))
        if self.is_custom():
            value = draft.address if field == "address" else draft.model if field == "model" else ""
            return _format_validation_error(field, raw, value)
        return raw

    def is_dirty(self) -> bool:
        return self.draft_cloud() != self._baseline

    def has_inline_edit(self) -> bool:
        return not self.key_editor.isHidden()

    def cancel_inline_edit(self) -> bool:
        """Closes inline key entry and wipes any typed secret. Returns True if it was open."""
        was_open = not self.key_editor.isHidden()
        self.key_input.clear()
        self.key_error.clear()
        self.key_error.hide()
        self.key_editor.hide()
        return was_open

    def refresh_key_status(self) -> None:
        host = self.current_host()
        self._last_key_host = host
        if not host:
            self._key_present = False
            self.key_status.setText("Enter a valid Base URL to manage its Keychain key.")
            self.add_key_button.setText("Add key…")
            self.add_key_button.setEnabled(False)
            self.remove_key_button.setVisible(False)
            self._apply_key_status_style()
            return
        self.add_key_button.setEnabled(True)
        try:
            present = bool(self.actions.has_key(host))
        except Exception as error:  # noqa: BLE001 - Keychain error shown cleanly
            present = False
            self.key_status.setText(f"Could not check Keychain for {host}: {_first_line(error)}")
        else:
            if present:
                self.key_status.setText(f"Saved in macOS Keychain for {host}")
            else:
                self.key_status.setText(f"No key saved for {host}")
        self._key_present = present
        self.add_key_button.setText("Replace key…" if present else "Add key…")
        self.remove_key_button.setVisible(present)
        self._apply_key_status_style()

    def test_connection(self, on_done: Callable[[Check], None] | None = None) -> None:
        if self._testing or self.validation_error():
            return
        self._test_seq += 1
        seq = self._test_seq
        cloud = self.draft_cloud()
        self._testing = True
        self.test_state_changed.emit(True, "Checking…", False)

        def worker() -> None:
            try:
                result = self.actions.test_cloud(cloud)
            except Exception as error:  # noqa: BLE001 - surfaced inline
                result = Check("Model", False, _first_line(error))
            if not self._closed:
                self._test_signals.finished.emit(seq, (result, on_done))

        threading.Thread(target=worker, name="test-cloud", daemon=True).start()

    def closeEvent(self, event) -> None:
        self._closed = True
        self.cancel_inline_edit()
        super().closeEvent(event)

    def restyle(self) -> None:
        t = self._theme = theme.current()
        c = semantic_colors(t)
        self.card.setStyleSheet(
            f"QFrame#groupCard {{ background: {c['group_bg']};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 10px; }}"
            f"QFrame#divider {{ background: {c['divider']}; max-height: 1px; border: 0; }}"
            f"QFrame#otherBox {{ background: {theme.css(t.raised)};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 8px; }}"
            f"QLabel#cautionBanner {{ background: {c['accent_soft']};"
            f" border: 1px solid {c['accent_ring']}; border-radius: 6px;"
            f" padding: 6px 8px; color: {theme.css(t.text)}; }}"
            f"QComboBox, QLineEdit {{ background: {c['input_bg']}; color: {theme.css(t.text)};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 7px;"
            f" padding: 4px 9px; min-height: 22px; }}"
            f"QComboBox:focus, QLineEdit:focus {{ border-color: {theme.css(t.accent)}; }}"
            f"QPushButton#secondaryBtn {{ background: {theme.css(t.raised)};"
            f" color: {theme.css(t.text)}; border: 1px solid {theme.css(t.border)};"
            f" border-radius: 7px; padding: 4px 11px; min-height: 22px; }}"
            f"QPushButton#secondaryBtn:hover {{ background: {theme.css(t.hover)}; }}"
            f"QPushButton#secondaryBtn:disabled {{ color: {theme.css(t.muted)}; }}"
            f"QPushButton#accentBtn {{ background: {theme.css(t.accent)};"
            f" color: {theme.css(t.on_accent)}; border: 1px solid transparent;"
            f" border-radius: 7px; padding: 4px 12px; min-height: 22px; font-weight: 600; }}"
            f"QPushButton#quietBtn {{ background: transparent; color: {theme.css(t.muted)};"
            f" border: 1px solid transparent; border-radius: 7px; padding: 4px 8px; }}"
            f"QPushButton#quietBtn:hover {{ background: {theme.css(t.hover)};"
            f" color: {theme.css(t.text)}; }}"
            f"QFrame#segmented {{ background: {theme.css(t.raised)};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 7px; }}"
            f"QPushButton#segBtn {{ background: transparent; color: {theme.css(t.muted)};"
            f" border: 0; border-radius: 5px; padding: 3px 10px; font-size: 12px; }}"
            f"QPushButton#segBtn:checked {{ background: {theme.css(t.surface)};"
            f" color: {theme.css(t.text)}; font-weight: 600; }}"
        )
        for title in (self.service_title, self.custom_url_title, self.key_title, self.model_title,
                      self.thinking_title, self.tier_title, self.other_label):
            title.setStyleSheet(f"color: {theme.css(t.text)}")
        for hint in (self.service_hint, self.custom_url_hint, self.model_hint,
                     self.thinking_hint, self.tier_hint):
            hint.setStyleSheet(f"color: {theme.css(t.muted)}")
        self.custom_url_error.setStyleSheet(f"color: {theme.css(t.accent)}")
        self.key_error.setStyleSheet(f"color: {theme.css(t.accent)}")
        self.validation_label.setStyleSheet(f"color: {theme.css(t.accent)}")
        self._apply_key_status_style()

    def _apply_key_status_style(self) -> None:
        c = semantic_colors(self._theme)
        color = c["ok"] if self._key_present else c["warn"]
        self.key_status.setStyleSheet(f"color: {color}")

    # Internal slots

    def _populate_models(self, service: CloudService, *, selected: str) -> None:
        was_loading = self._loading
        self._loading = True
        try:
            self.model_combo.clear()
            known_ids = {m.id for m in service.tested_models}
            for item in service.tested_models:
                self.model_combo.addItem(item.label, item.id)
            self.model_combo.insertSeparator(self.model_combo.count())
            self.model_combo.addItem("Other model…", OTHER_MODEL)
            if selected in known_ids:
                self.model_combo.setCurrentIndex(self.model_combo.findData(selected))
                self.other_input.clear()
                self.other_box.hide()
            else:
                self.model_combo.setCurrentIndex(self.model_combo.findData(OTHER_MODEL))
                self.other_input.setText(selected)
                self.other_box.show()
            self.model_hint.setText(service.hint)
        finally:
            self._loading = was_loading

    def _update_custom_trust_warning(self) -> None:
        target = self.current_host() or "that server"
        self.custom_trust_warning.setText(
            f"Your Request, the text of the Current window, and occasional screenshots "
            f"are sent to {target}."
        )

    def _sync_service_ui(self, service: CloudService | None) -> None:
        custom = service is None
        self.custom_url_row.setVisible(custom)
        self.custom_url_divider.setVisible(custom)
        self.custom_model_input.setVisible(custom)
        self.model_combo.setVisible(not custom)
        if custom:
            self.other_box.hide()
            self.model_hint.setText(CUSTOM_MODEL_HINT)
            self.tier_divider.hide()
            self.tier_row.hide()
        else:
            show_tier = self.show_advanced and service.has_tier
            self.tier_divider.setVisible(show_tier)
            self.tier_row.setVisible(show_tier)

    def _on_service_changed(self) -> None:
        if self._loading:
            return
        service = self.current_service()
        self._loading = True
        try:
            if service is None:
                think_idx = self.thinking_combo.findData("")
                self.thinking_combo.setCurrentIndex(max(0, think_idx))
                self.standard_tier_button.setChecked(True)
                self._sync_service_ui(None)
                self._update_custom_trust_warning()
            else:
                self._populate_models(service, selected=service.default_model)
                think_idx = self.thinking_combo.findData(service.default_thinking)
                self.thinking_combo.setCurrentIndex(max(0, think_idx))
                if not service.has_tier:
                    self.standard_tier_button.setChecked(True)
                self._sync_service_ui(service)
            self.cancel_inline_edit()
            self.refresh_key_status()
        finally:
            self._loading = False
        self.test_state_changed.emit(False, "", True)
        self._on_draft_changed()

    def _on_custom_url_changed(self) -> None:
        if self._loading:
            return
        self._update_custom_trust_warning()
        if self.current_host() != self._last_key_host:
            self.cancel_inline_edit()
            self.refresh_key_status()
        self.test_state_changed.emit(False, "", True)
        self._on_draft_changed()

    def _on_model_changed(self) -> None:
        if self._loading:
            return
        is_other = self.model_combo.currentData() == OTHER_MODEL
        self.other_box.setVisible(is_other)
        if is_other and not self.other_input.text().strip():
            self.other_input.setFocus(Qt.FocusReason.OtherFocusReason)
        self._on_draft_changed()

    def _on_draft_changed(self) -> None:
        if self._loading:
            return
        self._update_validation()
        self.changed.emit()

    def _update_validation(self) -> None:
        if self.is_custom():
            draft = self.draft_cloud()
            errors = validate_cloud(draft)
            if "address" in errors:
                self.custom_url_error.setText(
                    _format_validation_error("address", errors["address"], draft.address)
                )
                self.custom_url_error.show()
            else:
                self.custom_url_error.clear()
                self.custom_url_error.hide()
            other_errors = [(k, v) for k, v in errors.items() if k != "address"]
            if other_errors:
                field, raw = other_errors[0]
                value = draft.model if field == "model" else ""
                self.validation_label.setText(_format_validation_error(field, raw, value))
                self.validation_label.show()
            else:
                self.validation_label.clear()
                self.validation_label.hide()
            return
        self.custom_url_error.clear()
        self.custom_url_error.hide()
        err = self.validation_error()
        self.validation_label.setText(err)
        self.validation_label.setVisible(bool(err))

    def _open_key_editor(self) -> None:
        if not self.current_host():
            return
        self.key_error.clear()
        self.key_error.hide()
        self.key_input.clear()
        self.key_editor.show()
        self.key_input.setFocus(Qt.FocusReason.OtherFocusReason)

    def _save_key(self) -> None:
        host = self.current_host()
        if not host:
            return
        secret = self.key_input.text().strip()
        try:
            self.actions.save_key(host, secret)
        except Exception as error:  # noqa: BLE001 - shown without echoing secret
            message = _first_line(error)
            if secret and secret in message:
                message = "The key could not be saved."
            self.key_error.setText(message)
            self.key_error.show()
            return
        self.cancel_inline_edit()
        self.refresh_key_status()
        self.key_changed.emit(host)

    def _remove_key(self) -> None:
        host = self.current_host()
        if not host:
            return
        try:
            self.actions.delete_key(host)
        except Exception as error:  # noqa: BLE001 - surfaced inline
            self.key_status.setText(_first_line(error))
            return
        self.refresh_key_status()
        self.key_changed.emit(host)

    @Slot(int, object)
    def _on_test_finished(self, seq: int, payload: object) -> None:
        if seq != self._test_seq or self._closed:
            return
        result, on_done = payload
        assert isinstance(result, Check)
        self._testing = False
        self.test_state_changed.emit(False, result.detail, result.ok)
        if on_done is not None:
            on_done(result)


def _meta(title: str, hint: str) -> tuple[QVBoxLayout, QLabel, QLabel]:
    col = QVBoxLayout()
    col.setContentsMargins(0, 0, 0, 0)
    col.setSpacing(2)
    title_label = QLabel(title)
    title_label.setFont(theme.font(13, QFont.Weight.Medium))
    hint_label = QLabel(hint)
    hint_label.setFont(theme.font(11.5))
    hint_label.setWordWrap(True)
    col.addWidget(title_label)
    col.addWidget(hint_label)
    return col, title_label, hint_label


def _divider() -> QFrame:
    line = QFrame()
    line.setObjectName("divider")
    line.setFixedHeight(1)
    return line


def _host_for_address(address: str) -> str:
    cleaned = address.strip()
    if not cleaned:
        return ""
    if "address" in validate_cloud(Cloud(address=cleaned, model="x")):
        return ""
    return Cloud(address=cleaned, model="x").host


def _format_validation_error(field: str, raw: str, value: str) -> str:
    if field == "address":
        if not value.strip():
            return "Base URL is required (e.g. https://example.com/v1)."
        if "https://" in raw:
            return (
                "Base URL must start with https:// (http:// is allowed only for "
                "localhost, 127.0.0.1, or [::1])."
            )
        return "Enter a valid Base URL such as https://example.com/v1."
    if field == "model":
        if not value.strip():
            return "Enter a model ID without spaces."
        return "Model ID cannot contain spaces or unsupported characters."
    return raw


def _first_line(error: Exception) -> str:
    return str(error).strip().split("\n")[0] or type(error).__name__

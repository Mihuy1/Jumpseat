"""Reusable cloud model picker form shared by Settings (#3/#4/#5) and Onboarding (#8)."""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, QPointF, QSize, Qt, Signal, Slot
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QPushButton,
    QSizePolicy,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from ..diagnostics import redacted
from ..model.client import MODEL_LIST_SERVICES, ModelError
from ..settings import (
    CHATGPT_TESTED_MODELS,
    CLOUD_SERVICES,
    THINKING,
    Cloud,
    CloudService,
    cloud_model_key,
    service_by_id,
    service_for_address,
    validate_cloud,
)
from . import theme
from .doctor import Check
from .setup_actions import SetupActions

log = logging.getLogger(__name__)

OTHER_MODEL = "__other__"
CUSTOM_SERVICE = "custom"
CUSTOM_LABEL = "Custom (OpenAI-compatible)…"
CUSTOM_MODEL_HINT = (
    "Enter the model ID served by this endpoint. Vision and structured JSON output are required."
)
OTHER_CAUTION = (
    "Untested model — make sure it supports vision (for screenshots) "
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


class _ComboItemDelegate(QStyledItemDelegate):
    """Renders compact 1px separators and section headers in non-native QComboBox popups."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._divider = QColor(theme.current().border)
        self._muted = QColor(theme.current().muted)

    def set_colors(self, divider: QColor, muted: QColor) -> None:
        self._divider = QColor(divider)
        self._muted = QColor(muted)

    @staticmethod
    def _is_separator(index) -> bool:
        return index.data(Qt.ItemDataRole.AccessibleDescriptionRole) == "separator"

    @staticmethod
    def _is_header(index) -> bool:
        return index.data(Qt.ItemDataRole.AccessibleDescriptionRole) == "section_header"

    def sizeHint(self, option, index) -> QSize:
        if self._is_separator(index):
            return QSize(0, 9)
        if self._is_header(index):
            return QSize(0, 22)
        return super().sizeHint(option, index)

    def paint(self, painter: QPainter, option, index) -> None:
        if self._is_separator(index):
            painter.save()
            y = option.rect.center().y()
            painter.setPen(QPen(self._divider, 1.0))
            painter.drawLine(option.rect.left() + 8, y, option.rect.right() - 8, y)
            painter.restore()
            return
        if self._is_header(index):
            painter.save()
            painter.setFont(theme.font(10.5, QFont.Weight.DemiBold))
            painter.setPen(self._muted)
            rect = option.rect.adjusted(10, 2, -10, 0)
            painter.drawText(
                rect,
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                str(index.data(Qt.ItemDataRole.DisplayRole) or ""),
            )
            painter.restore()
            return
        super().paint(painter, option, index)


class StyledComboBox(QComboBox):
    """QComboBox with a theme-matched non-native popup, no text truncation, and vector chevron."""

    popup_closed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._chevron_color = QColor(theme.current().muted)
        self._popup_open = False
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        view = QListView(self)
        view.setObjectName("comboPopupView")
        view.setSpacing(2)
        view.setUniformItemSizes(False)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._delegate = _ComboItemDelegate(view)
        view.setItemDelegate(self._delegate)
        self.setView(view)

    def add_section_header(self, title: str) -> None:
        self.addItem(title, None)
        model = self.model()
        item = model.item(self.count() - 1) if hasattr(model, "item") else None
        if item is not None:
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            item.setData("section_header", Qt.ItemDataRole.AccessibleDescriptionRole)

    def restyle(self, t: theme.Theme) -> None:
        self._chevron_color = QColor(t.muted)
        self._delegate.set_colors(t.border, t.muted)
        pal = theme.palette(t)
        self.setPalette(pal)
        view = self.view()
        if view is not None:
            view.setPalette(pal)
            view.setStyleSheet(
                f"QListView#comboPopupView {{"
                f" background: {theme.css(t.surface)}; color: {theme.css(t.text)};"
                f" border: 1px solid {theme.css(t.border)}; border-radius: 8px;"
                f" padding: 4px; outline: 0; }}"
                f"QListView#comboPopupView::item {{"
                f" padding: 6px 10px; border-radius: 5px; min-height: 20px;"
                f" color: {theme.css(t.text)}; }}"
                f"QListView#comboPopupView::item:hover {{"
                f" background: {theme.css(t.hover)}; color: {theme.css(t.text)}; }}"
                f"QListView#comboPopupView::item:selected {{"
                f" background: {theme.css(t.hover)}; color: {theme.css(t.text)}; }}"
                + theme.scrollbar_qss(t)
            )
            container = view.window()
            if container is not None and container is not self.window():
                container.setPalette(pal)
        self.update()

    def is_popup_open(self) -> bool:
        return self._popup_open

    def showPopup(self) -> None:
        view = self.view()
        if view is not None:
            fm = QFontMetrics(self.font())
            widest = max(
                (fm.horizontalAdvance(self.itemText(i)) for i in range(self.count())),
                default=0,
            )
            # Generous padding for item margins + rounded border so long labels never truncate.
            view.setMinimumWidth(max(self.width(), widest + 48))
        self._popup_open = True
        super().showPopup()

    def hidePopup(self) -> None:
        was_open = self._popup_open
        self._popup_open = False
        super().hidePopup()
        if was_open:
            self.popup_closed.emit()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(
            self._chevron_color,
            1.6,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
        p.setPen(pen)
        cx = self.width() - 14.5
        cy = self.height() / 2.0 + 0.5
        p.drawPolyline([
            QPointF(cx - 4.0, cy - 2.0),
            QPointF(cx, cy + 2.2),
            QPointF(cx + 4.0, cy - 2.0),
        ])
        p.end()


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


def form_controls_qss(t: theme.Theme) -> str:
    """Shared inputs and actions for the Model and Speech forms."""
    c = semantic_colors(t)
    return (
        f"QComboBox {{ combobox-popup: 0; background: {c['input_bg']};"
        f" color: {theme.css(t.text)}; border: 1px solid {theme.css(t.border)};"
        f" border-radius: 7px; padding: 4px 28px 4px 10px; min-height: 22px; }}"
        f"QComboBox:hover {{ border-color: {theme.css(t.muted)}; }}"
        f"QComboBox:focus {{ border-color: {theme.css(t.accent)}; }}"
        f"QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: top right;"
        f" width: 24px; border: 0; background: transparent; }}"
        f"QComboBox::down-arrow {{ image: none; width: 0px; height: 0px; }}"
        f"QLineEdit {{ background: {c['input_bg']}; color: {theme.css(t.text)};"
        f" border: 1px solid {theme.css(t.border)}; border-radius: 7px;"
        f" padding: 4px 9px; min-height: 22px; }}"
        f"QLineEdit:hover {{ border-color: {theme.css(t.muted)}; }}"
        f"QLineEdit:focus {{ border-color: {theme.css(t.accent)}; }}"
        f"QPushButton#secondaryBtn {{ background: {theme.css(t.raised)};"
        f" color: {theme.css(t.text)}; border: 1px solid {theme.css(t.border)};"
        f" border-radius: 7px; padding: 4px 11px; min-height: 22px; }}"
        f"QPushButton#secondaryBtn:hover {{ background: {theme.css(t.hover)}; }}"
        f"QPushButton#secondaryBtn:disabled {{ color: {theme.css(t.muted)}; }}"
        f"QPushButton#accentBtn {{ background: {theme.css(t.accent)};"
        f" color: {theme.css(t.on_accent)}; border: 1px solid transparent;"
        f" border-radius: 7px; padding: 4px 12px; min-height: 22px; font-weight: 600; }}"
        f"QPushButton#accentBtn:disabled {{ background: {theme.css(t.raised)};"
        f" color: {theme.css(t.muted)}; border-color: {theme.css(t.border)}; }}"
        "QComboBox QLineEdit { background: transparent; padding: 0; border: 0; min-height: 0; }"
    )


class _TestSignals(QObject):
    finished = Signal(int, object)


class _OAuthSignals(QObject):
    url_ready = Signal(int, str)
    finished = Signal(int, str, bool, object)
    models_loaded = Signal(int, object)
    service_models_loaded = Signal(int, str, bool, object)


class CloudModelForm(QWidget):
    """Cloud service, auth (API key or browser OAuth), model picker, thinking, and speed tier."""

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
        self._oauth_seq = 0
        self._oauth_running = False
        self._oauth_provider = ""
        self._oauth_cancel: threading.Event | None = None
        self._oauth_url = ""
        self._oauth_signing_out = False
        self._chatgpt_signed_in = False
        self._chatgpt_models: list[tuple[str, str]] = []
        self._chatgpt_problem = ""  # why the sign-in could not be read
        self._chatgpt_models_problem = ""  # why the model list could not be loaded
        self._service_models: dict[str, list[tuple[str, str]]] = {}
        self._service_models_failed: set[str] = set()
        self._other_user_chosen = False
        self._model_is_fallback = False
        self._saved_models: dict[str, str] = {}
        self._draft_models: dict[str, tuple[str, bool]] = {}
        self._saved_thinking: dict[str, str] = {}
        self._draft_thinking: dict[str, str] = {}
        self._saved_tiers: dict[str, str] = {}
        self._draft_tiers: dict[str, str] = {}
        self._active_model_key: str | None = None
        self._pending_models_refresh = False
        self._models_seq = 0
        self._auth_modes: dict[str, str] = {"openai": "chatgpt", "openrouter": "oauth"}
        self._openai_auth_touched = False
        self._tier_touched = False
        self._theme = theme.current()
        # Workers can finish after the parent window's deleteLater(). Keep the signal
        # bridges alive with the worker; Qt disconnects deleted receivers automatically.
        self._test_signals = _TestSignals()
        self._test_signals.finished.connect(self._on_test_finished)
        self._oauth_signals = _OAuthSignals()
        self._oauth_signals.url_ready.connect(self._on_oauth_url)
        self._oauth_signals.finished.connect(self._on_oauth_finished)
        self._oauth_signals.models_loaded.connect(self._on_chatgpt_models_loaded)
        self._oauth_signals.service_models_loaded.connect(self._on_service_models_loaded)
        self._build()
        self.key_changed.connect(self._invalidate_test)
        self.restyle()
        self.load_cloud(Cloud(), refresh=False)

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
        self.service_combo = StyledComboBox()
        self.service_combo.setAccessibleName("Cloud service")
        self.service_combo.setMinimumWidth(224)
        for svc in CLOUD_SERVICES:
            self.service_combo.addItem(svc.label, svc.id)
        if self.allow_custom:
            self.service_combo.insertSeparator(self.service_combo.count())
            self.service_combo.addItem(CUSTOM_LABEL, CUSTOM_SERVICE)
        self.service_combo.currentIndexChanged.connect(self._on_service_changed)
        svc_layout.addLayout(svc_meta[0], 1)
        svc_layout.addWidget(self.service_combo, 0, Qt.AlignmentFlag.AlignVCenter)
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
        url_head.addWidget(self.custom_url_input, 0, Qt.AlignmentFlag.AlignVCenter)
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
        self.custom_trust_warning.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum
        )
        self.custom_trust_warning.setFont(theme.font(11.5))
        url_outer.addWidget(self.custom_trust_warning)
        self.custom_url_divider = _divider()
        self.custom_url_row.hide()
        self.custom_url_divider.hide()
        card_layout.addWidget(self.custom_url_row)
        card_layout.addWidget(self.custom_url_divider)

        # Auth mode row (shown for services supporting browser sign-in: OpenAI & OpenRouter)
        self.auth_mode_row = QWidget()
        auth_layout = QHBoxLayout(self.auth_mode_row)
        auth_layout.setContentsMargins(14, 10, 14, 10)
        auth_layout.setSpacing(14)
        auth_meta = _meta("Credentials", "Choose how to connect to this service.")
        self.auth_mode_title, self.auth_mode_hint = auth_meta[1], auth_meta[2]
        self.auth_mode_frame = QFrame()
        self.auth_mode_frame.setObjectName("segmented")
        self.auth_mode_frame.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        auth_seg = QHBoxLayout(self.auth_mode_frame)
        auth_seg.setContentsMargins(2, 2, 2, 2)
        auth_seg.setSpacing(2)
        self.auth_chatgpt_button = QPushButton("Sign in with ChatGPT")
        self.auth_chatgpt_button.setCheckable(True)
        self.auth_chatgpt_button.setObjectName("segBtn")
        self.auth_chatgpt_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.auth_oauth_button = QPushButton("Sign in")
        self.auth_oauth_button.setCheckable(True)
        self.auth_oauth_button.setObjectName("segBtn")
        self.auth_oauth_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.auth_key_button = QPushButton("API key")
        self.auth_key_button.setCheckable(True)
        self.auth_key_button.setObjectName("segBtn")
        self.auth_key_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._auth_group = QButtonGroup(self)
        self._auth_group.setExclusive(True)
        self._auth_group.addButton(self.auth_chatgpt_button, 0)
        self._auth_group.addButton(self.auth_oauth_button, 1)
        self._auth_group.addButton(self.auth_key_button, 2)
        self._auth_group.idClicked.connect(self._on_auth_mode_clicked)
        auth_seg.addWidget(self.auth_chatgpt_button)
        auth_seg.addWidget(self.auth_oauth_button)
        auth_seg.addWidget(self.auth_key_button)
        auth_layout.addLayout(auth_meta[0], 1)
        auth_layout.addWidget(self.auth_mode_frame, 0, Qt.AlignmentFlag.AlignVCenter)
        self.auth_mode_row.hide()
        self.auth_mode_divider = _divider()
        self.auth_mode_divider.hide()
        card_layout.addWidget(self.auth_mode_row)
        card_layout.addWidget(self.auth_mode_divider)

        # Browser sign-in row (OpenAI ChatGPT & OpenRouter OAuth PKCE)
        self.oauth_row = QWidget()
        oauth_outer = QVBoxLayout(self.oauth_row)
        oauth_outer.setContentsMargins(14, 11, 14, 11)
        oauth_outer.setSpacing(8)
        oauth_head = QHBoxLayout()
        oauth_head.setSpacing(10)
        self.oauth_status = QLabel("Not signed in")
        self.oauth_status.setTextFormat(Qt.TextFormat.PlainText)
        self.oauth_status.setWordWrap(True)
        self.oauth_status.setFont(theme.font(12))
        self.oauth_action_button = QPushButton("Sign in with ChatGPT")
        self.oauth_action_button.setObjectName("accentBtn")
        self.oauth_action_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.oauth_action_button.clicked.connect(self._on_oauth_action_clicked)
        oauth_head.addWidget(self.oauth_status, 1)
        oauth_head.addWidget(self.oauth_action_button)
        oauth_outer.addLayout(oauth_head)

        self.oauth_wait_row = QFrame()
        self.oauth_wait_row.setObjectName("otherBox")
        wait_layout = QHBoxLayout(self.oauth_wait_row)
        wait_layout.setContentsMargins(10, 8, 10, 8)
        wait_layout.setSpacing(8)
        self.oauth_wait_label = QLabel("Waiting for browser sign-in…")
        self.oauth_wait_label.setTextFormat(Qt.TextFormat.PlainText)
        self.oauth_wait_label.setFont(theme.font(12))
        self.copy_link_button = QPushButton("Copy link")
        self.copy_link_button.setObjectName("secondaryBtn")
        self.copy_link_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_link_button.setEnabled(False)
        self.copy_link_button.clicked.connect(self.copy_oauth_link)
        self.oauth_cancel_button = QPushButton("Cancel")
        self.oauth_cancel_button.setObjectName("secondaryBtn")
        self.oauth_cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.oauth_cancel_button.clicked.connect(self.cancel_oauth)
        wait_layout.addWidget(self.oauth_wait_label, 1)
        wait_layout.addWidget(self.copy_link_button)
        wait_layout.addWidget(self.oauth_cancel_button)
        self.oauth_wait_row.hide()
        oauth_outer.addWidget(self.oauth_wait_row)

        self.oauth_error = QLabel("")
        self.oauth_error.setTextFormat(Qt.TextFormat.PlainText)
        self.oauth_error.setWordWrap(True)
        self.oauth_error.setFont(theme.font(11.5))
        self.oauth_error.hide()
        oauth_outer.addWidget(self.oauth_error)
        self.oauth_row.hide()
        card_layout.addWidget(self.oauth_row)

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
            "Vision support lets Jumpseat click items apps don’t describe.",
        )
        self.model_title, self.model_hint = model_meta[1], model_meta[2]
        self.model_combo = StyledComboBox()
        self.model_combo.setAccessibleName("Model")
        self.model_combo.setMinimumWidth(224)
        self.model_combo.setMaxVisibleItems(14)
        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        self.model_combo.popup_closed.connect(self._on_model_popup_closed)
        self.custom_model_input = QLineEdit()
        self.custom_model_input.setObjectName("monoInput")
        self.custom_model_input.setPlaceholderText("e.g. my-vision-model")
        self.custom_model_input.setAccessibleName("Custom model ID")
        self.custom_model_input.setMinimumWidth(224)
        self.custom_model_input.textChanged.connect(self._on_draft_changed)
        self.custom_model_input.hide()
        model_head.addLayout(model_meta[0], 1)
        model_head.addWidget(self.model_combo, 0, Qt.AlignmentFlag.AlignVCenter)
        model_head.addWidget(self.custom_model_input, 0, Qt.AlignmentFlag.AlignVCenter)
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
        self.other_input.textEdited.connect(self._on_other_text_edited)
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

        self.untested_caution = QLabel(OTHER_CAUTION)
        self.untested_caution.setObjectName("cautionBanner")
        self.untested_caution.setWordWrap(True)
        self.untested_caution.setFont(theme.font(11.5))
        self.untested_caution.hide()
        model_outer.addWidget(self.untested_caution)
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
        self.thinking_combo = StyledComboBox()
        self.thinking_combo.setAccessibleName("Thinking level")
        self.thinking_combo.setMinimumWidth(152)
        for value in THINKING:
            self.thinking_combo.addItem(THINKING_LABELS[value], value)
        self.thinking_combo.currentIndexChanged.connect(self._on_thinking_changed)
        think_layout.addLayout(think_meta[0], 1)
        think_layout.addWidget(self.thinking_combo, 0, Qt.AlignmentFlag.AlignVCenter)
        card_layout.addWidget(self.thinking_divider)
        card_layout.addWidget(self.thinking_row)

        # Speed tier / Fast mode row (Gemini and OpenAI)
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
        self.tier_group_frame.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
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
        self._tier_group.idClicked.connect(self._on_tier_clicked)
        seg_layout.addWidget(self.standard_tier_button)
        seg_layout.addWidget(self.priority_tier_button)
        tier_layout.addLayout(tier_meta[0], 1)
        tier_layout.addWidget(self.tier_group_frame, 0, Qt.AlignmentFlag.AlignVCenter)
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
        address = self.custom_url_input.text()
        return "" if service_for_address(address) else _host_for_address(address)

    def _key_account(self) -> str:
        return self.draft_cloud().key_account

    def load_cloud(
        self,
        cloud: Cloud,
        *,
        refresh: bool = True,
        saved_models: dict[str, str] | None = None,
        saved_thinking: dict[str, str] | None = None,
        saved_tiers: dict[str, str] | None = None,
    ) -> None:
        self.cancel_oauth(show_message=False)
        self._invalidate_test()
        self._models_seq += 1
        self._other_user_chosen = False
        self._model_is_fallback = False
        self._saved_models = dict(saved_models or {})
        self._draft_models.clear()
        self._saved_thinking = dict(saved_thinking or {})
        self._draft_thinking.clear()
        self._saved_tiers = dict(saved_tiers or {})
        self._draft_tiers.clear()
        self._active_model_key = None
        self._pending_models_refresh = False
        self._service_models_failed.clear()
        self._chatgpt_models_problem = ""
        self._loading = True
        try:
            custom_fallback = not self.allow_custom and service_for_address(cloud.address) is None
            if custom_fallback:
                fallback_service = CLOUD_SERVICES[0]
                fallback_model = self._saved_models.get(
                    fallback_service.id, fallback_service.default_model
                )
                fallback_thinking = self._saved_thinking.get(
                    fallback_model, fallback_service.default_thinking
                )
                fallback_tier = self._saved_tiers.get(fallback_model, "")
                cloud = Cloud(model=fallback_model, thinking=fallback_thinking, tier=fallback_tier)
            self._baseline = cloud
            service = service_for_address(cloud.address)
            if cloud.model and not custom_fallback:
                self._saved_thinking[cloud.model] = cloud.thinking
                if service is not None and service.has_tier:
                    self._saved_tiers[cloud.model] = cloud.tier
            self._refresh_chatgpt_state()
            self._openai_auth_touched = self._tier_touched = False
            if service is None and self.allow_custom:
                self.service_combo.setCurrentIndex(self.service_combo.findData(CUSTOM_SERVICE))
                self.custom_url_input.setText(cloud.address)
                self.custom_model_input.setText(cloud.model)
                think_idx = self.thinking_combo.findData(cloud.thinking)
                self.thinking_combo.setCurrentIndex(max(0, think_idx))
                self.standard_tier_button.setChecked(True)
                self._update_custom_trust_warning()
            else:
                service = service or CLOUD_SERVICES[0]
                self.service_combo.setCurrentIndex(self.service_combo.findData(service.id))
                if service.id == "openai":
                    self._auth_modes["openai"] = "chatgpt" if cloud.auth == "chatgpt" else "key"
                elif service.id == "openrouter":
                    self._auth_modes["openrouter"] = "oauth"
                if cloud.model and not custom_fallback:
                    self._saved_models[cloud_model_key(service.id, cloud.auth)] = cloud.model
                self._model_is_fallback = (
                    custom_fallback and service.id not in self._saved_models
                )
                self._populate_models(service, selected=cloud.model)
                think_idx = self.thinking_combo.findData(cloud.thinking)
                self.thinking_combo.setCurrentIndex(max(0, think_idx))
                if _tier_is_priority(service, cloud.tier):
                    self.priority_tier_button.setChecked(True)
                else:
                    self.standard_tier_button.setChecked(True)
            self._active_model_key = self._service_model_key(service)
            self._set_oauth_error("")
            self.cancel_inline_edit()
            self.refresh_key_status()
            if (
                service is not None
                and service.id in MODEL_LIST_SERVICES
                and not self._key_present
                and self._service_models.pop(service.id, None) is not None
            ):
                self._populate_models(service, selected=cloud.model)
            self._sync_service_ui(service)
        finally:
            self._loading = False
        self._update_validation()
        self.changed.emit()
        if refresh:
            self._fetch_available_models()

    def refresh_models(self) -> None:
        """Fetches live model lists for the currently active cloud service, if authenticated."""
        self._fetch_available_models()

    def mark_saved(
        self,
        cloud: Cloud,
        *,
        saved_models: dict[str, str] | None = None,
        saved_thinking: dict[str, str] | None = None,
        saved_tiers: dict[str, str] | None = None,
    ) -> None:
        matches_draft = self.draft_cloud() == cloud
        self._baseline = cloud
        if saved_models is not None:
            self._saved_models = dict(saved_models)
        if saved_thinking is not None:
            self._saved_thinking = dict(saved_thinking)
        if saved_tiers is not None:
            self._saved_tiers = dict(saved_tiers)
        service = service_for_address(cloud.address)
        if service is not None and cloud.model:
            key = cloud_model_key(service.id, cloud.auth)
            self._saved_models[key] = cloud.model
            if matches_draft:
                self._draft_models.pop(key, None)
        if cloud.model:
            self._saved_thinking[cloud.model] = cloud.thinking
            if matches_draft:
                self._draft_thinking.pop(cloud.model, None)
            if service is not None and service.has_tier:
                self._saved_tiers[cloud.model] = cloud.tier
                if matches_draft:
                    self._draft_tiers.pop(cloud.model, None)
        if matches_draft:
            self._model_is_fallback = False
            self._openai_auth_touched = self._tier_touched = False
        self.changed.emit()

    def draft_cloud(self) -> Cloud:
        service = self.current_service()
        thinking = str(self.thinking_combo.currentData() or "")
        saved = self._baseline
        if service is None:
            address = self.custom_url_input.text().strip()
            same = address == saved.address
            return Cloud(
                address=address,
                model=self.custom_model_input.text().strip(),
                thinking=thinking,
                tier=saved.tier if same else "",
                auth=saved.auth if same else "",
            )
        # Values written by hand that this form can't show are kept until the user changes them.
        same = service_for_address(saved.address) == service
        selected_model = self.model_combo.currentData()
        if selected_model == OTHER_MODEL:
            model_name = self.other_input.text().strip()
        else:
            model_name = str(selected_model or service.default_model)
        if self._supports_tier(service) and self.priority_tier_button.isChecked():
            tier = "priority"
        elif self._supports_tier(service):
            tier = saved.tier if same and not self._tier_touched else ""
        else:
            tier = saved.tier if same and saved.tier not in ("", "priority", "fast") else ""
        if service.id == "openai":
            if self._auth_modes["openai"] == "chatgpt":
                auth = "chatgpt"
            elif same and saved.auth == "" and not self._openai_auth_touched:
                auth = ""
            else:
                auth = "key"
        else:
            auth = saved.auth if same else ""
        return Cloud(
            address=saved.address if same else service.address,
            model=model_name,
            thinking=thinking,
            tier=tier,
            auth=auth,
        )

    def validation_error(self) -> str:
        draft = self.draft_cloud()
        if self.is_custom() and (named := service_for_address(draft.address)):
            return f"Choose {named.label} in the service list for this Base URL."
        errors = validate_cloud(draft)
        if not errors:
            return ""
        field, raw = next(iter(errors.items()))
        if self.is_custom() or field == "model":
            value = draft.address if field == "address" else draft.model if field == "model" else ""
            return _format_validation_error(field, raw, value)
        return raw

    def is_dirty(self) -> bool:
        return self.draft_cloud() != self._baseline

    def connected(self) -> bool:
        if self._oauth_running or self._oauth_signing_out or self.has_inline_edit():
            return False
        return self._chatgpt_signed_in if self.draft_cloud().auth == "chatgpt" else self._key_present

    def has_inline_edit(self) -> bool:
        return not self.key_editor.isHidden()

    def is_oauth_running(self) -> bool:
        return self._oauth_running

    def oauth_url(self) -> str:
        return self._oauth_url

    def cancel_inline_edit(self) -> bool:
        """Closes inline key entry and wipes any typed secret. Returns True if it was open."""
        was_open = not self.key_editor.isHidden()
        self.key_input.clear()
        self.key_error.clear()
        self.key_error.hide()
        self.key_editor.hide()
        if was_open and not self._loading:
            self.changed.emit()
        return was_open

    def cancel_oauth(self, *, show_message: bool = True) -> bool:
        """Aborts an in-progress browser sign-in immediately. Returns True if one was active."""
        if not self._oauth_running:
            return False
        cancel_event = self._oauth_cancel
        self._oauth_seq += 1
        self._oauth_running = False
        self._oauth_cancel = None
        self._oauth_url = ""
        self._oauth_provider = ""
        if cancel_event is not None:
            cancel_event.set()
        self.oauth_wait_row.hide()
        self.copy_link_button.setText("Copy link")
        self.copy_link_button.setEnabled(False)
        self.oauth_action_button.setEnabled(True)
        if show_message:
            self._set_oauth_error("Sign-in cancelled.")
        self._sync_oauth_controls()
        self.changed.emit()
        return True

    def end_session(self) -> None:
        self.cancel_active()
        self._models_seq += 1
        self._invalidate_test()

    def cancel_active(self) -> bool:
        """Cancels an active OAuth wait or inline key edit. Returns True if anything closed."""
        return self.cancel_oauth() or self.cancel_inline_edit()

    def copy_oauth_link(self) -> bool:
        """Copies the current browser sign-in URL to the clipboard."""
        if not self._oauth_url:
            return False
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self._oauth_url)
        self.copy_link_button.setText("Copied")
        return True

    def start_oauth(self, provider: str | None = None) -> None:
        if self._oauth_running or self._oauth_signing_out:
            return
        service = self.current_service()
        target = provider or (service.id if service is not None else "")
        if target not in ("openai", "openrouter"):
            return
        login_fn = (
            self.actions.login_chatgpt if target == "openai" else self.actions.login_openrouter
        )
        if login_fn is None:
            self._set_oauth_error("Browser sign-in isn’t available here.")
            return
        self._oauth_seq += 1
        seq = self._oauth_seq
        cancel_event = threading.Event()
        self._oauth_running = True
        self._oauth_provider = target
        self._oauth_cancel = cancel_event
        self._oauth_url = ""
        self._set_oauth_error("")
        self.copy_link_button.setText("Copy link")
        self.copy_link_button.setEnabled(False)
        self.oauth_wait_label.setText("Waiting for browser sign-in…")
        self.oauth_wait_row.show()
        self.changed.emit()
        self.oauth_action_button.setEnabled(False)

        def on_url(url: str) -> None:
            if not self._closed:
                self._oauth_signals.url_ready.emit(seq, url)

        def worker() -> None:
            try:
                result = login_fn(on_url=on_url, cancel_event=cancel_event)
            except Exception as error:
                if not isinstance(error, ModelError):
                    log.warning("Signing in to a cloud service failed: %s", type(error).__name__,
                                exc_info=redacted(error))
                if not self._closed:
                    self._oauth_signals.finished.emit(seq, target, False, _first_line(error))
                return
            if not self._closed:
                models = []
                if target == "openai" and isinstance(result, tuple) and len(result) == 2:
                    models = result[1]
                self._oauth_signals.finished.emit(seq, target, True, models)

        threading.Thread(target=worker, name=f"oauth-{target}", daemon=True).start()

    def sign_out_oauth(self, provider: str | None = None) -> None:
        if self._oauth_running or self._oauth_signing_out:
            return
        service = self.current_service()
        target = provider or (service.id if service is not None else "")
        if target not in ("openai", "openrouter"):
            return
        if target == "openrouter":
            logout_fn = self.actions.logout_openrouter
            try:
                if logout_fn is not None:
                    logout_fn()
                else:
                    self.actions.delete_key("openrouter.ai")
            except Exception as error:
                if not isinstance(error, ModelError):
                    log.warning("Signing out of OpenRouter failed: %s", type(error).__name__,
                                exc_info=redacted(error))
                self._set_oauth_error(_first_line(error))
            else:
                self._set_oauth_error("")
            self.refresh_key_status()
            self._sync_oauth_controls()
            self.key_changed.emit("openrouter.ai")
            return

        logout_fn = self.actions.logout_chatgpt
        if logout_fn is None:
            self._set_oauth_error("Sign-out isn’t available here.")
            return
        self._oauth_seq += 1
        seq = self._oauth_seq
        self._models_seq += 1
        self._oauth_signing_out = True
        self.changed.emit()
        self.oauth_action_button.setEnabled(False)
        self.oauth_action_button.setText("Signing out…")

        def worker() -> None:
            err = ""
            try:
                logout_fn()
            except Exception as error:
                if not isinstance(error, ModelError):
                    log.warning("Signing out of ChatGPT failed: %s", type(error).__name__,
                                exc_info=redacted(error))
                err = _first_line(error)
            if not self._closed:
                self._oauth_signals.finished.emit(seq, "logout_chatgpt", not err, err)

        threading.Thread(target=worker, name="oauth-logout-chatgpt", daemon=True).start()

    def refresh_oauth_status(self) -> None:
        self._refresh_chatgpt_state()
        self.refresh_key_status()
        self._sync_oauth_controls()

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
            present = bool(self.actions.has_key(self._key_account()))
        except Exception as error:
            if not isinstance(error, ModelError):
                log.warning("Looking for a key in the Keychain failed: %s", type(error).__name__,
                            exc_info=redacted(error))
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
            except Exception as error:
                if not isinstance(error, ModelError):
                    log.warning("Testing the cloud model failed: %s", type(error).__name__,
                                exc_info=redacted(error))
                result = Check("Model", False, _first_line(error))
            if not self._closed:
                self._test_signals.finished.emit(seq, (result, on_done))

        threading.Thread(target=worker, name="test-cloud", daemon=True).start()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape and self.cancel_active():
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        self._closed = True
        self.end_session()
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
            f"QPushButton#quietBtn {{ background: transparent; color: {theme.css(t.muted)};"
            f" border: 1px solid transparent; border-radius: 7px; padding: 4px 8px; }}"
            f"QPushButton#quietBtn:hover {{ background: {theme.css(t.hover)};"
            f" color: {theme.css(t.text)}; }}"
            f"QFrame#segmented {{ background: {theme.css(t.raised)};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 8px; }}"
            f"QPushButton#segBtn {{ background: transparent; color: {theme.css(t.muted)};"
            f" border: 1px solid transparent; border-radius: 6px; padding: 3px 11px;"
            f" min-height: 20px; font-size: 12px; font-weight: 500; }}"
            f"QPushButton#segBtn:hover {{ color: {theme.css(t.text)}; }}"
            f"QPushButton#segBtn:checked {{ background: {theme.css(t.surface)};"
            f" color: {theme.css(t.text)}; border-color: {theme.css(t.border)};"
            f" font-weight: 600; }}"
            + form_controls_qss(t)
        )
        for combo in (self.service_combo, self.model_combo, self.thinking_combo):
            combo.restyle(t)
        for title in (self.service_title, self.custom_url_title, self.auth_mode_title,
                      self.key_title, self.model_title, self.thinking_title, self.tier_title,
                      self.other_label, self.oauth_wait_label):
            title.setStyleSheet(f"color: {theme.css(t.text)}")
        for hint in (self.service_hint, self.custom_url_hint, self.auth_mode_hint, self.model_hint,
                     self.thinking_hint, self.tier_hint):
            hint.setStyleSheet(f"color: {theme.css(t.muted)}")
        self.custom_url_error.setStyleSheet(f"color: {theme.css(t.accent)}")
        self.key_error.setStyleSheet(f"color: {theme.css(t.accent)}")
        self.oauth_error.setStyleSheet(f"color: {theme.css(t.accent)}")
        self.validation_label.setStyleSheet(f"color: {theme.css(t.accent)}")
        self._apply_key_status_style()
        self._apply_oauth_status_style()

    def _apply_key_status_style(self) -> None:
        c = semantic_colors(self._theme)
        color = c["ok"] if self._key_present else c["warn"]
        self.key_status.setStyleSheet(f"color: {color}")

    def _apply_oauth_status_style(self) -> None:
        c = semantic_colors(self._theme)
        service = self.current_service()
        openai = service is not None and service.id == "openai"
        signed_in = self._chatgpt_signed_in if openai else self._key_present
        color = c["ok"] if signed_in else theme.css(self._theme.muted)
        if openai and self._chatgpt_problem:
            color = c["warn"]
        self.oauth_status.setStyleSheet(f"color: {color}")

    # Internal slots

    def _uses_chatgpt(self, service: CloudService) -> bool:
        return service.id == "openai" and self._auth_modes["openai"] == "chatgpt"

    def _model_choices(self, service: CloudService) -> tuple[tuple[str, str], ...]:
        if self._uses_chatgpt(service):
            if self._chatgpt_models:
                available = dict(self._chatgpt_models)
                return tuple(
                    (m.id, available[m.id]) for m in CHATGPT_TESTED_MODELS if m.id in available
                )
            return tuple((m.id, m.label) for m in CHATGPT_TESTED_MODELS)
        return tuple((m.id, m.label) for m in service.tested_models)

    def _is_untested_selected(self, service: CloudService | None) -> bool:
        if service is None:
            return False
        current = self.model_combo.currentData()
        if not isinstance(current, str) or not current or current == OTHER_MODEL:
            return False
        tested = CHATGPT_TESTED_MODELS if self._uses_chatgpt(service) else service.tested_models
        return current not in {m.id for m in tested}

    def _populate_models(
        self,
        service: CloudService,
        *,
        selected: str,
        keep_other_input: bool = False,
    ) -> None:
        was_loading = self._loading
        self._loading = True
        try:
            self.model_combo.clear()
            choices = self._model_choices(service)
            tested_ids = {slug for slug, _ in choices}
            if self._uses_chatgpt(service):
                available = self._chatgpt_models or [(m.id, m.label) for m in service.tested_models]
            else:
                available = self._service_models.get(service.id, [])
            extra_choices = [(slug, label) for slug, label in available if slug not in tested_ids]
            known_ids = tested_ids | {slug for slug, _ in extra_choices}
            for slug, label in choices:
                self.model_combo.addItem(label, slug)
            if extra_choices:
                if choices:
                    self.model_combo.insertSeparator(self.model_combo.count())
                self.model_combo.add_section_header("Untested models")
                for slug, label in extra_choices:
                    self.model_combo.addItem(label, slug)
            self.model_combo.insertSeparator(self.model_combo.count())
            self.model_combo.addItem("Other model…", OTHER_MODEL)
            if keep_other_input:
                self.model_combo.setCurrentIndex(self.model_combo.findData(OTHER_MODEL))
                self.other_box.show()
            elif selected in known_ids:
                self.model_combo.setCurrentIndex(self.model_combo.findData(selected))
                self.other_input.clear()
                self.other_box.hide()
                self._other_user_chosen = False
            else:
                self.model_combo.setCurrentIndex(self.model_combo.findData(OTHER_MODEL))
                if self.other_input.text() != selected:
                    self.other_input.setText(selected)
                self.other_box.show()
            self.untested_caution.setVisible(self._is_untested_selected(service))
            self._update_model_hint(service, has_extra=bool(extra_choices))
        finally:
            self._loading = was_loading

    def _update_model_hint(self, service: CloudService, *, has_extra: bool) -> None:
        if self._uses_chatgpt(service) and self._chatgpt_models_problem:
            fallback = (
                "Showing the last loaded list."
                if self._chatgpt_models
                else "You can still use a tested model or Other model…."
            )
            self.model_hint.setText(
                f"Couldn’t load the model list: {self._chatgpt_models_problem} {fallback}"
            )
        elif service.id in self._service_models_failed:
            if has_extra:
                self.model_hint.setText(
                    "Couldn’t refresh the model list — showing the last loaded list."
                )
            else:
                self.model_hint.setText(
                    "Couldn’t load the model list. You can still use a tested model or Other model…."
                )
        elif self._uses_chatgpt(service):
            self.model_hint.setText(
                "Luna, Terra, and Sol 6.1 are tested. Choose “Other model…” for another vision model."
            )
        elif has_extra:
            self.model_hint.setText(
                "Tested models first, then other models available to your key."
            )
        else:
            self.model_hint.setText(service.hint)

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
            self.untested_caution.hide()
            self.model_hint.setText(CUSTOM_MODEL_HINT)
            self.tier_divider.hide()
            self.tier_row.hide()
        else:
            self.untested_caution.setVisible(self._is_untested_selected(service))
            show_tier = self.show_advanced and self._supports_tier(service)
            self.tier_divider.setVisible(show_tier)
            self.tier_row.setVisible(show_tier)
            if service.id == "openai":
                self.tier_title.setText("Fast mode")
                self.standard_tier_button.setText("Off")
                self.priority_tier_button.setText("On")
                self.standard_tier_button.setAccessibleName("Fast mode off")
                self.priority_tier_button.setAccessibleName("Fast mode on")
                self.tier_hint.setText("Faster responses; about 2× cost.")
            else:
                self.tier_title.setText("Speed tier")
                self.standard_tier_button.setText("Standard")
                self.priority_tier_button.setText("Priority")
                self.standard_tier_button.setAccessibleName("Speed tier standard")
                self.priority_tier_button.setAccessibleName("Speed tier priority")
                self.tier_hint.setText("Faster when busy; about 1.8× cost on paid plans.")

        has_oauth = service is not None and service.id in ("openai", "openrouter")
        self.auth_mode_row.setVisible(has_oauth)
        self.auth_mode_divider.setVisible(has_oauth)
        if service is not None and service.id == "openai":
            self.auth_chatgpt_button.show()
            self.auth_oauth_button.hide()
            mode = self._auth_modes["openai"]
            self.auth_chatgpt_button.setChecked(mode == "chatgpt")
            self.auth_key_button.setChecked(mode == "key")
            use_oauth = mode == "chatgpt"
        elif service is not None and service.id == "openrouter":
            self.auth_chatgpt_button.hide()
            self.auth_oauth_button.show()
            mode = self._auth_modes["openrouter"]
            self.auth_oauth_button.setChecked(mode == "oauth")
            self.auth_key_button.setChecked(mode == "key")
            use_oauth = mode == "oauth"
        else:
            self.auth_chatgpt_button.hide()
            self.auth_oauth_button.hide()
            use_oauth = False

        self.oauth_row.setVisible(use_oauth)
        self.key_row.setVisible(not use_oauth)
        if use_oauth:
            self.cancel_inline_edit()
        self._sync_oauth_controls()

    def _sync_oauth_controls(self) -> None:
        service = self.current_service()
        if service is not None and service.id == "openai":
            signed_in = self._chatgpt_signed_in
            if self._chatgpt_problem:
                status = f"Couldn’t check your ChatGPT sign-in. {self._chatgpt_problem}"
            else:
                status = "Signed in with ChatGPT" if signed_in else "Not signed in with ChatGPT"
            self.oauth_status.setText(status)
            action_text = "Sign out" if signed_in else "Sign in with ChatGPT"
        elif service is not None and service.id == "openrouter":
            signed_in = self._key_present
            self.oauth_status.setText(
                "Signed in with OpenRouter"
                if signed_in
                else "Sign in to create a scoped key for Jumpseat."
            )
            action_text = "Sign out" if signed_in else "Sign in with OpenRouter"
        else:
            signed_in = False
            action_text = "Sign in"
        if not self._oauth_signing_out:
            self.oauth_action_button.setText(action_text)
        self.oauth_action_button.setObjectName("secondaryBtn" if signed_in else "accentBtn")
        self.oauth_action_button.style().unpolish(self.oauth_action_button)
        self.oauth_action_button.style().polish(self.oauth_action_button)
        self.oauth_action_button.setEnabled(
            not self._oauth_running and not self._oauth_signing_out
        )
        self._apply_oauth_status_style()

    def _refresh_chatgpt_state(self) -> None:
        cached, problem = None, ""
        try:
            cached = self.actions.cached_chatgpt_models()
        except ModelError as error:
            problem = _first_line(error)
        except Exception as error:
            log.warning("Reading the ChatGPT sign-in failed: %s", type(error).__name__,
                        exc_info=redacted(error))
            problem = f"Something went wrong ({type(error).__name__})."
        self._chatgpt_problem = problem
        self._chatgpt_signed_in = cached is not None
        self._chatgpt_models = cached or []

    def _set_oauth_error(self, message: str) -> None:
        self.oauth_error.setText(message)
        self.oauth_error.setVisible(bool(message))

    def _current_model_id(self) -> str:
        if self.model_combo.currentData() == OTHER_MODEL:
            return self.other_input.text().strip()
        return str(self.model_combo.currentData() or "")

    def _active_thinking_model_id(self) -> str:
        if self.is_custom():
            return self.custom_model_input.text().strip()
        return self._current_model_id()

    def _resolve_thinking_for(
        self,
        service: CloudService | None,
        model_id: str,
    ) -> str:
        if model_id and model_id in self._draft_thinking:
            return self._draft_thinking[model_id]
        saved = self._baseline
        if model_id and model_id == saved.model and service_for_address(saved.address) == service:
            return saved.thinking
        if model_id and model_id in self._saved_thinking:
            return self._saved_thinking[model_id]
        return service.default_thinking if service is not None else ""

    def _apply_thinking_for(
        self,
        service: CloudService | None,
        model_id: str,
    ) -> None:
        thinking = self._resolve_thinking_for(service, model_id)
        prev_loading = self._loading
        self._loading = True
        try:
            think_idx = self.thinking_combo.findData(thinking)
            self.thinking_combo.setCurrentIndex(max(0, think_idx))
        finally:
            self._loading = prev_loading

    def _supports_tier(self, service: CloudService | None) -> bool:
        return (
            service is not None
            and service.has_tier
            and not (service.id == "openai" and self._auth_modes["openai"] == "chatgpt")
        )

    def _resolve_tier_for(
        self,
        service: CloudService | None,
        model_id: str,
    ) -> str:
        if service is None or not service.has_tier:
            return ""
        if model_id and model_id in self._draft_tiers:
            return self._draft_tiers[model_id]
        saved = self._baseline
        if model_id and model_id == saved.model and service_for_address(saved.address) == service:
            return saved.tier
        if model_id and model_id in self._saved_tiers:
            return self._saved_tiers[model_id]
        return ""

    def _apply_tier_for(
        self,
        service: CloudService | None,
        model_id: str,
    ) -> None:
        tier = self._resolve_tier_for(service, model_id)
        priority = _tier_is_priority(service, tier)
        (self.priority_tier_button if priority else self.standard_tier_button).setChecked(True)
        saved = self._baseline
        same_saved = (
            service is not None
            and service.has_tier
            and service_for_address(saved.address) == service
            and model_id == saved.model
            and (
                service.id != "openai"
                or (self._auth_modes["openai"] == "chatgpt") == (saved.auth == "chatgpt")
            )
        )
        self._tier_touched = not (same_saved and model_id not in self._draft_tiers)

    def _service_model_key(self, service: CloudService | None) -> str | None:
        if service is None:
            return None
        auth = self._auth_modes["openai"] if service.id == "openai" else ""
        return cloud_model_key(service.id, auth)

    def _remember_current_draft(self) -> None:
        if not self._active_model_key:
            return
        current = self._current_model_id()
        if not current:
            self._draft_models.pop(self._active_model_key, None)
        elif not self._model_is_fallback:
            self._draft_models[self._active_model_key] = (current, self._other_user_chosen)

    def _default_model_for(self, service: CloudService) -> str:
        if self._uses_chatgpt(service) and self._chatgpt_models:
            tested = self._model_choices(service)
            return tested[0][0] if tested else self._chatgpt_models[0][0]
        return service.default_model

    def _resolve_model_for(
        self,
        service: CloudService,
        *,
        back: bool,
    ) -> tuple[str, bool, bool]:
        """Returns (model_id, is_other_user_chosen, is_fallback) for the active service/auth."""
        key = self._service_model_key(service)
        if key and key in self._draft_models:
            model_id, is_other = self._draft_models[key]
            return model_id, is_other, False
        saved = self._baseline
        same_auth = service.id != "openai" or (
            (self._auth_modes["openai"] == "chatgpt") == (saved.auth == "chatgpt")
        )
        if back and same_auth and saved.model:
            return saved.model, False, False
        if key and key in self._saved_models:
            return self._saved_models[key], False, False
        return self._default_model_for(service), False, True

    def _apply_live_chatgpt_models(self, *, preserve_custom: bool) -> None:
        self._pending_models_refresh = False
        service = self.current_service()
        if (
            service is None
            or service.id != "openai"
            or self._auth_modes["openai"] != "chatgpt"
            or not self._chatgpt_models
        ):
            return
        current = self._current_model_id()
        known_ids = {slug for slug, _ in self._chatgpt_models}
        was_other = self.model_combo.currentData() == OTHER_MODEL
        keep_other = was_other and (
            (self._other_user_chosen and (not current or current not in known_ids))
            or self.other_input.hasFocus()
        )
        if keep_other or current in known_ids or (
                not self._model_is_fallback and (preserve_custom or was_other) and current):
            target = current
        else:
            target = self._default_model_for(service)
            self._model_is_fallback = True
            if self._active_model_key:
                self._draft_models.pop(self._active_model_key, None)
        self._populate_models(service, selected=target, keep_other_input=keep_other)
        if target != current:
            self._apply_thinking_for(service, target)
            self._apply_tier_for(service, target)
            self._on_draft_changed()
        else:
            self._update_validation()
            self.changed.emit()

    def _fetch_available_models(self) -> None:
        if self.draft_cloud().auth == "chatgpt" and self._chatgpt_signed_in:
            self._fetch_chatgpt_models()
            return
        service = self.current_service()
        if service is not None and service.id in MODEL_LIST_SERVICES and self._key_present:
            self._fetch_service_models(service.id)

    def _fetch_service_models(self, service_id: str) -> None:
        list_fn = self.actions.list_service_models
        if list_fn is None or service_id not in MODEL_LIST_SERVICES:
            return
        self._models_seq += 1
        seq = self._models_seq

        def worker() -> None:
            try:
                models = list_fn(service_id)
            except Exception as error:
                if not isinstance(error, ModelError):
                    log.warning("Loading a service's model list failed: %s", type(error).__name__,
                                exc_info=redacted(error))
                if not self._closed:
                    self._oauth_signals.service_models_loaded.emit(seq, service_id, False, None)
                return
            if not self._closed:
                self._oauth_signals.service_models_loaded.emit(seq, service_id, True, models)

        threading.Thread(target=worker, name=f"{service_id}-models", daemon=True).start()

    def _fetch_chatgpt_models(self) -> None:
        list_fn = self.actions.list_chatgpt_models
        if list_fn is None:
            return
        self._models_seq += 1
        seq = self._models_seq

        def worker() -> None:
            result: object  # the list, or why there is none
            try:
                result = list_fn()
            except ModelError as error:
                result = _first_line(error)
            except Exception as error:
                log.warning("Loading the ChatGPT model list failed: %s", type(error).__name__,
                            exc_info=redacted(error))
                result = f"Something went wrong ({type(error).__name__})."
            if not self._closed:
                self._oauth_signals.models_loaded.emit(seq, result)

        threading.Thread(target=worker, name="chatgpt-models", daemon=True).start()

    def _on_auth_mode_clicked(self, button_id: int) -> None:
        if self._loading:
            return
        service = self.current_service()
        if service is None:
            return
        self.cancel_oauth(show_message=False)
        self._set_oauth_error("")
        if service.id == "openai":
            new_mode = "chatgpt" if button_id == 0 else "key"
            if self._auth_modes["openai"] != new_mode:
                self._remember_current_draft()
                self._auth_modes["openai"] = new_mode
                self._openai_auth_touched = True
                back = service_for_address(self._baseline.address) == service
                same_auth = back and (new_mode == "chatgpt") == (self._baseline.auth == "chatgpt")
                selected, is_other, is_fallback = self._resolve_model_for(service, back=back)
                self._other_user_chosen = is_other
                self._model_is_fallback = is_fallback
                self._active_model_key = self._service_model_key(service)
                self._populate_models(service, selected=selected)
                self._apply_thinking_for(service, selected)
                if same_auth:
                    self._apply_tier_for(service, selected)
                else:
                    self.standard_tier_button.setChecked(True)
                    self._tier_touched = True
        elif service.id == "openrouter":
            self._auth_modes["openrouter"] = "oauth" if button_id == 1 else "key"
        self._sync_service_ui(service)
        self._fetch_available_models()
        self._on_draft_changed()

    def _on_oauth_action_clicked(self) -> None:
        service = self.current_service()
        if service is None:
            return
        signed_in = self._chatgpt_signed_in if service.id == "openai" else self._key_present
        if signed_in:
            self.sign_out_oauth(service.id)
        else:
            self.start_oauth(service.id)

    @Slot(int, str)
    def _on_oauth_url(self, seq: int, url: str) -> None:
        if seq != self._oauth_seq or self._closed or not self._oauth_running:
            return
        self._oauth_url = url
        self.copy_link_button.setEnabled(bool(url))

    @Slot(int, str, bool, object)
    def _on_oauth_finished(self, seq: int, provider: str, ok: bool, payload: object) -> None:
        if seq != self._oauth_seq or self._closed:
            return
        if provider == "logout_chatgpt":
            self._oauth_signing_out = False
            self._chatgpt_models_problem = ""
            self._refresh_chatgpt_state()
            service = self.current_service()
            if (
                not self._chatgpt_signed_in
                and service is not None
                and service.id == "openai"
                and self._auth_modes["openai"] == "chatgpt"
            ):
                was_other = self.model_combo.currentData() == OTHER_MODEL
                keep_other = was_other and (
                    self._other_user_chosen or self.other_input.hasFocus()
                )
                if keep_other:
                    selected = self._current_model_id()
                elif self._model_is_fallback:
                    selected = service.default_model
                else:
                    selected = self._current_model_id() or service.default_model
                self._populate_models(service, selected=selected, keep_other_input=keep_other)
                self._update_validation()
            if service is not None and service.id == "openai":
                self._set_oauth_error("" if ok else str(payload))
            self._sync_oauth_controls()
            self.changed.emit()
            self.key_changed.emit("api.openai.com")
            return

        self._oauth_running = False
        self._oauth_cancel = None
        self._oauth_url = ""
        self._oauth_provider = ""
        self.oauth_wait_row.hide()
        self.copy_link_button.setText("Copy link")
        self.copy_link_button.setEnabled(False)
        if not ok:
            self.changed.emit()
            self._set_oauth_error(str(payload) or "Sign-in did not complete.")
            self._sync_oauth_controls()
            return

        self._set_oauth_error("")
        if provider == "openai":
            self._chatgpt_signed_in = True
            self._chatgpt_problem = self._chatgpt_models_problem = ""
            models: list[tuple[str, str]] = []
            if isinstance(payload, list):
                models = [(str(slug), str(label or slug)) for slug, label in payload if slug]
            if models:
                self._chatgpt_models = models
                self._apply_live_chatgpt_models(preserve_custom=False)
            else:
                self.changed.emit()
                self._fetch_chatgpt_models()  # sign-in works without a list; this says why
            self._sync_oauth_controls()
            self.key_changed.emit("api.openai.com")
        else:
            self.refresh_key_status()
            self._sync_oauth_controls()
            self.changed.emit()
            self.key_changed.emit("openrouter.ai")

    @Slot(int, object)
    def _on_chatgpt_models_loaded(self, seq: int, payload: object) -> None:
        if seq != self._models_seq or self._closed:
            return
        service = self.current_service()
        had_problem = bool(self._chatgpt_models_problem)
        self._chatgpt_models_problem = payload if isinstance(payload, str) else ""
        if isinstance(payload, str):
            loaded = self._chatgpt_models
            self._refresh_chatgpt_state()  # a refused refresh signs out
            if self._chatgpt_signed_in and loaded:
                self._chatgpt_models = loaded  # newer than the cache, if that could not be written
            self._sync_oauth_controls()
        if (
            service is not None
            and self._uses_chatgpt(service)
            and (had_problem or isinstance(payload, str))
        ):
            self._update_model_hint(service, has_extra=False)
        if not isinstance(payload, list):
            self.changed.emit()
            return
        models = [(str(slug), str(label or slug)) for slug, label in payload if slug]
        if models and models != self._chatgpt_models:
            self._chatgpt_models = models
            if self.model_combo.is_popup_open():
                self._pending_models_refresh = True
                return
            self._apply_live_chatgpt_models(preserve_custom=True)

    @Slot(int, str, bool, object)
    def _on_service_models_loaded(
        self, seq: int, service_id: str, ok: bool, payload: object
    ) -> None:
        if seq != self._models_seq or self._closed:
            return
        if not ok or not isinstance(payload, list):
            self._service_models_failed.add(service_id)
            service = self.current_service()
            if service is not None and service.id == service_id:
                tested_ids = {m.id for m in service.tested_models}
                has_extra = any(
                    slug not in tested_ids for slug, _ in self._service_models.get(service_id, ())
                )
                self._update_model_hint(service, has_extra=has_extra)
            return
        self._service_models_failed.discard(service_id)
        models = [(str(slug), str(label or slug)) for slug, label in payload if slug]
        self._service_models[service_id] = models
        service = self.current_service()
        if service is None or service.id != service_id:
            return
        if self.model_combo.is_popup_open():
            self._pending_models_refresh = True
            return
        self._apply_service_models(service)

    def _apply_service_models(self, service: CloudService) -> None:
        self._pending_models_refresh = False
        keep_other = self.model_combo.currentData() == OTHER_MODEL and (
            self._other_user_chosen or self.other_input.hasFocus()
        )
        current = self._current_model_id()
        if not current and self.model_combo.currentData() != OTHER_MODEL:
            current = service.default_model
        self._populate_models(service, selected=current, keep_other_input=keep_other)
        self._update_validation()
        self.changed.emit()

    def _on_model_popup_closed(self) -> None:
        if not self._pending_models_refresh or self._closed:
            return
        service = self.current_service()
        if (
            service is not None
            and service.id == "openai"
            and self._auth_modes["openai"] == "chatgpt"
            and self._chatgpt_models
        ):
            self._apply_live_chatgpt_models(preserve_custom=True)
        elif service is not None and service.id in MODEL_LIST_SERVICES:
            self._apply_service_models(service)
        else:
            self._pending_models_refresh = False

    def _on_service_changed(self) -> None:
        if self._loading:
            return
        self._remember_current_draft()
        self.cancel_oauth(show_message=False)
        self._set_oauth_error("")
        self._other_user_chosen = False
        self._model_is_fallback = False
        self._pending_models_refresh = False
        service = self.current_service()
        saved = self._baseline
        # Back at the saved service: show what was saved, not the defaults.
        back = service_for_address(saved.address) == service
        self._loading = True
        try:
            self._refresh_chatgpt_state()
            self.refresh_key_status()
            self._tier_touched = False
            if service is None:
                self._apply_thinking_for(None, self.custom_model_input.text().strip())
                self.standard_tier_button.setChecked(True)
                self._update_custom_trust_warning()
            else:
                if service.id == "openai" and back:
                    self._auth_modes["openai"] = "chatgpt" if saved.auth == "chatgpt" else "key"
                    self._openai_auth_touched = False
                elif service.id == "openai":
                    if self._chatgpt_signed_in:
                        self._auth_modes["openai"] = "chatgpt"
                    elif self._key_present:
                        self._auth_modes["openai"] = "key"
                    else:
                        self._auth_modes["openai"] = "chatgpt"
                    self._openai_auth_touched = True
                elif service.id == "openrouter":
                    self._auth_modes["openrouter"] = "oauth"
                if service.id in MODEL_LIST_SERVICES and not self._key_present:
                    self._service_models.pop(service.id, None)
                selected, is_other, is_fallback = self._resolve_model_for(service, back=back)
                self._other_user_chosen = is_other
                self._model_is_fallback = is_fallback
                self._populate_models(service, selected=selected)
                self._apply_thinking_for(service, selected)
                self._apply_tier_for(service, selected)
            self._active_model_key = self._service_model_key(service)
            self.cancel_inline_edit()
            self._sync_service_ui(service)
        finally:
            self._loading = False
        self._fetch_available_models()
        self._on_draft_changed()

    def _on_custom_url_changed(self) -> None:
        if self._loading:
            return
        self._update_custom_trust_warning()
        if self.current_host() != self._last_key_host:
            self.cancel_inline_edit()
            self.refresh_key_status()
        self._on_draft_changed()

    def _on_model_changed(self) -> None:
        if self._loading:
            return
        is_other = self.model_combo.currentData() == OTHER_MODEL
        self._other_user_chosen = is_other
        self._model_is_fallback = False
        self.other_box.setVisible(is_other)
        self.untested_caution.setVisible(self._is_untested_selected(self.current_service()))
        if is_other and not self.other_input.text().strip():
            self.other_input.setFocus(Qt.FocusReason.OtherFocusReason)
        model_id = self._active_thinking_model_id()
        if model_id:
            service = self.current_service()
            self._apply_thinking_for(service, model_id)
            self._apply_tier_for(service, model_id)
        self._on_draft_changed()

    def _on_thinking_changed(self) -> None:
        if self._loading:
            return
        model_id = self._active_thinking_model_id()
        if model_id:
            self._draft_thinking[model_id] = str(self.thinking_combo.currentData() or "")
        self._on_draft_changed()

    def _on_other_text_edited(self, _text: str) -> None:
        if not self._loading:
            self._other_user_chosen = True
            self._model_is_fallback = False

    def _on_tier_clicked(self, _button_id: int) -> None:
        self._tier_touched = True
        service = self.current_service()
        model_id = self._active_thinking_model_id()
        if service is not None and service.has_tier and model_id:
            self._draft_tiers[model_id] = (
                "priority" if self.priority_tier_button.isChecked() else ""
            )
        self._on_draft_changed()

    def _on_draft_changed(self) -> None:
        if self._loading:
            return
        self._invalidate_test()
        self._update_validation()
        self.changed.emit()

    def _invalidate_test(self) -> None:
        self._test_seq += 1
        self._testing = False
        self.test_state_changed.emit(False, "", True)

    def _update_validation(self) -> None:
        if self.is_custom():
            draft = self.draft_cloud()
            errors = validate_cloud(draft)
            if service_for_address(draft.address):
                self.custom_url_error.setText(self.validation_error())
                self.custom_url_error.show()
            elif "address" in errors:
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
        self.changed.emit()
        self.key_input.setFocus(Qt.FocusReason.OtherFocusReason)

    def _save_key(self) -> None:
        host = self.current_host()
        if not host:
            return
        secret = self.key_input.text().strip()
        try:
            self.actions.save_key(self._key_account(), secret)
        except Exception as error:
            if not isinstance(error, ModelError):
                log.warning("Saving a key failed: %s", type(error).__name__,
                            exc_info=redacted(error))
            message = _first_line(error)
            if secret and secret in message:
                message = "The key could not be saved."
            self.key_error.setText(message)
            self.key_error.show()
            return
        self.cancel_inline_edit()
        self.refresh_key_status()
        service = self.current_service()
        if service is not None and service.id in MODEL_LIST_SERVICES and self._key_present:
            self._service_models.pop(service.id, None)
            self._service_models_failed.discard(service.id)
            current = self._current_model_id()
            if not current and self.model_combo.currentData() != OTHER_MODEL:
                current = service.default_model
            self._populate_models(
                service,
                selected=current,
                keep_other_input=self.model_combo.currentData() == OTHER_MODEL
                and (self._other_user_chosen or self.other_input.hasFocus()),
            )
            self._fetch_service_models(service.id)
        self.key_changed.emit(host)

    def _remove_key(self) -> None:
        host = self.current_host()
        if not host:
            return
        try:
            self.actions.delete_key(self._key_account())
        except Exception as error:
            if not isinstance(error, ModelError):
                log.warning("Removing a key failed: %s", type(error).__name__,
                            exc_info=redacted(error))
            self.key_status.setText(_first_line(error))
            return
        self.refresh_key_status()
        service = self.current_service()
        if service is not None and service.id in MODEL_LIST_SERVICES:
            self._models_seq += 1
            self._service_models.pop(service.id, None)
            self._service_models_failed.discard(service.id)
            current = self._current_model_id()
            if not current and self.model_combo.currentData() != OTHER_MODEL:
                current = service.default_model
            self._populate_models(service, selected=current)
        self.key_changed.emit(host)

    @Slot(int, object)
    def _on_test_finished(self, seq: int, payload: object) -> None:
        if seq != self._test_seq or self._closed:
            return
        result, on_done = payload
        assert isinstance(result, Check)
        self._testing = False
        detail = result.detail if result.ok or not result.fix else result.fix
        self.test_state_changed.emit(False, detail, result.ok)
        if on_done is not None:
            on_done(result)


def _tier_is_priority(service: CloudService | None, tier: str) -> bool:
    if service is None or not service.has_tier:
        return False
    if service.id == "openai":
        return tier in ("priority", "fast")
    return tier == "priority"


def _meta(title: str, hint: str) -> tuple[QVBoxLayout, QLabel, QLabel]:
    col = QVBoxLayout()
    col.setContentsMargins(0, 0, 0, 0)
    col.setSpacing(2)
    title_label = QLabel(title)
    title_label.setFont(theme.font(13, QFont.Weight.Medium))
    hint_label = QLabel(hint)
    hint_label.setFont(theme.font(11.5))
    hint_label.setWordWrap(True)
    hint_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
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
    from ..model.client import ModelError

    if isinstance(error, ModelError):
        return str(error).strip().split("\n")[0] or "Couldn’t connect. Try again."
    return "Couldn’t complete that operation. Try again."

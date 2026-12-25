"""Reusable permission rows and the Settings Permissions & System tab."""
from __future__ import annotations

import re
import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .. import settings
from . import theme
from .cloud_form import semantic_colors
from .doctor import Check, active_local_model, local_needed_gb
from .setup_actions import SetupActions

_MEMORY_HINTS = {
    "cloud": "About 1 GB needed for speech in Cloud mode.",
    "local": "About {needed:.0f} GB needed for the local model and speech.",
}

_PERMISSION_SPECS: tuple[tuple[str, str, str, str, str], ...] = (
    (
        "accessibility",
        "Accessibility",
        "Required",
        "Needed to read the Current window and perform Actions like clicks.",
        "accessibility",
    ),
    (
        "screen",
        "Screen Recording",
        "Recommended",
        "Needed to find Items apps don’t describe.",
        "screen",
    ),
    (
        "microphone",
        "Microphone",
        "Optional",
        "Without it you can still type Requests.",
        "microphone",
    ),
)

_SYSTEM_SPECS: tuple[tuple[str, str, str, str, str], ...] = (
    (
        "speech",
        "Speech model",
        "",
        "Local transcription and voice activity detector.",
        "",
    ),
    (
        "memory",
        "Memory",
        "",
        _MEMORY_HINTS["cloud"],
        "",
    ),
)

_CHECK_KEY_MAP = {
    "accessibility": "accessibility",
    "screen recording": "screen",
    "microphone": "microphone",
    "speech": "speech",
    "speech model": "speech",
    "memory": "memory",
}


class _RecheckSignals(QObject):
    finished = Signal(int, object)


def _format_check(key: str, check: Check) -> tuple[str, str]:
    """Returns `(badge_text, tone)` where tone is 'ok', 'warn', or 'neutral'."""
    detail = check.detail.strip()
    lower = detail.casefold()
    if key in {"accessibility", "screen", "microphone"}:
        if "will ask" in lower:
            return "Will ask on first use", "neutral"
        return ("Allowed", "ok") if check.ok else ("Not allowed", "warn")
    if key == "speech":
        if check.ok:
            return "Downloaded", "ok"
        if "not downloaded" in lower:
            return "Not downloaded", "warn"
        return (detail.capitalize() if detail else "Unavailable"), "warn"
    if key == "memory":
        if "could not be measured" in lower:
            return "Unknown", "neutral"
        if match := re.search(r"(\d+(?:\.\d+)?)\s*GB", detail, re.IGNORECASE):
            return f"{match.group(1)} GB free", "ok" if check.ok else "warn"
        return (detail or "Unknown"), "ok" if check.ok else "warn"
    return (detail or ("OK" if check.ok else "Check")), "ok" if check.ok else "warn"


def _badge_style(tone: str, t: theme.Theme, *, compact: bool = False) -> str:
    c = semantic_colors(t)
    radius = "5px" if compact else "8px"
    pad = "1px 6px" if compact else "3px 9px"
    if tone == "ok":
        return f"color: {c['ok']}; background: {c['ok_soft']}; border-radius: {radius}; padding: {pad};"
    if tone == "warn":
        return (
            f"color: {c['warn']}; background: {c['accent_soft']};"
            f" border-radius: {radius}; padding: {pad};"
        )
    return (
        f"color: {theme.css(t.muted)}; background: {theme.css(t.raised)};"
        f" border-radius: {radius}; padding: {pad};"
    )


class PermissionRow(QWidget):
    """Reusable status row used by both Permissions & System and Onboarding (#8)."""

    open_requested = Signal(str)

    def __init__(
        self,
        key: str,
        title: str,
        hint: str,
        *,
        requirement: str = "",
        pane_key: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.key = key
        self.pane_key = pane_key
        self._default_hint = hint
        self._status_tone = "neutral"
        self._theme = theme.current()

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(12)

        meta = QVBoxLayout()
        meta.setContentsMargins(0, 0, 0, 0)
        meta.setSpacing(2)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(6)
        self.title_label = QLabel(title)
        self.title_label.setFont(theme.font(13, QFont.Weight.Medium))
        title_row.addWidget(self.title_label)
        self.requirement_badge: QLabel | None = None
        if requirement:
            req = QLabel(requirement)
            req.setFont(theme.font(10.5, QFont.Weight.Medium))
            self.requirement_badge = req
            title_row.addWidget(req)
        title_row.addStretch(1)
        meta.addLayout(title_row)

        self.hint_label = QLabel(hint)
        self.hint_label.setTextFormat(Qt.TextFormat.PlainText)
        self.hint_label.setFont(theme.font(11.5))
        self.hint_label.setWordWrap(True)
        meta.addWidget(self.hint_label)
        layout.addLayout(meta, 1)

        controls = QHBoxLayout()
        controls.setSpacing(8)
        self.status_badge = QLabel("Checking…")
        self.status_badge.setTextFormat(Qt.TextFormat.PlainText)
        self.status_badge.setFont(theme.font(11.5, QFont.Weight.Medium))
        self.status_badge.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        controls.addWidget(self.status_badge, 0, Qt.AlignmentFlag.AlignVCenter)

        self.open_button: QPushButton | None = None
        if pane_key:
            button = QPushButton("Open System Settings")
            button.setObjectName("secondaryBtn")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setAccessibleName(f"Open System Settings for {title}")
            button.clicked.connect(lambda _=False, p=pane_key: self.open_requested.emit(p))
            self.open_button = button
            controls.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(controls)
        self.restyle()

    def set_status(self, text: str, *, tone: str = "neutral", hint: str | None = None) -> None:
        self._status_tone = tone
        self.status_badge.setText(text)
        if hint is not None:
            self.hint_label.setText(hint)
        self.status_badge.setStyleSheet(_badge_style(tone, self._theme))

    def set_default_hint(self, hint: str) -> None:
        self._default_hint = hint
        self.hint_label.setText(hint)

    def apply_check(self, check: Check) -> None:
        text, tone = _format_check(self.key, check)
        hint = self._default_hint
        if self.key == "memory" and not check.ok and check.fix:
            hint = f"{self._default_hint} {check.fix}"
        elif not check.ok and check.fix and self.key != "memory":
            hint = check.fix
        self.set_status(text, tone=tone, hint=hint)

    def restyle(self, t: theme.Theme | None = None) -> None:
        t = self._theme = t or theme.current()
        self.title_label.setStyleSheet(f"color: {theme.css(t.text)}")
        self.hint_label.setStyleSheet(f"color: {theme.css(t.muted)}")
        if self.requirement_badge is not None:
            self.requirement_badge.setStyleSheet(_badge_style("neutral", t, compact=True))
        self.status_badge.setStyleSheet(_badge_style(self._status_tone, t))


class PermissionsList(QFrame):
    """Reusable grouped card of macOS permission rows for Onboarding (#8)."""

    def __init__(
        self,
        *,
        on_open_pane: Callable[[str], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("groupCard")
        self._on_open_pane = on_open_pane
        self._theme = theme.current()
        self.rows: dict[str, PermissionRow] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        for idx, (key, title, req, hint, pane_key) in enumerate(_PERMISSION_SPECS):
            if idx > 0:
                layout.addWidget(_divider())
            row = PermissionRow(key, title, hint, requirement=req, pane_key=pane_key)
            row.open_requested.connect(self._handle_open_pane)
            self.rows[key] = row
            layout.addWidget(row)
        self.restyle()

    def _handle_open_pane(self, pane: str) -> None:
        if self._on_open_pane is not None:
            self._on_open_pane(pane)

    def update_from_checks(self, checks: list[Check]) -> None:
        for check in checks:
            key = _CHECK_KEY_MAP.get(check.name.casefold())
            if key and key in self.rows:
                self.rows[key].apply_check(check)

    def restyle(self, t: theme.Theme | None = None) -> None:
        t = self._theme = t or theme.current()
        c = semantic_colors(t)
        self.setStyleSheet(
            f"QFrame#groupCard {{ background: {c['group_bg']};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 10px; }}"
            f"QFrame#divider {{ background: {c['divider']}; max-height: 1px; border: 0; }}"
            f"QPushButton#secondaryBtn {{ background: {theme.css(t.raised)};"
            f" color: {theme.css(t.text)}; border: 1px solid {theme.css(t.border)};"
            f" border-radius: 7px; padding: 4px 10px; min-height: 22px; font-weight: 500; }}"
            f"QPushButton#secondaryBtn:hover {{ background: {theme.css(t.hover)}; }}"
        )
        for row in self.rows.values():
            row.restyle(t)


class PermissionsSystemTab(QWidget):
    """Settings tab showing live doctor checks, Re-check, System Settings links, and config."""

    run_setup_requested = Signal()

    def __init__(
        self,
        actions: SetupActions,
        *,
        on_run_setup: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.actions = actions
        self._on_run_setup = on_run_setup
        self._mode = "cloud"
        self._overall_tone = "neutral"
        self._theme = theme.current()
        self._checking = False
        self._closed = False
        self._check_seq = 0
        self.has_checked = False
        self._signals = _RecheckSignals()
        self._signals.finished.connect(self._on_checks_finished)
        self.rows: dict[str, PermissionRow] = {}
        self._build()
        self.restyle()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(12)

        # Header
        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.title_label = QLabel("Permissions & System")
        self.title_label.setFont(theme.font(17, QFont.Weight.DemiBold))
        self.desc_label = QLabel("What OpenSkydive needs on this Mac.")
        self.desc_label.setFont(theme.font(12))
        title_col.addWidget(self.title_label)
        title_col.addWidget(self.desc_label)
        header.addLayout(title_col, 1)
        self.overall_badge = QLabel("Not checked")
        self.overall_badge.setFont(theme.font(11.5, QFont.Weight.Medium))
        header.addWidget(self.overall_badge, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(header)

        # Grouped checks card
        self.card = QFrame()
        self.card.setObjectName("groupCard")
        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(0)

        all_specs = (*_PERMISSION_SPECS, *_SYSTEM_SPECS)
        for idx, (key, title, req, hint, pane_key) in enumerate(all_specs):
            if idx > 0:
                card_layout.addWidget(_divider())
            row = PermissionRow(key, title, hint, requirement=req, pane_key=pane_key)
            row.open_requested.connect(self._open_system_settings)
            self.rows[key] = row
            card_layout.addWidget(row)
        layout.addWidget(self.card)

        # Actions row
        actions_row = QHBoxLayout()
        actions_row.setSpacing(8)
        self.recheck_button = QPushButton("Re-check")
        self.recheck_button.setObjectName("secondaryBtn")
        self.recheck_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.recheck_button.clicked.connect(self.recheck)

        self.run_setup_button = QPushButton("Run setup again…")
        self.run_setup_button.setObjectName("secondaryBtn")
        self.run_setup_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.run_setup_button.clicked.connect(self._handle_run_setup)
        self.set_run_setup_handler(self._on_run_setup)

        self.status_label = QLabel("")
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setFont(theme.font(11.5))

        actions_row.addWidget(self.recheck_button)
        actions_row.addWidget(self.run_setup_button)
        actions_row.addWidget(self.status_label, 1)
        layout.addLayout(actions_row)

        layout.addStretch(1)

        # Bottom escape hatch
        bottom = QHBoxLayout()
        self.open_config_button = QPushButton("Open config.toml in text editor")
        self.open_config_button.setObjectName("quietLink")
        self.open_config_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_config_button.clicked.connect(self._open_config)
        self.config_path_label = _ElidedLabel(settings._shown(settings.path()))
        self.config_path_label.setFont(theme.font(11))
        bottom.addWidget(self.open_config_button)
        bottom.addWidget(self.config_path_label, 1)
        layout.addLayout(bottom)

    # Public API

    def set_mode(self, use: str, model: str = "4b") -> None:
        self._mode = "local" if use == "local" else "cloud"
        hint = _MEMORY_HINTS[self._mode].format(needed=local_needed_gb(active_local_model(model)))
        self.rows["memory"].set_default_hint(hint)
        self.has_checked = False
        self._check_seq += 1
        self._checking = False
        if self.isVisible():
            self.recheck()
        self.config_path_label.setText(settings._shown(settings.path()))

    def set_run_setup_handler(self, handler: Callable[[], None] | None) -> None:
        self._on_run_setup = handler
        self.run_setup_button.setEnabled(handler is not None)
        self.run_setup_button.setToolTip(
            "" if handler is not None else "Setup isn’t available here."
        )

    def ensure_checked(self) -> None:
        if not self.has_checked and not self._checking:
            self.recheck()

    def recheck(self) -> None:
        if self._checking:
            return
        self.config_path_label.setText(settings._shown(settings.path()))
        self._check_seq += 1
        seq = self._check_seq
        self._checking = True
        self.recheck_button.setEnabled(False)
        self.recheck_button.setText("Checking…")
        self.status_label.setText("")
        self._set_overall("Checking…", "neutral")

        checker = self.actions.check_system
        if checker is None:
            self._on_checks_finished(seq, [])
            return

        def worker() -> None:
            try:
                results = list(checker())
            except Exception as error:  # noqa: BLE001 - shown cleanly
                results = [Check("System", False, str(error).strip().split("\n")[0])]
            if not self._closed:
                self._signals.finished.emit(seq, results)

        threading.Thread(target=worker, name="check-system", daemon=True).start()

    def closeEvent(self, event) -> None:
        self._closed = True
        super().closeEvent(event)

    def restyle(self, t: theme.Theme | None = None) -> None:
        t = self._theme = t or theme.current()
        c = semantic_colors(t)
        self.card.setStyleSheet(
            f"QFrame#groupCard {{ background: {c['group_bg']};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 10px; }}"
            f"QFrame#divider {{ background: {c['divider']}; max-height: 1px; border: 0; }}"
            f"QPushButton#secondaryBtn {{ background: {theme.css(t.raised)};"
            f" color: {theme.css(t.text)}; border: 1px solid {theme.css(t.border)};"
            f" border-radius: 7px; padding: 4px 10px; min-height: 22px; font-weight: 500; }}"
            f"QPushButton#secondaryBtn:hover {{ background: {theme.css(t.hover)}; }}"
        )
        self.open_config_button.setStyleSheet(
            f"QPushButton {{ background: transparent; border: 0; padding: 2px 0;"
            f" color: {theme.css(t.muted)}; text-align: left; }}"
            f"QPushButton:hover {{ color: {theme.css(t.accent)}; }}"
        )
        self.title_label.setStyleSheet(f"color: {theme.css(t.text)}")
        self.desc_label.setStyleSheet(f"color: {theme.css(t.muted)}")
        self.status_label.setStyleSheet(f"color: {theme.css(t.muted)}")
        self.config_path_label.set_color(t.muted)
        self.overall_badge.setStyleSheet(_badge_style(self._overall_tone, t))
        for row in self.rows.values():
            row.restyle(t)

    # Internals

    @Slot(int, object)
    def _on_checks_finished(self, seq: int, results: object) -> None:
        if seq != self._check_seq or self._closed:
            return
        self._checking = False
        self.has_checked = True
        self.recheck_button.setEnabled(True)
        self.recheck_button.setText("Re-check")

        checks = list(results)
        matched = 0
        for check in checks:
            key = _CHECK_KEY_MAP.get(check.name.casefold())
            if key and key in self.rows:
                self.rows[key].apply_check(check)
                matched += 1

        required_ok = all(c.ok for c in checks if c.required)
        if checks and matched:
            if required_ok:
                self._set_overall("Ready", "ok")
                self.status_label.setText("Everything needed is in place.")
            else:
                self._set_overall("Needs attention", "warn")
                self.status_label.setText("Fix the highlighted items, then re-check.")
        else:
            self._set_overall("Unavailable", "neutral")
            self.status_label.setText("System checks are not available.")

    def _set_overall(self, text: str, tone: str) -> None:
        self._overall_tone = tone
        self.overall_badge.setText(text)
        self.overall_badge.setStyleSheet(_badge_style(tone, self._theme))

    def _open_system_settings(self, pane: str) -> None:
        if self.actions.open_system_settings is not None:
            self.actions.open_system_settings(pane)

    def _open_config(self) -> None:
        if self.actions.open_config is not None:
            self.actions.open_config(settings.path())

    def _handle_run_setup(self) -> None:
        self.run_setup_requested.emit()
        if self._on_run_setup is not None:
            self._on_run_setup()


def _divider() -> QFrame:
    line = QFrame()
    line.setObjectName("divider")
    line.setFixedHeight(1)
    return line


class _ElidedLabel(QLabel):
    """Single-line right-aligned label that middle-elides long paths without losing `.text()`."""

    def __init__(self, text: str = "") -> None:
        super().__init__(text)
        self._color: QColor | None = None
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setToolTip(text)

    def setText(self, text: str) -> None:
        super().setText(text)
        self.setToolTip(text)

    def set_color(self, color: QColor) -> None:
        self._color = color
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        elided = self.fontMetrics().elidedText(
            self.text(), Qt.TextElideMode.ElideMiddle, max(0, self.width())
        )
        painter.setPen(self._color or self.palette().color(self.foregroundRole()))
        painter.drawText(self.rect(), int(self.alignment()), elided)
        painter.end()

"""Reusable permission rows and the Settings Permissions tab."""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .. import settings
from ..diagnostics import redacted
from . import theme
from .cloud_form import semantic_colors
from .doctor import Check, CheckFailure, CheckState, run_checks
from .setup_actions import SetupActions

log = logging.getLogger(__name__)

_APPROVAL_SPECS: tuple[tuple[str, str, str, str], ...] = (
    (
        "some",
        "Approve some",
        "Default",
        "Ask before sending or posting, buying, deleting for good, or shutting down.",
    ),
    (
        "nothing",
        "Approve nothing",
        "",
        "Never ask before acting. Always-blocked apps, sites, and password fields stay blocked.",
    ),
)

_MEMORY_HINTS = {
    "cloud": "About {needed:g} GB needed for speech on this Mac.",
    "local": "About {needed:g} GB needed for the local model and speech.",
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
        "Needed to find items apps don’t describe.",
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
        _MEMORY_HINTS["cloud"].format(needed=1.0),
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
    if key in {"accessibility", "screen", "microphone"}:
        if check.state is CheckState.WILL_ASK:
            return "Will ask on first use", "neutral"
        return ("Allowed", "ok") if check.ok else ("Not allowed", "warn")
    if key == "speech":
        if check.state is CheckState.DOWNLOADED:
            return "Downloaded", "ok"
        if check.state is CheckState.NOT_DOWNLOADED:
            return "Not downloaded", "warn"
        return ("Configured", "neutral") if check.ok else ("Unavailable", "warn")
    if key == "memory" and check.state is CheckState.UNKNOWN:
        return "Unknown", "neutral"
    tone = "ok" if check.ok else "warn"
    if key == "memory" and check.free_gb is not None:
        return f"{check.free_gb:.1f} GB free", tone
    return ("OK" if check.ok else "Check"), tone


def failure_text(failure: CheckFailure) -> str:
    return f"Couldn’t check: {failure.message}"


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
    """Reusable status row used by Permissions, System, and Onboarding (#8)."""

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

    def set_unknown(self) -> None:
        """Nothing is known, also not what an earlier check found."""
        self.set_status("Unknown", hint=self._default_hint)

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

    def show_unknown(self) -> None:
        for row in self.rows.values():
            row.set_unknown()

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


class _DiagnosticsTab(QWidget):
    """Base Settings tab for live async doctor checks with Re-check and status badge."""

    def __init__(
        self,
        actions: SetupActions,
        *,
        title: str,
        description: str,
        specs: tuple[tuple[str, str, str, str, str], ...],
        unavailable_message: str,
        require_all_checks: bool = False,
        checks_section_title: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.actions = actions
        self._title = title
        self._description = description
        self._specs = specs
        self._unavailable_message = unavailable_message
        self._require_all_checks = require_all_checks
        self._checks_section_title = checks_section_title
        self._overall_tone = "neutral"
        self._theme = theme.current()
        self._checking = False
        self._closed = False
        self._check_seq = 0
        self.has_checked = False
        self._signals = _RecheckSignals()
        self._signals.finished.connect(self._on_checks_finished)
        self.rows: dict[str, PermissionRow] = {}
        self.checks_section_label: QLabel | None = None
        self._build_base()

    def _build_base(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        body = QWidget()
        self._root_layout = QVBoxLayout(body)
        self._root_layout.setContentsMargins(24, 18, 24, 18)
        self._root_layout.setSpacing(12)

        # Header
        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.title_label = QLabel(self._title)
        self.title_label.setFont(theme.font(17, QFont.Weight.DemiBold))
        self.desc_label = QLabel(self._description)
        self.desc_label.setFont(theme.font(12))
        title_col.addWidget(self.title_label)
        title_col.addWidget(self.desc_label)
        header.addLayout(title_col, 1)
        self.overall_badge = QLabel("Not checked")
        self.overall_badge.setFont(theme.font(11.5, QFont.Weight.Medium))
        if not self._checks_section_title:
            header.addWidget(self.overall_badge, 0, Qt.AlignmentFlag.AlignTop)
        self._root_layout.addLayout(header)

        self._add_before_checks(self._root_layout)

        if self._checks_section_title:
            section_header = QHBoxLayout()
            section_header.setSpacing(8)
            self.checks_section_label = QLabel(self._checks_section_title)
            self.checks_section_label.setFont(theme.font(13, QFont.Weight.DemiBold))
            section_header.addWidget(self.checks_section_label)
            section_header.addStretch(1)
            section_header.addWidget(self.overall_badge, 0, Qt.AlignmentFlag.AlignVCenter)
            self._root_layout.addLayout(section_header)

        # Grouped checks card
        self.card = QFrame()
        self.card.setObjectName("groupCard")
        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(0)

        for idx, (key, title, req, hint, pane_key) in enumerate(self._specs):
            if idx > 0:
                card_layout.addWidget(_divider())
            row = PermissionRow(key, title, hint, requirement=req, pane_key=pane_key)
            row.open_requested.connect(self._open_system_settings)
            self.rows[key] = row
            card_layout.addWidget(row)
        self._root_layout.addWidget(self.card)

        # Actions row
        self._actions_row = QHBoxLayout()
        self._actions_row.setSpacing(8)
        self.recheck_button = QPushButton("Re-check")
        self.recheck_button.setObjectName("secondaryBtn")
        self.recheck_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.recheck_button.clicked.connect(self.recheck)

        self.status_label = QLabel("")
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setFont(theme.font(11.5))
        self.status_label.setWordWrap(True)

        self._actions_row.addWidget(self.recheck_button)
        self._add_extra_actions(self._actions_row)
        self._actions_row.addWidget(self.status_label, 1)
        self._root_layout.addLayout(self._actions_row)

        self._root_layout.addStretch(1)
        self._add_footer(self._root_layout)

        self._scroll.setWidget(body)
        outer.addWidget(self._scroll)

    def _add_before_checks(self, layout: QVBoxLayout) -> None:
        """Hook for subclasses to insert sections above the checks card."""

    def _add_extra_actions(self, actions_row: QHBoxLayout) -> None:
        """Hook for subclasses to insert buttons next to Re-check."""

    def _add_footer(self, layout: QVBoxLayout) -> None:
        """Hook for subclasses to append bottom controls."""

    def _before_recheck(self) -> None:
        """Hook for subclasses to refresh labels before starting a check."""

    # Public API

    def invalidate_checks(self) -> None:
        self.has_checked = False
        self._check_seq += 1
        self._checking = False
        if self.isVisible():
            self.recheck()

    def ensure_checked(self) -> None:
        if not self.has_checked and not self._checking:
            self.recheck()

    def recheck(self) -> None:
        if self._checking:
            return
        self._before_recheck()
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
            results = run_checks(checker)
            if not self._closed:
                self._signals.finished.emit(seq, results)

        threading.Thread(target=worker, name="check-system", daemon=True).start()

    def closeEvent(self, event) -> None:
        self._closed = True
        super().closeEvent(event)

    def restyle(self, t: theme.Theme | None = None) -> None:
        t = self._theme = t or theme.current()
        c = semantic_colors(t)
        self.setStyleSheet(
            f"QScrollArea, QScrollArea > QWidget > QWidget {{"
            f" background: {theme.css(t.surface)}; }}"
            f"QFrame#groupCard {{ background: {c['group_bg']};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 10px; }}"
            f"QFrame#divider {{ background: {c['divider']}; max-height: 1px; border: 0; }}"
            f"QPushButton#secondaryBtn {{ background: {theme.css(t.raised)};"
            f" color: {theme.css(t.text)}; border: 1px solid {theme.css(t.border)};"
            f" border-radius: 7px; padding: 4px 10px; min-height: 22px; font-weight: 500; }}"
            f"QPushButton#secondaryBtn:hover {{ background: {theme.css(t.hover)}; }}"
            + theme.scrollbar_qss(t)
        )
        self.title_label.setStyleSheet(f"color: {theme.css(t.text)}")
        self.desc_label.setStyleSheet(f"color: {theme.css(t.muted)}")
        self.status_label.setStyleSheet(f"color: {theme.css(t.muted)}")
        if self.checks_section_label is not None:
            self.checks_section_label.setStyleSheet(f"color: {theme.css(t.text)}")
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

        if isinstance(results, CheckFailure):
            for row in self.rows.values():
                row.set_unknown()
            self._set_overall("Check failed", "warn")
            self.status_label.setText(failure_text(results))
            return

        matched_checks: list[Check] = []
        for check in list(results):
            key = _CHECK_KEY_MAP.get(check.name.casefold())
            if key and key in self.rows:
                self.rows[key].apply_check(check)
                matched_checks.append(check)

        if matched_checks:
            all_ok = (
                all(c.ok for c in matched_checks)
                if self._require_all_checks
                else all(c.ok for c in matched_checks if c.required)
            )
            if all_ok:
                self._set_overall("Ready", "ok")
                self.status_label.setText("Everything needed is in place.")
            else:
                self._set_overall("Needs attention", "warn")
                self.status_label.setText("Fix the highlighted items, then re-check.")
        else:
            self._set_overall("Unavailable", "neutral")
            self.status_label.setText(self._unavailable_message)

    def _set_overall(self, text: str, tone: str) -> None:
        self._overall_tone = tone
        self.overall_badge.setText(text)
        self.overall_badge.setStyleSheet(_badge_style(tone, self._theme))

    def _open_system_settings(self, pane: str) -> None:
        if self.actions.open_system_settings is not None:
            self.actions.open_system_settings(pane)


class _ApprovalOptionRow(QWidget):
    """Clickable radio row for one Approval mode option."""

    selected = Signal(str)

    def __init__(
        self,
        mode: str,
        title: str,
        hint: str,
        *,
        badge: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.mode = mode
        self._theme = theme.current()
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(10)

        self.radio = QRadioButton()
        self.radio.setAccessibleName(title)
        self.radio.setCursor(Qt.CursorShape.PointingHandCursor)
        self.radio.clicked.connect(lambda _=False, m=mode: self.selected.emit(m))
        layout.addWidget(self.radio, 0, Qt.AlignmentFlag.AlignTop)

        meta = QVBoxLayout()
        meta.setContentsMargins(0, 0, 0, 0)
        meta.setSpacing(2)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(6)
        self.title_label = QLabel(title)
        self.title_label.setFont(theme.font(13, QFont.Weight.Medium))
        title_row.addWidget(self.title_label)
        self.badge_label: QLabel | None = None
        if badge:
            badge_widget = QLabel(badge)
            badge_widget.setFont(theme.font(10.5, QFont.Weight.Medium))
            self.badge_label = badge_widget
            title_row.addWidget(badge_widget)
        title_row.addStretch(1)
        meta.addLayout(title_row)

        self.hint_label = QLabel(hint)
        self.hint_label.setTextFormat(Qt.TextFormat.PlainText)
        self.hint_label.setFont(theme.font(11.5))
        self.hint_label.setWordWrap(True)
        meta.addWidget(self.hint_label)
        layout.addLayout(meta, 1)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.radio.click()
            event.accept()
            return
        super().mousePressEvent(event)

    def restyle(self, t: theme.Theme | None = None) -> None:
        t = self._theme = t or theme.current()
        self.title_label.setStyleSheet(f"color: {theme.css(t.text)}")
        self.hint_label.setStyleSheet(f"color: {theme.css(t.muted)}")
        if self.badge_label is not None:
            self.badge_label.setStyleSheet(_badge_style("neutral", t, compact=True))


class PermissionsTab(_DiagnosticsTab):
    """Settings tab for Approval mode and live macOS permissions."""

    approve_changed = Signal(str)

    def __init__(
        self,
        actions: SetupActions,
        *,
        save_approve: Callable[[str], bool] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        self._save_approve = save_approve
        self._approve = "some"
        self._approval_rows: dict[str, _ApprovalOptionRow] = {}
        self.approval_radios: dict[str, QRadioButton] = {}
        super().__init__(
            actions,
            title="Permissions",
            description="Choose when Jumpseat asks first, and check macOS permissions.",
            specs=_PERMISSION_SPECS,
            unavailable_message="Permission checks are not available.",
            require_all_checks=False,
            checks_section_title="macOS permissions",
            parent=parent,
        )
        self.load_approve(self._approve)
        self.restyle()

    def _add_before_checks(self, layout: QVBoxLayout) -> None:
        self._approval_group = QButtonGroup(self)
        self._approval_group.setExclusive(True)
        self.approval_section_label = QLabel("Approval mode")
        self.approval_section_label.setFont(theme.font(13, QFont.Weight.DemiBold))
        layout.addWidget(self.approval_section_label)

        self.approval_card = QFrame()
        self.approval_card.setObjectName("groupCard")
        card_layout = QVBoxLayout(self.approval_card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(0)

        for idx, (mode, title, badge, hint) in enumerate(_APPROVAL_SPECS):
            if idx > 0:
                card_layout.addWidget(_divider())
            row = _ApprovalOptionRow(mode, title, hint, badge=badge)
            row.selected.connect(self._select_approve)
            self._approval_group.addButton(row.radio)
            self._approval_rows[mode] = row
            self.approval_radios[mode] = row.radio
            card_layout.addWidget(row)
        layout.addWidget(self.approval_card)

        self.approval_error = QLabel("")
        self.approval_error.setTextFormat(Qt.TextFormat.PlainText)
        self.approval_error.setWordWrap(True)
        self.approval_error.setFont(theme.font(11.5))
        self.approval_error.hide()
        layout.addWidget(self.approval_error)

    # Public API

    def approve_mode(self) -> str:
        return self._approve

    def load_approve(self, mode: str) -> None:
        self._approve = mode if mode in settings.APPROVE else "some"
        for key, radio in self.approval_radios.items():
            radio.blockSignals(True)
            radio.setChecked(key == self._approve)
            radio.blockSignals(False)
        self.approval_error.clear()
        self.approval_error.hide()

    def show_approval_error(self, message: str) -> None:
        self.approval_error.setText(message)
        self.approval_error.show()

    def restyle(self, t: theme.Theme | None = None) -> None:
        t = t or theme.current()
        super().restyle(t)
        self.approval_section_label.setStyleSheet(f"color: {theme.css(t.text)}")
        self.approval_error.setStyleSheet(f"color: {theme.css(t.accent)}")
        for row in self._approval_rows.values():
            row.restyle(t)

    # Internals

    def _select_approve(self, mode: str) -> None:
        if mode not in settings.APPROVE or mode == self._approve:
            return
        if self._save_approve is not None:
            try:
                ok = bool(self._save_approve(mode))
            except Exception as error:
                log.warning("Saving the Approval mode failed: %s", type(error).__name__,
                            exc_info=redacted(error))
                self._revert_approve(str(error).strip().split("\n")[0])
                return
            if not ok:
                self._revert_approve("Could not save approval mode to config.toml.")
                return
        self._approve = mode
        self.approval_error.clear()
        self.approval_error.hide()
        self.approve_changed.emit(mode)

    def _revert_approve(self, message: str) -> None:
        for key, radio in self.approval_radios.items():
            radio.blockSignals(True)
            radio.setChecked(key == self._approve)
            radio.blockSignals(False)
        self.approval_error.setText(message)
        self.approval_error.show()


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

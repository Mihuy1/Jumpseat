"""Settings System tab: speech/memory diagnostics, setup rerun, and config.toml."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from .. import settings
from ..voice.catalog import local_speech_model
from . import theme
from .doctor import active_local_model, local_needed_gb, speech_needed_gb
from .permissions_tab import _MEMORY_HINTS, _SYSTEM_SPECS, _DiagnosticsTab, _ElidedLabel
from .setup_actions import SetupActions


class SystemTab(_DiagnosticsTab):
    """Settings tab showing speech & memory diagnostics, Run setup again, and config.toml."""

    run_setup_requested = Signal()

    def __init__(
        self,
        actions: SetupActions,
        *,
        on_run_setup: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        self._on_run_setup = on_run_setup
        self._mode = "cloud"
        super().__init__(
            actions,
            title="System",
            description="Speech, memory, setup, and configuration on this Mac.",
            specs=_SYSTEM_SPECS,
            unavailable_message="System checks are not available.",
            require_all_checks=True,
            parent=parent,
        )
        self.restyle()

    def _add_extra_actions(self, actions_row: QHBoxLayout) -> None:
        self.run_setup_button = QPushButton("Run setup again…")
        self.run_setup_button.setObjectName("secondaryBtn")
        self.run_setup_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.run_setup_button.clicked.connect(self._handle_run_setup)
        self.set_run_setup_handler(self._on_run_setup)
        actions_row.addWidget(self.run_setup_button)

    def _add_footer(self, layout: QVBoxLayout) -> None:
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

    def _before_recheck(self) -> None:
        self.config_path_label.setText(settings._shown(settings.path()))

    # Public API

    def set_mode(self, use: str, model: str, speech: settings.Speech) -> None:
        self._mode = "local" if use == "local" else "cloud"
        needed = speech_needed_gb(speech)
        if speech.use == "local":
            name = local_speech_model(speech.model).name
            speech_hint = f"{name} runs on this Mac."
        else:
            speech_hint = f"{speech.model} runs in Google Gemini. Silence is trimmed on this Mac."
        self.rows["speech"].set_default_hint(speech_hint)
        if self._mode == "local":
            needed = local_needed_gb(active_local_model(model), speech)
        self.rows["memory"].set_default_hint(_MEMORY_HINTS[self._mode].format(needed=needed))
        self.invalidate_checks()
        self.config_path_label.setText(settings._shown(settings.path()))

    def set_run_setup_handler(self, handler: Callable[[], None] | None) -> None:
        self._on_run_setup = handler
        self.run_setup_button.setEnabled(handler is not None)
        self.run_setup_button.setToolTip(
            "" if handler is not None else "Setup isn’t available here."
        )

    def restyle(self, t: theme.Theme | None = None) -> None:
        t = t or theme.current()
        super().restyle(t)
        self.open_config_button.setStyleSheet(
            f"QPushButton {{ background: transparent; border: 0; padding: 2px 0;"
            f" color: {theme.css(t.muted)}; text-align: left; }}"
            f"QPushButton:hover {{ color: {theme.css(t.accent)}; }}"
        )
        self.config_path_label.set_color(t.muted)

    # Internals

    def _open_config(self) -> None:
        if self.actions.open_config is not None:
            self.actions.open_config(settings.path())

    def _handle_run_setup(self) -> None:
        self.run_setup_requested.emit()
        if self._on_run_setup is not None:
            self._on_run_setup()

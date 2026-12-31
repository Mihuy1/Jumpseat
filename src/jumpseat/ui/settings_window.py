"""The PySide6 Settings window with macOS top toolbar tabs."""
from __future__ import annotations

import logging
import os
from collections.abc import Callable
from dataclasses import replace

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QIcon,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QShortcut,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import settings
from ..diagnostics import redacted
from ..never import Never
from ..voice.download import SpeechDownload
from . import native, theme
from .blocked_tab import BlockedTab
from .cloud_form import CloudModelForm, semantic_colors
from .local_form import LocalModelForm
from .permissions_tab import PermissionsTab
from .setup_actions import SetupActions
from .speech_form import SpeechSelector
from .system_tab import SystemTab

log = logging.getLogger(__name__)

WIDTH = 620


class SettingsWindow(QMainWindow):
    """Interactive macOS-styled Settings window. Add tabs cleanly via `add_tab()`."""

    run_setup_requested = Signal()

    def __init__(
        self,
        actions: SetupActions,
        *,
        on_applied: Callable[[], None] | None = None,
        on_never_changed: Callable[[], None] | None = None,
        on_memory_changed: Callable[[], None] | None = None,
        current_approve: Callable[[], str] | None = None,
        approve_unsaved: Callable[[], bool] | None = None,
        on_approve_changed: Callable[[str], None] | None = None,
        on_run_setup: Callable[[], None] | None = None,
        on_speech_download: Callable[[SpeechDownload], None] | None = None,
        app_speech_download: Callable[[], SpeechDownload | None] | None = None,
        resume_speech: Callable[[SpeechDownload], bool] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.actions = actions
        self._on_applied = on_applied
        self._on_never_changed = on_never_changed
        self._on_memory_changed = on_memory_changed
        self._current_approve = current_approve
        self._approve_unsaved = approve_unsaved
        self._on_approve_changed = on_approve_changed
        self._on_speech_download = on_speech_download
        self._app_speech_download = app_speech_download
        self._resume_speech = resume_speech
        self._on_run_setup = on_run_setup
        self._loaded_settings = settings.Settings()
        self._changed_hosts: set[str] = set()
        self._theme = theme.current()
        self.tabs: dict[str, QToolButton] = {}
        self._tab_order: list[str] = []
        self._tab_group = QButtonGroup(self)
        self._tab_group.setExclusive(True)
        self._test_running = False
        self._test_ok = True
        self._test_message = ""
        self._saved_message = ""
        self._speech_test_running = False
        self._speech_test_ok = True
        self._speech_test_message = ""
        self._speech_message = ""

        self.setWindowTitle("Jumpseat Settings")
        self.setWindowIcon(theme.app_icon())
        self.setMinimumSize(WIDTH, 520)
        self.resize(WIDTH, 640)

        self._build_toolbar()
        self._build_body()
        self._build_shortcuts()
        QGuiApplication.styleHints().colorSchemeChanged.connect(self.restyle)
        self.restyle()
        self.reload_from_disk()

    def _build_toolbar(self) -> None:
        self.toolbar = QToolBar("Settings sections", self)
        self.toolbar.setMovable(False)
        self.toolbar.setFloatable(False)
        self.toolbar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.toolbar.setIconSize(QSize(18, 18))
        left_spacer = QWidget()
        left_spacer.setObjectName("toolbarSpacer")
        left_spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._right_spacer = QWidget()
        self._right_spacer.setObjectName("toolbarSpacer")
        self._right_spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.toolbar.addWidget(left_spacer)
        self._right_spacer_action = self.toolbar.addWidget(self._right_spacer)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.toolbar)

    def _build_body(self) -> None:
        root = QWidget(self)
        root.setObjectName("settingsRoot")
        self._root = root
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)

        # Model tab wrapped in a frameless scroll area so tall Custom/OAuth states never clip.
        model_scroll = QScrollArea()
        model_scroll.setObjectName("modelScroll")
        model_scroll.setWidgetResizable(True)
        model_scroll.setFrameShape(QFrame.Shape.NoFrame)
        model_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.model_scroll = model_scroll
        model_page = QWidget()
        model_page.setObjectName("modelScrollBody")
        page_layout = QVBoxLayout(model_page)
        page_layout.setContentsMargins(24, 18, 24, 18)
        page_layout.setSpacing(12)

        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.model_title = QLabel("Model")
        self.model_title.setFont(theme.font(17, QFont.Weight.DemiBold))
        self.model_desc = QLabel("Choose what plans each Action for your Request.")
        self.model_desc.setFont(theme.font(12))
        title_col.addWidget(self.model_title)
        title_col.addWidget(self.model_desc)
        header.addLayout(title_col, 1)
        page_layout.addLayout(header)

        # Top Cloud | Local (On this Mac) switch
        self.use_switch = QFrame()
        self.use_switch.setObjectName("useSwitch")
        switch_layout = QHBoxLayout(self.use_switch)
        switch_layout.setContentsMargins(3, 3, 3, 3)
        switch_layout.setSpacing(2)
        self.use_cloud_button = QPushButton("Cloud")
        self.use_cloud_button.setCheckable(True)
        self.use_cloud_button.setObjectName("useSegBtn")
        self.use_cloud_button.setCursor(Qt.CursorShape.PointingHandCursor)
        external = bool(os.environ.get("JUMPSEAT_SERVER_URL"))
        self.use_local_button = QPushButton("Local (External server)" if external else "Local (On this Mac)")
        self.use_local_button.setCheckable(True)
        self.use_local_button.setObjectName("useSegBtn")
        self.use_local_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._use_group = QButtonGroup(self)
        self._use_group.setExclusive(True)
        self._use_group.addButton(self.use_cloud_button, 0)
        self._use_group.addButton(self.use_local_button, 1)
        self.use_cloud_button.setChecked(True)
        self._use_group.idClicked.connect(lambda _: self._on_use_changed())
        switch_layout.addWidget(self.use_cloud_button, 1)
        switch_layout.addWidget(self.use_local_button, 1)
        page_layout.addWidget(self.use_switch)

        self.model_stack = QStackedWidget()
        self.model_form = CloudModelForm(self.actions, allow_custom=True, show_advanced=True)
        self.model_form.changed.connect(self._sync_footer)
        self.model_form.key_changed.connect(self._credential_changed)
        self.model_form.test_state_changed.connect(self._on_test_state)
        self.local_form = LocalModelForm(self.actions)
        self.local_form.changed.connect(self._sync_footer)
        self.local_form.download_state_changed.connect(lambda _: self._sync_footer())
        self.model_stack.addWidget(self.model_form)
        self.model_stack.addWidget(self.local_form)
        page_layout.addWidget(self.model_stack)

        self.memory_card = MemoryCard(save_memory=self.apply_memory)
        page_layout.addWidget(self.memory_card)

        self.load_error = QLabel("")
        self.load_error.setTextFormat(Qt.TextFormat.PlainText)
        self.load_error.setWordWrap(True)
        self.load_error.setFont(theme.font(11.5))
        self.load_error.hide()
        page_layout.addWidget(self.load_error)

        page_layout.addStretch(1)
        model_scroll.setWidget(model_page)

        # Footer bar
        self.footer = QFrame()
        self.footer.setObjectName("footerBar")
        footer_layout = QHBoxLayout(self.footer)
        footer_layout.setContentsMargins(20, 10, 20, 10)
        footer_layout.setSpacing(10)

        self.test_button = QPushButton("Test connection")
        self.test_button.setObjectName("secondaryBtn")
        self.test_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_button.clicked.connect(self._on_test_clicked)
        self.test_status = QLabel("")
        self.test_status.setWordWrap(True)
        self.test_status.setTextFormat(Qt.TextFormat.PlainText)
        self.test_status.setFont(theme.font(11.5))
        self.apply_button = QPushButton("Apply")
        self.apply_button.setObjectName("accentBtn")
        self.apply_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.apply_button.clicked.connect(self.apply)

        footer_layout.addWidget(self.test_button)
        footer_layout.addWidget(self.test_status, 1)
        footer_layout.addWidget(self.apply_button)
        layout.addWidget(self.footer)

        self.setCentralWidget(root)
        self.blocked_tab = BlockedTab(save_never=self.apply_never)
        self.permissions_tab = PermissionsTab(
            self.actions,
            save_approve=self.apply_approve,
        )
        self.system_tab = SystemTab(
            self.actions,
            on_run_setup=self._on_run_setup,
        )
        self.system_tab.run_setup_requested.connect(self.run_setup_requested.emit)
        self.speech_form = SpeechSelector(
            self.actions,
            app_download=self._app_speech_download,
            resume_speech=self._resume_speech,
        )
        self.speech_form.changed.connect(self._speech_changed)
        self.speech_form.key_changed.connect(self._speech_key_changed)
        self.speech_form.cloud_test_changed.connect(self._sync_footer)
        self.speech_form.test_state_changed.connect(self._on_speech_test_state)
        self.add_tab("model", "Model", model_scroll, icon_name="sparkle")
        self.add_tab("speech", "Speech", self.speech_form, icon_name="mic")
        self.add_tab("blocked", "Blocked", self.blocked_tab, icon_name="shield")
        self.add_tab("permissions", "Permissions", self.permissions_tab, icon_name="lock")
        self.add_tab("system", "System", self.system_tab, icon_name="gear")
        self.select_tab("model")

    def _build_shortcuts(self) -> None:
        close_shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Close), self)
        close_shortcut.activated.connect(self.close)
        prefs_shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Preferences), self)
        prefs_shortcut.activated.connect(self.present)
        esc_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        esc_shortcut.activated.connect(self._handle_escape)

    # Tabs

    def add_tab(self, key: str, label: str, widget: QWidget, icon_name: str = "") -> QToolButton:
        button = QToolButton(self.toolbar)
        button.setText(label.replace("&", "&&"))
        button.setAccessibleName(label)
        button.setCheckable(True)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFont(theme.font(11, QFont.Weight.Medium))
        button.setObjectName("toolbarTab")
        button.setProperty("icon_name", icon_name)
        button.clicked.connect(lambda _=False, k=key: self.select_tab(k))
        self._tab_group.addButton(button)
        self.toolbar.insertWidget(self._right_spacer_action, button)
        self.stack.addWidget(widget)
        self.tabs[key] = button
        self._tab_order.append(key)
        self._update_tab_icons()
        self._equalize_tab_widths()
        return button

    def select_tab(self, key: str) -> None:
        if key not in self.tabs:
            return
        index = self._tab_order.index(key)
        self.stack.setCurrentIndex(index)
        self.tabs[key].setChecked(True)
        self.footer.setVisible(key in ("model", "speech"))
        self._sync_footer()
        self._update_tab_icons()
        if key == "model":
            self.model_scroll.verticalScrollBar().setValue(0)
        elif key == "permissions":
            self.permissions_tab.ensure_checked()
        elif key == "system":
            self.system_tab.ensure_checked()

    def current_tab(self) -> str:
        index = self.stack.currentIndex()
        return self._tab_order[index] if 0 <= index < len(self._tab_order) else ""

    # Lifecycle & Actions

    def reload_from_disk(self) -> None:
        config_exists = os.path.lexists(settings.path())
        load_ok = True
        try:
            loaded = settings.read_existing()
            self.load_error.hide()
        except settings.SettingsError as error:
            load_ok = False
            loaded = settings.Settings()
            self.load_error.setText(f"{error} Open config.toml in System to fix it.")
            self.load_error.show()
        unsaved = self._approve_unsaved() if self._approve_unsaved is not None else False
        if load_ok and config_exists and not unsaved:
            approve_mode = loaded.approve
            if (
                self._current_approve is not None
                and approve_mode != self._current_approve()
                and self._on_approve_changed is not None
            ):
                self._on_approve_changed(approve_mode)
        else:
            approve_mode = (
                self._current_approve()
                if self._current_approve is not None
                else self._loaded_settings.approve
            )
            loaded = replace(loaded, approve=approve_mode)
        self._loaded_settings = loaded
        self.speech_form.load_speech(loaded.speech)
        self.model_form.load_cloud(
            loaded.cloud,
            refresh=loaded.use == "cloud",
            saved_models=dict(loaded.cloud_models),
            saved_thinking=dict(loaded.cloud_thinking),
            saved_tiers=dict(loaded.cloud_tiers),
        )
        self.local_form.load_local(loaded.local, refresh=loaded.use == "local")
        if loaded.use == "local":
            self.use_local_button.setChecked(True)
        else:
            self.use_cloud_button.setChecked(True)
        self._apply_use_ui()
        self.memory_card.load_memory(loaded.remember_requests, loaded.remember_minutes)
        self.blocked_tab.load_never(loaded.never)
        self.permissions_tab.load_approve(approve_mode)
        self.permissions_tab.invalidate_checks()
        self.system_tab.set_mode(loaded.use, loaded.local.model, loaded.speech)
        if self.current_tab() == "permissions":
            self.permissions_tab.ensure_checked()
        elif self.current_tab() == "system":
            self.system_tab.ensure_checked()
        self._saved_message = ""
        self._speech_message = ""
        self._speech_test_running = False
        self._speech_test_ok = True
        self._speech_test_message = ""
        self.model_scroll.verticalScrollBar().setValue(0)
        self._sync_footer()

    def selected_use(self) -> str:
        return "local" if self.use_local_button.isChecked() else "cloud"

    def apply_never(self, never: Never) -> bool:
        current = settings.read_existing()
        if current.never != self._loaded_settings.never:
            raise settings.SettingsError("Blocked rules changed. Reopen Settings and try again.")
        updated = replace(current, never=never)
        settings.save(updated)
        self._loaded_settings = replace(self._loaded_settings, never=never)
        self.load_error.hide()
        if self._on_never_changed is not None:
            self._on_never_changed()
        return True

    def apply_memory(self, requests: int, minutes: int) -> bool:
        current = settings.read_existing()
        updated = replace(current, remember_requests=requests, remember_minutes=minutes)
        settings.save(updated)
        self._loaded_settings = replace(
            self._loaded_settings,
            remember_requests=requests,
            remember_minutes=minutes,
        )
        self.load_error.hide()
        if self._on_memory_changed is not None:
            self._on_memory_changed()
        return True

    def apply_approve(self, mode: str) -> bool:
        current = settings.read_existing()
        updated = replace(current, approve=mode)
        settings.save(updated)
        self._loaded_settings = replace(self._loaded_settings, approve=mode)
        self.load_error.hide()
        if self._on_approve_changed is not None:
            self._on_approve_changed(mode)
        return True

    def sync_approve(self, mode: str) -> None:
        if mode in settings.APPROVE:
            self._loaded_settings = replace(self._loaded_settings, approve=mode)
            self.permissions_tab.load_approve(mode)

    def show_approve_error(self, message: str) -> None:
        self.permissions_tab.show_approval_error(message)

    def _credential_changed(self, host: str) -> None:
        self._changed_hosts.add(host)
        self._sync_footer()

    def present(self) -> None:
        if not self.isVisible():
            self.reload_from_disk()
        self.model_scroll.verticalScrollBar().setValue(0)
        native.show_interactive(self)

    def apply(self) -> bool:
        if self.current_tab() == "speech":
            return self._apply_speech()
        use = self.selected_use()
        if use == "cloud" and self.model_form.validation_error():
            return False
        if use == "local" and self.local_form.is_downloading():
            return False
        try:
            had_config = os.path.lexists(settings.path())
            current = settings.read_existing()
            unsaved = self._approve_unsaved() if self._approve_unsaved is not None else False
            approve_mode = (
                self._current_approve()
                if unsaved and self._current_approve is not None
                else current.approve
            )
            next_cloud = self.model_form.draft_cloud() if use == "cloud" else current.cloud
            cloud_models = current.cloud_models
            cloud_thinking = current.cloud_thinking
            cloud_tiers = current.cloud_tiers
            if use == "cloud":
                to_record = (current.cloud, next_cloud) if had_config else (next_cloud,)
                cloud_models = settings.with_saved_cloud_model(cloud_models, *to_record)
                cloud_thinking = settings.with_saved_cloud_thinking(cloud_thinking, *to_record)
                cloud_tiers = settings.with_saved_cloud_tier(cloud_tiers, *to_record)
            updated = replace(
                current, use=use,
                cloud=next_cloud,
                local=self.local_form.draft_local() if use == "local" else current.local,
                approve=approve_mode,
                cloud_models=cloud_models,
                cloud_thinking=cloud_thinking,
                cloud_tiers=cloud_tiers,
            )
            settings.save(updated)
        except settings.SettingsError as error:
            self._test_ok = False
            self._test_message = str(error)
            self._sync_footer()
            return False
        self._loaded_settings = updated
        self.load_error.hide()
        if use == "cloud":
            self._changed_hosts.discard(updated.cloud.host)
        self.blocked_tab.load_never(updated.never)
        self.permissions_tab.load_approve(updated.approve)
        if self._on_approve_changed is not None and (
            unsaved
            or (self._current_approve is not None and updated.approve != self._current_approve())
        ):
            self._on_approve_changed(updated.approve)
        self.model_form.mark_saved(
            updated.cloud,
            saved_models=dict(updated.cloud_models),
            saved_thinking=dict(updated.cloud_thinking),
            saved_tiers=dict(updated.cloud_tiers),
        )
        self.local_form.mark_saved(updated.local)
        self.speech_form.mark_saved(updated.speech)
        self.system_tab.set_mode(updated.use, updated.local.model, updated.speech)
        self._test_message = ""
        self._test_ok = True
        self._saved_message = "Applied"
        self._sync_footer()
        if self._on_applied is not None:
            self._on_applied()
        return True

    def _apply_speech(self) -> bool:
        if not self.speech_form.is_dirty() or self.speech_form.validation_error():
            return False
        speech = self.speech_form.draft_speech()
        try:
            current = settings.read_existing()
            if current.speech != self._loaded_settings.speech:
                raise settings.SettingsError("Speech settings changed. Reopen Settings and try again.")
            settings.save(replace(current, speech=speech))
        except settings.SettingsError as error:
            self._speech_test_message = ""
            self._speech_message = str(error)
            self._sync_footer()
            return False
        self._loaded_settings = replace(self._loaded_settings, speech=speech)
        if (self._on_speech_download is not None and speech.use == "local"
                and self.speech_form.downloading() == speech.model
                and (download := self.speech_form.take_download()) is not None):
            self._on_speech_download(download)
        if self._on_applied is not None:
            self._on_applied()
        self.speech_form.mark_saved(speech)  # and goes on showing the download, which is the app's now
        self.system_tab.set_mode(current.use, current.local.model, speech)
        self._speech_test_message = ""
        self._speech_test_ok = True
        self._speech_message = "Applied"
        self._sync_footer()
        return True

    def keyPressEvent(self, event) -> None:
        if event.matches(QKeySequence.StandardKey.Close):
            self.close()
            event.accept()
            return
        if (
            event.key() == Qt.Key.Key_Escape and self.current_tab() == "speech"
            and self.speech_form.cancel_active()
        ):
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and self.current_tab() == "model":
            if self.selected_use() == "cloud" and self.model_form.cancel_active():
                event.accept()
                return
            if self.selected_use() == "local" and self.local_form.cancel_download():
                event.accept()
                return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        self.model_form.end_session()
        self.local_form.cancel_download()
        native.leave_interactive(self)
        super().closeEvent(event)

    def restyle(self) -> None:
        t = self._theme = theme.current()
        c = semantic_colors(t)
        self.setPalette(theme.palette(t))
        self.setStyleSheet(
            f"QMainWindow, QWidget#settingsRoot, QScrollArea#modelScroll,"
            f" QWidget#modelScrollBody {{ background: {theme.css(t.surface)}; }}"
            f"QWidget {{ color: {theme.css(t.text)}; }}"
            f"QLabel, QWidget#toolbarSpacer {{ background: transparent; }}"
            f"QToolBar {{ background: {c['toolbar_bg']}; border: 0;"
            f" border-bottom: 1px solid {theme.css(t.border)}; padding: 6px 12px; spacing: 6px; }}"
            f"QToolButton#toolbarTab {{ background: transparent; color: {theme.css(t.muted)};"
            f" border: 1px solid transparent; border-radius: 7px; padding: 5px 5px; }}"
            f"QToolButton#toolbarTab:hover {{ background: {theme.css(t.hover)};"
            f" color: {theme.css(t.text)}; }}"
            f"QToolButton#toolbarTab:checked {{ background: {theme.css(t.raised)};"
            f" border-color: {theme.css(t.border)}; color: {theme.css(t.text)}; }}"
            f"QFrame#footerBar {{ background: {c['toolbar_bg']};"
            f" border-top: 1px solid {theme.css(t.border)}; }}"
            f"QPushButton#secondaryBtn {{ background: {theme.css(t.raised)};"
            f" color: {theme.css(t.text)}; border: 1px solid {theme.css(t.border)};"
            f" border-radius: 7px; padding: 5px 12px; font-weight: 500; }}"
            f"QPushButton#secondaryBtn:hover {{ background: {theme.css(t.hover)}; }}"
            f"QPushButton#secondaryBtn:disabled {{ opacity: 0.55; color: {theme.css(t.muted)}; }}"
            f"QPushButton#accentBtn {{ background: {theme.css(t.accent)};"
            f" color: {theme.css(t.on_accent)}; border: 1px solid transparent;"
            f" border-radius: 7px; padding: 5px 16px; font-weight: 600; }}"
            f"QPushButton#accentBtn:disabled {{ background: {theme.css(t.raised)};"
            f" color: {theme.css(t.muted)}; border-color: {theme.css(t.border)}; }}"
            + theme.use_switch_qss(t)
            + theme.scrollbar_qss(t)
        )
        self.model_title.setStyleSheet(f"color: {theme.css(t.text)}")
        self.model_desc.setStyleSheet(f"color: {theme.css(t.muted)}")
        self.load_error.setStyleSheet(f"color: {theme.css(t.accent)}")
        self.model_form.restyle()
        self.local_form.restyle()
        self.memory_card.restyle(t)
        self.speech_form.restyle()
        self.blocked_tab.restyle(t)
        self.permissions_tab.restyle(t)
        self.system_tab.restyle(t)
        self._update_tab_icons()
        self._equalize_tab_widths()
        self._sync_footer()

    # Internals

    def _on_use_changed(self) -> None:
        self._test_ok = True
        self._test_message = ""
        self._apply_use_ui()
        if self.selected_use() == "local":
            self.model_form.end_session()
            self.local_form.refresh_status()
        else:
            self.local_form.cancel_download()
            self.model_form.refresh_models()
        self._sync_footer()

    def _apply_use_ui(self) -> None:
        is_local = self.selected_use() == "local"
        self.model_stack.setCurrentIndex(1 if is_local else 0)
        self.memory_card.setVisible(not is_local)

    def _handle_escape(self) -> None:
        if self.current_tab() == "speech":
            self.speech_form.cancel_active()
            return
        if self.current_tab() != "model":
            return
        if self.selected_use() == "cloud":
            self.model_form.cancel_active()
        elif self.selected_use() == "local" and self.local_form.is_downloading():
            self.local_form.cancel_download()

    def _on_test_state(self, running: bool, message: str, ok: bool) -> None:
        self._test_running = running
        self._test_message = message
        self._test_ok = ok
        if message:
            self._saved_message = ""
        self.model_scroll.verticalScrollBar().setValue(0)
        self._sync_footer()

    def _on_test_clicked(self) -> None:
        if self.current_tab() == "speech":
            self.speech_form.test_connection()
        else:
            self.model_form.test_connection()

    def _on_speech_test_state(self, running: bool, message: str, ok: bool) -> None:
        self._speech_test_running = running
        self._speech_test_ok = ok
        self._speech_test_message = message
        if message:
            self._speech_message = ""
        self._sync_footer()

    def _speech_changed(self) -> None:
        self._speech_message = ""
        self._sync_footer()

    def _speech_key_changed(self, host: str) -> None:
        service = self.model_form.current_service()
        if service is not None and service.host == host:
            self.model_form.refresh_key_status()
            self._credential_changed(host)

    def _sync_footer(self) -> None:
        if self.current_tab() == "speech":
            dirty = self.speech_form.is_dirty()
            error = self.speech_form.validation_error()
            cloud = self.speech_form.is_cloud_mode()
            self.apply_button.setEnabled(dirty and not error)
            self.test_button.setVisible(cloud)
            if cloud:
                self.test_button.setEnabled(self.speech_form.can_test_cloud())
            c = semantic_colors(self._theme)
            if cloud and self._speech_test_message:
                self.test_status.setText(self._speech_test_message)
                if self._speech_test_running:
                    color = theme.css(self._theme.muted)
                else:
                    color = c["ok"] if self._speech_test_ok else theme.css(self._theme.accent)
            else:
                self.test_status.setText(self._speech_message)
                color = theme.css(self._theme.accent) if dirty else c["ok"]
            self.test_status.setStyleSheet(f"color: {color}")
            return
        is_local = self.selected_use() == "local"
        use_dirty = self.selected_use() != self._loaded_settings.use
        if is_local:
            dirty = use_dirty or self.local_form.is_dirty()
            if dirty:
                self._saved_message = ""
            self.test_button.hide()
            self.apply_button.setEnabled(dirty and not self.local_form.is_downloading())
            self.test_status.setText(self._saved_message if self._test_ok else self._test_message)
            c = semantic_colors(self._theme)
            color = c["ok"] if self._test_ok else theme.css(self._theme.accent)
            self.test_status.setStyleSheet(f"color: {color}")
            return
        error = self.model_form.validation_error()
        dirty = (use_dirty or self.model_form.is_dirty()
                 or self.model_form.current_host() in self._changed_hosts)
        if dirty:
            self._saved_message = ""
        self.test_button.show()
        editing = self.model_form.has_inline_edit() or self.model_form.is_oauth_running()
        self.apply_button.setEnabled(dirty and not error and not editing)
        self.test_button.setEnabled(not self._test_running and not error)
        text = self._test_message or self._saved_message
        self.test_status.setText(text)
        c = semantic_colors(self._theme)
        if self._test_running:
            color = theme.css(self._theme.muted)
        elif self._test_message:
            color = c["ok"] if self._test_ok else theme.css(self._theme.accent)
        else:
            color = c["ok"]
        self.test_status.setStyleSheet(f"color: {color}")

    def _update_tab_icons(self) -> None:
        for button in self.tabs.values():
            icon_name = button.property("icon_name") or ""
            color = self._theme.accent if button.isChecked() else self._theme.muted
            button.setIcon(_tab_icon(icon_name, color))

    def _equalize_tab_widths(self) -> None:
        if not self.tabs:
            return
        for button in self.tabs.values():
            button.setMinimumWidth(0)
            button.ensurePolished()
        width = max(button.sizeHint().width() for button in self.tabs.values())
        for button in self.tabs.values():
            button.setMinimumWidth(width)


class _StillSlider(QSlider):
    """The wheel scrolls the tab over it. It would change and save the setting on the way."""

    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()


class MemoryCard(QFrame):
    """Cloud Memory sliders on the Model tab. Saves immediately without reloading the model."""

    def __init__(
        self,
        *,
        save_memory: Callable[[int, int], bool] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("memoryCard")
        self._save_memory = save_memory
        self._requests = settings.Settings().remember_requests
        self._minutes = settings.Settings().remember_minutes
        self._build()
        self.load_memory(self._requests, self._minutes)
        self.restyle(theme.current())

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        header = QVBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(2)
        self.title_label = QLabel("Memory")
        self.title_label.setFont(theme.font(13, QFont.Weight.DemiBold))
        self.hint_label = QLabel(
            "What a cloud model knows from earlier Requests. Applies from the next Request."
        )
        self.hint_label.setFont(theme.font(11.5))
        self.hint_label.setWordWrap(True)
        header.addWidget(self.title_label)
        header.addWidget(self.hint_label)
        layout.addLayout(header)

        self._divider1 = self._make_divider()
        layout.addWidget(self._divider1)

        req_top = QHBoxLayout()
        req_top.setContentsMargins(0, 0, 0, 0)
        self.requests_label = QLabel("Requests to remember")
        self.requests_label.setFont(theme.font(12.5, QFont.Weight.Medium))
        self.requests_value = QLabel("")
        self.requests_value.setFont(theme.font(12.5, QFont.Weight.Medium))
        self.requests_value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        req_top.addWidget(self.requests_label)
        req_top.addStretch(1)
        req_top.addWidget(self.requests_value)
        layout.addLayout(req_top)

        self.requests_slider = _StillSlider(Qt.Orientation.Horizontal)
        self.requests_slider.setRange(0, 10)
        self.requests_slider.setSingleStep(1)
        self.requests_slider.setPageStep(1)
        self.requests_slider.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.requests_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.requests_slider.setAccessibleName("Requests to remember")
        self.requests_slider.setAccessibleDescription(
            "Number of earlier Requests a cloud model remembers, from 0 to 10. 0 turns Memory off."
        )
        self.requests_label.setBuddy(self.requests_slider)
        self.requests_slider.valueChanged.connect(self._on_requests_changed)
        self.requests_slider.sliderReleased.connect(self._commit)
        layout.addWidget(self.requests_slider)

        self._divider2 = self._make_divider()
        layout.addWidget(self._divider2)

        min_top = QHBoxLayout()
        min_top.setContentsMargins(0, 0, 0, 0)
        self.minutes_label = QLabel("Forget after")
        self.minutes_label.setFont(theme.font(12.5, QFont.Weight.Medium))
        self.minutes_value = QLabel("")
        self.minutes_value.setFont(theme.font(12.5, QFont.Weight.Medium))
        self.minutes_value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        min_top.addWidget(self.minutes_label)
        min_top.addStretch(1)
        min_top.addWidget(self.minutes_value)
        layout.addLayout(min_top)

        self.minutes_slider = _StillSlider(Qt.Orientation.Horizontal)
        self.minutes_slider.setRange(1, 60)
        self.minutes_slider.setSingleStep(1)
        self.minutes_slider.setPageStep(5)
        self.minutes_slider.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.minutes_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.minutes_slider.setAccessibleName("Forget after")
        self.minutes_slider.setAccessibleDescription(
            "Minutes before each remembered Request is forgotten, from 1 to 60."
        )
        self.minutes_label.setBuddy(self.minutes_slider)
        self.minutes_slider.valueChanged.connect(self._on_minutes_changed)
        self.minutes_slider.sliderReleased.connect(self._commit)
        layout.addWidget(self.minutes_slider)

        self.error_label = QLabel("")
        self.error_label.setTextFormat(Qt.TextFormat.PlainText)
        self.error_label.setWordWrap(True)
        self.error_label.setFont(theme.font(11.5))
        self.error_label.hide()
        layout.addWidget(self.error_label)

    @staticmethod
    def _make_divider() -> QFrame:
        line = QFrame()
        line.setObjectName("memoryDivider")
        line.setFixedHeight(1)
        return line

    @staticmethod
    def _format_requests(value: int) -> str:
        return "0 (off)" if value == 0 else str(value)

    @staticmethod
    def _format_minutes(value: int) -> str:
        return "1 minute" if value == 1 else f"{value} minutes"

    def load_memory(self, requests: int, minutes: int) -> None:
        self._requests = max(0, min(10, requests))
        self._minutes = max(1, min(60, minutes))
        self._sync_sliders()
        self.error_label.clear()
        self.error_label.hide()

    def restyle(self, t: theme.Theme) -> None:
        c = semantic_colors(t)
        self.setStyleSheet(
            f"QFrame#memoryCard {{ background: {c['group_bg']};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 10px; }}"
            f"QFrame#memoryDivider {{ background: {c['divider']}; border: 0; }}"
            f"QSlider::groove:horizontal {{ height: 4px; background: {theme.css(t.border)};"
            f" border-radius: 2px; }}"
            f"QSlider::sub-page:horizontal {{ background: {theme.css(t.accent)};"
            f" border-radius: 2px; }}"
            f"QSlider::handle:horizontal {{ background: {theme.css(t.surface)};"
            f" border: 1.5px solid {theme.css(t.border)}; width: 14px; height: 14px;"
            f" margin: -6px 0; border-radius: 8px; }}"
            f"QSlider::handle:horizontal:hover, QSlider::handle:horizontal:focus {{"
            f" border-color: {theme.css(t.accent)}; }}"
        )
        self.title_label.setStyleSheet(f"color: {theme.css(t.text)}")
        self.hint_label.setStyleSheet(f"color: {theme.css(t.muted)}")
        self.requests_label.setStyleSheet(f"color: {theme.css(t.text)}")
        self.minutes_label.setStyleSheet(f"color: {theme.css(t.text)}")
        self.requests_value.setStyleSheet(f"color: {theme.css(t.muted)}")
        self.minutes_value.setStyleSheet(f"color: {theme.css(t.muted)}")
        self.error_label.setStyleSheet(f"color: {theme.css(t.accent)}")

    def _sync_sliders(self) -> None:
        self.requests_slider.blockSignals(True)
        self.requests_slider.setValue(self._requests)
        self.requests_slider.blockSignals(False)
        self.requests_value.setText(self._format_requests(self._requests))
        self.minutes_slider.blockSignals(True)
        self.minutes_slider.setValue(self._minutes)
        self.minutes_slider.blockSignals(False)
        self.minutes_value.setText(self._format_minutes(self._minutes))

    def _on_requests_changed(self, value: int) -> None:
        self.requests_value.setText(self._format_requests(value))
        if not self.requests_slider.isSliderDown():
            self._commit()

    def _on_minutes_changed(self, value: int) -> None:
        self.minutes_value.setText(self._format_minutes(value))
        if not self.minutes_slider.isSliderDown():
            self._commit()

    def _commit(self) -> None:
        requests = self.requests_slider.value()
        minutes = self.minutes_slider.value()
        if requests == self._requests and minutes == self._minutes:
            return
        if self._save_memory is not None:
            try:
                ok = bool(self._save_memory(requests, minutes))
            except Exception as error:
                log.warning("Saving the Memory settings failed: %s", type(error).__name__,
                            exc_info=redacted(error))
                self._revert(str(error).strip().split("\n")[0])
                return
            if not ok:
                self._revert("Could not save Memory settings to config.toml.")
                return
        self._requests = requests
        self._minutes = minutes
        self.error_label.clear()
        self.error_label.hide()

    def _revert(self, message: str) -> None:
        self._sync_sliders()
        self.error_label.setText(message)
        self.error_label.show()


def _tab_icon(name: str, color: QColor) -> QIcon:
    pixmap = QPixmap(36, 36)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(color, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                  Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    if name == "sparkle":
        p.drawPolygon([
            QPointF(9, 2), QPointF(10.8, 7.2), QPointF(16, 9), QPointF(10.8, 10.8),
            QPointF(9, 16), QPointF(7.2, 10.8), QPointF(2, 9), QPointF(7.2, 7.2),
        ])
    elif name == "mic":
        p.drawRoundedRect(QRectF(6.6, 2, 4.8, 8.5), 2.4, 2.4)
        p.drawArc(QRectF(4.5, 5, 9, 8), 180 * 16, 180 * 16)
        p.drawLine(QPointF(9, 13), QPointF(9, 16))
        p.drawLine(QPointF(6.7, 16), QPointF(11.3, 16))
    elif name == "shield":
        p.drawPolygon([
            QPointF(9, 2.2), QPointF(14.5, 4.5), QPointF(14.5, 9),
            QPointF(9, 15.8), QPointF(3.5, 9), QPointF(3.5, 4.5),
        ])
    elif name == "lock":
        p.drawRoundedRect(QRectF(4, 8, 10, 7.5), 1.8, 1.8)
        p.drawArc(QRectF(6, 2.5, 6, 6), 0, 180 * 16)
        p.drawLine(QPointF(6, 5.5), QPointF(6, 8))
        p.drawLine(QPointF(12, 5.5), QPointF(12, 8))
    else:
        p.drawEllipse(QRectF(6, 6, 6, 6))
        p.drawEllipse(QRectF(2.5, 2.5, 13, 13))
    p.end()
    return QIcon(pixmap)

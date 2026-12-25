"""The PySide6 Settings window with macOS top toolbar tabs."""
from __future__ import annotations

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
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import settings
from ..never import Never
from . import native, theme
from .blocked_tab import BlockedTab
from .cloud_form import CloudModelForm, semantic_colors
from .permissions_tab import PermissionsSystemTab
from .setup_actions import SetupActions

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
        on_run_setup: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.actions = actions
        self._on_applied = on_applied
        self._on_never_changed = on_never_changed
        self._on_run_setup = on_run_setup
        self._loaded_settings = settings.Settings()
        self._theme = theme.current()
        self.tabs: dict[str, QToolButton] = {}
        self._tab_order: list[str] = []
        self._tab_group = QButtonGroup(self)
        self._tab_group.setExclusive(True)
        self._test_running = False
        self._test_ok = True
        self._test_message = ""
        self._saved_message = ""

        self.setWindowTitle("OpenSkydive Settings")
        self.setMinimumWidth(WIDTH)
        self.resize(WIDTH, 470)
        self.setUnifiedTitleAndToolBarOnMac(True)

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
        left_spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._right_spacer = QWidget()
        self._right_spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.toolbar.addWidget(left_spacer)
        self._right_spacer_action = self.toolbar.addWidget(self._right_spacer)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.toolbar)

    def _build_body(self) -> None:
        root = QWidget(self)
        self._root = root
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)

        # Model tab (cloud API-key services in #3; #4/#5/#6 extend this page).
        model_page = QWidget()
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
        self.section_pill = QLabel("[cloud]")
        self.section_pill.setObjectName("codePill")
        self.section_pill.setFont(theme.font(11))
        header.addWidget(self.section_pill, 0, Qt.AlignmentFlag.AlignTop)
        page_layout.addLayout(header)

        self.model_form = CloudModelForm(self.actions, allow_custom=False, show_advanced=True)
        self.model_form.changed.connect(self._sync_footer)
        self.model_form.test_state_changed.connect(self._on_test_state)
        page_layout.addWidget(self.model_form)

        self.load_error = QLabel("")
        self.load_error.setTextFormat(Qt.TextFormat.PlainText)
        self.load_error.setWordWrap(True)
        self.load_error.setFont(theme.font(11.5))
        self.load_error.hide()
        page_layout.addWidget(self.load_error)

        page_layout.addStretch(1)

        # Footer bar
        self.footer = QFrame()
        self.footer.setObjectName("footerBar")
        footer_layout = QHBoxLayout(self.footer)
        footer_layout.setContentsMargins(20, 10, 20, 10)
        footer_layout.setSpacing(10)

        self.test_button = QPushButton("Test connection")
        self.test_button.setObjectName("secondaryBtn")
        self.test_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.test_button.clicked.connect(lambda: self.model_form.test_connection())
        self.test_status = QLabel("")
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
        self.permissions_tab = PermissionsSystemTab(
            self.actions,
            on_run_setup=self._on_run_setup,
        )
        self.permissions_tab.run_setup_requested.connect(self.run_setup_requested.emit)
        self.add_tab("model", "Model", model_page, icon_name="sparkle")
        self.add_tab("blocked", "Blocked", self.blocked_tab, icon_name="shield")
        self.add_tab("system", "Permissions & System", self.permissions_tab, icon_name="gear")
        self.select_tab("model")

    def _build_shortcuts(self) -> None:
        close_shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Close), self)
        close_shortcut.activated.connect(self.close)
        prefs_shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Preferences), self)
        prefs_shortcut.activated.connect(self.present)
        esc_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        esc_shortcut.activated.connect(self._handle_escape)

    # Tabs (extension point for #7 Blocked & Permissions & System)

    def add_tab(self, key: str, label: str, widget: QWidget, icon_name: str = "") -> QToolButton:
        button = QToolButton(self.toolbar)
        button.setText(label)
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
        return button

    def select_tab(self, key: str) -> None:
        if key not in self.tabs:
            return
        index = self._tab_order.index(key)
        self.stack.setCurrentIndex(index)
        self.tabs[key].setChecked(True)
        self.footer.setVisible(key == "model")
        self._update_tab_icons()
        if key == "system":
            self.permissions_tab.ensure_checked()

    def current_tab(self) -> str:
        index = self.stack.currentIndex()
        return self._tab_order[index] if 0 <= index < len(self._tab_order) else ""

    # Lifecycle & Actions

    def reload_from_disk(self) -> None:
        file = settings.path()
        if not file.exists():
            loaded = settings.Settings()
            self.load_error.hide()
        else:
            try:
                loaded = settings.parse(file.read_text(encoding="utf-8"))
                self.load_error.hide()
            except (settings.SettingsError, OSError, UnicodeDecodeError) as error:
                loaded = settings.Settings()
                self.load_error.setText(str(error).split("\n")[0])
                self.load_error.show()
        self._loaded_settings = loaded
        self.model_form.load_cloud(loaded.cloud)
        self.blocked_tab.load_never(loaded.never)
        self.permissions_tab.set_mode(loaded.use)
        self._saved_message = ""
        self._sync_footer()

    def apply_never(self, never: Never) -> bool:
        updated = replace(self._loaded_settings, never=never)
        settings.save(updated)
        self._loaded_settings = updated
        self.load_error.hide()
        if self._on_never_changed is not None:
            self._on_never_changed()
        return True

    def present(self) -> None:
        self.reload_from_disk()
        native.show_interactive(self)

    def apply(self) -> bool:
        if self.model_form.validation_error():
            return False
        updated = settings.Settings(
            use="cloud",
            cloud=self.model_form.draft_cloud(),
            never=self._loaded_settings.never,
        )
        try:
            settings.save(updated)
        except settings.SettingsError as error:
            self._test_ok = False
            self._test_message = str(error)
            self._sync_footer()
            return False
        self._loaded_settings = updated
        self.load_error.hide()
        self.model_form.mark_saved(updated.cloud)
        self._saved_message = "Applied"
        self._sync_footer()
        if self._on_applied is not None:
            self._on_applied()
        return True

    def keyPressEvent(self, event) -> None:
        if event.matches(QKeySequence.StandardKey.Close):
            self.close()
            event.accept()
            return
        if (
            event.key() == Qt.Key.Key_Escape
            and self.current_tab() == "model"
            and self.model_form.cancel_inline_edit()
        ):
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        self.model_form.cancel_inline_edit()
        native.leave_interactive(self)
        super().closeEvent(event)

    def restyle(self) -> None:
        t = self._theme = theme.current()
        c = semantic_colors(t)
        self.setStyleSheet(
            f"QMainWindow, QWidget {{ background: {theme.css(t.surface)};"
            f" color: {theme.css(t.text)}; }}"
            f"QToolBar {{ background: {c['toolbar_bg']}; border: 0;"
            f" border-bottom: 1px solid {theme.css(t.border)}; padding: 6px 12px; spacing: 6px; }}"
            f"QToolButton#toolbarTab {{ background: transparent; color: {theme.css(t.muted)};"
            f" border: 1px solid transparent; border-radius: 7px; padding: 5px 14px; }}"
            f"QToolButton#toolbarTab:hover {{ background: {theme.css(t.hover)};"
            f" color: {theme.css(t.text)}; }}"
            f"QToolButton#toolbarTab:checked {{ background: {theme.css(t.raised)};"
            f" border-color: {theme.css(t.border)}; color: {theme.css(t.text)}; }}"
            f"QLabel#codePill {{ background: {theme.css(t.raised)}; color: {theme.css(t.muted)};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 5px; padding: 2px 6px; }}"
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
        )
        self.model_title.setStyleSheet(f"color: {theme.css(t.text)}")
        self.model_desc.setStyleSheet(f"color: {theme.css(t.muted)}")
        self.load_error.setStyleSheet(f"color: {theme.css(t.accent)}")
        self.model_form.restyle()
        self.blocked_tab.restyle(t)
        self.permissions_tab.restyle(t)
        self._update_tab_icons()
        self._sync_footer()

    # Internals

    def _handle_escape(self) -> None:
        if self.current_tab() == "model" and self.model_form.has_inline_edit():
            self.model_form.cancel_inline_edit()

    def _on_test_state(self, running: bool, message: str, ok: bool) -> None:
        self._test_running = running
        self._test_message = message
        self._test_ok = ok
        if message:
            self._saved_message = ""
        self._sync_footer()

    def _sync_footer(self) -> None:
        error = self.model_form.validation_error()
        dirty = self.model_form.is_dirty()
        if dirty:
            self._saved_message = ""
        self.apply_button.setEnabled(dirty and not error)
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
    elif name == "shield":
        p.drawPolygon([
            QPointF(9, 2.2), QPointF(14.5, 4.5), QPointF(14.5, 9),
            QPointF(9, 15.8), QPointF(3.5, 9), QPointF(3.5, 4.5),
        ])
    else:
        p.drawEllipse(QRectF(6, 6, 6, 6))
        p.drawEllipse(QRectF(2.5, 2.5, 13, 13))
    p.end()
    return QIcon(pixmap)

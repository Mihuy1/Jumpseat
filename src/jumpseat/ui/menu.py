"""The menu, and its icon in the menu bar. The panel is hidden most of the time, so this is always there."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QGuiApplication,
    QIcon,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from .. import settings
from ..agent.trace import runs_dir
from . import native
from .controller import Controller
from .history import DEFAULT_LIMIT, RecentRequest, read_recent
from .panel_text import clean

MODES = {"some": "Approve some: ask before sending, buying, deleting", "nothing": "Approve nothing: never ask"}
STATUS_LABELS = {
    "done": "Done",
    "unverified": "Please check",
    "failed": "Couldn’t do it",
    "stopped": "Stopped",
    "refused": "Blocked",
    "needs_user": "Needs you",
}
TITLE_LIMIT = 42
SUMMARY_LIMIT = 80


class Menu(QMenu):
    def __init__(
        self,
        controller: Controller,
        quit_: Callable[[], None],
        open_settings: Callable[[], None] | None = None,
        *,
        read_history: Callable[[], list[RecentRequest]] | None = None,
        open_log: Callable[[Path], None] | None = None,
        open_logs_folder: Callable[[Path], None] | None = None,
        copy_text: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__()
        self.controller = controller
        self._read_history = read_history or (lambda: read_recent(runs_dir(), limit=DEFAULT_LIMIT))
        self._open_log = open_log or (lambda path: native.open_text(path))
        self._open_logs_folder = open_logs_folder or (lambda path: native.open_folder(path))
        self._copy_text = copy_text or _copy_to_clipboard
        self._was_running = False
        self._dynamic_actions: list[QAction] = []
        self._rerun_actions: list[QAction] = []
        self.recent_actions: list[QAction] = []

        self.type = self.addAction(
            "Type a request (tap right Option twice)",
            lambda _=False: controller.open_typing(),
        )
        self.stop = self.addAction("Stop (Esc)", controller.stop_clicked)
        self.retry = self.addAction("Try again", controller.load)
        self.addSeparator()
        self._recent_header = self.addAction("Recent requests")
        self._recent_header.setEnabled(False)
        self._recent_end = self.addSeparator()
        group = QActionGroup(self)
        self.modes = {}
        for mode, text in MODES.items():
            action = self.modes[mode] = group.addAction(text)
            action.setCheckable(True)
            action.triggered.connect(lambda _=False, mode=mode: self._approve(mode))
            self.addAction(action)
        self.addSeparator()
        # Temporary, while the two kinds of Screen list are compared.
        self.plain_list = self.addAction("Plain list (cloud models, for testing)")
        self.plain_list.setCheckable(True)
        self.plain_list.triggered.connect(
            lambda checked: controller.set_screen_list("plain" if checked else "grouped"))
        self.addSeparator()
        on_settings = open_settings or (lambda: native.open_text(settings.path()))
        self.settings = self.addAction("Settings…", on_settings)
        self.settings.setShortcut(QKeySequence(QKeySequence.StandardKey.Preferences))
        self.settings.setMenuRole(QAction.MenuRole.NoRole)
        self.open_logs = self.addAction(
            "Open logs folder",
            lambda _=False: self._open_logs_folder(runs_dir()),
        )
        self.quit = self.addAction("Quit Jumpseat", quit_)
        controller.state_changed.connect(self.refresh)
        controller.approval_changed.connect(self.refresh)
        controller.screen_list_changed.connect(self.refresh)
        self.aboutToShow.connect(self.refresh_recent)
        self.refresh_recent()
        self.refresh()

    def refresh(self) -> None:
        state = self.controller.state
        running = state.running
        self.type.setEnabled(not running)
        self.stop.setVisible(state.can_stop)
        self.retry.setVisible(self.controller.can_retry)
        self.modes[self.controller.approve].setChecked(True)
        self.plain_list.setChecked(self.controller.screen_list == "plain")
        for action in self._rerun_actions:
            action.setEnabled(not running)
        if self._was_running and not running:
            self.refresh_recent()
        self._was_running = running

    def refresh_recent(self) -> None:
        for action in self._dynamic_actions:
            self.removeAction(action)
            submenu = action.menu()
            if submenu is not None:
                submenu.deleteLater()
            else:
                action.deleteLater()
        self._dynamic_actions.clear()
        self._rerun_actions.clear()
        self.recent_actions.clear()

        entries = self._read_history()
        if not entries:
            empty = QAction("No recent requests", self)
            empty.setEnabled(False)
            self.insertAction(self._recent_end, empty)
            self._dynamic_actions.append(empty)
            return

        running = self.controller.state.running
        for entry in entries:
            submenu = self._build_submenu(entry, running=running)
            title = _menu_text(clean(entry.request, TITLE_LIMIT))
            action = self.insertMenu(self._recent_end, submenu)
            action.setText(title)
            action.setIcon(_status_icon("instant" if entry.instant and entry.status == "done" else entry.status))
            action.setData(entry)
            self._dynamic_actions.append(action)
            self.recent_actions.append(action)

    def _build_submenu(self, entry: RecentRequest, *, running: bool) -> QMenu:
        submenu = QMenu(self)
        status_label = STATUS_LABELS.get(entry.status, "Finished" if entry.status else "Incomplete")
        header = f"Instant Action · {status_label}" if entry.instant else status_label
        if entry.timestamp is not None:
            header = f"{header} · {entry.timestamp:%H:%M}"
        _add_summary(submenu, header)

        if entry.message and entry.status != "done":
            _add_summary(submenu, clean(entry.message, SUMMARY_LIMIT))

        if entry.actions:
            for action_text in entry.actions:
                _add_summary(submenu, clean(action_text, SUMMARY_LIMIT))
            extra = entry.total_actions - len(entry.actions)
            if extra > 0:
                word = "action" if extra == 1 else "actions"
                _add_summary(submenu, f"… {extra} more {word}")
        elif entry.status == "done" and entry.answer:
            _add_summary(submenu, "Answer, no actions")

        if entry.answer:
            _add_summary(submenu, f"Answer: {clean(entry.answer, SUMMARY_LIMIT)}")

        submenu.addSeparator()
        if entry.answer:
            submenu.addAction(
                "Copy answer",
                lambda _=False, text=entry.answer: self._copy_text(text),
            )
        rerun = submenu.addAction(
            "Run again…",
            lambda _=False, req=entry.request: self.controller.open_typing(req),
        )
        rerun.setEnabled(not running)
        self._rerun_actions.append(rerun)
        submenu.addAction(
            "Open log",
            lambda _=False, path=entry.log_path: self._open_log(path),
        )
        return submenu

    def _approve(self, mode: str) -> None:
        if mode != self.controller.approve:
            self.controller.switch_approval()

    def showEvent(self, event) -> None:
        """Only when it is opened from the panel: under the icon macOS shows a menu of its own."""
        super().showEvent(event)
        native.float_above(self)


def tray(menu: Menu) -> QSystemTrayIcon:
    icon = QSystemTrayIcon(_wave())
    icon.setToolTip("Jumpseat")
    icon.setContextMenu(menu)
    icon.show()
    return icon


def _add_summary(menu: QMenu, text: str) -> None:
    action = menu.addAction(_menu_text(text))
    action.setEnabled(False)


def _menu_text(text: str) -> str:
    """Escape ampersands so Qt does not turn screen text into shortcut mnemonics."""
    return text.replace("&", "&&")


def _copy_to_clipboard(text: str) -> None:
    clipboard = QGuiApplication.clipboard()
    if clipboard is not None:
        clipboard.setText(text)


def _status_icon(status: str) -> QIcon:
    """Small monochrome template mark matching the panel's shapes."""
    image = QPixmap(28, 28)
    image.setDevicePixelRatio(2)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(Qt.GlobalColor.black, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
               Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    match status:
        case "instant":  # done at once: a lightning bolt
            p.setBrush(Qt.GlobalColor.black)
            p.drawPolygon([QPointF(*at) for at in ((8, 1), (3, 8), (6.5, 8), (5.5, 13), (11, 5.5), (7.5, 5.5))])
        case "done":
            p.drawPolyline([QPointF(2.8, 7.3), QPointF(5.7, 10.2), QPointF(11.2, 3.8)])
        case "unverified" | "failed" | "needs_user":
            p.drawEllipse(QPointF(7, 7), 5.0, 5.0)
            p.drawLine(QPointF(7, 4.3), QPointF(7, 7.4))
            p.drawPoint(QPointF(7, 9.7))
        case "stopped":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(Qt.GlobalColor.black)
            p.drawRoundedRect(3.5, 3.5, 7, 7, 1.5, 1.5)
        case "refused":
            p.drawLine(QPointF(4, 4), QPointF(10, 10))
            p.drawLine(QPointF(10, 4), QPointF(4, 10))
        case _:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(Qt.GlobalColor.black)
            p.drawEllipse(QPointF(7, 7), 2.2, 2.2)
    p.end()
    icon = QIcon(image)
    icon.setIsMask(True)
    return icon


def _wave() -> QIcon:
    """The sound wave of the panel. macOS colours it to fit the menu bar."""
    image = QPixmap(36, 36)
    image.setDevicePixelRatio(2)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(Qt.GlobalColor.black, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    for x, half in zip((3, 6, 9, 12, 15), (1.5, 4, 6.5, 3, 1.5), strict=True):
        p.drawLine(QPointF(x, 9 - half), QPointF(x, 9 + half))
    p.end()
    icon = QIcon(image)
    icon.setIsMask(True)
    return icon

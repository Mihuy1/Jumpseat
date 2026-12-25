"""The menu, and its icon in the menu bar. The panel is hidden most of the time, so this is always there."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QAction, QActionGroup, QIcon, QKeySequence, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from .. import settings
from . import native
from .controller import Controller

MODES = {"some": "Approve some: ask before sending, buying, deleting", "nothing": "Approve nothing: never ask"}


class Menu(QMenu):
    def __init__(
        self,
        controller: Controller,
        quit_: Callable[[], None],
        open_settings: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self.controller = controller
        self.type = self.addAction("Type a request (tap right Option twice)", controller.open_typing)
        self.stop = self.addAction("Stop (Esc)", controller.stop_clicked)
        self.retry = self.addAction("Try again", controller.load)
        self.addSeparator()
        group = QActionGroup(self)
        self.modes = {}
        for mode, text in MODES.items():
            action = self.modes[mode] = group.addAction(text)
            action.setCheckable(True)
            action.triggered.connect(lambda _=False, mode=mode: self._approve(mode))
            self.addAction(action)
        self.addSeparator()
        on_settings = open_settings or (lambda: native.open_text(settings.path()))
        self.settings = self.addAction("Settings…", on_settings)
        self.settings.setShortcut(QKeySequence(QKeySequence.StandardKey.Preferences))
        self.settings.setMenuRole(QAction.MenuRole.NoRole)
        self.quit = self.addAction("Quit OpenSkydive", quit_)
        controller.state_changed.connect(self.refresh)
        controller.approval_changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        state = self.controller.state
        self.type.setEnabled(not state.running)
        self.stop.setVisible(state.can_stop)
        self.retry.setVisible(self.controller.can_retry)
        self.modes[self.controller.approve].setChecked(True)

    def _approve(self, mode: str) -> None:
        if mode != self.controller.approve:
            self.controller.switch_approval()

    def showEvent(self, event) -> None:
        """Only when it is opened from the panel: under the icon macOS shows a menu of its own."""
        super().showEvent(event)
        native.float_above(self)


def tray(menu: Menu) -> QSystemTrayIcon:
    icon = QSystemTrayIcon(_wave())
    icon.setToolTip("OpenSkydive")
    icon.setContextMenu(menu)
    icon.show()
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

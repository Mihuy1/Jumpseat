"""The outline that shows where the next action will land. Clicks pass through it."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from . import native, theme

GAP = 5
SPACE = 9  # room for the line and its halo
SHOWN_MS = 1100
MAX_LINE = 3.0


class Ring(QWidget):
    def __init__(self) -> None:
        super().__init__()
        native.prepare(self)
        self.setWindowFlag(Qt.WindowType.WindowTransparentForInput, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._timer = QTimer(self, singleShot=True, interval=SHOWN_MS)
        self._timer.timeout.connect(self._fade)
        self._fading = QPropertyAnimation(self, b"windowOpacity", self)
        self._fading.setDuration(theme.FADE_MS)
        self._fading.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._fading.finished.connect(self._faded)

    def point_at(self, target: QRectF) -> None:
        """Appears at once, without a flight across the screen: the action follows directly."""
        self._fading.stop()
        around = target.adjusted(-GAP - SPACE, -GAP - SPACE, GAP + SPACE, GAP + SPACE)
        self.setGeometry(around.toAlignedRect())
        self.setWindowOpacity(1.0)
        self.show()
        native.float_above(self, click_through=True)
        self.update()
        self._timer.start()

    def _fade(self) -> None:
        if theme.reduced_motion():
            self.hide()
            return
        self._fading.setStartValue(1.0)
        self._fading.setEndValue(0.0)
        self._fading.start()

    def _faded(self) -> None:
        if self.windowOpacity() < 0.05:
            self.hide()

    def clear(self) -> None:
        self._timer.stop()
        self._fading.stop()
        self.hide()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(SPACE, SPACE, -SPACE, -SPACE)
        p.setBrush(Qt.BrushStyle.NoBrush)
        radius = min(10.0, box.height() / 2, box.width() / 2)
        # A dark line inside a light one stays visible on any background, whatever its colour.
        for color, width in ((QColor(0, 0, 0, 70), 7.0), (QColor(255, 255, 255, 235), 5.4),
                             (theme.LIGHT.accent, MAX_LINE)):
            p.setPen(QPen(color, width))
            p.drawRoundedRect(box, radius, radius)

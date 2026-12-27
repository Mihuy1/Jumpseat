"""The small painted pieces the panel is made of."""
from __future__ import annotations

import time

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QLayout, QSizePolicy, QWidget

from . import theme
from .state import Mode

WAITING = {Mode.LOADING, Mode.HEARING, Mode.THINKING, Mode.ACTING}
BOLT = ((11.5, 1), (4, 11.5), (9, 11.5), (7.5, 19), (16, 7.5), (10.5, 7.5))  # in the 20 by 20 of the sign
PADDING = 26  # beside the text of a button, both sides together
ALLOW_GUARD = 0.6  # seconds in which a click meant for something else can't hit Allow


def format_bytes(count: int) -> str:
    if count >= 1_000_000_000:
        return f"{count / 1_000_000_000:.1f} GB"
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f} MB"
    if count >= 1_000:
        return f"{count / 1_000:.0f} KB"
    return f"{count} B"


class FlowLayout(QLayout):
    """Lightweight wrapping layout for removable pills."""

    def __init__(self, parent: QWidget | None = None, spacing: int = 6) -> None:
        super().__init__(parent)
        self._items = []
        self._spacing = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), dry_run=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, dry_run=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        return size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    def _do_layout(self, rect: QRect, *, dry_run: bool) -> int:
        x = rect.x()
        y = rect.y()
        line_height = 0
        for item in self._items:
            hint = item.sizeHint()
            next_x = x + hint.width() + self._spacing
            if next_x - self._spacing > rect.right() and line_height > 0:
                x = rect.x()
                y = y + line_height + self._spacing
                next_x = x + hint.width() + self._spacing
                line_height = 0
            if not dry_run:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x
            line_height = max(line_height, hint.height())
        return y + line_height - rect.y()


class Indicator(QWidget):
    """One quiet sign per state. Differs in shape, not only in colour."""

    def __init__(self, parent: QWidget | None = None, bars: int = 4) -> None:
        super().__init__(parent)
        self.setFixedSize(round(1.6 + bars * 4.6), 20)
        self.theme = theme.DARK
        self.still = False
        self._mode = Mode.LOADING
        self._instant = False
        self._level = 0.0
        self._bars = [0.0] * bars
        self._timer = QTimer(self, interval=33)
        self._timer.timeout.connect(self._tick)

    def set_mode(self, mode: Mode, instant: bool = False) -> None:
        self._instant = instant and mode in (Mode.ACTING, Mode.DONE)  # a bolt, without movement
        if mode is Mode.LISTENING and self._mode is not mode:
            self._level, self._bars = 0.0, [0.0] * len(self._bars)
        self._mode = mode
        self._sync_timer()
        self.update()

    def set_level(self, level: float) -> None:
        self._level = level

    def _sync_timer(self) -> None:
        animated = self._mode is Mode.LISTENING or (
            self._mode in WAITING and not (self.still or self._instant))
        if animated and self.isVisible():
            self._timer.start()
        else:
            self._timer.stop()

    def showEvent(self, event) -> None:
        self._sync_timer()

    def hideEvent(self, event) -> None:
        self._timer.stop()

    def _tick(self) -> None:
        if self._mode is Mode.LISTENING:
            self._bars = [*self._bars[1:], self._level]
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        accent, muted = self.theme.accent, self.theme.muted
        middle = QPointF(10, 10)
        if self._mode is not Mode.LISTENING:
            p.translate((self.width() - 20) / 2, 0)
        if self._instant:
            p.setPen(_pen(accent, 1.2))
            p.setBrush(theme.BOLT)
            p.drawPolygon([QPointF(*at) for at in BOLT])
            return
        match self._mode:
            case Mode.LISTENING:
                p.setPen(_pen(accent, 2.6))
                for i, level in enumerate(self._bars):
                    half = 1.0 + 6.5 * level
                    x = 3.1 + i * 4.6
                    p.drawLine(QPointF(x, 10 - half), QPointF(x, 10 + half))
            case Mode.LOADING | Mode.HEARING | Mode.THINKING | Mode.ACTING:
                track = QColor(muted)
                track.setAlpha(70)
                p.setPen(_pen(track, 2.2))
                p.drawEllipse(middle, 7, 7)
                turn = 0 if self.still else time.monotonic() * 0.8 % 1
                p.setPen(_pen(accent, 2.2))
                p.drawArc(QRectF(3, 3, 14, 14), int((90 - turn * 360) * 16), -100 * 16)
            case Mode.STARTING:
                track = QColor(muted)
                track.setAlpha(70)
                p.setPen(_pen(track, 2.2))
                p.drawEllipse(middle, 7, 7)
            case Mode.PAUSED:
                p.setPen(_pen(accent, 3))
                for x in (7, 13):
                    p.drawLine(QPointF(x, 5.5), QPointF(x, 14.5))
            case Mode.CONFIRM | Mode.ASKING:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(accent)
                p.drawEllipse(middle, 8.5, 8.5)
                p.setPen(_pen(self.theme.on_accent, 2.2))
                p.drawLine(QPointF(10, 5.6), QPointF(10, 10.6))
                p.drawPoint(QPointF(10, 14.2))
            case Mode.DONE:
                p.setPen(_pen(accent, 2.4))
                p.drawPolyline([QPointF(4, 10.6), QPointF(8.2, 14.8), QPointF(16, 5.8)])
            case Mode.CHECK | Mode.FAILED:
                p.setPen(_pen(self.theme.text, 1.8))
                p.drawEllipse(middle, 7.5, 7.5)
                p.setPen(_pen(self.theme.text, 2))
                p.drawLine(QPointF(10, 6.4), QPointF(10, 10.4))
                p.drawPoint(QPointF(10, 13.6))
            case Mode.STOPPED:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(muted)
                p.drawRoundedRect(QRectF(5, 5, 10, 10), 2.5, 2.5)
            case Mode.READY:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(accent)
                p.drawEllipse(middle, 4.5, 4.5)


class Button(QAbstractButton):
    """Text button. `primary` is the filled one. Space presses it; Return only if `on_return`,
    so that the Allow button can't be hit by a habitual Return."""

    def __init__(self, text: str, *, primary: bool = False, on_return: bool = True) -> None:
        super().__init__()
        self.setText(text)
        self.setAccessibleName(text)
        self.theme = theme.DARK
        self.primary, self.on_return = primary, on_return
        self.hint = ""  # a shortcut or the seconds left, set quieter than the label
        self.setFont(theme.font(13, theme.QFont.Weight.Medium))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def set_hint(self, hint: str) -> None:
        if hint != self.hint:
            self.hint = hint
            self.updateGeometry()
            self.update()

    def sizeHint(self) -> QSize:
        width = self.fontMetrics().horizontalAdvance(self.text())
        if self.hint:
            # Digits change every second; a fixed slot keeps the label from wobbling.
            slot = "00" if self.hint.isdigit() else self.hint
            width += 7 + self.fontMetrics().horizontalAdvance(slot)
        return QSize(width + PADDING, 30)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.on_return:
                self.click()
            return
        super().keyPressEvent(event)

    def enterEvent(self, event) -> None:
        self.update()

    leaveEvent = enterEvent

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = self.theme
        fill, ink = (t.accent, t.on_accent) if self.primary else (t.raised, t.text)
        if self.isEnabled() and (self.isDown() or self.underMouse()):
            fill = fill.lighter(108) if self.primary else t.hover
        if not self.isEnabled():
            p.setOpacity(0.55)
        box = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.drawRoundedRect(box, box.height() / 2, box.height() / 2)
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(_pen(t.text, 1.8))
            p.drawRoundedRect(box, box.height() / 2, box.height() / 2)
        p.setFont(self.font())
        p.setPen(ink)
        metrics = self.fontMetrics()
        label = metrics.horizontalAdvance(self.text())
        total = self.sizeHint().width() - PADDING
        x = (self.width() - total) / 2
        area = QRectF(x, 0, self.width(), self.height())
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        p.drawText(area, left, self.text())
        if self.hint:
            if not self.primary:
                p.setPen(t.muted)
            p.drawText(area.translated(label + 7, 0), left, self.hint)


class IconButton(QAbstractButton):
    """Round, borderless, drawn with lines: `keyboard`, `more` or `close`."""

    def __init__(self, icon: str, name: str) -> None:
        super().__init__()
        self.icon_name = icon
        self.theme = theme.DARK
        self.setAccessibleName(name)
        self.setToolTip(name)
        self.setFixedSize(30, 30)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            return
        super().keyPressEvent(event)

    def enterEvent(self, event) -> None:
        self.update()

    leaveEvent = enterEvent

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = self.theme
        active = self.underMouse() or self.isDown()
        if active or self.hasFocus():
            p.setPen(_pen(t.text, 1.8) if self.hasFocus() else Qt.PenStyle.NoPen)
            p.setBrush(t.hover if active else Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5))
        p.setPen(_pen(t.text if active else t.muted, 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        if self.icon_name == "keyboard":
            p.drawRoundedRect(QRectF(7, 9.5, 16, 11), 2.5, 2.5)
            for x in (11, 15, 19):
                p.drawPoint(QPointF(x, 13))
            p.drawLine(QPointF(12, 17), QPointF(18, 17))
        elif self.icon_name == "more":
            p.setPen(_pen(t.text if active else t.muted, 2.6))
            for x in (10, 15, 20):
                p.drawPoint(QPointF(x, 15))
        else:
            p.drawLine(QPointF(11, 11), QPointF(19, 19))
            p.drawLine(QPointF(19, 11), QPointF(11, 19))


class Countdown(QWidget):
    """A thin line that runs out."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedHeight(3)
        self.theme = theme.DARK
        self._left = 1.0

    def set_left(self, fraction: float) -> None:
        self._left = min(1.0, max(0.0, fraction))
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.theme.raised)
        p.drawRoundedRect(QRectF(self.rect()), 1.5, 1.5)
        width = self.width() * self._left
        if width >= 3:
            p.setBrush(self.theme.accent)
            p.drawRoundedRect(QRectF(0, 0, width, 3), 1.5, 1.5)


def _pen(color: QColor, width: float) -> QPen:
    return QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin)

"""The floating panel: a small pill that grows when there is something to say."""
from __future__ import annotations

import time

from PySide6.QtCore import (
    QEvent,
    QPoint,
    QRect,
    QRectF,
    QSettings,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QAccessible,
    QAccessibleAnnouncementEvent,
    QFont,
    QGuiApplication,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QMenu, QVBoxLayout, QWidget

from . import native, theme
from .panel_text import clean, soft
from .state import RESULTS, Mode, PanelState, seconds_left
from .widgets import ALLOW_GUARD, Button, Countdown, IconButton, Indicator

WIDTH = 440
MARGIN = 14  # distance kept from the screen edges and from what the agent is about to click
RADIUS = 21.0


class Panel(QWidget):
    stop_clicked = Signal()
    answered = Signal(bool)
    submitted = Signal(str)
    typing_requested = Signal()
    typing_closed = Signal()
    quit_clicked = Signal()
    retry_clicked = Signal()
    approval_clicked = Signal()

    def __init__(self, settings: QSettings | None = None) -> None:
        super().__init__()
        native.prepare(self)
        self.setWindowTitle("OpenSkydive")
        self._settings = settings
        self._state = PanelState()
        self._shown_mode: Mode | None = None
        self._confirm_since = 0.0
        self._drag: QPoint | None = None
        self._away = False
        self._home: tuple[float, float, bool] | None = None  # centre x, edge y, grows upwards
        self._build()
        self._morph = QVariantAnimation(self, duration=theme.FADE_MS)
        self._morph.valueChanged.connect(self.setGeometry)
        self._second = QTimer(self, interval=100)
        self._second.timeout.connect(self._count_down)
        QGuiApplication.styleHints().colorSchemeChanged.connect(self.restyle)
        self.restyle()

    # Building

    def _build(self) -> None:
        self.content = QWidget(self)
        self.indicator = Indicator()
        self.title = _label(14, QFont.Weight.DemiBold)
        self.hint = _label(13)
        self.stop_button = Button("Stop")
        self.stop_button.set_hint("Esc")
        self.stop_button.clicked.connect(self.stop_clicked)
        self.retry_button = Button("Try again")
        self.retry_button.clicked.connect(self.retry_clicked)
        self.approve_button = Button("Approve nothing", small=True)
        self.approve_button.setToolTip(
            "What needs your yes first: some (sending, buying, deleting for good) or nothing")
        self.approve_button.clicked.connect(self.approval_clicked)
        self.type_button = IconButton("keyboard", "Type a request")
        self.type_button.clicked.connect(self.typing_requested)
        self.more_button = IconButton("more", "More")
        self.more_button.clicked.connect(self._open_menu)
        self.close_button = IconButton("close", "Close")
        self.close_button.clicked.connect(self.typing_closed)

        header = QHBoxLayout()
        header.setSpacing(0)
        header.addWidget(self.indicator)
        header.addSpacing(9)
        header.addWidget(self.title)
        header.addSpacing(8)
        header.addWidget(self.hint)
        header.addStretch()
        header.addSpacing(10)
        for button in (self.approve_button, self.stop_button, self.retry_button, self.type_button,
                       self.more_button, self.close_button):
            header.addWidget(button)

        self.heard = _label(13, wrap=True)
        self.detail = _label(14, wrap=True)
        self.answer = _label(14, wrap=True)
        self.field = QLineEdit()
        self.field.setFont(theme.font(14))
        self.field.setPlaceholderText("What should I do?")
        self.field.setAccessibleName("Request")
        self.field.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
        self.field.returnPressed.connect(self._submit)
        self.countdown = Countdown()
        self.deny_button = Button("Don’t allow", primary=True)
        self.deny_button.clicked.connect(lambda: self.answered.emit(False))
        self.allow_button = Button("Allow", on_return=False)
        self.allow_button.setToolTip("Click, or press Space")
        self.allow_button.clicked.connect(self._allow)

        self.answers = QWidget()
        row = QHBoxLayout(self.answers)
        row.setContentsMargins(0, 2, 0, 0)
        row.setSpacing(6)
        row.addStretch()
        row.addWidget(self.allow_button)
        row.addWidget(self.deny_button)

        self.body = QWidget()
        body = QVBoxLayout(self.body)
        body.setContentsMargins(29, 1, 7, 8)  # text lines up with the title, not the indicator
        body.setSpacing(7)
        for widget in (self.heard, self.detail, self.answer, self.countdown, self.field, self.answers):
            body.addWidget(widget)

        layout = QVBoxLayout(self.content)
        layout.setContentsMargins(13, 6, 6, 6)
        layout.setSpacing(2)
        layout.addLayout(header)
        layout.addWidget(self.body)

    def restyle(self) -> None:
        t = self._theme = theme.current()
        for widget in (self.indicator, self.approve_button, self.stop_button, self.retry_button,
                       self.type_button, self.more_button, self.close_button, self.countdown, self.deny_button,
                       self.allow_button):
            widget.theme = t
        self.indicator.still = theme.reduced_motion()
        for label, color in ((self.title, t.text), (self.hint, t.muted), (self.heard, t.muted),
                             (self.detail, t.text), (self.answer, t.text)):
            label.setStyleSheet(f"color: {theme.css(color)}")
        self.field.setStyleSheet(
            f"QLineEdit {{ color: {theme.css(t.text)}; background: {theme.css(t.raised)};"
            f" border: 1.5px solid {theme.css(t.border)}; border-radius: 9px; padding: 6px 9px;"
            f" placeholder-text-color: {theme.css(t.muted)};"
            f" selection-background-color: {theme.css(t.accent)};"
            f" selection-color: {theme.css(t.on_accent)}; }}"
            f"QLineEdit:focus {{ border-color: {theme.css(t.accent)}; }}"
        )
        self.update()

    # Showing state

    def render_state(self, state: PanelState) -> None:
        before, self._state = self._state, state
        mode = state.mode
        entering = mode is not self._shown_mode or state.deadline != before.deadline
        self._shown_mode = mode
        idle = mode is Mode.READY or mode in RESULTS or mode is Mode.LOADING

        self.indicator.set_mode(mode)
        self.title.setText("Type a request" if state.typing else state.title)
        self.hint.setText(self._hint(state))
        self.heard.setText(f"“{soft(clean(state.heard, 160))}”")
        self.detail.setText(soft(clean(state.detail, 700), 12 if state.answer else 24))
        self.answer.setText(soft(clean(state.answer, 700), 12))

        asked = mode is Mode.CONFIRM
        label = f"Approve {state.approve}"
        self.approve_button.setText(label)
        self.approve_button.setAccessibleName(label)
        self.approve_button.updateGeometry()
        self.approve_button.setVisible(
            not (state.typing or state.can_retry or asked or state.stopping or state.queued)
            and mode not in {Mode.LISTENING, Mode.HEARING, Mode.LOADING})
        self.hint.setVisible(bool(self.hint.text()))
        self.stop_button.setVisible(state.can_stop)
        self.retry_button.setVisible(state.can_retry)
        self.type_button.setVisible(idle and not state.typing and not state.can_retry)
        self.more_button.setVisible(idle and not state.typing)
        self.close_button.setVisible(state.typing)
        self.heard.setVisible(bool(state.heard) and not state.typing)
        # Short states say it all in the pill's one line.
        brief = mode is Mode.READY or (mode is Mode.LOADING and not state.queued)
        detailed = bool(state.detail) and not brief
        self.detail.setVisible(detailed and not state.typing)
        self.answer.setVisible(bool(state.answer) and not state.typing)
        self.field.setVisible(state.typing)
        self.countdown.setVisible(asked)
        self.answers.setVisible(asked)
        self.body.setVisible(asked or state.typing or bool(state.heard) or detailed
                             or bool(state.answer))

        if asked and entering:
            self._confirm_since = time.monotonic()
            self.allow_button.setEnabled(False)
            self._second.start()
        elif not asked:
            self._second.stop()
        if asked:
            self._count_down()
        self._fit()
        if state.typing != before.typing or (before.mode is Mode.CONFIRM and not asked):
            self._move_keyboard(state)
        if entering and (asked or mode in RESULTS):
            self._announce(" ".join(filter(None, [f"{state.title}.", state.detail, state.answer])))

    @staticmethod
    def _hint(state: PanelState) -> str:
        if state.typing:
            return ""
        return {
            Mode.READY: state.detail or "Hold right Option",
            Mode.LISTENING: "Release to send",
            Mode.LOADING: "" if state.queued else state.detail,  # Stop needs the room
        }.get(state.mode, "")

    def _count_down(self) -> None:
        now = time.monotonic()
        self.deny_button.set_hint(str(seconds_left(self._state, now)))
        self.countdown.set_left((self._state.deadline - now) / (self._state.timeout or 1))
        if now - self._confirm_since >= ALLOW_GUARD:
            self.allow_button.setEnabled(True)

    def _announce(self, text: str) -> None:
        if QAccessible.isActive():
            QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(self, text))

    # Size and place

    def _fit(self) -> None:
        layout = self.content.layout()
        # isHidden, not isVisible: nothing is visible while the panel itself isn't shown yet.
        open_ = not self.body.isHidden()
        self.content.setMinimumSize(0, 0)
        self.content.setMaximumSize(16777215, 16777215)
        # The inner one too: it remembers the height of the text that was there before.
        self.body.layout().invalidate()
        self.body.updateGeometry()
        layout.invalidate()
        layout.activate()
        width = WIDTH if open_ else layout.sizeHint().width()
        wraps = open_ and layout.hasHeightForWidth()
        height = layout.totalHeightForWidth(width) if wraps else layout.sizeHint().height()
        if wraps and not self.answer.isHidden():
            area = self._screen().adjusted(MARGIN, MARGIN, -MARGIN, -MARGIN)
            while height > area.height() and width < area.width():
                width = min(area.width(), width + 100)
                height = layout.totalHeightForWidth(width)
        self.content.setFixedSize(width, height)
        target = self._place(width, height)
        if target == self.geometry() and self._morph.state() != self._morph.State.Running:
            return
        self._morph.stop()
        if not self.isVisible() or self._drag is not None or theme.reduced_motion():
            self.setGeometry(target)
            return
        self._morph.setStartValue(self.geometry())
        self._morph.setEndValue(target)
        self._morph.start()

    def _screen(self) -> QRect:
        x, y, _ = self._home or (0, 0, True)
        screen = QGuiApplication.screenAt(QPoint(round(x), round(y))) if self._home else None
        return (screen or QGuiApplication.primaryScreen()).availableGeometry()

    def _place(self, width: int, height: int) -> QRect:
        if self._home is None:
            self._home = self._saved_home()
        x, edge, upwards = self._home
        area = self._screen().adjusted(MARGIN, MARGIN, -MARGIN, -MARGIN)
        left = min(max(area.left(), round(x - width / 2)), area.right() - width + 1)
        top = round(edge - height if upwards else edge)
        return QRect(left, min(max(area.top(), top), area.bottom() - height + 1), width, height)

    def _saved_home(self) -> tuple[float, float, bool]:
        saved = self._settings.value("panel/home") if self._settings else None
        try:
            x, y, upwards = (float(v) for v in saved)
            if QGuiApplication.screenAt(QPoint(round(x), round(y))):
                return x, y, bool(upwards)
        except (TypeError, ValueError):
            pass
        area = QGuiApplication.primaryScreen().availableGeometry()
        return area.center().x(), area.bottom() - MARGIN, True

    def _settle(self) -> None:
        """Where the user let go. Grows away from the nearer screen edge."""
        box, area = self.geometry(), self._screen_under(self.geometry().center())
        upwards = box.center().y() > area.center().y()
        self._home = (box.x() + box.width() / 2, box.y() + (box.height() if upwards else 0),
                      upwards)
        if self._settings:
            self._settings.setValue("panel/home", [self._home[0], self._home[1], int(upwards)])

    @staticmethod
    def _screen_under(point: QPoint) -> QRect:
        screen = QGuiApplication.screenAt(point) or QGuiApplication.primaryScreen()
        return screen.availableGeometry()

    def avoid(self, target: QRectF) -> None:
        """Get out of the way at once: a click meant for the app must not land on the panel."""
        near = target.adjusted(-MARGIN, -MARGIN, MARGIN, MARGIN).toAlignedRect()
        if not self.geometry().intersects(near):
            return
        if self._morph.state() == self._morph.State.Running:
            self._morph.stop()
        size, area = self.content.size(), self._screen_under(near.center())
        area = area.adjusted(MARGIN, MARGIN, -MARGIN, -MARGIN)
        right, bottom = area.right() - size.width() + 1, area.bottom() - size.height() + 1
        middle = area.center().x() - size.width() // 2
        for x, y in ((middle, area.top()), (middle, bottom), (area.left(), area.top()),
                     (right, area.top()), (area.left(), bottom), (right, bottom)):
            spot = QRect(QPoint(x, y), size)
            if not spot.intersects(near):
                old = self._home
                upwards = y == bottom
                self._home = (spot.x() + size.width() / 2,
                              y + (size.height() if upwards else 0), upwards)
                self._away = self._away or old
                self.setGeometry(spot)
                return

    def go_home(self) -> None:
        if self._away:
            self._home, self._away = self._away, False
            self._fit()

    # Keyboard

    def _move_keyboard(self, state: PanelState) -> None:
        if not self.isVisible():
            return
        if state.typing:
            self.field.clear()
            native.take_keyboard(self)
            self.field.setFocus(Qt.FocusReason.OtherFocusReason)
        else:
            native.give_back_keyboard(self)

    def focus_answers(self) -> None:
        """Asked for with the keyboard. Starts on the safe button."""
        if self._state.mode is Mode.CONFIRM:
            native.take_keyboard(self)
            self.deny_button.setFocus(Qt.FocusReason.TabFocusReason)

    def _submit(self) -> None:
        if text := self.field.text().strip():
            self.submitted.emit(text)

    def _allow(self) -> None:
        if self._state.mode is Mode.CONFIRM:
            self.answered.emit(True)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            (self.typing_closed if self._state.typing else self.stop_clicked).emit()
        elif (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
              and self._state.mode is Mode.CONFIRM):
            pass  # Return only ever acts on a focused button, and never on Allow
        else:
            super().keyPressEvent(event)

    def _open_menu(self) -> None:
        menu = QMenu(self)
        menu.addAction("Type a request", self.typing_requested.emit)
        menu.addSeparator()
        menu.addAction("Quit OpenSkydive", self.quit_clicked.emit)
        menu.popup(self.more_button.mapToGlobal(QPoint(0, self.more_button.height() + 4)))

    # Window events

    def showEvent(self, event) -> None:
        super().showEvent(event)
        native.float_above(self)

    def resizeEvent(self, event) -> None:
        self.content.move((self.width() - self.content.width()) // 2, 0)
        native.refresh_shadow(self)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._morph.stop()
            self._drag = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event) -> None:
        if self._drag is not None:
            self.move(event.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag is not None:
            self._drag = None
            self._away = False
            self._settle()
            self._fit()

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.FontChange:
            self._fit()
        super().changeEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = min(box.height() / 2, RADIUS)
        p.setPen(QPen(self._theme.border, 1))
        p.setBrush(self._theme.surface)
        p.drawRoundedRect(box, radius, radius)


def _label(size: float, weight: QFont.Weight = QFont.Weight.Normal, wrap: bool = False) -> QLabel:
    label = QLabel()
    # Labels quote what is on screen; plain text keeps a web page from styling our questions.
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setFont(theme.font(size, weight))
    label.setWordWrap(wrap)
    label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    return label

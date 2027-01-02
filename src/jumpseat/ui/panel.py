"""The floating panel: hidden, a small sign without words, or a card when there is something to read or answer."""
from __future__ import annotations

import time

from PySide6.QtCore import (
    QEvent,
    QPoint,
    QRect,
    QRectF,
    QSettings,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QAccessible,
    QAccessibleAnnouncementEvent,
    QCursor,
    QFont,
    QGuiApplication,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from . import native, theme
from .panel_text import clean, soft
from .pen import covered
from .state import RESULTS, Mode, PanelState
from .widgets import ALLOW_GUARD, Button, Countdown, IconButton, Indicator

WIDTH = 440
MARGIN = 14  # distance kept from the screen edges and from what the agent is about to click
BELOW_BAR = 6  # distance from the menu bar
PILL = QSize(68, 32)
RADIUS = 21.0
RETURN = (Qt.Key.Key_Return, Qt.Key.Key_Enter)
MODIFIERS = (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier
             | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier)


class Panel(QWidget):
    stop_clicked = Signal()
    answered = Signal(bool)
    submitted = Signal(str)
    typing_requested = Signal()
    close_clicked = Signal()
    retry_clicked = Signal()
    speech_retry_clicked = Signal()
    settings_requested = Signal()

    def __init__(self, settings: QSettings | None = None) -> None:
        super().__init__()
        native.prepare(self)
        self.setWindowTitle("Jumpseat")
        self._settings = settings
        self._state = PanelState()
        self._shown_mode: Mode | None = None
        self._confirm_since = 0.0
        self._drag: QPoint | None = None
        # Both: centre x, edge y, grows upwards.
        self._home = self._saved_home()  # where the user put it. None: top centre
        self._refuge: tuple[float, float, bool] | None = None  # off something it would cover
        self._mouse = QPoint()  # where the mouse was when the panel appeared: on that screen
        self._goal = QRect()  # where it is or is moving to
        self.menu: QMenu | None = None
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
        self.pill = Indicator(self, bars=9)
        self.title = _label(14, QFont.Weight.DemiBold)
        self.hint = _label(13)
        self.stop_button = Button("Stop")
        self.stop_button.set_hint("Esc")
        self.stop_button.clicked.connect(self.stop_clicked)
        self.retry_button = Button("Retry")
        self.retry_button.clicked.connect(self.retry_clicked)
        self.settings_button = Button("Settings")
        self.settings_button.clicked.connect(self.settings_requested)
        self.type_button = IconButton("keyboard", "Type a request")
        self.type_button.clicked.connect(self.typing_requested)
        self.more_button = IconButton("more", "More")
        self.more_button.clicked.connect(self._open_menu)
        self.close_button = IconButton("close", "Close")
        self.close_button.clicked.connect(self.close_clicked)

        header = QHBoxLayout()
        header.setSpacing(0)
        header.addWidget(self.indicator)
        header.addSpacing(9)
        header.addWidget(self.title)
        header.addSpacing(8)
        header.addWidget(self.hint)
        header.addStretch()
        header.addSpacing(10)
        for button in (self.stop_button, self.retry_button, self.settings_button,
                       self.type_button, self.more_button, self.close_button):
            header.addWidget(button)

        self.heard = _label(13, wrap=True)
        self.detail = _label(14, wrap=True)
        self.answer = _label(16, QFont.Weight.Medium, wrap=True)
        self.speech_status = _label(12, wrap=True)
        self.speech_progress = QProgressBar()
        self.pill_progress = QProgressBar(self)
        self.pill_progress.setGeometry(14, PILL.height() - 6, PILL.width() - 28, 3)
        for bar in (self.speech_progress, self.pill_progress):
            bar.setAccessibleName("Speech model download progress")
            bar.setFixedHeight(3)
            bar.setTextVisible(False)
            bar.hide()
        self.speech_retry = Button("Retry Speech model")
        self.speech_retry.clicked.connect(self.speech_retry_clicked)
        self.field = QLineEdit()
        self.field.setFont(theme.font(14))
        self.field.setPlaceholderText("What should I do?")
        self.field.setAccessibleName("Request")
        self.field.setAttribute(Qt.WidgetAttribute.WA_MacShowFocusRect, False)
        self.field.returnPressed.connect(self._submit)
        self.field.installEventFilter(self)
        self.countdown = Countdown()
        self.deny_button = Button("Don’t allow")
        self.deny_button.set_hint("Esc")
        self.deny_button.setToolTip("Click, or press Esc to stop the task")
        self.deny_button.setAccessibleDescription("Esc stops the task, which also means no")
        self.deny_button.clicked.connect(lambda: self.answered.emit(False))
        self.allow_button = Button("Allow", primary=True)
        self.allow_button.set_hint("↩")
        self.allow_button.setToolTip("Click, or press Return")
        self.allow_button.setAccessibleDescription("Return allows")
        self.allow_button.clicked.connect(self._allow)
        for button in (self.stop_button, self.speech_retry, self.deny_button, self.allow_button):
            button.installEventFilter(self)  # during a question Return allows, whatever has the focus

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
        for widget in (self.heard, self.detail, self.answer, self.countdown, self.field,
                       self.answers, self.speech_status, self.speech_progress):
            body.addWidget(widget)
        body.addWidget(self.speech_retry, alignment=Qt.AlignmentFlag.AlignLeft)

        layout = QVBoxLayout(self.content)
        layout.setContentsMargins(13, 6, 6, 6)
        layout.setSpacing(2)
        layout.addLayout(header)
        layout.addWidget(self.body)

    def restyle(self) -> None:
        t = self._theme = theme.current()
        for widget in (self.indicator, self.pill, self.stop_button, self.retry_button,
                       self.settings_button, self.type_button, self.more_button, self.close_button,
                       self.countdown, self.deny_button, self.allow_button, self.speech_retry):
            widget.theme = t
        self.indicator.still = self.pill.still = theme.reduced_motion()
        for label, color in ((self.title, t.text), (self.hint, t.muted), (self.heard, t.muted),
                             (self.detail, t.text), (self.answer, t.text), (self.speech_status, t.muted)):
            label.setStyleSheet(f"color: {theme.css(color)}")
        for bar in (self.speech_progress, self.pill_progress):
            bar.setStyleSheet(
                f"QProgressBar {{ background: {theme.css(t.raised)}; border-radius: 1px; }}"
                f"QProgressBar::chunk {{ background: {theme.css(t.accent)}; border-radius: 1px; }}"
            )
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

        self.indicator.set_mode(mode, state.instant)
        self.pill.set_mode(mode, state.instant)
        self.pill.setAccessibleName(f"Instant Action: {state.title}" if state.instant else state.title)
        self._render_speech(state)
        if state.hidden:
            self._second.stop()
            self._keyboard_after(before)
            self.hide()
            return
        if state.small:
            self._second.stop()
            self._fit()
            self._appear()
            self._keyboard_after(before)
            return
        self.title.setText("Type a request" if state.typing else state.title)
        self.hint.setText(self._hint(state))
        self.heard.setText(f"“{soft(clean(state.heard, 160))}”")
        self.detail.setText(soft(clean(state.detail, 700), 12 if state.answer else 24))
        self.answer.setText(soft(clean(state.answer, 700), 12))

        asked = mode is Mode.CONFIRM
        self.hint.setVisible(bool(self.hint.text()))
        self.stop_button.setVisible(state.can_stop and not asked)  # Don’t allow does the same
        self.retry_button.setVisible(state.can_retry)
        self.settings_button.setVisible(state.can_retry)
        self.type_button.setVisible(not (state.typing or asked))
        self.more_button.setVisible(not asked)
        self.close_button.setVisible(state.typing or mode in RESULTS)
        self.heard.setVisible(bool(state.heard) and not state.typing and not state.answer)
        # Short states say it all in one line.
        brief = mode is Mode.READY or (mode is Mode.LOADING and not state.queued)
        detailed = bool(state.detail) and not brief
        self.detail.setVisible(detailed and not state.typing)
        self.answer.setVisible(bool(state.answer) and not state.typing)
        self.field.setVisible(state.typing)
        self.countdown.setVisible(asked)
        self.answers.setVisible(asked)
        self.body.setVisible(not all(w.isHidden() for w in (
            self.heard, self.detail, self.answer, self.field, self.answers, self.speech_status,
        )))

        if asked and entering:
            self._confirm_since = time.monotonic()
            self.allow_button.setEnabled(False)
            self._second.start()
        elif not asked:
            self._second.stop()
        if asked:
            self._count_down()
        self._fit()
        self._appear()
        self._keyboard_after(before)
        if entering and (asked or mode in RESULTS):
            keys = "Press Return to allow, or Esc to stop." if asked else ""
            self._announce(" ".join(filter(None, [f"{state.title}.", state.detail, state.answer, keys])))

    def _render_speech(self, state: PanelState) -> None:
        progress = state.speech_progress
        text = soft(clean(state.speech_error, 700))
        if progress is not None:
            text = "Downloading Speech model…"
            if progress >= 0:
                text = f"{text} {progress}%"
            for bar in (self.speech_progress, self.pill_progress):
                bar.setRange(0, 0 if progress < 0 else 100)
                bar.setValue(max(0, progress))
        self.speech_status.setText(text)
        self.speech_status.setVisible(bool(text))
        self.speech_retry.setVisible(bool(state.speech_error))
        self.speech_progress.setVisible(progress is not None)
        self.pill_progress.setVisible(progress is not None and state.small and not state.hidden)

    @staticmethod
    def _hint(state: PanelState) -> str:
        if state.typing:
            return ""
        return {
            Mode.READY: state.detail or "Hold right Option",
            Mode.LOADING: "" if state.queued else state.detail,  # Stop needs the room
        }.get(state.mode, "")

    def _count_down(self) -> None:
        now = time.monotonic()
        self.countdown.set_left((self._state.deadline - now) / (self._state.timeout or 1))
        if now - self._confirm_since >= ALLOW_GUARD:
            self.allow_button.setEnabled(True)

    def _announce(self, text: str) -> None:
        if QAccessible.isActive():
            QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(self, text))

    # Size and place

    def _appear(self) -> None:
        if not self.isVisible():
            self.show()
            native.float_above(self)

    def under_mouse(self) -> bool:
        """Asked for: a window of an app that is not in front may get no hover events."""
        return self.isVisible() and self.geometry().contains(QCursor.pos())

    def covers(self, x: float, y: float) -> bool:
        """Whether a click at that point of the screen is for the panel."""
        return self.isVisible() and QRectF(self.geometry()).contains(x, y)

    def _fit(self) -> None:
        if not self.isVisible():
            self._mouse = QCursor.pos()
        small = self._state.small or self._state.hidden
        self.pill.setVisible(small)
        self.content.setVisible(not small)
        if small:
            self.content.setFixedSize(PILL)
            self._go_to(self._place(PILL.width(), PILL.height()))
            return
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
        width = self._width() if open_ else layout.sizeHint().width()
        wraps = open_ and layout.hasHeightForWidth()
        height = layout.totalHeightForWidth(width) if wraps else layout.sizeHint().height()
        if wraps and not self.answer.isHidden():
            area = self._area()
            while height > area.height() and width < area.width():
                width = min(area.width(), width + 100)
                height = layout.totalHeightForWidth(width)
        self.content.setFixedSize(width, height)
        self._go_to(self._place(width, height))

    def _width(self) -> int:
        """As wide as the text needs on one line, up to WIDTH."""
        if not self.field.isHidden() or not self.answers.isHidden():
            return WIDTH
        texts = [w for w in (self.heard, self.detail, self.answer, self.speech_status) if not w.isHidden()]
        outer, inner = self.content.layout(), self.body.layout().contentsMargins()
        margins = outer.contentsMargins()
        sides = margins.left() + margins.right()
        longest = max(w.fontMetrics().horizontalAdvance(w.text()) for w in texts)
        return min(WIDTH, max(outer.itemAt(0).sizeHint().width() + sides,
                              longest + inner.left() + inner.right() + sides + 4))

    def _go_to(self, target: QRect) -> None:
        self._goal = target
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
        """The usable part of the one it belongs on: where it was put, or where the mouse is."""
        place = self._refuge or self._home
        return self._screen_under(QPoint(round(place[0]), round(place[1])) if place else self._mouse)

    def _area(self) -> QRect:
        return self._screen().adjusted(MARGIN, BELOW_BAR, -MARGIN, -MARGIN)

    def _place(self, width: int, height: int) -> QRect:
        area = self._area()
        x, edge, upwards = self._refuge or self._home or (area.center().x(), area.top(), False)
        left = min(max(area.left(), round(x - width / 2)), area.right() - width + 1)
        top = round(edge - height if upwards else edge)
        return QRect(left, min(max(area.top(), top), area.bottom() - height + 1), width, height)

    def _saved_home(self) -> tuple[float, float, bool] | None:
        if self._settings is None:
            return None
        self._settings.remove("panel/home")  # from before the rename to Jumpseat; nothing writes it any more
        saved = self._settings.value("panel/place")
        try:
            x, y, upwards = (float(v) for v in saved)
            if QGuiApplication.screenAt(QPoint(round(x), round(y))):
                return x, y, bool(upwards)
        except (TypeError, ValueError):
            pass
        return None

    def _settle(self) -> None:
        """Where the user let go. Grows away from the nearer screen edge."""
        box, area = self.geometry(), self._screen_under(self.geometry().center())
        upwards = box.center().y() > area.center().y()
        self._home = (box.x() + box.width() / 2, box.y() + (box.height() if upwards else 0),
                      upwards)
        if self._settings:
            self._settings.setValue("panel/place", [self._home[0], self._home[1], int(upwards)])

    @staticmethod
    def _screen_under(point: QPoint) -> QRect:
        screen = QGuiApplication.screenAt(point) or QGuiApplication.primaryScreen()
        return native.usable(screen)

    def avoid(self, *targets: QRectF) -> None:
        """Get out of the way at once: a click meant for the app must not land on the panel, nor hide a drawing."""
        near = [t.adjusted(-MARGIN, -MARGIN, MARGIN, MARGIN) for t in targets]
        # Both ends and all between: a panel on its way elsewhere may still cross a target.
        if self._state.hidden or not covered(QRectF(self.geometry().united(self._goal)), near):
            return
        around = QRectF()
        for t in targets:
            around = around.united(t)
        area = self._screen_under(around.center().toPoint()).adjusted(MARGIN, BELOW_BAR, -MARGIN, -MARGIN)
        w, h = self._goal.width(), self._goal.height()
        right, bottom = area.right() - w + 1, area.bottom() - h + 1
        across, down = area.center().x() - w // 2, area.center().y() - h // 2
        # The bottom comes last: the Dock is there.
        spots = [self._goal, *(QRect(x, y, w, h) for x, y in (
            (across, area.top()), (right, area.top()), (area.left(), area.top()), (right, down), (area.left(), down),
            (right, bottom), (area.left(), bottom), (across, bottom)))]
        spot = min(spots, key=lambda s: covered(QRectF(s), near))
        if spot != self._goal:
            up = spot.y() == bottom
            self._refuge = spot.x() + w / 2, spot.y() + (h if up else 0), up
        self._morph.stop()
        self._goal = spot
        self.setGeometry(spot)

    def go_home(self) -> None:
        if self._refuge:
            self._refuge = None
            self._fit()

    # Keyboard

    def _keyboard_after(self, before: PanelState) -> None:
        if (self._state.typing != before.typing
                or (self._state.typing and self._state.draft != before.draft)
                or (before.mode is Mode.CONFIRM and self._state.mode is not Mode.CONFIRM)):
            self._move_keyboard(self._state)

    def _move_keyboard(self, state: PanelState) -> None:
        if not self.isVisible():
            return
        if state.typing:
            self.field.setText(state.draft)
            self.field.end(False)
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

    def _return(self, event) -> None:
        """While the panel has the keyboard. `allow_button` stays off for the first 0.6 s."""
        if not (event.isAutoRepeat() or event.modifiers() & MODIFIERS):
            self.allow_button.click()

    def eventFilter(self, obj, event) -> bool:
        if (obj is not self.field and self._state.mode is Mode.CONFIRM
                and event.type() == QEvent.Type.KeyPress and event.key() in RETURN):
            self._return(event)
            return True
        if (
            obj is self.field
            and event.type() == QEvent.Type.MouseButtonPress
            and self._state.typing
            and self.isVisible()
        ):
            native.take_keyboard(self)
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            asked = self._state.mode is Mode.CONFIRM and not self._state.typing
            (self.stop_clicked if asked else self.close_clicked).emit()
        elif event.key() in RETURN and self._state.mode is Mode.CONFIRM:
            self._return(event)
        else:
            super().keyPressEvent(event)

    def _open_menu(self) -> None:
        if self.menu:
            pos = self.more_button.mapToGlobal(QPoint(0, self.more_button.height() + 4))
            if not native.popup_menu(self.menu, pos):
                self.menu.popup(pos)

    # Window events

    def resizeEvent(self, event) -> None:
        self.content.move((self.width() - self.content.width()) // 2, 0)
        self.pill.move((self.width() - self.pill.width()) // 2, (PILL.height() - self.pill.height()) // 2)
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
            self._refuge = None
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

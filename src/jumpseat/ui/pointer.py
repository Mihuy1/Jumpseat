"""The Assistant pointer that glides across the screen to show where each Action lands. Clicks pass through it."""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from . import native, theme

SIZE = 92  # canvas room for the pointer, orange glow, click ripple and slide/scroll nudges
HOT_X = 32.0
HOT_Y = 32.0

SPAWN_FADE_MS = 80
GLIDE_MIN_MS = 120
GLIDE_MAX_MS = 210
LINGER_MS = 1800
DIM_OPACITY = 0.30
DIM_FADE_MS = 140
TICK_MS = 16

_ACTION_DURATIONS_MS = {
    "click": 420,
    "double_click": 520,
    "type": 950,
    "scroll": 480,
    "slide": 540,
}

# Classic macOS arrow silhouette (~1.35x native size), tip at (0, 0).
_ARROW_POINTS = (
    (0.0, 0.0),
    (0.0, 25.5),
    (6.8, 19.3),
    (11.5, 29.5),
    (16.0, 27.4),
    (11.3, 17.2),
    (20.5, 17.2),
)

_GLOW_LAYERS = (
    (QColor(255, 138, 43, 28), 11.5),
    (QColor(255, 138, 43, 55), 8.2),
    (QColor(255, 122, 24, 215), 5.6),
)
_WHITE_RIM = QColor(255, 255, 255, 250)
_FILL = QColor("#111111")
_ACCENT_LIGHT = QColor("#ff8a2b")
_ACCENT_DEEP = QColor("#d95b00")


def _out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3


def _arrow_polygon() -> QPolygonF:
    return QPolygonF([QPointF(x, y) for x, y in _ARROW_POINTS])


class AssistantPointer(QWidget):
    """Floating, click-through pointer that tracks each highlighted Action."""

    def __init__(self) -> None:
        super().__init__()
        native.prepare(self)
        self.setWindowFlag(Qt.WindowType.WindowTransparentForInput, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.resize(SIZE, SIZE)

        self._pos = QPointF(0.0, 0.0)
        self._glide_from = QPointF(0.0, 0.0)
        self._glide_to = QPointF(0.0, 0.0)
        self._glide_start = 0.0
        self._glide_ms = 0
        self._gliding = False

        self._action = "click"
        self._direction = "down"
        self._pending_action: tuple[str, str] | None = None
        self._action_start = 0.0
        self._action_ms = 0
        self._acting = False

        self._dimmed = False
        self._opacity_from = 0.0
        self._opacity_to = 0.0
        self._opacity_start = 0.0
        self._opacity_ms = 0
        self._fading_opacity = False
        self._hide_on_fade = False

        self._linger = QTimer(self, singleShot=True, interval=LINGER_MS)
        self._linger.timeout.connect(self._begin_fade_out)
        self._tick_timer = QTimer(self, interval=TICK_MS)
        self._tick_timer.timeout.connect(self._tick)

    @property
    def hotspot(self) -> QPointF:
        return QPointF(self._pos)

    @property
    def dimmed(self) -> bool:
        return self._dimmed

    def point_at(self, target: QRectF, action: str = "click", direction: str = "down") -> None:
        """Spawns at the first target, or glides smoothly from the current spot if already visible."""
        kind = action if action in _ACTION_DURATIONS_MS else "click"
        dir_name = direction if direction in ("up", "down", "left", "right") else "down"
        dest = target.center()
        reduced = theme.reduced_motion()

        self._linger.stop()
        self._fading_opacity = False
        self._hide_on_fade = False
        self._dimmed = False
        now = time.monotonic()

        was_visible = self.isVisible() and self.windowOpacity() > 0.05
        if not was_visible:
            self._gliding = False
            self._pending_action = None
            self._place(dest)
            self.setWindowOpacity(1.0 if reduced else 0.0)
            self.show()
            native.float_above(self, click_through=True)
            if not reduced:
                self._animate_opacity(0.0, 1.0, SPAWN_FADE_MS, now, hide_after=False)
            self._start_action(kind, dir_name, now, reduced)
        else:
            if self.windowOpacity() < 0.99 and not reduced:
                self._animate_opacity(self.windowOpacity(), 1.0, SPAWN_FADE_MS, now, hide_after=False)
            else:
                self.setWindowOpacity(1.0)
            dist = math.hypot(dest.x() - self._pos.x(), dest.y() - self._pos.y())
            if reduced or dist < 2.0:
                self._gliding = False
                self._pending_action = None
                self._place(dest)
                self._start_action(kind, dir_name, now, reduced)
            else:
                self._glide_from = QPointF(self._pos)
                self._glide_to = QPointF(dest)
                self._glide_start = now
                self._glide_ms = max(GLIDE_MIN_MS, min(GLIDE_MAX_MS, int(115 + dist * 0.14)))
                self._gliding = True
                self._acting = False
                self._pending_action = (kind, dir_name)

        self._ensure_ticking()
        self.update()

    def set_dimmed(self, dimmed: bool) -> None:
        """Dims while paused or awaiting confirmation, and restores when resuming."""
        if self._dimmed == dimmed:
            return
        self._dimmed = dimmed
        if not self.isVisible() or self._hide_on_fade:
            return
        target = DIM_OPACITY if dimmed else 1.0
        if theme.reduced_motion():
            self._fading_opacity = False
            self.setWindowOpacity(target)
            return
        self._animate_opacity(self.windowOpacity(), target, DIM_FADE_MS, time.monotonic(), hide_after=False)
        self._ensure_ticking()

    def finish(self) -> None:
        """Lingers briefly at the final Action's spot, then fades out."""
        if not self.isVisible() or self._hide_on_fade:
            return
        self._dimmed = False
        self._linger.start()

    def clear(self, *, instant: bool = False) -> None:
        """Stops lingering and fades out immediately (or hides at once when instant / reduced motion)."""
        self._linger.stop()
        self._gliding = False
        self._acting = False
        self._pending_action = None
        self._dimmed = False
        if not self.isVisible():
            self._fading_opacity = False
            self._hide_on_fade = False
            self._tick_timer.stop()
            return
        if instant or theme.reduced_motion():
            self._fading_opacity = False
            self._hide_on_fade = False
            self._tick_timer.stop()
            self.hide()
            return
        self._begin_fade_out()

    def _begin_fade_out(self) -> None:
        self._linger.stop()
        if not self.isVisible():
            return
        if theme.reduced_motion():
            self._fading_opacity = False
            self._hide_on_fade = False
            self._tick_timer.stop()
            self.hide()
            return
        self._animate_opacity(self.windowOpacity(), 0.0, theme.FADE_MS, time.monotonic(), hide_after=True)
        self._ensure_ticking()

    def _animate_opacity(self, start: float, end: float, ms: int, now: float, *, hide_after: bool) -> None:
        self._opacity_from = start
        self._opacity_to = end
        self._opacity_start = now
        self._opacity_ms = max(1, ms)
        self._fading_opacity = True
        self._hide_on_fade = hide_after

    def _start_action(self, kind: str, direction: str, now: float, reduced: bool) -> None:
        self._action = kind
        self._direction = direction
        if reduced:
            self._acting = False
            self._action_ms = 0
            return
        self._action_start = now
        self._action_ms = _ACTION_DURATIONS_MS[kind]
        self._acting = True

    def _place(self, point: QPointF) -> None:
        self._pos = QPointF(point)
        self.move(round(point.x() - HOT_X), round(point.y() - HOT_Y))

    def _ensure_ticking(self) -> None:
        if (self._gliding or self._acting or self._fading_opacity) and not self._tick_timer.isActive():
            self._tick_timer.start()

    def _tick(self) -> None:
        now = time.monotonic()
        dirty = False

        if self._gliding:
            elapsed = (now - self._glide_start) * 1000.0
            if elapsed >= self._glide_ms:
                self._gliding = False
                self._place(self._glide_to)
                if self._pending_action is not None:
                    kind, direction = self._pending_action
                    self._pending_action = None
                    self._start_action(kind, direction, now, False)
            else:
                eased = _out_cubic(elapsed / self._glide_ms)
                x = self._glide_from.x() + (self._glide_to.x() - self._glide_from.x()) * eased
                y = self._glide_from.y() + (self._glide_to.y() - self._glide_from.y()) * eased
                self._place(QPointF(x, y))
            dirty = True

        if self._acting:
            elapsed = (now - self._action_start) * 1000.0
            if elapsed >= self._action_ms:
                self._acting = False
            dirty = True

        if self._fading_opacity:
            elapsed = (now - self._opacity_start) * 1000.0
            if elapsed >= self._opacity_ms:
                self._fading_opacity = False
                self.setWindowOpacity(self._opacity_to)
                if self._hide_on_fade:
                    self._hide_on_fade = False
                    self._acting = False
                    self._gliding = False
                    self.hide()
            else:
                eased = _out_cubic(elapsed / self._opacity_ms)
                opacity = self._opacity_from + (self._opacity_to - self._opacity_from) * eased
                self.setWindowOpacity(opacity)

        if not (self._gliding or self._acting or self._fading_opacity):
            self._tick_timer.stop()
        if dirty:
            self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        elapsed = (time.monotonic() - self._action_start) * 1000.0 if self._acting else -1.0
        scale, dx, dy = self._pointer_transform(elapsed)

        # Ripples and action cues draw behind/around the hotspot before the pointer itself.
        if self._acting:
            self._paint_action_effects(p, elapsed)

        p.save()
        p.translate(HOT_X + dx, HOT_Y + dy)
        p.scale(scale, scale)

        poly = _arrow_polygon()
        p.setBrush(Qt.BrushStyle.NoBrush)
        for color, width in _GLOW_LAYERS:
            p.setPen(QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPolygon(poly)

        p.setPen(QPen(_WHITE_RIM, 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(_FILL)
        p.drawPolygon(poly)
        p.restore()

    def _pointer_transform(self, elapsed: float) -> tuple[float, float, float]:
        if not self._acting or elapsed < 0:
            return 1.0, 0.0, 0.0

        if self._action in ("click", "type"):
            return self._dip_transform(elapsed, 240.0)

        if self._action == "double_click":
            if elapsed < 200.0:
                return self._dip_transform(elapsed, 190.0)
            if elapsed < 420.0:
                return self._dip_transform(elapsed - 200.0, 200.0)
            return 1.0, 0.0, 0.0

        if self._action == "scroll":
            t = min(1.0, elapsed / 460.0)
            nudge = math.sin(t * math.pi) * 7.0
            signs = {"down": (0.0, 1.0), "up": (0.0, -1.0), "right": (1.0, 0.0), "left": (-1.0, 0.0)}
            sx, sy = signs.get(self._direction, (0.0, 1.0))
            return 1.0, sx * nudge, sy * nudge

        if self._action == "slide":
            t = min(1.0, elapsed / 540.0)
            if t < 0.2:
                k = t / 0.2
                return 1.0 - 0.12 * k, 0.0, 1.5 * k
            if t < 0.72:
                k = _out_cubic((t - 0.2) / 0.52)
                return 0.88, 15.0 * k, 1.5
            k = _out_cubic((t - 0.72) / 0.28)
            return 0.88 + 0.12 * k, 15.0 * (1.0 - k), 1.5 * (1.0 - k)

        return 1.0, 0.0, 0.0

    @staticmethod
    def _dip_transform(elapsed: float, duration: float) -> tuple[float, float, float]:
        t = min(1.0, max(0.0, elapsed / duration))
        if t < 0.35:
            k = _out_cubic(t / 0.35)
        else:
            k = 1.0 - _out_cubic((t - 0.35) / 0.65)
        return 1.0 - 0.15 * k, 1.0 * k, 2.0 * k

    def _paint_action_effects(self, p: QPainter, elapsed: float) -> None:
        if self._action == "click":
            self._paint_ripple(p, elapsed, 420.0, _ACCENT_LIGHT)
        elif self._action == "double_click":
            self._paint_ripple(p, elapsed, 380.0, _ACCENT_LIGHT)
            if elapsed >= 140.0:
                self._paint_ripple(p, elapsed - 140.0, 380.0, _ACCENT_DEEP)
        elif self._action == "type":
            self._paint_ripple(p, elapsed, 360.0, _ACCENT_LIGHT)
            if elapsed >= 160.0:
                self._paint_caret(p, elapsed - 160.0)
        elif self._action == "scroll":
            self._paint_scroll_chevrons(p, elapsed)
        elif self._action == "slide":
            self._paint_ripple(p, elapsed, 360.0, _ACCENT_LIGHT)

    def _paint_ripple(self, p: QPainter, elapsed: float, duration: float, base: QColor) -> None:
        if elapsed < 0 or elapsed >= duration:
            return
        t = _out_cubic(elapsed / duration)
        radius = 3.0 + 19.0 * t
        color = QColor(base)
        color.setAlpha(int(235 * (1.0 - t)))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(color, 2.4 - 0.8 * t))
        p.drawEllipse(QPointF(HOT_X, HOT_Y), radius, radius)

    def _paint_caret(self, p: QPainter, elapsed: float) -> None:
        # Soft two-beat pulse of a vertical typing caret right beside the hotspot.
        t = min(1.0, elapsed / 790.0)
        alpha = max(0.0, math.sin(t * math.pi * 2.0) ** 2 * (1.0 - 0.35 * t))
        if alpha <= 0.02:
            return
        color = QColor(_ACCENT_LIGHT)
        color.setAlpha(int(240 * alpha))
        p.setPen(QPen(color, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(HOT_X - 2.0, HOT_Y - 11.0), QPointF(HOT_X - 2.0, HOT_Y + 5.0))

    def _paint_scroll_chevrons(self, p: QPainter, elapsed: float) -> None:
        t = min(1.0, elapsed / 480.0)
        alpha = math.sin(t * math.pi)
        if alpha <= 0.02:
            return
        color = QColor(_ACCENT_LIGHT)
        color.setAlpha(int(235 * alpha))
        p.save()
        p.translate(HOT_X + 18.0, HOT_Y + 20.0)
        angles = {"down": 0.0, "left": 90.0, "up": 180.0, "right": 270.0}
        p.rotate(angles.get(self._direction, 0.0))
        drift = (t - 0.3) * 8.0
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(color, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        for offset in (-3.0, 2.0):
            path = QPainterPath()
            path.moveTo(-4.0, offset + drift)
            path.lineTo(0.0, offset + 4.0 + drift)
            path.lineTo(4.0, offset + drift)
            p.drawPath(path)
        p.restore()

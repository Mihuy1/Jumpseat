"""Colours, sizes and the user's display preferences."""
from __future__ import annotations

import logging
import sys
from dataclasses import dataclass

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QGuiApplication,
    QIcon,
    QLinearGradient,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
)

from ..diagnostics import redacted

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Theme:
    surface: QColor
    raised: QColor  # buttons and the text field
    hover: QColor
    border: QColor
    text: QColor
    muted: QColor  # still at least 4.5:1 on the surface
    accent: QColor
    on_accent: QColor


def _theme(*colors: str) -> Theme:
    return Theme(*(QColor(c) for c in colors))


DARK = _theme("#1d1d1c", "#30302e", "#3b3b38", "#454542", "#f4f3ef", "#aeaca5", "#ff9d47", "#241202")
LIGHT = _theme("#fcfbf9", "#efede8", "#e5e2db", "#d5d2ca", "#1c1b19", "#65625b", "#b84a00", "#ffffff")

FADE_MS = 170
BOLT = QColor("#ffd60a")  # the lightning of an Instant Action, the same in both looks


def current() -> Theme:
    scheme = QGuiApplication.styleHints().colorScheme()
    if scheme == Qt.ColorScheme.Dark:
        return DARK
    if scheme == Qt.ColorScheme.Light:
        return LIGHT
    if sys.platform == "darwin":
        try:
            from AppKit import NSApplication

            appearance = NSApplication.sharedApplication().effectiveAppearance()
            best = appearance.bestMatchFromAppearancesWithNames_(
                ["NSAppearanceNameAqua", "NSAppearanceNameDarkAqua"]
            )
            if best == "NSAppearanceNameDarkAqua":
                return DARK
        except Exception as error:
            log.warning("Asking macOS for its appearance failed: %s", type(error).__name__,
                        exc_info=redacted(error))
    return LIGHT


def palette(t: Theme | None = None) -> QPalette:
    """QPalette harmonized with Jumpseat's warm Light/Dark tokens for native Qt widgets."""
    t = t or current()
    p = QPalette()
    p.setColor(QPalette.ColorRole.Window, t.surface)
    p.setColor(QPalette.ColorRole.WindowText, t.text)
    p.setColor(QPalette.ColorRole.Base, t.surface)
    p.setColor(QPalette.ColorRole.AlternateBase, t.raised)
    p.setColor(QPalette.ColorRole.ToolTipBase, t.raised)
    p.setColor(QPalette.ColorRole.ToolTipText, t.text)
    p.setColor(QPalette.ColorRole.Text, t.text)
    p.setColor(QPalette.ColorRole.Button, t.raised)
    p.setColor(QPalette.ColorRole.ButtonText, t.text)
    p.setColor(QPalette.ColorRole.BrightText, t.on_accent)
    p.setColor(QPalette.ColorRole.Highlight, t.accent)
    p.setColor(QPalette.ColorRole.HighlightedText, t.on_accent)
    p.setColor(QPalette.ColorRole.Link, t.accent)
    p.setColor(QPalette.ColorRole.Mid, t.border)
    p.setColor(QPalette.ColorRole.Dark, t.border)
    p.setColor(QPalette.ColorRole.PlaceholderText, t.muted)
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, t.muted)
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, t.muted)
    p.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, t.muted)
    return p


def use_switch_qss(t: Theme) -> str:
    return (
        f"QFrame#useSwitch {{ background: {css(t.raised)};"
        f" border: 1px solid {css(t.border)}; border-radius: 9px; }}"
        f"QPushButton#useSegBtn {{ background: transparent; color: {css(t.muted)};"
        f" border: 0; border-radius: 6px; padding: 5px 12px; font-size: 12.5px;"
        f" font-weight: 500; }}"
        f"QPushButton#useSegBtn:checked {{ background: {css(t.surface)};"
        f" color: {css(t.text)}; border: 1px solid {css(t.border)}; }}"
    )


def scrollbar_qss(t: Theme | None = None) -> str:
    """Subtle macOS-style thin scrollbar matching Jumpseat's Light/Dark theme."""
    t = t or current()
    return (
        f"QScrollBar:vertical {{ background: transparent; width: 10px; margin: 4px 2px 4px 0; }}"
        f"QScrollBar::handle:vertical {{ background: {css(t.border)}; border-radius: 4px;"
        f" min-height: 28px; }}"
        f"QScrollBar::handle:vertical:hover {{ background: {css(t.muted)}; }}"
        f"QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,"
        f" QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{"
        f" background: transparent; height: 0px; border: 0; }}"
    )


def _render_app_icon_pixmap(size: int) -> QPixmap:
    """Renders the temporary Jumpseat macOS squircle app icon at `size`x`size` pixels."""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    # Apple HIG macOS icon visual margin (~8.5% inset) with warm espresso squircle.
    margin = size * 0.085
    rect = QRectF(margin, margin, size - 2 * margin, size - 2 * margin)
    radius = rect.width() * 0.225

    bg = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    bg.setColorAt(0.0, QColor("#2e2c2a"))
    bg.setColorAt(1.0, QColor("#181716"))
    p.setPen(QPen(QColor(255, 244, 232, 34), max(1.0, size * 0.014)))
    p.setBrush(bg)
    p.drawRoundedRect(rect, radius, radius)

    # Signature 5-bar Jumpseat sound wave in warm luminous orange.
    wave_grad = QLinearGradient(
        QPointF(size * 0.5, rect.top() + rect.height() * 0.22),
        QPointF(size * 0.5, rect.bottom() - rect.height() * 0.22),
    )
    wave_grad.setColorAt(0.0, QColor("#ffad5c"))
    wave_grad.setColorAt(1.0, QColor("#d95b00"))

    stroke = max(1.5, rect.width() * 0.085)
    p.setPen(QPen(wave_grad, stroke, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    cx = rect.center().x()
    cy = rect.center().y()
    step = rect.width() * 0.145
    heights = (0.08, 0.21, 0.31, 0.16, 0.08)
    for idx, frac in enumerate(heights):
        x = cx + (idx - 2) * step
        half = rect.height() * frac
        p.drawLine(QPointF(x, cy - half), QPointF(x, cy + half))

    p.end()
    return pixmap


def app_icon() -> QIcon:
    """Multi-resolution Jumpseat app icon for Qt windows and the macOS Dock."""
    icon = QIcon()
    for size in (16, 32, 64, 128, 256, 512):
        icon.addPixmap(_render_app_icon_pixmap(size))
    return icon


def app_icon_png(size: int = 512) -> bytes:
    """PNG-encoded Jumpseat app icon bytes for macOS NSApplication.setApplicationIconImage_."""
    pixmap = _render_app_icon_pixmap(size)
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    pixmap.save(buf, "PNG")
    return bytes(buf.data())


def font(size: float = 13, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    f = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont)
    f.setPointSizeF(size if sys.platform == "darwin" else size * 0.75)
    f.setWeight(weight)
    return f


def reduced_motion() -> bool:
    if sys.platform != "darwin":
        return False
    from AppKit import NSWorkspace

    return bool(NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceMotion())


def css(color: QColor) -> str:
    return color.name()

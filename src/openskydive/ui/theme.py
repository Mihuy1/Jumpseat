"""Colours, sizes and the user's display preferences."""
from __future__ import annotations

import sys
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication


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


def current() -> Theme:
    dark = QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    return DARK if dark else LIGHT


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

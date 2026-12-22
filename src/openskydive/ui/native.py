"""Window behaviour Qt can't express: a macOS panel that never activates our app.

Every function is a no-op on other platforms and on Qt's offscreen platform.
"""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

FLAGS = (
    Qt.WindowType.Tool
    | Qt.WindowType.FramelessWindowHint
    | Qt.WindowType.WindowStaysOnTopHint
    | Qt.WindowType.WindowDoesNotAcceptFocus
)
NONACTIVATING = 1 << 7
STARTUP_MS = 400
STATUS_LEVEL = 25  # above normal and floating windows, below the screen saver
ALL_SPACES = (1 << 0) | (1 << 4) | (1 << 8)  # every space, stationary, over full screen apps


def before_app() -> None:
    """Must run before QApplication exists, or Qt gives us a Dock icon and takes focus."""
    os.environ["QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM"] = "1"
    if sys.platform == "darwin":
        from AppKit import NSApplication

        NSApplication.sharedApplication().setActivationPolicy_(1)  # accessory


def after_app() -> None:
    """Right after QApplication exists. Qt activates the app once its event loop starts, whatever
    the policy was before, so activation is forbidden until that moment has passed."""
    if sys.platform != "darwin" or QGuiApplication.platformName() != "cocoa":
        return
    from AppKit import NSApplication

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(2)  # prohibited
    QTimer.singleShot(STARTUP_MS, lambda: app.setActivationPolicy_(1))


def _window(widget: QWidget):
    if sys.platform != "darwin" or QGuiApplication.platformName() != "cocoa":
        return None
    import objc

    return objc.objc_object(c_void_p=int(widget.winId())).window()


def prepare(widget: QWidget) -> None:
    widget.setWindowFlags(FLAGS)
    widget.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    widget.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)


def float_above(widget: QWidget, *, click_through: bool = False) -> None:
    """Call after show() and after any flag change: Qt resets these when it touches the window."""
    window = _window(widget)
    if window is None:
        return
    window.setStyleMask_(window.styleMask() | NONACTIVATING)
    window.setLevel_(STATUS_LEVEL)
    window.setHidesOnDeactivate_(False)
    window.setCollectionBehavior_(ALL_SPACES)
    window.setIgnoresMouseEvents_(click_through)
    window.setHasShadow_(not click_through)


def refresh_shadow(widget: QWidget) -> None:
    window = _window(widget)
    if window is not None:
        window.invalidateShadow()


def take_keyboard(widget: QWidget) -> None:
    """Typing goes to our panel while the user's app stays the active one."""
    widget.windowHandle().setFlag(Qt.WindowType.WindowDoesNotAcceptFocus, False)
    float_above(widget)
    window = _window(widget)
    if window is not None:
        window.makeKeyWindow()
    else:
        widget.activateWindow()


def give_back_keyboard(widget: QWidget) -> None:
    """Must have taken effect before the agent types, or its keys would land in our panel."""
    widget.windowHandle().setFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)
    float_above(widget)
    window = _window(widget)
    if window is not None and window.isKeyWindow():
        # Leaving the screen is what makes macOS hand the keyboard back to the active app.
        window.orderOut_(None)
        window.orderFrontRegardless()


def has_keyboard(widget: QWidget) -> bool:
    window = _window(widget)
    return bool(window is not None and window.isKeyWindow())

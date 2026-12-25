"""Window behaviour Qt can't express: a macOS panel that never activates our app.

Every function is a no-op on other platforms and on Qt's offscreen platform.
"""
from __future__ import annotations

import os
import subprocess
import sys
from contextlib import suppress
from pathlib import Path
from weakref import WeakSet

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QScreen
from PySide6.QtWidgets import QWidget

FLAGS = (
    Qt.WindowType.Tool
    | Qt.WindowType.FramelessWindowHint
    | Qt.WindowType.WindowStaysOnTopHint
    | Qt.WindowType.WindowDoesNotAcceptFocus
)
NONACTIVATING = 1 << 7
RESIZABLE = 1 << 3
STARTUP_MS = 400
STATUS_LEVEL = 25  # above normal and floating windows, below the screen saver
ALL_SPACES = (1 << 0) | (1 << 4) | (1 << 8)  # every space, stationary, over full screen apps


APP_NAME = "OpenSkydive"


def _set_bundle_identity() -> None:
    """Sets macOS bundle/process name so Dock, App Switcher, and menu bar show OpenSkydive."""
    if sys.platform != "darwin":
        return
    with suppress(Exception):
        from Foundation import NSBundle, NSProcessInfo

        info = NSBundle.mainBundle().infoDictionary()
        if info is not None:
            info["CFBundleName"] = APP_NAME
            info["CFBundleDisplayName"] = APP_NAME
        proc = NSProcessInfo.processInfo()
        if proc.respondsToSelector_("setProcessName:"):
            proc.setProcessName_(APP_NAME)


def apply_app_identity(icon_png: bytes | None = None) -> None:
    """Applies OpenSkydive app name, main menu title, and Dock icon on macOS Cocoa."""
    if sys.platform != "darwin" or QGuiApplication.platformName() != "cocoa":
        return
    _set_bundle_identity()
    with suppress(Exception):
        from AppKit import NSApplication, NSImage
        from Foundation import NSData

        ns_app = NSApplication.sharedApplication()
        if icon_png is None:
            from . import theme

            icon_png = theme.app_icon_png(512)
        if icon_png and hasattr(ns_app, "setApplicationIconImage_"):
            data = NSData.dataWithBytes_length_(icon_png, len(icon_png))
            image = NSImage.alloc().initWithData_(data)
            if image is not None:
                ns_app.setApplicationIconImage_(image)
        main_menu = ns_app.mainMenu() if hasattr(ns_app, "mainMenu") else None
        if main_menu is not None and main_menu.numberOfItems() > 0:
            app_item = main_menu.itemAtIndex_(0)
            app_item.setTitle_(APP_NAME)
            submenu = app_item.submenu()
            if submenu is not None:
                submenu.setTitle_(APP_NAME)
                for idx in range(submenu.numberOfItems()):
                    item = submenu.itemAtIndex_(idx)
                    title = str(item.title() or "")
                    if "Python" in title:
                        item.setTitle_(title.replace("Python", APP_NAME))


def before_app() -> None:
    """Must run before QApplication exists, or Qt gives us a Dock icon and takes focus."""
    os.environ["QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM"] = "1"
    if sys.platform == "darwin":
        _set_bundle_identity()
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
    apply_app_identity()

    def finish_startup() -> None:
        if not _INTERACTIVE:
            app.setActivationPolicy_(1)

    QTimer.singleShot(STARTUP_MS, finish_startup)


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


def float_above(widget: QWidget, *, click_through: bool = False, below: bool = False) -> None:
    """Call after show() and after any flag change: Qt resets these when it touches the window. `below`: under our
    other windows."""
    window = _window(widget)
    if window is None:
        return
    # Qt makes every window resizable, and macOS keeps clicks near the edge of such a window for itself: on the
    # small x that was all of it.
    window.setStyleMask_((window.styleMask() | NONACTIVATING) & ~RESIZABLE)
    # Set after the window was made, that style doesn't reach the window server, and a click would bring our app to
    # the front. Only this private method tells it.
    if window.respondsToSelector_("_setPreventsActivation:"):
        window._setPreventsActivation_(True)
    window.setLevel_(STATUS_LEVEL - below)
    window.setHidesOnDeactivate_(False)
    window.setCollectionBehavior_(ALL_SPACES)
    window.setIgnoresMouseEvents_(click_through)
    window.setHasShadow_(not click_through)


def usable(screen: QScreen) -> QRect:
    """Without the menu bar and the Dock, and below the notch, also while the menu bar is hidden."""
    area = screen.availableGeometry()
    if sys.platform == "darwin" and QGuiApplication.platformName() == "cocoa":
        from AppKit import NSScreen

        whole = screen.geometry()
        for s in NSScreen.screens():
            frame = s.frame()
            if (frame.origin.x, frame.size.width) == (whole.x(), whole.width()):
                area.setTop(max(area.top(), whole.top() + round(s.safeAreaInsets().top)))
    return area


PRIVACY_PANES = {
    "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
    "screen": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
    "microphone": "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
    "privacy": "x-apple.systempreferences:com.apple.preference.security?Privacy",
}


def open_text(path: Path) -> None:
    """In the user's text editor."""
    subprocess.Popen(["open", "-t", str(path)])


def open_folder(path: Path) -> None:
    """In Finder (creating the folder if it does not exist yet)."""
    path.mkdir(parents=True, exist_ok=True)
    subprocess.Popen(["open", str(path)])


def open_system_settings(pane: str = "privacy") -> None:
    """Opens the matching macOS System Settings › Privacy & Security pane."""
    if sys.platform != "darwin":
        return
    url = PRIVACY_PANES.get(pane, PRIVACY_PANES["privacy"])
    subprocess.Popen(["open", url])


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
        # The window was shown while it refused the keyboard, so macOS left Qt's view out: the keys would stop at the
        # window until a click on the view.
        window.makeFirstResponder_(window.contentView())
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


_INTERACTIVE: WeakSet[QWidget] = WeakSet()


def show_interactive(widget: QWidget) -> None:
    """Opens a normal interactive window (Settings or Onboarding) with full keyboard focus."""
    _INTERACTIVE.add(widget)
    if widget.isMinimized():  # show() would leave it in the Dock
        widget.setWindowState(widget.windowState() & ~Qt.WindowState.WindowMinimized)
    if sys.platform == "darwin" and QGuiApplication.platformName() == "cocoa":
        from AppKit import NSApplication

        app = NSApplication.sharedApplication()
        app.setActivationPolicy_(0)  # regular while a normal window is open
        apply_app_identity()
        widget.show()
        widget.raise_()
        widget.activateWindow()
        app.activateIgnoringOtherApps_(True)
        window = _window(widget)
        if window is not None:
            window.makeKeyAndOrderFront_(None)
        QTimer.singleShot(0, apply_app_identity)
        return
    widget.show()
    widget.raise_()
    widget.activateWindow()


def leave_interactive(widget: QWidget) -> None:
    """Returns macOS to accessory background mode when the last interactive window closes."""
    _INTERACTIVE.discard(widget)
    if any(w.isVisible() for w in list(_INTERACTIVE)):
        return
    if sys.platform == "darwin" and QGuiApplication.platformName() == "cocoa":
        from AppKit import NSApplication

        NSApplication.sharedApplication().setActivationPolicy_(1)  # accessory

"""Window behaviour Qt can't express: a macOS panel that never activates our app.

On other platforms and on Qt's offscreen platform the panel functions do nothing special: only plain Qt is left.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
from pathlib import Path
from weakref import WeakSet

from PySide6.QtCore import QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QIcon, QKeySequence, QScreen
from PySide6.QtWidgets import QMenu, QWidget

from ..diagnostics import redacted

log = logging.getLogger(__name__)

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


APP_NAME = "Jumpseat"


def _set_bundle_identity() -> None:
    """Sets macOS bundle/process name so Dock, App Switcher, and menu bar show Jumpseat."""
    if sys.platform != "darwin":
        return
    try:
        from Foundation import NSBundle, NSProcessInfo

        info = NSBundle.mainBundle().infoDictionary()
        if info is not None:
            info["CFBundleName"] = APP_NAME
            info["CFBundleDisplayName"] = APP_NAME
        proc = NSProcessInfo.processInfo()
        if proc.respondsToSelector_("setProcessName:"):
            proc.setProcessName_(APP_NAME)
    except Exception as error:  # only looks: the app works without it
        log.warning("Naming the app for macOS failed: %s", type(error).__name__,
                    exc_info=redacted(error))


def apply_app_identity(icon_png: bytes | None = None) -> None:
    """Applies Jumpseat app name, main menu title, and Dock icon on macOS Cocoa."""
    if sys.platform != "darwin" or QGuiApplication.platformName() != "cocoa":
        return
    _set_bundle_identity()
    try:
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
    except Exception as error:  # only looks: the app works without it
        log.warning("Setting the app's icon and menu name failed: %s", type(error).__name__,
                    exc_info=redacted(error))


def before_app() -> None:
    """Must run before QApplication exists, or Qt gives us a Dock icon and takes focus."""
    os.environ["QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM"] = "1"
    if sys.platform == "darwin":
        _set_bundle_identity()
        from AppKit import NSApplication

        NSApplication.sharedApplication().setActivationPolicy_(1)  # accessory


def _to_background(app) -> None:
    """For when no normal window is open. Without the private method that `float_above` needs, our app may never become
    the active one: then too a click on the panel leaves the user's app in front."""
    from AppKit import NSPanel

    app.setActivationPolicy_(1)  # accessory
    if not NSPanel.instancesRespondToSelector_("_setPreventsActivation:"):
        app.setActivationPolicy_(2)  # prohibited. Straight from regular, macOS would hide our app, panel and all.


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
            _to_background(app)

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
    # the front. Only this private method tells it. `_to_background` covers for it if it is ever gone.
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
    """Puts our app in the background again when the last interactive window closes."""
    _INTERACTIVE.discard(widget)
    if any(w.isVisible() for w in list(_INTERACTIVE)):
        return
    if sys.platform == "darwin" and QGuiApplication.platformName() == "cocoa":
        from AppKit import NSApplication

        _to_background(NSApplication.sharedApplication())


_MNEMONIC_RE = re.compile(r"&(.)")
_MENU_TARGET_CLASS = None


def _unescape_menu_text(text: str) -> str:
    return _MNEMONIC_RE.sub(r"\1", text)


def _menu_target_class():
    global _MENU_TARGET_CLASS
    if _MENU_TARGET_CLASS is None:
        import objc
        from Foundation import NSObject

        class _JumpseatMenuTarget(NSObject):
            def init(self):
                obj = objc.super(_JumpseatMenuTarget, self).init()
                if obj is not None:
                    obj.actions = {}
                    obj.chosen = None
                return obj

            def invoke_(self, sender):
                self.chosen = self.actions.get(int(sender.tag()))

        _MENU_TARGET_CLASS = _JumpseatMenuTarget
    return _MENU_TARGET_CLASS


def _ns_image_from_qicon(icon: QIcon):
    if icon.isNull():
        return None
    from AppKit import NSImage, NSSize
    from Foundation import NSData
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize

    pixmap = icon.pixmap(QSize(14, 14), 2.0)
    if pixmap.isNull():
        return None
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    if not pixmap.save(buf, "PNG"):
        return None
    raw = bytes(data)
    ns_data = NSData.dataWithBytes_length_(raw, len(raw))
    image = NSImage.alloc().initWithData_(ns_data)
    if image is None:
        return None
    dpr = pixmap.devicePixelRatio() or 1.0
    image.setSize_(NSSize(pixmap.width() / dpr, pixmap.height() / dpr))
    image.setTemplate_(icon.isMask())
    return image


def _ns_shortcut(shortcut: QKeySequence) -> tuple[str, int]:
    if shortcut.isEmpty():
        return "", 0
    from AppKit import (
        NSEventModifierFlagCommand,
        NSEventModifierFlagControl,
        NSEventModifierFlagOption,
        NSEventModifierFlagShift,
    )

    combo = shortcut[0]
    key_text = QKeySequence(combo.key()).toString()
    if len(key_text) != 1:
        return "", 0
    mods = combo.keyboardModifiers()
    mask = 0
    if mods & Qt.KeyboardModifier.ControlModifier:
        mask |= NSEventModifierFlagCommand
    if mods & Qt.KeyboardModifier.AltModifier:
        mask |= NSEventModifierFlagOption
    if mods & Qt.KeyboardModifier.ShiftModifier:
        mask |= NSEventModifierFlagShift
    if mods & Qt.KeyboardModifier.MetaModifier:
        mask |= NSEventModifierFlagControl
    return key_text.lower(), mask


def _build_ns_menu(qmenu: QMenu, target, shown: list[QMenu] | None = None):
    from AppKit import NSControlStateValueOn, NSMenu, NSMenuItem

    qmenu.aboutToShow.emit()
    if shown is not None:
        shown.append(qmenu)
    ns_menu = NSMenu.alloc().initWithTitle_(_unescape_menu_text(qmenu.title()))
    ns_menu.setAutoenablesItems_(False)

    pending_separator = False
    has_items = False

    for action in qmenu.actions():
        if not action.isVisible():
            continue
        if action.isSeparator():
            if has_items:
                pending_separator = True
            continue

        if pending_separator:
            ns_menu.addItem_(NSMenuItem.separatorItem())
            pending_separator = False

        title = _unescape_menu_text(action.text())
        key_equiv, mod_mask = _ns_shortcut(action.shortcut())
        item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, None, key_equiv)
        if key_equiv:
            item.setKeyEquivalentModifierMask_(mod_mask)
        item.setEnabled_(action.isEnabled())

        if action.isCheckable() and action.isChecked():
            item.setState_(NSControlStateValueOn)

        ns_image = _ns_image_from_qicon(action.icon())
        if ns_image is not None:
            item.setImage_(ns_image)

        submenu = action.menu()
        if submenu is not None:
            item.setSubmenu_(_build_ns_menu(submenu, target, shown))
        elif action.isEnabled():
            tag = len(target.actions) + 1
            target.actions[tag] = action
            item.setTag_(tag)
            item.setTarget_(target)
            item.setAction_(b"invoke:")

        ns_menu.addItem_(item)
        has_items = True

    return ns_menu


def popup_menu(menu: QMenu, global_pos: QPoint) -> bool:
    """Shows a QMenu as a native macOS NSMenu at global_pos. Returns False off Cocoa."""
    if sys.platform != "darwin" or QGuiApplication.platformName() != "cocoa":
        return False
    from AppKit import NSPoint, NSScreen
    from shiboken6 import isValid

    screens = NSScreen.screens()
    if not screens:
        return False
    primary_height = float(screens[0].frame().size.height)
    location = NSPoint(float(global_pos.x()), primary_height - float(global_pos.y()))

    target = _menu_target_class().alloc().init()
    shown: list[QMenu] = []
    ns_menu = _build_ns_menu(menu, target, shown)
    if ns_menu.numberOfItems() > 0:
        ns_menu.popUpMenuPositioningItem_atLocation_inView_(None, location, None)
    for opened in reversed(shown):
        if isValid(opened):
            opened.aboutToHide.emit()
    if target.chosen is not None and isValid(target.chosen):
        target.chosen.trigger()
    return True

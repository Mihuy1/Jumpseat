"""A native test window for scrolling that never comes to the front: no Dock icon, never active, a window that can't take the
keyboard, ordered behind other windows. Usage: native_window.py LAYOUT [SECONDS]

Layouts: "main" a narrow list beside a wide text; "twin" two lists of the same size under a caption; "sheet" the same as main with a dialog in
front that has a list of its own; "flash" an empty window that quits after SECONDS, to check that nothing came to the front.

It prints what it shows, about every 0.1 s: `POS name above room` for each part, in points, the truth the eval checks against.
Commands on stdin: `wheel X Y DY` scrolls the part under that point by DY points, as a pretended wheel; `hang S` blocks the app
for S seconds, as a slow app does; `quit`."""
from __future__ import annotations

import sys
import threading
import time

import objc
from AppKit import (
    NSApplication,
    NSBackingStoreBuffered,
    NSButton,
    NSMakeRect,
    NSObject,
    NSScreen,
    NSScrollView,
    NSTableColumn,
    NSTableView,
    NSTextField,
    NSTextView,
    NSWindow,
)
from PyObjCTools import AppHelper

PROHIBITED = 2  # no Dock icon, never active
STANDARD = 1 | 2 | 4 | 8  # titled, closable, small, resizable: a standard window to accessibility


class Window(NSWindow):
    def canBecomeKeyWindow(self):
        return False


class Rows(NSObject):
    def initWithCount_name_(self, count, name):
        self = objc.super(Rows, self).init()  # noqa: PLW0642 - how Objective-C initialisers work
        self.count, self.name = count, name
        return self

    def numberOfRowsInTableView_(self, table):
        return self.count

    def tableView_objectValueForTableColumn_row_(self, table, column, row):
        return f"{self.name} {row + 1}"


parts: dict[str, NSScrollView] = {}
keep: list = []  # Objective-C objects that must live as long as the window


def scroller(view, name, frame):
    s = NSScrollView.alloc().initWithFrame_(frame)
    s.setHasVerticalScroller_(True)
    s.setAutohidesScrollers_(False)
    view.addSubview_(s)
    parts[name] = s
    return s


def table(view, name, frame, rows):
    s = scroller(view, name, frame)
    t = NSTableView.alloc().initWithFrame_(NSMakeRect(0, 0, frame.size.width - 20, frame.size.height))
    c = NSTableColumn.alloc().initWithIdentifier_("a")
    c.setWidth_(frame.size.width - 30)
    c.headerCell().setStringValue_(name)
    t.addTableColumn_(c)
    source = Rows.alloc().initWithCount_name_(rows, name.capitalize())
    keep.append(source)
    t.setDataSource_(source)
    s.setDocumentView_(t)


def text(view, name, frame, lines):
    s = scroller(view, name, frame)
    t = NSTextView.alloc().initWithFrame_(NSMakeRect(0, 0, frame.size.width - 20, frame.size.height))
    t.setString_("\n".join(f"Line {i + 1} of the long text, which goes on for a while" for i in range(lines)))
    t.setEditable_(False)
    s.setDocumentView_(t)


def window_(rect, title):
    p = Window.alloc().initWithContentRect_styleMask_backing_defer_(rect, STANDARD, NSBackingStoreBuffered, False)
    p.setTitle_(title)
    p.setReleasedWhenClosed_(False)
    return p


def build(layout):
    screen = NSScreen.mainScreen().visibleFrame()
    rect = NSMakeRect(screen.origin.x + 60, screen.origin.y + 60, 900, 560)
    window = window_(rect, "Scroll test")
    view = window.contentView()
    if layout == "twin":
        table(view, "left", NSMakeRect(0, 0, 450, 500), 400)
        table(view, "right", NSMakeRect(450, 0, 450, 500), 400)
        caption = NSTextField.labelWithString_("Two lists of the same size side by side, and this caption above both of them, "
                                               "which is the longest text in the window")
        caption.setFrame_(NSMakeRect(10, 510, 880, 40))
        view.addSubview_(caption)
    elif layout in ("main", "sheet"):
        table(view, "sidebar", NSMakeRect(0, 0, 200, 560), 300)
        text(view, "text", NSMakeRect(200, 0, 700, 560), 1000)
    keep.append(window)
    window.orderBack_(None)
    if layout == "sheet":
        sheet = window_(NSMakeRect(0, 0, 420, 300), "Choose")
        table(sheet.contentView(), "choices", NSMakeRect(10, 50, 400, 240), 200)
        button = NSButton.buttonWithTitle_target_action_("Close", None, None)
        button.setFrame_(NSMakeRect(310, 10, 100, 30))
        sheet.contentView().addSubview_(button)
        keep.append(sheet)
        window.beginSheet_completionHandler_(sheet, None)


def tell():
    for name, s in parts.items():
        above = s.contentView().bounds().origin.y
        room = s.documentView().frame().size.height - s.contentView().bounds().size.height
        print(f"POS {name} {above:.1f} {room:.1f}", flush=True)
    AppHelper.callLater(0.1, tell)


def wheel(x, y, dy):
    """The part under a point on the screen, as accessibility counts it: from the top left of the main screen."""
    height = NSScreen.screens()[0].frame().size.height
    for s in parts.values():
        frame = s.window().convertRectToScreen_(s.convertRect_toView_(s.bounds(), None))
        top = height - frame.origin.y - frame.size.height
        if frame.origin.x <= x <= frame.origin.x + frame.size.width and top <= y <= top + frame.size.height:
            clip = s.contentView()
            room = s.documentView().frame().size.height - clip.bounds().size.height
            to = min(max(clip.bounds().origin.y + dy, 0), max(room, 0))
            clip.scrollToPoint_((clip.bounds().origin.x, to))
            s.reflectScrolledClipView_(clip)
            print(f"WHEEL {dy:.0f}", flush=True)
            return
    print("WHEEL missed", flush=True)


def listen():
    for line in sys.stdin:
        words = line.split()
        if not words:
            continue
        if words[0] == "wheel":
            AppHelper.callAfter(wheel, *map(float, words[1:4]))
        elif words[0] == "hang":
            AppHelper.callAfter(time.sleep, float(words[1]))
        elif words[0] == "quit":
            break
    AppHelper.callAfter(AppHelper.stopEventLoop)


def main():
    layout = sys.argv[1]
    seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 120.0  # never left running for long
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(PROHIBITED)
    app.finishLaunching()  # without it accessibility sees no windows; it does not activate an app that may not be active
    build(layout)
    print("READY", flush=True)
    AppHelper.callLater(0.2, tell)
    AppHelper.callLater(seconds, AppHelper.stopEventLoop)
    threading.Thread(target=listen, daemon=True).start()
    AppHelper.runConsoleEventLoop(installInterrupt=True)


if __name__ == "__main__":
    main()

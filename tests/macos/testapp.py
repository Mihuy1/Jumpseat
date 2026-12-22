"""A small AppKit app for the live tests. Usage: testapp.py STATE.json

Everything that happens in it is written to the JSON file, so tests can check what the app itself
noticed rather than what accessibility claims.
"""
from __future__ import annotations

import json
import os
import sys

import objc
from AppKit import (
    NSAlert,
    NSApplication,
    NSButton,
    NSColor,
    NSFont,
    NSMakeRect,
    NSMenu,
    NSMenuItem,
    NSMutableIndexSet,
    NSObject,
    NSPopover,
    NSPopUpButton,
    NSScreen,
    NSScrollView,
    NSSecureTextField,
    NSSlider,
    NSTableColumn,
    NSTableView,
    NSTextField,
    NSTextView,
    NSTimer,
    NSView,
    NSViewController,
    NSWindow,
)

WIDTH, HEIGHT = 620, 690
PEOPLE = ["Tom", "Anna", "Omar", "Lea", "Noa", "Ben", "Mia", "Sam", "Ida", "Max"]


class State:
    def __init__(self, path: str) -> None:
        self.path = path
        self.data = {"pid": os.getpid(), "log": [], "ready": False}

    def set(self, **changes) -> None:
        self.data.update(changes)
        with open(self.path + ".tmp", "w") as f:
            json.dump(self.data, f)
        os.replace(self.path + ".tmp", self.path)

    def log(self, what: str) -> None:
        self.set(log=[*self.data["log"], what])


class Flipped(NSView):
    def isFlipped(self):
        return True


class App(NSObject):
    def initWithState_(self, state):
        self = objc.super(App, self).init()  # noqa: PLW0642 - how Objective-C initialisers work
        self.state = state
        self.rows = [f"Invoice {PEOPLE[i % 10]} {i + 1}" for i in range(40)]
        self.letters = [f"Letter {PEOPLE[i % 10]} {i + 1}" for i in range(20)]
        self.popover = None
        return self

    # --- window ---

    @objc.python_method
    def button(self, title, x, y, w=120, action=b"pressed:"):
        b = NSButton.buttonWithTitle_target_action_(title, self, action)
        b.setFrame_(NSMakeRect(x, y, w, 28))
        self.view.addSubview_(b)
        return b

    @objc.python_method
    def add(self, view, x, y, w, h):
        view.setFrame_(NSMakeRect(x, y, w, h))
        self.view.addSubview_(view)
        return view

    @objc.python_method
    def build(self):
        top = NSScreen.screens()[0].frame().size.height
        self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(15, top - 60 - HEIGHT, WIDTH, HEIGHT), 1 | 2 | 4, 2, False
        )
        self.window.setTitle_("Paperwork Testbed")
        self.view = Flipped.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH, HEIGHT))
        self.window.setContentView_(self.view)

        self.button("Save", 15, 10)
        self.button("Unavailable", 145, 10).setEnabled_(False)
        self.button("Show sheet", 275, 10, action=b"sheet:")
        self.button("Blocking alert", 405, 10, action=b"alert:")
        icon = self.button("", 535, 10, 40)
        icon.setAccessibilityLabel_("Compose")

        self.add(NSTextField.labelWithString_("Subject:"), 15, 52, 70, 20)
        self.subject = self.add(NSTextField.alloc().init(), 90, 48, 200, 24)
        self.subject.setDelegate_(self)
        self.search = self.add(NSTextField.alloc().init(), 310, 48, 200, 24)
        self.search.setPlaceholderString_("Find people")
        self.search.setDelegate_(self)
        self.add(NSTextField.labelWithString_("Password:"), 15, 84, 70, 20)
        self.secret = self.add(NSSecureTextField.alloc().init(), 90, 80, 200, 24)
        self.secret.setStringValue_("hunter2")

        check = NSButton.checkboxWithTitle_target_action_("Dark mode", self, b"toggled:")
        self.add(check, 310, 80, 120, 24)
        self.add(NSTextField.labelWithString_("Colour:"), 15, 116, 70, 20)
        self.popup = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(0, 0, 1, 1), False)
        self.popup.addItemsWithTitles_(["Red", "Green", "Blue"])
        self.popup.setTarget_(self)
        self.popup.setAction_(b"picked:")
        self.add(self.popup, 90, 112, 200, 26)
        self.add(NSTextField.labelWithString_("Volume:"), 310, 116, 60, 20)
        slider = NSSlider.sliderWithValue_minValue_maxValue_target_action_(
            30, 0, 100, self, b"slid:"
        )
        self.add(slider, 375, 112, 135, 24)
        self.button("Show popover", 15, 146, action=b"showPopover:")
        self.button("Shuffle rows", 145, 146, action=b"shuffle:")
        self.status = self.add(NSTextField.labelWithString_("Status: idle"), 290, 150, 280, 20)

        self.table = NSTableView.alloc().initWithFrame_(NSMakeRect(0, 0, 570, 200))
        for name, width in (("Item", 380), ("Action", 150)):
            column = NSTableColumn.alloc().initWithIdentifier_(name)
            column.setWidth_(width)
            column.headerCell().setStringValue_(name)
            self.table.addTableColumn_(column)
        self.table.setRowHeight_(28)
        self.table.setDataSource_(self)
        self.table.setDelegate_(self)
        scroll = NSScrollView.alloc().init()
        scroll.setDocumentView_(self.table)
        scroll.setHasVerticalScroller_(True)
        self.add(scroll, 15, 185, 590, 220)
        self.scroll = scroll

        self.add(NSTextField.labelWithString_("Notes:"), 15, 412, 70, 18)
        notes = NSScrollView.alloc().init()
        self.add(notes, 15, 432, 590, 110)
        self.notes = NSTextView.alloc().initWithFrame_(NSMakeRect(0, 0, 580, 110))
        self.notes.setFont_(NSFont.systemFontOfSize_(13))
        self.notes.setBackgroundColor_(NSColor.textBackgroundColor())
        self.notes.setDelegate_(self)
        for turn_off in (
            self.notes.setAutomaticSpellingCorrectionEnabled_,
            self.notes.setAutomaticTextCompletionEnabled_,
            self.notes.setAutomaticQuoteSubstitutionEnabled_,
        ):
            turn_off(False)
        notes.setDocumentView_(self.notes)
        self.build_letters()
        self.window.makeKeyAndOrderFront_(None)
        self.window.makeFirstResponder_(None)

    @objc.python_method
    def build_letters(self):
        """A list in which several rows can be selected, most of them out of view, and a button
        that acts on the selection."""
        self.button("Select two", 15, 550, action=b"selectTwo:")
        self.button("Remove", 145, 550, action=b"removeLetters:")
        self.letter_table = NSTableView.alloc().initWithFrame_(NSMakeRect(0, 0, 570, 90))
        column = NSTableColumn.alloc().initWithIdentifier_("Letter")
        column.setWidth_(540)
        self.letter_table.addTableColumn_(column)
        self.letter_table.setHeaderView_(None)
        self.letter_table.setRowHeight_(24)
        self.letter_table.setAllowsMultipleSelection_(True)
        self.letter_table.setDataSource_(self)
        self.letter_table.setDelegate_(self)
        scroll = NSScrollView.alloc().init()
        scroll.setDocumentView_(self.letter_table)
        scroll.setHasVerticalScroller_(True)
        self.add(scroll, 15, 584, 590, 90)

    @objc.python_method
    def build_menu(self, app):
        bar = NSMenu.alloc().init()
        app.setMainMenu_(bar)
        edit = [("Cut", b"cut:", "x"), ("Copy", b"copy:", "c"), ("Select All", b"selectAll:", "a")]
        menus = {
            "Testbed": [("Quit Testbed", b"terminate:", "")],
            "File": [("New Item…", b"newItem:", "n"), ("Not Now", None, "")],
            "Edit": edit,
        }
        for title, entries in menus.items():
            holder = NSMenuItem.alloc().init()
            bar.addItem_(holder)
            menu = NSMenu.alloc().initWithTitle_(title)
            for name, action, key in entries:
                menu.addItem_(NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                    name, action, key
                ))
            holder.setSubmenu_(menu)

    # --- actions ---

    def pressed_(self, sender):
        self.state.log(f"pressed {sender.title() or sender.accessibilityLabel()}")

    def toggled_(self, sender):
        self.state.set(dark=bool(sender.state()))

    def picked_(self, sender):
        self.state.set(colour=str(sender.titleOfSelectedItem()))

    def slid_(self, sender):
        self.state.set(volume=sender.doubleValue())

    def newItem_(self, _sender):
        self.state.log("new item")

    def archive_(self, sender):
        self.state.log(f"archived {self.rows[sender.tag()]}")

    def shuffle_(self, _sender):
        self.rows.reverse()
        self.table.reloadData()
        self.state.log("shuffled")

    def selectTwo_(self, _sender):
        rows = NSMutableIndexSet.indexSet()
        rows.addIndex_(0)
        rows.addIndex_(15)
        self.letter_table.selectRowIndexes_byExtendingSelection_(rows, False)
        self.letter_table.scrollRowToVisible_(0)
        self.state.log("selected two")

    def removeLetters_(self, _sender):
        chosen = self.letter_table.selectedRowIndexes()
        gone = [n for i, n in enumerate(self.letters) if chosen.containsIndex_(i)]
        self.letters = [n for n in self.letters if n not in gone]
        self.letter_table.deselectAll_(None)
        self.letter_table.reloadData()
        self.state.log(f"removed {', '.join(gone)}")

    @objc.python_method
    def question(self, text):
        alert = NSAlert.alloc().init()
        alert.setMessageText_(text)
        alert.setInformativeText_("This cannot be undone.")
        alert.addButtonWithTitle_("Delete")
        alert.addButtonWithTitle_("Cancel")
        return alert

    def sheet_(self, _sender):
        self.asked = self.question("Delete the draft?")
        self.asked.beginSheetModalForWindow_completionHandler_(
            self.window, lambda code: self.state.log(f"sheet {code}")
        )

    def alert_(self, _sender):
        self.state.log("alert open")
        alert = self.question("Empty the trash?")
        alert.layout()
        frame = self.window.frame()
        alert.window().setFrameOrigin_((frame.origin.x + 150, frame.origin.y + 200))
        self.state.log(f"alert {alert.runModal()}")

    def showPopover_(self, sender):
        view = Flipped.alloc().initWithFrame_(NSMakeRect(0, 0, 200, 60))
        inner = NSButton.buttonWithTitle_target_action_("Share link", self, b"pressed:")
        inner.setFrame_(NSMakeRect(30, 15, 140, 28))
        view.addSubview_(inner)
        controller = NSViewController.alloc().init()
        controller.setView_(view)
        self.popover = NSPopover.alloc().init()
        self.popover.setContentViewController_(controller)
        self.popover.setBehavior_(1)
        self.popover.showRelativeToRect_ofView_preferredEdge_(sender.bounds(), sender, 1)

    # --- delegates ---

    def controlTextDidChange_(self, note):
        field = note.object()
        which = "subject" if field == self.subject else "search"
        self.state.set(**{which: str(field.stringValue())})

    def textDidChange_(self, _note):
        self.state.set(notes=str(self.notes.string()))

    def numberOfRowsInTableView_(self, table):
        return len(self.rows if table == self.table else self.letters)

    def tableView_viewForTableColumn_row_(self, _table, column, row):
        if column.identifier() == "Letter":
            return NSTextField.labelWithString_(self.letters[row])
        if column.identifier() == "Item":
            return NSTextField.labelWithString_(self.rows[row])
        button = NSButton.buttonWithTitle_target_action_("Archive", self, b"archive:")
        button.setTag_(row)
        return button

    def tableViewSelectionDidChange_(self, note):
        if note.object() != self.table:
            return
        row = self.table.selectedRow()
        self.state.set(selected=self.rows[row] if row >= 0 else None)

    def applicationShouldTerminateAfterLastWindowClosed_(self, _app):
        return True

    def tick_(self, _timer):
        offset = self.scroll.contentView().bounds().origin.y
        if offset != self.state.data.get("scrolled"):
            self.state.set(scrolled=offset)
        if os.getppid() == 1 and not os.path.exists(self.state.path):
            NSApplication.sharedApplication().terminate_(None)


def main() -> None:
    state = State(sys.argv[1])
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(0)
    delegate = App.alloc().initWithState_(state)
    app.setDelegate_(delegate)
    delegate.build_menu(app)
    delegate.build()
    NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
        0.1, delegate, b"tick:", None, True
    )
    app.activateIgnoringOtherApps_(True)
    state.set(ready=True)
    app.run()


if __name__ == "__main__":
    main()

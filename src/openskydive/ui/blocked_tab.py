"""Settings tab for the user's `[never]` blocked apps, websites, and extra tab words."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .. import settings
from ..never import Never, plain_app, site_host, words
from . import theme
from .cloud_form import semantic_colors

_ALWAYS_BLOCKED_TEXT = (
    "Always blocked (cannot be removed)\n"
    "Password managers, Terminal, permission pop-ups, security settings, and password fields "
    "are never read or touched in any Approval mode, including Approve nothing."
)

_EMPTY_MESSAGES = {
    "apps": "Enter an app name or bundle ID.",
    "sites": "Enter a website domain (for example mybank.example).",
    "tab_words": "Enter a word with letters or digits.",
}

_SECTIONS: tuple[tuple[str, str, str, str], ...] = (
    (
        "apps",
        "Apps",
        "Name as in the Dock, or bundle ID (for example com.apple.MobileSMS).",
        "Add app name or bundle ID…",
    ),
    (
        "sites",
        "Websites",
        "Covers subdomains and hides matching browser tabs.",
        "Add website (e.g. bank.example)…",
    ),
    (
        "tab_words",
        "Extra tab words",
        "Hides tabs whose titles contain these words.",
        "Add word (e.g. Netbank)…",
    ),
)


class _FlowLayout(QLayout):
    """Lightweight wrapping layout for removable rule pills."""

    def __init__(self, parent: QWidget | None = None, spacing: int = 6) -> None:
        super().__init__(parent)
        self._items = []
        self._spacing = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), dry_run=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, dry_run=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        return size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    def _do_layout(self, rect: QRect, *, dry_run: bool) -> int:
        x = rect.x()
        y = rect.y()
        line_height = 0
        for item in self._items:
            hint = item.sizeHint()
            next_x = x + hint.width() + self._spacing
            if next_x - self._spacing > rect.right() and line_height > 0:
                x = rect.x()
                y = y + line_height + self._spacing
                next_x = x + hint.width() + self._spacing
                line_height = 0
            if not dry_run:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x
            line_height = max(line_height, hint.height())
        return y + line_height - rect.y()


def _rule_key(section: str, value: str) -> object:
    if section == "apps":
        return plain_app(value)
    if section == "sites":
        return site_host(value)
    return words(value)


def validate_entry(section: str, raw: str, existing: tuple[str, ...]) -> tuple[str, str]:
    """Returns `(normalized_value, error_message)` using the canonical settings validators."""
    candidate = raw.strip()
    if not candidate:
        return "", _EMPTY_MESSAGES[section]
    if wrong := settings.SECTIONS["never"][section]([candidate]):
        return "", f"This entry {wrong}."
    # Do not save credentials, query strings or fragments from pasted URLs.
    if section == "sites" and any(char in candidate for char in "@?#"):
        candidate = site_host(candidate)
    new_key = _rule_key(section, candidate)
    if any(_rule_key(section, item) == new_key for item in existing):
        return "", "Already on your blocked list."
    return candidate, ""


class BlockedTab(QWidget):
    """Interactive `[never]` editor with non-removable Always blocked summary."""

    never_changed = Signal(object)  # emits updated Never after persisting

    def __init__(
        self,
        *,
        save_never: Callable[[Never], bool] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._save_never = save_never
        self._never = Never()
        self._theme = theme.current()
        self._pill_containers: dict[str, QWidget] = {}
        self._pill_layouts: dict[str, _FlowLayout] = {}
        self.inputs: dict[str, QLineEdit] = {}
        self.add_buttons: dict[str, QPushButton] = {}
        self.errors: dict[str, QLabel] = {}
        self._section_titles: list[QLabel] = []
        self._section_hints: list[QLabel] = []
        self._build()
        self.restyle()
        self.load_never(Never())

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(12)

        # Header
        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.title_label = QLabel("Blocked")
        self.title_label.setFont(theme.font(17, QFont.Weight.DemiBold))
        self.desc_label = QLabel(
            "Apps and websites OpenSkydive won’t open, read, click, or type in."
        )
        self.desc_label.setFont(theme.font(12))
        title_col.addWidget(self.title_label)
        title_col.addWidget(self.desc_label)
        header.addLayout(title_col, 1)
        self.section_pill = QLabel("[never]")
        self.section_pill.setObjectName("codePill")
        self.section_pill.setFont(theme.font(11))
        header.addWidget(self.section_pill, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(header)

        # Non-removable Always blocked summary
        self.always_blocked_box = QFrame()
        self.always_blocked_box.setObjectName("alwaysBlockedBox")
        callout_layout = QHBoxLayout(self.always_blocked_box)
        callout_layout.setContentsMargins(12, 10, 12, 10)
        callout_layout.setSpacing(10)
        self.always_blocked_label = QLabel(_ALWAYS_BLOCKED_TEXT)
        self.always_blocked_label.setTextFormat(Qt.TextFormat.PlainText)
        self.always_blocked_label.setWordWrap(True)
        self.always_blocked_label.setFont(theme.font(12))
        callout_layout.addWidget(self.always_blocked_label, 1)
        layout.addWidget(self.always_blocked_box)

        # Interactive lists card
        self.card = QFrame()
        self.card.setObjectName("groupCard")
        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(0, 0, 0, 0)
        card_layout.setSpacing(0)

        for idx, (key, heading, hint, placeholder) in enumerate(_SECTIONS):
            if idx > 0:
                divider = QFrame()
                divider.setObjectName("divider")
                divider.setFixedHeight(1)
                card_layout.addWidget(divider)
            row = self._build_section(key, heading, hint, placeholder)
            card_layout.addWidget(row)

        layout.addWidget(self.card)

        # Footer note
        footer = QHBoxLayout()
        self.footer_note = QLabel("Saved immediately to [never] in config.toml.")
        self.footer_note.setFont(theme.font(11.5))
        self.count_label = QLabel("No blocked rules yet")
        self.count_label.setFont(theme.font(11.5))
        footer.addWidget(self.footer_note, 1)
        footer.addWidget(self.count_label)
        layout.addLayout(footer)
        layout.addStretch(1)

        self._scroll.setWidget(body)
        outer.addWidget(self._scroll)

    def _build_section(self, key: str, heading: str, hint: str, placeholder: str) -> QWidget:
        row = QWidget()
        col = QVBoxLayout(row)
        col.setContentsMargins(14, 11, 14, 11)
        col.setSpacing(7)

        title = QLabel(heading)
        title.setFont(theme.font(13, QFont.Weight.Medium))
        hint_label = QLabel(hint)
        hint_label.setFont(theme.font(11.5))
        hint_label.setWordWrap(True)
        self._section_titles.append(title)
        self._section_hints.append(hint_label)
        col.addWidget(title)
        col.addWidget(hint_label)

        pill_container = QWidget()
        pill_container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        pill_layout = _FlowLayout(pill_container, spacing=6)
        self._pill_containers[key] = pill_container
        self._pill_layouts[key] = pill_layout
        col.addWidget(pill_container)

        add_row = QHBoxLayout()
        add_row.setSpacing(6)
        edit = QLineEdit()
        edit.setPlaceholderText(placeholder)
        edit.setAccessibleName(f"Add blocked {heading.lower()}")
        edit.returnPressed.connect(lambda k=key: self._add_entry(k))
        edit.textChanged.connect(lambda _text, k=key: self._clear_error(k))
        button = QPushButton("Add")
        button.setObjectName("secondaryBtn")
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(lambda _checked=False, k=key: self._add_entry(k))
        add_row.addWidget(edit, 1)
        add_row.addWidget(button)
        col.addLayout(add_row)

        error = QLabel("")
        error.setTextFormat(Qt.TextFormat.PlainText)
        error.setWordWrap(True)
        error.setFont(theme.font(11.5))
        error.hide()
        col.addWidget(error)

        self.inputs[key] = edit
        self.add_buttons[key] = button
        self.errors[key] = error
        return row

    # Public API

    def load_never(self, never: Never) -> None:
        self._never = never
        for key in self.errors:
            self._clear_error(key)
        self._render()

    def values(self, section: str) -> tuple[str, ...]:
        return getattr(self._never, section)

    def restyle(self, t: theme.Theme | None = None) -> None:
        t = self._theme = t or theme.current()
        c = semantic_colors(t)
        self.setStyleSheet(
            f"QScrollArea, QScrollArea > QWidget > QWidget {{"
            f" background: {theme.css(t.surface)}; }}"
            f"QFrame#alwaysBlockedBox {{ background: {c['accent_soft']};"
            f" border: 1px solid {c['accent_ring']}; border-radius: 10px; }}"
            f"QFrame#groupCard {{ background: {c['group_bg']};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 10px; }}"
            f"QFrame#divider {{ background: {c['divider']}; max-height: 1px; border: 0; }}"
            f"QFrame#rulePill {{ background: {theme.css(t.surface)};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 6px; }}"
            f"QPushButton[pillRemove=\"true\"] {{ background: transparent; border: 0;"
            f" color: {theme.css(t.muted)}; padding: 0; font-weight: 600; }}"
            f"QPushButton[pillRemove=\"true\"]:hover {{ color: {theme.css(t.accent)}; }}"
            f"QLineEdit {{ background: {c['input_bg']}; color: {theme.css(t.text)};"
            f" border: 1px solid {theme.css(t.border)}; border-radius: 7px;"
            f" padding: 4px 9px; min-height: 22px; }}"
            f"QLineEdit:focus {{ border-color: {theme.css(t.accent)}; }}"
            f"QPushButton#secondaryBtn {{ background: {theme.css(t.raised)};"
            f" color: {theme.css(t.text)}; border: 1px solid {theme.css(t.border)};"
            f" border-radius: 7px; padding: 4px 12px; min-height: 22px; font-weight: 500; }}"
            f"QPushButton#secondaryBtn:hover {{ background: {theme.css(t.hover)}; }}"
            + theme.scrollbar_qss(t)
        )
        self.title_label.setStyleSheet(f"color: {theme.css(t.text)}")
        self.desc_label.setStyleSheet(f"color: {theme.css(t.muted)}")
        self.always_blocked_label.setStyleSheet(f"color: {theme.css(t.text)}")
        self.footer_note.setStyleSheet(f"color: {theme.css(t.muted)}")
        self.count_label.setStyleSheet(f"color: {theme.css(t.muted)}")
        for title in self._section_titles:
            title.setStyleSheet(f"color: {theme.css(t.text)}")
        for hint in self._section_hints:
            hint.setStyleSheet(f"color: {theme.css(t.muted)}")
        for error in self.errors.values():
            error.setStyleSheet(f"color: {theme.css(t.accent)}")

    # Internals

    def _add_entry(self, section: str) -> None:
        current = self.values(section)
        value, err = validate_entry(section, self.inputs[section].text(), current)
        if err:
            self._show_error(section, err)
            return
        updated = replace(self._never, **{section: (*current, value)})
        if not self._commit(section, updated):
            return
        self.inputs[section].clear()
        self._clear_error(section)

    def _remove_entry(self, section: str, value: str) -> None:
        current = self.values(section)
        updated_values = tuple(item for item in current if item != value)
        if updated_values == current:
            return
        updated = replace(self._never, **{section: updated_values})
        if not self._commit(section, updated):
            return
        self._clear_error(section)

    def _commit(self, section: str, updated: Never) -> bool:
        if self._save_never is not None:
            try:
                ok = bool(self._save_never(updated))
            except Exception as error:  # noqa: BLE001 - shown inline
                self._show_error(section, str(error).strip().split("\n")[0])
                return False
            if not ok:
                self._show_error(section, "Could not save blocked rules to config.toml.")
                return False
        self._never = updated
        self._render()
        self.never_changed.emit(updated)
        return True

    def _render(self) -> None:
        total = 0
        for key, _, _, _ in _SECTIONS:
            layout = self._pill_layouts[key]
            while layout.count():
                item = layout.takeAt(0)
                if item and (w := item.widget()):
                    w.setParent(None)
                    w.deleteLater()
            entries = self.values(key)
            total += len(entries)
            container = self._pill_containers[key]
            container.setVisible(bool(entries))
            for value in entries:
                pill = self._make_pill(key, value)
                layout.addWidget(pill)
        if total == 0:
            self.count_label.setText("No blocked rules yet")
        elif total == 1:
            self.count_label.setText("1 blocked rule")
        else:
            self.count_label.setText(f"{total} blocked rules")

    def _make_pill(self, section: str, value: str) -> QFrame:
        pill = QFrame()
        pill.setObjectName("rulePill")
        row = QHBoxLayout(pill)
        row.setContentsMargins(8, 3, 5, 3)
        row.setSpacing(4)
        label = QLabel(value)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setFont(theme.font(12))
        remove = QPushButton("×")
        remove.setObjectName(f"remove:{section}:{value}")
        remove.setProperty("pillRemove", True)
        remove.setAccessibleName(f"Remove {value}")
        remove.setCursor(Qt.CursorShape.PointingHandCursor)
        remove.setFixedSize(16, 16)
        remove.clicked.connect(lambda _checked=False, s=section, v=value: self._remove_entry(s, v))
        row.addWidget(label)
        row.addWidget(remove)
        return pill

    def _show_error(self, section: str, message: str) -> None:
        self.errors[section].setText(message)
        self.errors[section].show()

    def _clear_error(self, section: str) -> None:
        self.errors[section].clear()
        self.errors[section].hide()

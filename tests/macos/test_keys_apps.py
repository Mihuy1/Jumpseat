"""Key names, typing pieces and app matching. Runs anywhere."""
from __future__ import annotations

import pytest

from openskydive.desktop.macos_apps import (
    NoMatch,
    looks_like_path_or_scheme,
    match_app,
    web_url,
)
from openskydive.desktop.macos_keys import (
    COMMAND,
    CONTROL,
    OPTION,
    SHIFT,
    US_LAYOUT,
    clean_single_line,
    parse_combo,
    typing_chunks,
    utf16_len,
)

APPS = ["Safari", "Google Chrome", "TextEdit", "Notes", "Visual Studio Code", "System Settings",
        "Microsoft Word", "Microsoft Excel", "T3 Code (Nightly)"]


@pytest.mark.parametrize(("combo", "code", "flags"), [
    ("cmd+n", 45, COMMAND),
    ("Command + Shift + T", 17, COMMAND | SHIFT),
    ("ctrl+alt+delete", 51, CONTROL | OPTION),
    ("return", 36, 0),
    ("arrow down", 125, 0),
    ("cmd++", 24, COMMAND | SHIFT),
    ("cmd+,", 43, COMMAND),
    ("?", 44, SHIFT),
    ("cmd+z", 6, COMMAND),
    ("cmd+m", 46, COMMAND),
    ("cmd+.", 47, COMMAND),
])
def test_combos(combo, code, flags):
    assert parse_combo(combo) == (code, flags)


@pytest.mark.parametrize("combo", ["", "cmd+", "hyper+n", "cmd+banana"])
def test_bad_combos(combo):
    with pytest.raises(ValueError, match="unknown"):
        parse_combo(combo)


def test_combos_follow_the_users_layout():
    french = {**US_LAYOUT, "a": (12, False), "q": (0, False)}
    assert parse_combo("cmd+a", french).code == 12


def test_typing_chunks_keep_characters_whole():
    text = "abc 👨‍👩‍👧 é 🇮🇱 👋🏽 " + "x" * 40 + "\nשלום\x07"
    chunks = typing_chunks(text)
    assert "".join(chunks) == text.replace("\x07", "")
    assert "\n" in chunks
    assert all(utf16_len(c) <= 16 for c in chunks)
    assert any("👨‍👩‍👧" in c for c in chunks)
    assert any("🇮🇱" in c for c in chunks)


def test_single_line_text_cannot_submit_or_leave_the_field():
    assert clean_single_line("a\nb\tc\r\nd") == "a b c d"


@pytest.mark.parametrize(("spoken", "app"), [
    ("safari", "Safari"), ("chrome", "Google Chrome"), ("text edit", "TextEdit"),
    ("Notes app", "Notes"), ("vs code", "Visual Studio Code"), ("t3 code", "T3 Code (Nightly)"),
    ("settings", "System Settings"), ("excel", "Microsoft Excel"),
    ("t3 code nightly", "T3 Code (Nightly)"),
])
def test_app_names(spoken, app):
    assert match_app(spoken, APPS) == app


@pytest.mark.parametrize("spoken", ["microsoft", "photoshop", "", "n", "saffari", "studio", "gmail"])
def test_app_names_are_not_guessed(spoken):
    with pytest.raises(NoMatch):
        match_app(spoken, APPS)


def test_only_web_addresses_and_names_pass():
    assert web_url("https://example.com/a?b=c") == "https://example.com/a?b=c"
    for bad in ("file:///etc/passwd", "javascript:alert(1)", "example.com", "https://", "http:x"):
        assert web_url(bad) is None
    for bad in ("/bin/sh", "~/x.app", "ssh:host", "file:///x", "../Safari"):
        assert looks_like_path_or_scheme(bad)
    assert not looks_like_path_or_scheme("T3 Code (Nightly)")

"""Watches the user's real keyboard and mouse. Picks the implementation for this platform."""
from __future__ import annotations

import sys

if sys.platform == "darwin":
    from .hotkeys_macos import InputWatcher
else:

    class InputWatcher:  # type: ignore[no-redef]
        def __init__(self, on_ptt, on_takeover, on_return=None) -> None:
            raise NotImplementedError(f"no input watcher for {sys.platform} yet")


__all__ = ["InputWatcher"]

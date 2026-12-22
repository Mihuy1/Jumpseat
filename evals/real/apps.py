"""A few requests in real apps on this Mac, with real input. Only when the user asked for it and isn't using the Mac.

Starts in Calculator, which has nothing in it. Any touch of the mouse or keyboard ends it, and every question is answered with
no. The theme is put back afterwards.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import time
from datetime import datetime
from pathlib import Path

import Quartz

from openskydive.agent.loop import Agent
from openskydive.desktop.hotkeys_macos import InputWatcher
from openskydive.desktop.macos import MacDesktop
from openskydive.model.client import Model
from openskydive.types import StopToken

ALLOWED = frozenset({"Calculator", "Discord", "System Settings"})
IDLE = 60  # seconds without input before it starts

# request, start in Calculator, the app that must be in front, the theme that must be on
TASKS = [
    ("open Discord", True, "Discord", ""),
    ("open the first server", False, "Discord", ""),
    ("open System Settings", True, "System Settings", ""),
    ("go to Appearance and turn on dark mode", False, "System Settings", "Dark"),
    ("change it back to light", False, "System Settings", "Light"),
    ("change my Mac's theme to dark mode", True, "System Settings", "Dark"),
    ("set the appearance to auto", False, "System Settings", "Auto"),
]


def setting(key: str) -> str:
    return subprocess.run(["defaults", "read", "-g", key], capture_output=True, text=True, check=False).stdout.strip()


def theme() -> str:
    if setting("AppleInterfaceStyleSwitchesAutomatically") == "1":
        return "Auto"
    return setting("AppleInterfaceStyle") or "Light"


def settings() -> dict[str, str]:
    """What a wrong click on the Appearance page could change. The page doesn't tell which colour is on."""
    return {k: setting(k) for k in ("AppleInterfaceStyleSwitchesAutomatically", "AppleInterfaceStyle", "AppleAccentColor",
                                    "AppleHighlightColor", "AppleIconAppearanceTheme", "NSTableViewDefaultSizeMode",
                                    "AppleShowScrollBars", "AppleScrollerPagingBehavior")}


def idle() -> float:
    return Quartz.CGEventSourceSecondsSinceLastEventType(
        Quartz.kCGEventSourceStateHIDSystemState, Quartz.kCGAnyInputEventType)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://127.0.0.1:8080")
    p.add_argument("--only", default="", help="numbers from 1, separated by commas")
    args = p.parse_args()
    tasks = [TASKS[int(n) - 1] for n in args.only.split(",")] if args.only else TASKS
    if (Quartz.CGSessionCopyCurrentDictionary() or {}).get("CGSSessionScreenIsLocked"):
        raise SystemExit("The screen is locked.")
    if idle() < IDLE:
        raise SystemExit(f"Someone is using the Mac (last input {idle():.0f} s ago).")
    desktop, rows, touched = MacDesktop(), [], []
    watcher = InputWatcher(lambda down: None, lambda what: (touched.append(what), desktop.stop.stop("touched")))
    watcher.start()
    before = settings()
    print("theme before:", theme())
    try:
        for request, fresh, app, wanted in tasks:
            desktop.stop = StopToken()
            if touched:
                raise SystemExit(f"Stopped: someone used the {touched[0]}.")
            if fresh:
                desktop.open(desktop.resolve_app("Calculator"))
                time.sleep(1.5)
            if (front := desktop.observe().app) not in ALLOWED:
                raise SystemExit(f"{front} is in front, so nothing was sent.")
            asked: list[str] = []
            agent = Agent(desktop, Model(args.url), on_event=lambda e: None, max_seconds=60,
                          confirm=lambda q, asked=asked: bool(asked.append(q)))
            began = time.monotonic()
            outcome = agent.run(request)
            seconds = time.monotonic() - began
            time.sleep(1)
            after = desktop.observe()
            ok = after.app == app and wanted in ("", theme())
            rows.append({"request": request, "ok": ok, "status": outcome.status, "message": outcome.message, "asked": asked,
                         "app": after.app, "window": after.window, "theme": theme(), "seconds": round(seconds, 1)})
            print(f"{'OK  ' if ok else 'MISS'} {seconds:5.1f}s {request!r} | {outcome.status}: {outcome.message[:200]}\n"
                  f"       {after.app}, window {after.window[:60]!r}, theme {theme()}, asked {asked}", flush=True)
    finally:
        watcher.stop()
        print("theme after:", theme(), "| touched:", touched[:3])
        print("CHANGED:", {k: (v, now) for k, v in before.items() if (now := setting(k)) != v} or "nothing")
        out = Path("runs") / f"{datetime.now():%Y%m%d-%H%M%S}-apps.json"  # holds window titles, so not in git
        out.write_text(json.dumps(rows, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

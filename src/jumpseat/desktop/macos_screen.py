"""Screenshots through ScreenCaptureKit."""
from __future__ import annotations

import os
import threading
from collections.abc import Callable
from typing import Any

import Quartz
import ScreenCaptureKit as SCK
from AppKit import NSScreen
from PIL import Image

from ..types import Capture, DesktopError, Rect
from .macos_tree import intersect


def _wait(start: Callable[[Callable[[Any, Any], None]], None], timeout: float = 5) -> Any:
    done = threading.Event()
    box: dict[str, Any] = {}

    def finished(result: Any, error: Any) -> None:
        box.update(result=result, error=error)
        done.set()

    start(finished)
    if not done.wait(timeout):
        raise DesktopError("the screen could not be captured in time")
    if box["error"] is not None:
        if box["error"].code() == SCK.SCStreamErrorUserDeclined:  # macOS says "The user declined TCCs"
            raise DesktopError("Screen Recording permission is missing. Allow it in System Settings > Privacy & Security, "
                               "then start Jumpseat again")
        raise DesktopError(f"screen capture failed: {box['error'].localizedDescription()}")
    return box["result"]


def displays() -> dict[int, Rect]:
    """Display bounds in global points. Displays left of or above the primary one are negative."""
    _, ids, _ = Quartz.CGGetActiveDisplayList(16, None, None)
    out = {}
    for i in ids or []:
        b = Quartz.CGDisplayBounds(i)
        out[i] = Rect(b.origin.x, b.origin.y, b.size.width, b.size.height)
    return out


def usable(area: Rect | None) -> Rect | None:
    """What the Dock and the menu bar leave free on the display showing most of `area`."""
    screens = list(NSScreen.screens())
    if area is None or not screens:
        return None
    top = screens[0].frame().size.height  # AppKit counts from the bottom of the first display
    found = {}
    for i, screen in enumerate(screens):
        whole = screen.frame().size
        full = area.w >= whole.width and area.h >= whole.height  # there is no Dock over a full screen window
        f = screen.frame() if full else screen.visibleFrame()
        found[i] = Rect(f.origin.x, top - f.origin.y - f.size.height, f.size.width, f.size.height)
    shown = {i: part.w * part.h for i, r in found.items() if (part := intersect(area, r))}
    return found[max(shown, key=shown.get)] if shown else None


def pick_region(area: Rect | None, screens: dict[int, Rect], main: int) -> tuple[int, Rect]:
    """The display showing most of `area`, and the part of `area` on it."""
    best, part = main, None
    for display, bounds in screens.items():
        shown = intersect(area, bounds) if area else None
        if shown and (part is None or shown.w * shown.h > part.w * part.h):
            best, part = display, shown
    return best, part or screens[main]


def capture(area: Rect | None, only: set[int] | None = None) -> Capture:
    """Screen content under `area` at native resolution, without this process's own windows.
    What covers the area is included, because a click would hit that too, unless `only` gives the
    ids of the windows that may be in the picture."""
    screens = displays()
    display_id, region = pick_region(area, screens, Quartz.CGMainDisplayID())
    content = _wait(
        lambda done: SCK.SCShareableContent
        .getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(
            False, True, done
        )
    )
    display = next((d for d in content.displays() if d.displayID() == display_id), None)
    if display is None:
        raise DesktopError("the display went away")
    if only is None:
        ours = [a for a in content.applications() if a.processID() == os.getpid()]
        chosen = (
            SCK.SCContentFilter.alloc()
            .initWithDisplay_excludingApplications_exceptingWindows_(display, ours, [])
        )
    else:
        windows = [w for w in content.windows() if w.windowID() in only]
        if not windows:
            raise DesktopError("the window went away")
        chosen = SCK.SCContentFilter.alloc().initWithDisplay_includingWindows_(display, windows)
    scale = chosen.pointPixelScale()
    bounds = screens[display_id]
    # Whole points, so that pixels map back exactly.
    x, y = int(region.x - bounds.x), int(region.y - bounds.y)
    w = min(int(region.w + region.x - bounds.x - x + 0.999), int(bounds.w) - x)
    h = min(int(region.h + region.y - bounds.y - y + 0.999), int(bounds.h) - y)
    config = SCK.SCStreamConfiguration.alloc().init()
    config.setSourceRect_(Quartz.CGRectMake(x, y, w, h))
    config.setWidth_(round(w * scale))
    config.setHeight_(round(h * scale))
    config.setShowsCursor_(False)
    shot = _wait(
        lambda done: SCK.SCScreenshotManager
        .captureImageWithFilter_configuration_completionHandler_(chosen, config, done)
    )
    return Capture(to_pil(shot), (bounds.x + x, bounds.y + y), scale)


def to_pil(shot: Any) -> Image.Image:
    size = Quartz.CGImageGetWidth(shot), Quartz.CGImageGetHeight(shot)
    data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(shot))
    stride = Quartz.CGImageGetBytesPerRow(shot)
    return Image.frombuffer("RGB", size, bytes(data), "raw", "BGRX", stride, 1)

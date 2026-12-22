"""Pointing benchmark: does `Model.point` land inside the right element?

Targets are spread over the sandbox apps, including canvas controls that no element list shows.
Usage: uv run python evals/grounding.py --port 8080
"""
import argparse
import statistics
import sys
import time
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1])]

from openskydive.desktop.browser import BrowserDesktop

# app -> (description, CSS selector, or a canvas hit box name)
TARGETS = {
    "Postbox": [
        ("the new message (compose) icon", "#new"), ("the archive icon in the toolbar", "#arch"),
        ("the delete icon", "#del"), ("the reply arrow", "#reply"), ("the flag icon", "#flag"),
        ("the search field", "#q"), ("the Trash folder", "nav button:nth-child(4)"),
        ("the email about the train booking", ".row:nth-child(4)"),
        ("the star next to Oskar Berg's email", ".row:nth-child(3) .star"),
        ("the star next to the Book Club email", ".row:nth-child(8) .star"),
    ],
    "Settings": [
        ("the Privacy page in the sidebar", "#nav button:nth-child(5)"),
        ("the Language pop-up menu", "[aria-label=Language]"),
        ("the Start at login switch", "[aria-label='Start at login']"),
    ],
    "Cabinet": [
        ("the column header that sorts by size", "#head button:nth-child(2)"),
        ("the three dots on the budget.xlsx row", "[aria-label='More actions for budget.xlsx']"),
        ("the Downloads folder", "#nav button:nth-child(2)"),
    ],
    "Datebook": [
        ("the next month arrow", "#nxt"), ("the 28th of December", "#grid button[aria-label^='28 ']"),
        ("the New event button", "#new"),
    ],
    "Corner Market": [
        ("the button that adds Desk lamp to the basket", "[aria-label='Add Desk lamp to basket']"),
        ("the product search box", "#q"),
    ],
    "Lockbox": [
        ("the Remember me checkbox", "#r"), ("the password field", "#p"),
    ],
    "Humdrum": [
        ("the pause button", "play"), ("the skip to next track button", "next"),
        ("the previous track button", "previous"), ("the heart button", "like"),
        ("the shuffle button", "shuffle"), ("the volume up button", "volume up"),
        ("the song Northern Line in the playlist", "track 3"),
    ],
}


def box(desktop, app: str, where: str) -> tuple[float, float, float, float]:
    """Screen points."""
    if app == "Humdrum":
        x, y, w, h = desktop.evaluate(app, "n => window.hitboxes[n]", where)
    else:
        x, y, w, h = desktop.evaluate(app, """s => {
            const r = document.querySelector(s).getBoundingClientRect();
            return [r.x, r.y, r.width, r.height] }""", where)
    return desktop.origin[0] + x, desktop.origin[1] + y, w, h


def main():
    from openskydive.model.client import Model

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8080)
    a = ap.parse_args()
    model = Model(f"http://127.0.0.1:{a.port}")
    hits, total, seconds, misses = 0, 0, [], []
    with BrowserDesktop() as desktop:
        for app, targets in TARGETS.items():
            desktop.open(app)
            capture = desktop.capture()
            for description, where in targets:
                left, top, w, h = box(desktop, app, where)
                start = time.time()
                x, y = model.point(capture, description)
                seconds.append(time.time() - start)
                total += 1
                if left <= x <= left + w and top <= y <= top + h:
                    hits += 1
                else:
                    misses.append(f"{app}: {description}: ({x:.0f},{y:.0f}) vs "
                                  f"{[round(v) for v in (left, top, w, h)]}")
    print(f"{hits}/{total} median {statistics.median(seconds):.2f}s "
          f"max {max(seconds):.2f}s total {sum(seconds):.0f}s")
    for miss in misses:
        print("   miss", miss)


if __name__ == "__main__":
    main()

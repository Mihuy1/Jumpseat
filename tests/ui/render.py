"""Draws every state of the panel to PNG. Not a test: run it and look.

    uv run python tests/ui/render.py [folder]        # default docs/images
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"  # the panel shows itself, and nobody wants that on the screen

from PySide6.QtCore import QPoint, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from jumpseat.types import Event, Outcome
from jumpseat.ui import state as s
from jumpseat.ui import theme
from jumpseat.ui.panel import WIDTH, Panel
from jumpseat.ui.pointer import HOT_X, HOT_Y, AssistantPointer

SCALE = 2
GOAL = "Open the invoice from Tom and archive it"


LONG = ("The mail is from Tom Baker. He asks whether you can come to Turku on 14 March, and says that the train at "
        "8:37 is the only one that arrives in time. He needs an answer by Friday, because the room has to be booked. "
        "The invoice he promised is attached, and the second attachment is a map of the way from the station.")


def states() -> dict[str, s.PanelState]:
    ready = s.replace(s.ready(s.PanelState()), news=True)
    run = s.started(s.replace(ready, news=False), GOAL)
    return {
        "loading": s.show(ready, s.Mode.LOADING, "Starting the model"),
        "ready": ready,
        "typing": s.replace(ready, typing=True),
        "listening": s.show(ready, s.Mode.LISTENING),
        "thinking": s.reduce(run, Event("status", "Looking at Mail")),
        "acting": s.reduce(run, Event("action", "Clicking “Invoice from Tom”")),
        "paused": s.reduce(run, Event("paused")),
        "instant": s.finished(run, Outcome("done", "Scrolled down 0.7 screens in the main part.", steps=1, instant=True)),
        "confirm": s.confirm(
            run, "Send this email to tom@example.com? The button is called “Send” in Mail.",
            time.monotonic() - 7, 25),
        "done": s.finished(run, Outcome("done", "Clicked “Archive”.", steps=1)),
        "answer": s.finished(run, Outcome("done", "", answer="2 plus 2 is 4.")),
        "done-answer": s.finished(run, Outcome(
            "done", "Clicked “Ferry tickets”.", steps=1,
            answer="Your ferry to Suomenlinna leaves on Friday at 9:40 from pier 3. Hilma sent the tickets.")),
        "long-answer": s.finished(run, Outcome("done", "", answer=LONG)),
        "check": s.finished(run, Outcome(
            "unverified", "Clicked “Archive”. I could not see that it changed anything.", steps=1,
            reason="I could not see that it changed anything.")),
        "failed": s.finished(run, Outcome("failed", "There is no button called “Archive” here.")),
        "asking": s.finished(run, Outcome("needs_user", "Which Tom: Tom Baker or Tom Reed?")),
        "broken": s.broken(ready, "Could not download the model. Check the internet connection."),
        "stopped": s.finished(run, Outcome("stopped", "esc")),
    }


def draw(name: str, state: s.PanelState) -> QImage:
    panel = Panel()
    panel.render_state(state)
    if name == "listening":
        panel.pill._bars = [0.1, 0.35, 0.6, 0.9, 0.7, 0.45, 0.8, 0.4, 0.15]
    if name == "confirm":
        panel._confirm_since -= 5
        panel._count_down()
    image = QImage(panel.size() * SCALE, QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(SCALE)
    image.fill(Qt.GlobalColor.transparent)
    panel.render(image)
    panel.deleteLater()
    return image


def sheet(images: list[QImage], dark: bool) -> QImage:
    gap, columns = 26, 2
    cell = WIDTH + gap
    rows = [images[i : i + columns] for i in range(0, len(images), columns)]
    heights = [max(i.height() // SCALE for i in row) + gap for row in rows]
    out = QImage((cell * columns + gap) * SCALE, (sum(heights) + gap) * SCALE,
                 QImage.Format.Format_RGB32)
    out.setDevicePixelRatio(SCALE)
    out.fill(QColor("#55585c" if dark else "#d9dbdd"))
    p = QPainter(out)
    y = gap
    for row, height in zip(rows, heights):
        for column, image in enumerate(row):
            p.drawImage(QPoint(gap + column * cell, y), image)
        y += height
    p.end()
    return out


def pointer() -> QImage:
    """The Assistant pointer over a light and a dark background."""
    out = QImage(420 * SCALE, 90 * SCALE, QImage.Format.Format_RGB32)
    out.setDevicePixelRatio(SCALE)
    out.fill(QColor("#ffffff"))
    p = QPainter(out)
    p.fillRect(210, 0, 210, 90, QColor("#1b1c1e"))
    for x, fill, ink in ((55, "#e9e9eb", "#111111"), (265, "#3a3b3e", "#ffffff")):
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(fill))
        p.drawRoundedRect(QRectF(x, 31, 100, 28), 6, 6)
        p.setPen(QColor(ink))
        p.setFont(theme.font(13))
        p.drawText(QRectF(x, 31, 100, 28), int(Qt.AlignmentFlag.AlignCenter), "Archive")
        ptr = AssistantPointer()
        ptr.render(p, QPoint(round(x + 50 - HOT_X), round(45 - HOT_Y)))
    p.end()
    return out


def main() -> None:
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/images")
    folder.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    for look, name in ((theme.DARK, "dark"), (theme.LIGHT, "light")):
        theme.current = lambda look=look: look
        images = {key: draw(key, value) for key, value in states().items()}
        for key, image in images.items():
            image.save(str(folder / f"panel-{key}-{name}.png"))
        sheet(list(images.values()), name == "dark").save(str(folder / f"panel-{name}.png"))
    pointer().save(str(folder / "pointer.png"))
    app.shutdown()


if __name__ == "__main__":
    main()

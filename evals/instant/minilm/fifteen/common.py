"""Rows, relabels and split of the fifteen-class experiment. Offline only."""

import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "expanded"))
sys.path.insert(0, str(HERE.parent / "limits"))

from cleanup import selective
from fifteen.entry import RUN
from run import forms
from thresholds import ACTIONS
from train import OUT, external, key, split

LIMITS = OUT / "limits"
LANGUAGES = ("en", "fi", "sv", "fi-en", "sv-en")
NEW = ("open_site", "new_tab", "close_tab")
CLASSES = ("defer", *ACTIONS, *NEW)

# Earlier rows labelled defer that are now one of the new Actions. Reviewed by hand from every defer
# row that mentions a site, domain or tab, or asks to open, close or go somewhere. Requests that
# name a browser, go "back" to a site, or ask for a page inside one stay defer.
RELABEL = {
    "open_site": (
        "Open the Wikipedia website.",
        "Avaa Ylen etusivu.",
        "Mene Wikipedian sivuille.",
        "Open Ylen homepage, kiitos.",
        "Open YouTube.",
        "go to the BBC news site",
        "Open my Gmail.",
        "take me to Google Maps",
        "go to github dot com",
        "Avaa YouTube.",
        "mee hesarin sivuille",
        "Öppna YouTube.",
        "Gå in på svt punkt se",
        "Starta Netflix",
        "Visa Blocket",
        "Öppna Google Kalender på nätet",
        "Avaa YouTube, I'm bored.",
        "open Gmail selaimessa",
        "Gå till wikipedia-sidan again.",
        "öppna Gmail, please",
        "starta Netflix åt mig",
        "Ta upp Google Maps, we are lost.",
    ),
    "new_tab": (
        "open a new tab",
        "Uusi välilehti.",
        "Open uusi tab.",
        "Can you open a new tab, jag behöver söka efter en sak.",
    ),
    "close_tab": (
        "Close this tab.",
        "Sulje tää välilehti.",
        "laita toi tabi kiinni",
        "Stäng fliken.",
        "Kan du vara snäll och stänga fliken?",
        "Sulje tää tab.",
        "close den här tabben",
    ),
}
# "Close this page" could mean the tab or the window: left out of training and scoring.
AMBIGUOUS = ("Sulje tämä sivu.",)


def old_rows():
    """The rows limits/fit.py saved, in its order, relabelled in memory."""
    rows = json.loads((LIMITS / "rows.json").read_text())
    new = {text: label for label, texts in RELABEL.items() for text in texts}
    found = set()
    for r in rows:
        r["before"] = r["label"]
        if r["text"] in new:
            assert r["label"] == "defer", r
            r["label"] = new[r["text"]]
            found.add(r["text"])
        elif r["text"] in AMBIGUOUS:
            r["excluded"] = True
            found.add(r["text"])
    assert found == set(new) | set(AMBIGUOUS), (set(new) | set(AMBIGUOUS)) - found
    return rows


def new_rows():
    """The authored rows with their part, checked against each other and every earlier row."""
    rows = []
    for lang in LANGUAGES:
        for line in (HERE / "data" / f"{lang}.jsonl").read_text().splitlines():
            r = json.loads(line)
            assert r["language"] == lang and r["label"] in ("defer", *NEW), r
            assert r["text"] and r["family"] and r["category"], r
            rows.append(r)
    part = split(rows)

    earlier = [r["text"] for r in json.loads((LIMITS / "rows.json").read_text())]
    earlier += [s for s, _, _ in external()]
    known = set().union(*map(forms, earlier))
    repeats = [r["text"] for r in rows if forms(r["text"]) & known]
    assert not repeats, f"Repeats earlier rows: {repeats}"
    for normal in (key, lambda s: key(selective(s))):
        counted = Counter(normal(r["text"]) for r in rows)
        twice = [s for s, n in counted.items() if n > 1]
        assert not twice, f"Twice in the new rows: {twice}"
    seen = {}
    for r, p in zip(rows, part):
        for form in forms(r["text"]):
            other = seen.setdefault(form, (str(p), r["text"]))
            assert other[0] == p, f"In two parts: {other[1]!r} and {r['text']!r}"
    return [
        {**r, "part": str(p), "source": "fifteen", "excluded": False, "before": r["label"]}
        for r, p in zip(rows, part)
    ]


__all__ = ["CLASSES", "LANGUAGES", "LIMITS", "NEW", "RUN", "new_rows", "old_rows"]

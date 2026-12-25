"""Makes text that quotes the screen safe to show."""
from __future__ import annotations

import unicodedata


def clean(text: str, limit: int) -> str:
    """One line, visible characters only: hidden or reordering characters could make a question
    read differently from what it asks."""
    text = " ".join(text.split())
    text = "".join(c for c in text if unicodedata.category(c) not in {"Cc", "Cf", "Cs"})
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def soft(text: str, longest: int = 24) -> str:
    """Lets long addresses and file names wrap."""
    return " ".join(
        "\u200b".join(word[i : i + longest] for i in range(0, len(word), longest)) or word
        for word in text.split(" ")
    )

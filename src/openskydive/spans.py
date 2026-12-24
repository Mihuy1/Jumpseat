"""Where words are written, when they may go over several pieces of text. Pure code."""
from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import NamedTuple

LOOSE = 12  # letters; with fewer, words without their punctuation could be anything


class Hit(NamedTuple):
    parts: tuple[tuple[int, int, int], ...]  # each piece that is touched: its number, and from where to where in it
    whole: bool  # begins and ends where words do: "AI" is also in "maintain"


def find(texts: Sequence[str], words: str) -> list[Hit]:
    """Every place in these consecutive texts where the words are. Spaces and capitals don't count, and punctuation doesn't
    when nothing is found with it. "…" stands for whatever was left out."""
    return _find(texts, words, lambda c: not c.isspace() and c.isprintable(), 1) or _find(texts, words, str.isalnum, LOOSE)


def _find(texts: Sequence[str], words: str, counts: Callable[[str], bool], least: int) -> list[Hit]:
    wanted = ["".join(filter(counts, piece)).casefold() for piece in re.split(r"…|\.\.\.", words)]
    wanted = [w for w in wanted if w]
    if sum(map(len, wanted)) < least or not wanted:
        return []
    chars = [(low, i, at) for i, text in enumerate(texts) for at, c in enumerate(text) if counts(c) for low in c.casefold()]
    have, hits, start = "".join(low for low, *_ in chars), [], 0
    while (begin := have.find(wanted[0], start)) >= 0:
        end = begin + len(wanted[0])
        for piece in wanted[1:]:
            if (at := have.find(piece, end)) < 0:
                return hits
            end = at + len(piece)
        (_, first, a), (_, last, b) = chars[begin], chars[end - 1]
        parts = tuple(
            (i, a if i == first else 0, b + 1 if i == last else len(texts[i]))
            for i in range(first, last + 1) if texts[i].strip())
        before, after = texts[first][a - 1:a], texts[last][b + 1:b + 2]
        hits.append(Hit(parts, not (before.isalnum() and texts[first][a].isalnum()
                                    or after.isalnum() and texts[last][b].isalnum())))
        start = end
    return hits


def best(hits: list[Hit]) -> list[Hit]:
    """Only those that are whole words, if there are any."""
    return [h for h in hits if h.whole] or hits

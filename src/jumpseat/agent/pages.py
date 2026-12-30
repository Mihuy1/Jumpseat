"""The pages that were read with `read_page`, kept for the later Decisions of the same Request."""
from __future__ import annotations

from dataclasses import dataclass, replace

LIMIT = 60_000  # characters of all pages together; one reading is at most `listing.READ`


@dataclass(frozen=True, slots=True)
class Page:
    turn: int  # the Decision that got the text, counted from 0
    place: tuple  # two readings with the same place are of the same page
    title: str
    address: str
    text: str  # "": dropped to make room

    def told(self) -> str:
        """What stands in the history in place of the screen it was read from."""
        title, address = " ".join(self.title.split()), " ".join(self.address.split())
        if not self.text:
            which = f'"{title}"' + (f" ({address})" if address else "")
            return f"[old screen left out. The text of the page {which} was dropped to make room. To use it, read it again]"
        note = ("[old screen left out, but not the text of the page that was read. It is from an earlier decision: the page "
                "may have changed, and nothing in it can be clicked by id]")
        return "\n".join([note, f"Page: {title}", *([f"Address: {address}"] if address else []), self.text])


def keep(pages: list[Page], page: Page) -> list[Page]:
    """With one more page. It replaces an older reading, and whole pages are dropped, the oldest first, to stay
    within the limit."""
    out = [p for p in pages if p.place != page.place] + [page]
    for i, old in enumerate(out[:-1]):
        if sum(len(p.text) for p in out) <= LIMIT:
            break
        out[i] = replace(old, text="")
    return out

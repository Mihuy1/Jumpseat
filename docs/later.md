# Later

What we would like to add and what is known to be wrong. One short entry each: what, why, and where to read more.
When something is built, take it off this page and record it in [decisions.md](decisions.md).

## Features

- **Answer a question by voice.** When it asks before doing something, you answer in the panel. Saying yes or no
  should work too.
- **More drawing:** marks that follow a scroll (now they go away), going through them with "next", and free sketches in
  a window of their own. See [research/drawing.md](research/drawing.md).
- **Comparing screenshots.** The model sees one image, once, so "compare the two charts" rests on what it wrote down about the first. A few recent
  ones could be kept in memory, with a way to ask for one again.
- **The local model doing what the cloud one does.** The list and the order: [cloud-and-local.md](cloud-and-local.md).
- **Email, calendar and files** as features of their own. Today they work only as far as their windows and pages do.
- **Windows and Linux.** Nothing is written yet; [windows.md](windows.md) and [linux.md](linux.md) say which parts of each system would do each job.

## Known problems

- **Scrolling** (entry 48): a box with nothing numbered in it, such as a box of code, can't be chosen, and nothing tells the model that a short
  box of links scrolls on its own: "scroll the opening hours down" was answered by marking them, three times. The local model
  keeps the old scrolling, see [cloud-and-local.md](cloud-and-local.md). Native windows were only tried in a test window of AppKit's own lists and text: not in real apps, SwiftUI, Catalyst or apps
  built like a web page. Horizontal scrolling there is still the wheel. A native list that loads more at its end isn't waited for. While an app hangs the line costs 0.3 s, from the check of the window in
  front that comes before it.
- **Feeds** (entry 48): one that takes longer than 1 s to load more at first is taken to have ended ("the end of what has loaded"). "To the
  bottom" costs 0.8 s more on every page, as an ordinary page can't be told from a feed without waiting; Chrome showed no sign of loading on the
  real feeds tried. On mastodon.social the position couldn't be read after the first move, as it takes away posts out of view; on a Bluesky
  profile it stopped as at the end and the page grew afterwards. Esc says only "stopped", not how far it got.
- **An answer from a table isn't scrolled to or marked** (entry 70). Answers already come with marks that scroll to what they rest on. But on
  Oomi's price table the model marked a whole row, "30.12.2026 22.00 13.19 c/kWh", and words are never joined across columns, so
  nothing was found. That was one cause. The other was that every cell was read twice, so even the words of one cell were "in two places"
  ([entry 79](decisions.md#79-each-thing-in-a-table-is-read-once)). That is fixed, but marks in a table are not tried with a model yet. The user wants to be taken to the fact, best with a mark, so that an answer can be checked. The table also scrolls on
  its own inside the page.
- **A wrong result can be reported as done** (entry 43).
- **"The first post", "the third post"** open the wrong thing at times (entry 41).
- **"Close all tabs except one site's"** can close one of that site's tabs, and "close all, then open …" mostly keeps
  the front tab (entry 44).
- **Cookie banners are accepted without asking** (entry 17; not checked again with the cloud model). Proposed: reject
  where that is offered, otherwise ask.

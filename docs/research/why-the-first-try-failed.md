# Why the first real try failed

Written 2026-12-22, from the logs of the user's 25 requests (`runs/20261222-1055*` to `-1103*`, not in git), the code at
`6d9ff3f`, and a small test. Facts only; what to do about them is decided separately.

## What happened

5 of 25 requests ended as `done`. One of those opened Mail for "Gmail". 9 ended because the user touched the mouse or
keyboard, which stops a task for good. The logs don't say whether that was meant as a stop.

| Cause | Evidence |
|---|---|
| **The right answer was not on offer.** Our reader took video titles on YouTube for plain text, which can't be clicked (see below). The list was then cut to 45 elements, which dropped most titles and kept six buttons called "More actions" | "Click on the first video": 90 elements read, 0 videos offered; Holo clicked "Show more" |
| **"Open X" was looked up as an installed app first**, and the screen was not consulted when that failed | "Click on the fern video" became `open "fern video"`: "no installed app called 'fern video'" |
| **The step was written without seeing the screen**, so misheard names could not be put right | "Snazi Labs" (Snazzy Labs), "COT3GG" (t3.gg) |
| **Harmless clicks asked first** | Opening a bookmark and following a link: "It may not be easy to undo" |

Entry 14 in [decisions.md](../decisions.md) names the second and last causes, but not the first. A better model alone would
not have fixed the first one.

## Small test

A home-made copy of that YouTube page (6 videos, with "fern" both in the sidebar and as a video's channel) and 9 of the
real requests. Holo-3.1-4B Q4, one model call from the user's own words, no planning step. Only the first action is judged.

| What Holo gets | Right | Of 6 video requests | Median |
|---|---|---|---|
| Flat list, titles clickable | 4/9 | 2 | 4.0 s |
| Screenshot, 1280 px | 6/9 | 3 | 6.4 s |
| List grouped as people see it (title, channel and views in one line; page areas named), writing a reason first | 7/9 | 6 | 4.4 s |
| Same, action only | 7/9 | 6 | 1.6 s |
| Screenshot, thinking on, only 3 requests that failed without it | 2/3 | 2 of 3 | 9.8 s |

- With the flat list and with the screenshot, "the fern video" went to the channel in the sidebar, as it did in Dive Makeup.
- The remaining errors with the grouped list were about where to go: "Open Twitter" pressed New Tab, and "Gmail" became an
  app or a wrong address.
- Limits: one page, nine requests, run once, and the grouping was written by hand after seeing the flat list fail. It
  shows a direction, not a success rate. Making such groups from real pages is not built.

## Is it Safari, YouTube, or us?

Us. Measured the same day by a Sonnet subagent, reading only, one screen each. The cause was then confirmed on a made-up
page: the same link is listed as `link` on its own and as `text` inside a heading.

YouTube puts a title's link inside a heading. `visit` in `desktop/macos_tree.py` notes a heading as plain text and returns
without looking inside, so the link is lost. Chrome shows the same result as the Safari log. Safari's raw tree was not read.

| | Depth | Listed | Left after the cut to 45 | Title clickable for macOS | In our list |
|---|---|---|---|---|---|
| T3 Code | 29 | 93 | 32 | 12 of 12 threads | 12 of 12, works |
| Discord | 30 | 124 | 42 | channels yes, messages no | 1 of 20 channels left after the cut |
| YouTube (Chrome) | 26 | 102 | 37 | 6 of 6 videos | 0 of 6 |
| X | 20 | 95 | 36 | the post as a whole, not its text | text only, then cut |
| Reddit | 27 | 127 | 33 | 10 of 10 posts | 10 of 10, but both feed posts cut |
| BBC News | 20 | 59 | 44 | 8 of 8 headlines | 8 of 8, but at most 1 left after the cut |

- Deep nesting is normal and not the problem: T3 Code is among the deepest and works.
- The cut is as harmful as the lost links. It gives links few points, so menus and sidebars push out the content. With
  the links repaired, only 1 of 6 videos was left after the cut.
- In all four sites each video, post or headline has a container of its own, repeated for its neighbours. General code
  could use that to form items.
- The cut was measured with a general "click on the first ..." request. Another request would keep other elements.

## What others do

- [H Company's guide](https://hub.hcompany.ai/agent-loop) for Holo: the original task plus a new screenshot at every step,
  at most the last 3 kept, thinking on, one action at a time. It doesn't mention element lists. We used Holo with short text
  commands, thinking off, and a list, which is not how the guide describes it.
- [Skydive's help page](https://help.openai.com/en/articles/20001745-using-skydive-on-your-mac): moving the mouse or
  typing can pause it, and it may go on afterwards. New instructions can be given while it works. It doesn't list what
  Skydive asks about first.

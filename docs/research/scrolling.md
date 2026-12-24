# How scrolling should work

Research of 2026-12-24/25. Nothing is built. Measured in the test browser (Chromium, in the background, signed in nowhere), in a small native
test window, and with 39 calls to Flash-Lite. The scripts are outside the repo, in `~/.local/share/openskydive-research/scrolling/`.

## In short

- **Why it is poor:** the model can only say "up" or "down", one scroll is always 70% of the visible part, the model never hears where on the
  page it is, and "done" only means that something changed.
- **Recommended:** two tools. `scroll` moves by a number of screens, `scroll_to` goes to a percentage of the whole length. Both take the number of
  any thing in the part to scroll. The list says where the main part is now. Code does the moving, reads the position again, and tells that.
- **Without the mouse in most cases:** a page can be asked to show the text nearest to the goal, and a native window's scroll bar can be set.

## Causes

| In the user's four requests | What happened |
|---|---|
| "Half way", twice | One scroll of 70% of a screen. Once the model called it complete right away, once after a second look |
| "To the bottom", first page | One scroll, called complete, reported as done |
| "All the way to the bottom", second page | Five scrolls, 2.4 s apart, about 1.2 s of each for the model. The user pressed Esc during the fifth |

1. **The tool can't say it.** `scroll` has only `direction` (`prompt.py`). The model's thought was "I will scroll down to the bottom of the page" each time.
2. **It isn't told the position.** The result says which texts appeared. A cloud model also gets some text from below, and may guess from it whether
   there is more, but only what could be read in 0.25 s. The local model gets nothing.
3. **The check is too weak.** `_finished` in `loop.py` asks whether the screen changed. After any scroll it did.
4. It is a mouse wheel, not accessibility. That isn't the cause: `Desktop.scroll` could already go further with `by`.

In one of the four, the list had no main content at all. Then there is no text to tell which part is meant, and the wheel goes to the middle of the window.

## How far: what the model says

Both were tried on one made-up page with two scrolling parts, with a line telling the position:

- **A, two tools:** `scroll(direction, screens, id)` and `scroll_to(percent, id)`
- **B, one text field:** `scroll(to, id)`, where `to` is "50%" or "+1"

| Flash-Lite | A | B |
|---|---|---|
| Usable answers to scroll requests | 17 of 17 | 7 of 16 |
| "Half way" | 50% once, 2 screens once | broken both times |
| "Bottom", "top", "two thirds" | 100, 0, 67 each time | "bottom" broken both times, the others right |
| "A tiny bit" / "scroll down" / "a lot further" | 0.3 / 1 / 2 screens | mostly broken |
| "The list of jobs on the left to the end" | the right part, both times | the right part, both times |
| Three other requests (click, answer, open) | right | right |
| Longer prompt | +610 characters (6%) | +356 |

B's broken answers left out `to` and had fields of `type` instead. This is one wording each and one page, so it shows the direction, not a rate.
"Half way" as "2 screens" came from the line "4.0 screens long": two screens down is 67% there. So the line should give the percentage and how many
screens are **left**, not the length.

Not recommended:

- **Fixed words** (a bit, a screen, top, bottom): can't say "two thirds" or "half way".
- **A target text or number:** what has a number is already in view. Going to a text exists already: marks, and `look` for a title further down.

No phrase is matched anywhere. The wording only explains the scale.

## Where: which part

`id` is any numbered thing in the part to scroll, 0 for the main part. Code goes from there up to the column around it, as `Desktop.scroll` and
`Desktop.column` do now.

- Measured: with an entry of the left list, only that list moved, and the other part and the page stayed.
- An area name ("sidebar") doesn't work: on the test page both parts are under "main content".
- With a dialog in front, 0 means the dialog. `main_text` already does that.
- **Gap:** a column counts only from 40% of the page's height, so a small scrolling box, such as a code box or a short list in a dialog, isn't found.
  A part without anything numbered can't be named either.
- **The main part can be guessed wrong.** On one documentation page the longest text in view was in a code box, and the position came out as 0%
  instead of 50%. Boxes below 40% of the page must not count as the main part; then the page itself is used. The same when there is no main text.

## How to move

| Way | Chrome pages | Parts inside a page | Native windows | Exact | Speed | Needs |
|---|---|---|---|---|---|---|
| **`AXScrollToVisible` on a text** | yes | yes | not offered by the text view and table tried | to the nearest text, then it is in the middle | at once; 1 to 2 s where the page animates | nothing |
| **Scroll bar's `AXValue`** | Chrome shows none | none | yes | text view within 1 point of 100, table exact | 2 ms | nothing |
| Wheel, many small steps (today) | yes | where the pointer is | yes | yes, if the distance is known | 7500 points/s at most: 5 s for a long article | moves the pointer |
| Wheel, one big step | not tested | not tested | not tested | – | – | moves the pointer |
| End, cmd+down | not tested | only the part with the focus | varies | only the two ends | – | the keyboard; in a field it moves the caret |

**Finding the text to ask for.** Chrome answers one question (`AXUIElementsForSearchPredicate`) with all texts of a page: 4356 in 9 ms. The place of each
is known also out of view. A sample of 150, then the ones around the best, is enough.

**Measured,** going to 50, 25, 100 and 0% (some also 75%), against what the page itself says:

- In the last version, 27 of 28 moves on made-up pages and two real sites ended within 3 points of the goal. Wikipedia, the Python docs and zen-browser.app
  were within 1 in the run before. Every "top" and "bottom" was exact.
- The miss: yle.fi's front page stopped at 41% instead of 50%. There was no text nearer, and the pretended wheel didn't move it. Perhaps the cookie
  question was in the way; not checked.
- 0.25 to 0.5 s in all on normal pages, whatever the length. 1.7 to 3.7 s on pages that animate their scrolling. The user's five scrolls took 11 s.

**So:**

1. A native scroll bar: set it.
2. A web page: ask for the text nearest to the goal, or for the last or first one.
3. The wheel, with the distance that is left, where neither helps: a long stretch without text, or a goal already in view. A text in view moves
   nothing, so **`scroll` by up to half a screen always needs the wheel** on a page.

Wait until the page has begun to move and then stands still for 0.3 s. With less, my script moved again in the middle of an animation.

## Reading the position

Chrome has no scroll bar, no page height and no position in accessibility: the page's frame is only the visible part. But the real place of the
outermost texts of a column tells how much is above and below.

- **Right within 3 points** on made-up pages and six real sites, apart from the code box above. A feed with pictures was 7 off at 90%.
- **Cost:** 5 to 14 ms once the texts are known, 50 to 160 ms in all. Reading every text took 0.4 s on Wikipedia, and one hidden text with a
  false place spoiled the result. So only the first and last 25 of the column.
- Hidden texts and empty space at the ends make 0 and 100% a little off. So "at the end" should mean: nothing of the column is further on, or asking again moves nothing.
- Native windows: the scroll bar's value.

**What the model should see:** one line at the top of the list, such as `Scrolled to: 40% of the main part, 2.1 screens left below`. After an action the
result says the same: `Scrolled to 50%`. When the position isn't known, no line: never a guess.

## Pages that grow

"To the bottom" should mean the end of what the page loads by itself, within a limit:

1. Go to the last text. Wait 1 s for more. If the column got longer, go again.
2. Stop after 5 rounds or 10 s, whichever is first, and say so: "Scrolled down 5 times. The page keeps loading more."

| Made-up feed | Result |
|---|---|
| 60 posts, more after 0.3 or 0.9 s | the real end, in 3.1 and 4.5 s |
| Endless | stopped after 5 rounds, 2.1 s, and said that it still grows |
| More only after 2 s | **stopped too early** and took it for the end |

The last one can't be told apart without waiting longer, so the message should be "the end of what has loaded". A real feed doubled its length on
reaching the end. It was only looked at once, and the loop was not run on it.

- **Percentages in a feed** are of what is loaded, and go down when it grows. They are not corrected afterwards.
- **Bars that stay in place** don't matter much, as the text lands in the middle. Their own text must not count as the end.
- **Lists that only keep what is in view** (some chats and mail apps) have no text further on. There it is wheel and look again. Not tested.
- **Folded text:** never ask for one in a fold, as that scrolls inside the fold (decision 39). `Passage.tucked` knows them.
- **Esc:** check before every move and while waiting. A single jump can't be cut in half, and nothing more is sent. What was reached is told.

## Checking that it got there

Code compares the position afterwards with the goal. `scroll_to` counts as done within 5 points, or at the end for 0 and 100. `scroll` counts when it moved by about
what was asked, or reached the end. Otherwise: "Tried to scroll to 50%, but it is at 41%", and "Please check". Sliders work this way already.

To reuse: `set_slider` and `_slide` for "tell the value it has afterwards"; `_bring` for up to three moves with the stop key, limits and the
same window checked before each; `_moved`; `Column` and `Passage`; `stepping_stone`; `evals/real/scrolling.py`, which has pages and the truth.

If the position can't be read, "to the bottom" may end as done only if a further scroll moved nothing.

## Would it help other tasks

Probably, but not measured:

- **Finding something further down:** the model can go on by several screens or jump to the end (contact details, prices) instead of stepping. It
  would also know when nothing is left, which it can't know now.
- **Text out of view:** the one search for all texts is much faster than the walk outward that stops after 0.25 s. The app could look for words in
  the whole page. A change of its own, for later.

## Both models

The moving, the position and the check don't depend on the model. The tools, the line and the rule should go to both. But the prompt was only tried
with Flash-Lite. Try Holo on the sets in [evals.md](../evals.md) first. If it gets worse, it keeps the old `scroll`, and that goes into
[cloud-and-local.md](../cloud-and-local.md).

## Size and risks

About 300 lines and tests: the tools and the line (`prompt.py`, `types.py`, `words.py`), position and moving (`macos_page.py`, `macos.py`, `base.py`,
`browser.py`), the loop and the check (`loop.py`), cases in `evals/real/scrolling.py`, docs.

- Two tools instead of one may pull the model to scrolling in other requests. Only three were tried.
- The position costs 0.05 to 0.16 s per look, against 1.1 s for the model.
- A wrong main part gives a wrong percentage. Better no line than a doubtful one.
- Jumping skips what lies between, so pages that load on the way may stay empty there for a moment.

Could come first alone: the two tools with today's wheel and a known distance. It fixes "half way" and "bottom", but takes up to 5 s on long pages.

## To decide

1. **What "to the bottom" means in an endless feed.** Recommended: up to 5 rounds or 10 s, then say that it keeps loading. The other way: once to the end of
   what is there now.
2. **Holo as well, or cloud first?** Recommended: both, after a try with Holo.

## Not tested

- The real mouse wheel. Events sent to the background browser alone had no effect; all wheel results are from the pretended one.
- The user's own Chrome, signed-in pages, Safari, and apps built like a web page (Slack, Discord).
- Real native apps. Only a text view and a table in a test window. That window came to the front for about 8 s, which was not intended.
- Whether the model stops properly at the second step, several steps with scrolling in them, and languages other than English.
- Holo with any of this.

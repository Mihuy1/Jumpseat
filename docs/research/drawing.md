# Drawing on the screen from the grouped list
2026-12-23. Question: can the model circle, box, underline and connect things on the user's screen from the list alone, without
a screenshot? Prototype: `evals/real/drawing.py`, of which only the free sketches are left. **Since built into the app** (entry 34 in [decisions.md](../decisions.md)); this is how it got there.

## What others do
- **Skydive** shows drawings, text and annotations in an overlay ([OpenAI](https://openai.com/index/meet-skydive)). They go away when
  asked or with an X ([help](https://help.openai.com/en/articles/20001745-using-skydive-on-your-mac)). Unofficial clients show pen strokes in image
  pixels ([notes](https://github.com/colonelpanic8/freefall/blob/main/docs/protocol.md)); OpenAI doesn't confirm that. Not found: whether
  drawings follow scrolling.
- **[Open-Dev-Society/OpenSkydive](https://github.com/Open-Dev-Society/OpenSkydive)** uses ids for controls and a 0–1000 grid for free drawing.
  **[teachy](https://github.com/VedSoni-dev/teachy)** says it re-reads the place of a marked control and hides the mark when it is gone. Read, not run.

## Measured
Gemini 3.5 Flash-Lite, 24 requests I wrote on five made-up pages, once each. Right: every meant thing marked, nothing else.

| The model gets → answers | Right | Median | Tokens in / out |
|---|---|---|---|
| list → ids, with exact words for a text in it | 24/24 | 1.11 s | 1357 / 168 |
| list with positions → coordinates | 22/24 | 1.13 s | 2391 / 196 |
| screenshot → coordinates | 20/24 | 1.63 s | 1626 / 248 |

- First scored 18 for screenshots. Two were marks around a whole video card with its picture, which is right but not in our list; the
  saved answers were judged again.
- One of the four screenshot misses is a near miss: a mark reaching just beyond the microphone button.
- Easy pages, tidy lists, one run, and no unseen set. Real sites are untested.
- **Right thing, not always a good drawing.** A text's place is often as wide as its column, so a circle around "89 €" is 480 points wide and
  arrows end beside short words. Labels sometimes cover a neighbour's text. The list has no pictures, so a video is marked without its thumbnail.
- **Free drawing**, six sketches: diagrams of simple shapes were readable. SVG looked much better than a list of shapes, but the
  water cycle had an arrow the wrong way and the layer mask was explained wrongly.

## Gemini 3.6 Flash on a part of it
Same day. 8 of the 24 requests, chosen to include all that Flash-Lite got wrong, once each, thinking `minimal` for both. Dollars per 1000 requests from
measured tokens and the [prices](https://aistudio.google.com/docs/pricing) of that day; those of 3.6 Flash double on 2027-01-01.

| | 3.6 Flash: right, median, $ | Flash-Lite: right, median, $ |
|---|---|---|
| ids | 8/8, 3.2 s, 2.18 | 8/8, 1.3 s, 1.01 |
| positions | 8/8, 2.6 s, 3.06 | 6/8, 1.2 s, 1.33 |
| screenshot | 6/8, 3.8 s, 3.65 | 4/8, 1.7 s, 1.45 |

- **With ids it brings nothing here** and is slower. It is better with coordinates, which the plan doesn't use.
- One of its two screenshot misses was an answer cut off at our limit of 2000 tokens.
- **Sketches** (3): from shapes it says more and is right; Flash-Lite's layer mask was empty boxes, and wrong as SVG. Two of its three SVGs were blank, cut off at the same limit.

## If it is built
1. **Ids only.** `marks` in the `answer` action: shape, id, words, area, a second id for an arrow, label. No separate action: it would wait for the
   screen to change and count as doing nothing. The model never gets or gives coordinates.
2. **Places from the reader.** `Item.rect` from the block in `grouping.py` (the prototype puts it together from ids), and the width of the words
   themselves instead of their column (`AXBoundsForRange`, untested).
3. **An overlay of its own**, one per display, under the panel and click-through. Not the ring, which is cleared when a request ends.
4. **Clearing:** Esc, a new request, scrolling, or another window. Moving the mouse must not clear it. Read again just before drawing.
5. **Later:** following a scroll, step by step with "next", free sketches in a window of their own.

Blocked windows stay blocked: the model gets no list there, so nothing can be shown in them. That includes macOS security settings.
Canvas apps, photos and videos have nothing in the list; only a screenshot could help there.

## The pen look
Same day. The marks look drawn by hand with a marker: a loose loop that runs a bit past its start, a curved arrow with a two-stroke
head, and labels in Bradley Hand (else Noteworthy or Marker Felt). Boxes and underlines are straight lines of one width, drawn with a
steady hand: at the corners they run a little past or stop a little short. The small differences come from the mark itself, so a
repaint draws the same line. On the screen the pen draws one mark after the other, 0.3–0.6 s each, and writes the label when its mark is done.

- **Marks span the words.** The saved pages give a text, and a title link, the rect of its whole block, often a column. When painting, the
  width of a one-line text (26 points high or less) or link (22 or less) is worked out from its words with a font of 0.875 × that height,
  plus 5 %, never wider than the rect. **It is an estimate, and assumes the words start at the left**: centred or right-aligned text
  would get its mark in the wrong place, and the rect alone can't tell. Buttons, fields, areas, taller rects and whole items stay as they
  are. Resolving, judging and prompts are unchanged.
- **The app doesn't estimate:** it asks for the pieces of text in the element, which have their exact places.
- **Keeping off other things.** A circle gets flatter where words are close above or below. A label takes the place beside its mark that
  covers the least of the other elements in the list. Pictures are not in the list, so a label may cover one.

This is our own idea of a hand-drawn look: no description of what Skydive's marks look like was found (one more search;
[MediaPost](https://www.mediapost.com/publications/article/420110/openai-voice-vision-app-can-run-a-marketers-mac.html) only says it
circles things on an overlay). Tried on saved answers, offscreen; not yet on a real screen.

# Writing training Requests

Instructions for the authors of `data/<language>.jsonl`. The examples train a classifier that maps one
short spoken Request to a user's computer to one of twelve intents. Write what a real person would say
aloud, as a Speech model would transcribe it. This file is all the background you need.

**Do not open** any other dataset, benchmark, result or research document: nothing in
`evals/instant/` outside this directory, `docs/research/`, `runs/`, `tests/`, or another author's file.
Some of them hold test Requests, and seeing those would spoil the experiment.

## Row format

One JSON object per line, UTF-8, no blank lines:

`{"text": "...", "language": "sv", "label": "back", "family": "sv-x-back-wrong-link", "category": "colloquial"}`

- `family`: `<language>-x-<slug>`, one idea expressed in 1 to 4 clearly different sentences, never one
  sentence with a word swapped.
- `category`: a short snake_case kind, such as `direct`, `polite`, `colloquial`, `context`, `filler`,
  `speech_error`; for `defer` the reason, such as `named_destination`, `tab`, `volume`, `negation`.

## Labels

| Label | Meaning |
| --- | --- |
| `scroll_up`, `scroll_down` | Move the page or view that way: unspecified, small, half or whole screens. The direction must be clear. |
| `scroll_top`, `scroll_middle`, `scroll_bottom` | Go to the very start, the halfway point or the very end of the whole page. |
| `scroll_more` | Continue the last scroll a little further. No direction named ("a bit more"). If a direction is named, it is `scroll_up` or `scroll_down`. |
| `repeat` | Do exactly the last Action again ("again", "same again"). |
| `open_app` | Open, start, show or switch to one named desktop app. |
| `close_app` | Quit or close one named desktop app in the ordinary way. |
| `back`, `forward` | One step back or forward in browser history, without naming the destination page. |
| `defer` | Anything else, even if it sounds similar. |

These all `defer`:

- Back or forward to something named or described: home page, front page, inbox, cart, results, an article,
  a site, a chapter, a page number, the next page of a list. "The previous page" alone is still `back`.
- Several history steps, the whole history, opening the history list; reload.
- Anything about tabs or windows: next, previous, move, close, reopen.
- Levels and values, including small amounts up or down: volume, brightness, zoom, text size, playback speed,
  temperature, price filters, numbers in a field.
- Seeking in or skipping video, music, podcasts and slides; moving meetings, files, items or layers up,
  down, back or forward; forwarding or replying to messages; undo and redo.
- Scrolling to a described thing, until something happens, sideways, automatically, in a specified pane,
  or by centimetres, pixels or lines.
- Closing or opening "it", "that", everything, an unnamed app, several apps; force quit, hide, minimise,
  restart, install, update; websites, files, folders, documents, settings; doing something inside an app.
- Two Actions, corrections ("up, no, down"), cancellations, negations, conditions, "later".
- Questions about how something works, quoted or mentioned commands, dictation, statements, small talk.
- "Again" and "more" about something that is not the last Action ("play that song again", "more results").

If two fluent speakers could disagree about the label, leave the sentence out.

## Apps

For three quarters of `open_app` and `close_app` rows, spread names evenly over: Chrome, Safari, Slack,
Spotify, Discord, Terminal, Notes, Zoom, Visual Studio Code, Calculator, Firefox, Mail. Use other real desktop apps
for the rest (nothing that is mainly a website). Inflect names as speakers do. Use the same names just as often in `defer`
rows, so that a name alone gives nothing away.

## Amount

About 700 rows per language: roughly 30 for each of the eleven Actions and 370 for `defer`. About a
third of the `defer` rows should be near misses that share the key words of an Action, spread over all
eleven Actions and all the reasons above; the rest should cover the other reasons and ordinary unrelated
Requests to a computer.

## Quality

- Write every sentence yourself. No scripts, templates, slot filling or lists of synonyms run through a
  frame. A script may only format or check what you wrote.
- Vary length (1 to 20 words), structure, register, verb, and whether there is a verb at all. Include
  fragments, impatience, reasons ("I missed something up there"), and plain everyday commands. Most people
  are brief, so at least 40% should be 5 words or fewer.
- No more than 10% polite wrappers, 10% filler words and 8% plausible Speech model errors
  (homophones, split or merged words). Vary case and final punctuation somewhat.
- In `fi` and `sv`, write the spoken language of adults and young people, not translated English.
  In `fi-en` and `sv-en`, mix as bilingual people do: an English verb with native inflection, a native sentence with
  an English computer term, or the reverse. Every row needs both languages. Avoid word-by-word alternation.
- Check afterwards: `python3 evals/instant/minilm/expanded/check.py <language>`. Fix every error,
  then read the whole file once more for wrong labels and unnatural sentences.

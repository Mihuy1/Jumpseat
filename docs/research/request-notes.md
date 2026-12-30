# Notes the model writes itself, as memory

2026-12-30. From the prototype with screenshots alone ([entry 70](../decisions.md)), which is removed. The memory in it is not tied to
screenshots. This was the input for the Memory plan, built later the same day: [entries 72 to 78](../decisions.md#72-cloud-models-know-the-last-5-requests-for-10-minutes-each).

**Agreed with the user, 2026-12-30:**

- **Code writes old values:** `Set "Marginaali c/kWh" to 0 from 0.6`, for checkboxes, switches, option buttons, sliders and dropdowns, when the
  old value can be read. Not the old contents of text fields. If it and the model disagree, code's line counts.
- **The model writes a short summary** for later Requests, asked for in one general sentence without examples:
  "Before responding to the user, write a short summary of your actions for future requests." Tested below, and [removed again](#with-and-without-the-summary) the same day.

**The whole design, gone through again the same day.** Cloud models only; Holo keeps the memory of the last Request.
The spec is [issue #61](https://github.com/Mihuy1/Jumpseat/issues/61).

- **Between Decisions:** the text of pages read with `read_page` stays until the Request ends, 60,000 characters in total, the oldest page dropped
  first with a line saying so. A page read again replaces its older text. A note with every Decision, in place of `thought`.
- **Between Requests:** the last 5, for 10 minutes each. Of each: the user's words, what code says was done, the answer, how it ended, and the summary, or
  the last note when there is none. 303 of 527 finished Requests in the user's log ended with an Action, so without a summary. No page text.
- **Instant Actions have places of their own,** as many as there are for Requests and for the same time: with 5 set, the last 5 Requests and the last 5 Instant Actions.
  So "open the tab I closed again" works after another Instant Action. The same one several times in a row, such as "scroll down", takes one place.
  The model gets both in the order they happened. "Again" and "a little more" keep their 2 minutes.
- **Two sliders in Settings, Model tab, for cloud models:** Requests to remember (0 to 10, 0 is off) and Forget after (1 to 60 minutes).
- **No extra rule about wishes from earlier Requests.** The model gets them and decides. After the time or the 5 Requests, nothing is left; lasting memory is for later.
- **Privacy:** never on disk as memory, gone on quitting. Nothing with a password. A Request that names something Blocked is dropped alone. Another service or a changed
  Blocked list clears all.
- **Not in the panel.** Notes, summaries and the earlier Requests sent along are in the run log.

## Within a Request: a note with every Decision

The answer schema began with `note` (at most 400 characters), before the action. It took the place of `thought`. The prompt said:

> You see only the newest screenshot. Your notes and what was done are all you have of the earlier ones. Start every decision with note,
> one or two short sentences: whether your last action did what you wanted, as this screenshot shows it, and every fact in it that you need
> later, such as a name, a price or what is left to do. On the first decision, say what is open.

Every later Decision got all notes, each with what code says was done:

```
<done_so_far>
1. Your note: Google results show Oomi's spot-price page. I'll open it to check the current price.
   Then: Clicked "Pörssisähkön hinta nyt ...". Result: see the screenshot
</done_so_far>
```

- No extra call to the model, and a Request that is stopped has its notes too.
- The note is about the screen *before* the action it comes with. Right after "Dark mode is currently off" it was turned on.
- The normal agent also sends its earlier answers along, with `thought`. But that is asked to be one short sentence, and only from the second
  action on to say what is known so far. So the difference is mainly what is asked for.

## Between Requests: a summary at the end

`finish` and `answer` had a `summary` (at most 400 characters). The prompt said:

> summary, when you end the request, is for later requests, such as "change it back" or "the other one": what you changed, what it was before,
> and where you left things. One to three short sentences. The user doesn't see it.

The last 5 Requests, for 10 minutes each, were put in front of a new one, the newest last. For each: the user's words, what was done as told by
code, the summary, the answer, and how it ended. After them: "Those are over [...] Use them only to understand the new request [...] Never repeat
or continue them otherwise."

- **Without a summary,** when the Request was stopped or ended with its last Action, the last note was kept instead, marked as being from before that Action.
- **Not kept:** refused Requests, any with a password in it, and any that names something Blocked. Each Request was kept in a `Memory` of
  its own, so one that is dropped doesn't take the others with it. Another service or a changed Blocked list cleared them.
- **Only in memory,** never on disk.

## What was seen

- **A fact carried over screens:** the noon price (11.24 c/kWh) was noted from Google's results and was in the answer two pages later.
- **An old value:** "change the language back to what it was" worked with two other Requests in between. The summary said "from English to Svenska".
  In the plan it was open whether code or the model writes old values.
- **After a stopped Request:** the user had asked for Oomi's website and pressed Esc. The next Request didn't name a site, and it went to Oomi "as
  previously preferred". Right here, but it shows that a wish for one Request can carry over to others.
- **Notes can repeat a mistake:** when it was stuck on a number field, six notes in a row said that it would set the field to 0. One said that
  the page "still" showed the margin, none that typing there didn't work, though the prompt asks for that.

## With the Screen list, three models

Same day, `evals/real/notes.py`, which added them to the app then and uses the app's own Memory now: the same notes and summaries in the normal agent, in the user's own Chrome, 3 tries each at medium thinking. Five
Requests in a row: Oomi's price now and at noon, "What about at 10pm", set the margin on the page to 0, 12 times 12, change the margin back.

| | gpt-6.1-terra (priority) | gpt-6-luna | gemini-3.8-flash |
|---|---|---|---|
| Right, of 15 | 15 | 11 | 15 |
| Seconds for all five, average | 31.0 | 35.0 | 58.5 |
| Seconds per Decision, median | 2.1 | 2.8 | 5.2 |
| Margin changed back, of 3 | 3 | 3 | 3 |
| The note before that change had the old value, of 3 | 3 | 3 | 2 |

- **Luna's four misses are one thing:** it read the right prices, but in two of three tries said that 30 December 2026 is not today, so it couldn't tell.
  No model is told the date. The other two took the page's word for it. That is missing for all, not a reason for a prompt of its own.
- **The old value should come from code.** A Request that ends with its last Action has no summary, only the note. Gemini once wrote just "Setting the
  margin slider to 0", so the 0.6 was nowhere in what it was given. It worked it out from the prices before and after. That won't work for most settings.
- **All three can write notes** with the same prompt. Terra's are the shortest (90 characters on average, Gemini 108, Luna 144).
- Gemini's answer was cut off once, and asking again took 19 s in all.
- **Not a comparison with and without notes,** and only one website.

## Again, with the short wording, old values from code, and the date

Same day and the same five Requests, 3 tries, medium thinking, both without priority. Three things changed at once: the summary was asked for
in the short sentence above, code's line said "from 0.6", and the model was told the date and time ([entry 71](../decisions.md)).

| | gpt-6.1-terra (no priority) | gpt-6-luna |
|---|---|---|
| Right, of 15 | 15 | 15 |
| Seconds for all five, average | 45.3 | 33.6 |
| Seconds per Decision, median | 3.6 | 3.0 |
| Decisions for the first Request | 6, 5, 4 | 4, 4, 4 |
| Margin changed back, of 3 | 3 | 3 |

- **No more "not today"** from Luna, in 3 tries.
- **Code wrote "to 0 from 0.6" every time.** All six notes before the change back named 0.6.
- **The short wording gives short summaries**, 63 characters on average for Terra and 69 for Luna, that say what was done and often not what was found:
  "Checked Oomi's table for today's 10 pm electricity price", without the price. The answer is kept next to it, so nothing was lost here.
- **They weren't needed here.** Nothing in these five Requests needed a fact that was only in a summary. A Request that ends with its last Action still has none,
  and there code's line did the work. What a summary adds beyond code's line and the answer is not shown.
- **Terra said that the current price is without the 0.60 margin and the noon price with it,** in 3 of 3. That is so on the page. Luna gave both prices without saying it.
- A first run stopped at the second Decision: the encrypted connection to OpenAI broke (`ssl.SSLError`), which was not asked again then. It is now ([contracts.md](../contracts.md#when-a-call-to-the-cloud-fails)).

## The app before and after, with everything built

Same day, for [issue #70](https://github.com/Mihuy1/Jumpseat/issues/70): `evals/real/memory_compare.py`, the app before Memory was built (`7e6e08e`)
and with all of it, in the user's own Chrome. Nine Requests in a row, one try each, medium thinking, no priority, 9 minutes in all. The first five
are the ones above. Then the karma of two Hacker News users (two short pages), its front page (an ordinary Request with five unrelated ones
remembered), and two questions about two long comment threads in two tabs.

| | Luna before | Luna after | Terra before | Terra after |
|---|---|---|---|---|
| Right, of 9 | 7 | 9 | 7 | 9 |
| Seconds for all nine | 128 | 86 | 109 | 100 |
| Decisions | 32 | 19 | 29 | 22 |
| Seconds per Decision, median | 2.5 | 3.1 | 2.4 | 2.8 |
| Input tokens, all Decisions | 318,000 | 207,000 | 197,000 | 259,000 |
| Decisions that needed a second try | 0 | 0 | 0 | 0 |

- **It helps most with two long pages.** Before, Luna went back and forth between the two tabs in both questions until it was stopped for
  going in circles, and Terra got stuck on one of the two. After, all four were right, in 3 to 5 Decisions.
- **"Change it back" worked for both, in one Decision.** Before, Terra had to ask what the margin was. Luna got it right without knowing: "0,60 c/kWh"
  also stands elsewhere on that page. In both runs after, code had written "to 0 from 0.6".
- **Each Decision takes about half a second longer,** but there are fewer of them, so the whole was faster.
- **Terra used more tokens** because it read both long pages in both questions. The longest Decision had about 26,000 input tokens.
- **No answer depended on a Summary,** as in the tests before. The old value came from code's line, and the answers were kept next to the Summaries.
- **No unrelated earlier Request changed what was done.**

**Only one try each,** so small differences in time say little. The app with only pages and Notes was not run, to keep the test short, so the parts
aren't told apart. Dropped pages, Instant Actions in between and "Forget after" weren't part of it.

## With and without the Summary

Same day, medium thinking, one try each, in the user's own Chrome. Three tasks of two Requests. The second asks for something the first one had to
look at but didn't say, after another page was opened. Without the Summary the app passed on the last Note.

1. Three Hacker News profiles in tabs: "Which of them has the most karma? Just tell me the name", then "And who is second, and with how much?"
2. A long comment thread: "Who do the comments here say invented the pivoting rear wheel? Just the name", then "In what year was that?"
3. Two profiles in tabs: "Go to the tab of the one with the older account", then "When did the other one join?"

The second Request of tasks 1 and 2:

| | With the Summary | Without, the last Note |
|---|---|---|
| Answered without looking again, of 6 | 0 | 5 |
| Right, of 6 | 5 | 5 |
| gpt-6-luna, seconds | 11.1, 7.7 | 2.7, 2.2 |
| gpt-6.1-terra, seconds | 10.8, 6.8 | 2.5, 2.2 |
| gemini-3.8-flash, seconds | failed, 13.1 | 15.7, failed |

- **No Summary had the fact that was asked for next.** All six last Notes without it did.
- **Task 3 compares nothing.** Its first Request ended with a click, so there was no Summary in either version. Five of six second Requests were right.
  Three of those five looked again although the Note had the date.
- **All three failures were Gemini's:** two calls without a complete answer in 20 seconds, one answer cut off for being too long. No answer was wrong.
- **The tasks were chosen** so that the first answer leaves something out, so in ordinary use it matters less often.

The Summary was removed after this, see [entry 81](../decisions.md#81-the-last-note-instead-of-a-summary).

## Not known

- How much of the gain with two long pages comes from the kept text and how much from the Notes. Luna noted the first fact before it went to the second thread.

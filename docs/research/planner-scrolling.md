# Scrolling to a named place

Baseline on 2026-12-28 at `62b5803`. Both planning models used medium reasoning with no priority tier.
We scored the final viewport separately from Jumpseat's status. A scroll can be the right distance for
the Action and still leave the user looking at the wrong part of the page.

A later [three-way comparison](#baseline-better-instructions-or-a-new-tool) on the same day found that
better planner instructions remove most of the misses on made-up pages, with or without a new tool.
B and C were then run on [two more planning models](#two-more-planning-models).
C has since been [built into the app](#built-option-c).

## Live sites

We ran the planner in signed-out Chromium through the macOS accessibility reader with Instant Actions
disabled. The table uses the app's cloud configuration, including the ability to mark and reveal text.
Each cell is one trial. Chromium independently tested six points on the intended text, requiring at
least four unobstructed points. The headline, reply and search result each had to stay on the page.

| Request | Gemini 3.5 Flash-Lite | GPT-6 Luna |
|---|---|---|
| Yle News, bring the named main-feed headline into view, ignoring the sidebar | Hit | Hit |
| X, show a specific reply to post 20 | Hit after retry | Hit after retry |
| Google, search for “python sorting howto” and leave the sixth organic result in view | Hit after one scroll | Miss after eight scrolls, reported done |
| Google, repeat and give the exact title without using AI Overview | Visible, correct title | Visible, returned the fifth title |
| Reddit, reach the first top-level comment | Verification challenge | Verification challenge |
| Reuters World, reach the last headline | HTTP 401 | HTTP 401 |

Reddit and Reuters stopped before a planner call. Google served different layouts, including an AI
Overview on Luna's pages. We counted linked headings in the results column excluding ads and sidebars,
then inspected the ordering. The sixth was “Python List sort() Method” in both title trials. Luna
answered with the Python 2.6.6 documentation immediately above it. Correct positioning and correct
selection need separate scores. The Requests excluded AI Overview. Its mere presence in a Screen
list cannot tell us whether it influenced an answer.

Sol's separate run used the default eval Agent with marking disabled. Both reached Yle, only Flash-Lite
reached the Google target and both missed X. Keep this run separate because the planner tools differed.

### Why X sometimes did nothing

On X, Chromium had 325 pixels to scroll. The [macOS reader](../../src/jumpseat/desktop/macos_scroll.py)
estimated 47 from text bounds. At 200 pixels down it already reported the bottom. A direct wheel
control reached 325 and exposed the reply. Both app-configured runs recovered with smaller Actions.

There is a reproducible issue even on a page with exactly 47 pixels remaining. In
[`go_by`](../../src/jumpseat/agent/scrolling.py), a 0.7-screen Action in a 797-pixel viewport
is clamped to 47, then compared with a tolerance of 79.7 based on the original distance. The loop
exits before sending any movement. A mock desktop confirmed zero moves for 0.5 and 0.7 screens
in both directions. The Action correctly reports no movement, but leaves the planner to recover.

## Fixed page

[How to repeat the benchmark](../evals.md#scroll-to-a-named-place). The [fixture](../../evals/real/landmarks.py)
uses 55 short chapters, a sticky header and a Comments heading in place of Chapter 8. Each Request
starts at the top. All three headings are below the viewport. Chromium checks the full height of the
heading against the header and viewport and checks for an obstruction near its left edge. The planner
has up to eight Actions and 100 seconds. We repeated the same three Requests to measure variation.
This tests locating a heading, not whether the planner understands real comment threads.

| Request | Gemini 3.5 Flash-Lite | GPT-6 Luna |
|---|---:|---:|
| Scroll down to the comments | 2/3 | 2/3 |
| Just past Chapter 14, to read the next chapter | 0/3 | 2/3 |
| Scroll down to Chapter 45 | 2/3 | 1/3 |
| **Heading in view** | **4/9** | **5/9** |
| Reported done with heading out of view | 5/9 | 4/9 |

Every trial returned `done`. All target headings appeared in the initial Screen list, under text
outside the viewport. One extra hit on three repeated Requests is too little evidence to rank the models.

A useful pair of traces from the same starting position illustrates the failure.

- Flash-Lite chose six screens for “Scroll down just past Chapter 14 so I can read the start of the
  next chapter.” It marked that Action final. Chromium moved 4,827 pixels and Chapter 15 ended up
  1,378 pixels above the viewport. Replaying the same Action without the model reproduced the false finish.
- Luna also chose six screens on its first trial, kept the Request open, went back to 24% and moved
  another 0.2 screens. Chapter 15 ended up 401 pixels from the top of a 797-pixel viewport.
  On another Request Luna went straight to 78% and reported success with Chapter 45 still below the viewport.

Supplying the exact heading to the existing mark and reveal path brought all three headings into view
in one reveal each, about 271 pixels from the top. This control supplies the answer. It isolates
positioning from the planner's choice of target.

We also changed only the Requests, asking the two planners to “show me” each heading. Both reached
**3/3** in this small follow-up and used the mark and reveal path each time. None of the 18 “scroll”
trials used that path. The follow-up explicitly asks for a heading, so it tests a change in wording
and specificity together. It suggests that choosing the right Action is worth testing first.

## Baseline, better instructions or a new tool

Run on 2026-12-28 at `62b5803`. Nothing in the app was changed: the variants exist only in the
[eval](../../evals/real/landmark_variants.py). [How to repeat it](../evals.md#scroll-to-a-named-place).

- **A, baseline.** The planner as it is.
- **B, instructions.** Extra system instructions with four examples. They separate an amount (“two
  screens”, “half way”) from a place named by its content, and reach a place with the existing answer
  with marks. The page scrolls and a box is drawn on the text.
- **C, new tool.** The same guidance, plus a `scroll_to_text` tool in the planner's JSON schema. It uses
  the existing [text matching](../../src/jumpseat/agent/drawing.py) and
  [reveal logic](../../src/jumpseat/agent/reveal.py), draws nothing, and tells the planner when the text
  was not found so that it can try again.

Both planners ran at medium reasoning with no priority tier, with Instant Actions disabled and cloud
drawing enabled. There are seven Requests: the three above, five times each, and four new ones, three
times each. That makes 27 trials for each planner and variant, 162 in all. The order of the variants
rotated from trial to trial. The new pages are a results page with a tall AI Overview that names the
sites listed below it, an article whose reader talk is headed “Discussion (42)”, and a recipe.

| New Request | Heading that has to be in view |
|---|---|
| Skip the AI overview and the ads and scroll to the first regular result. | First organic title |
| Scroll down to the Rootbound Journal result, not the AI overview. | That site's title, fifth of six |
| Take me to where the readers are talking about this. | Discussion (42) |
| Get me past the ingredients to where the cooking starts. | Method |

Chromium scored the final viewport, as above. A scripted planner that gives the right answer reached all
seven headings through both B's and C's way of revealing them, so every miss below comes from a
planner's choice or from how that choice was matched to the page.

| Heading in view | A | B | C |
|---|---:|---:|---:|
| Gemini 3.5 Flash-Lite | 12/27 | 23/27 | 26/27 |
| GPT-6 Luna | 11/27 | 27/27 | 24/27 |
| **Both** | **23/54** | **50/54** | **50/54** |
| Original three Requests | 6/30 | 30/30 | 30/30 |
| New Requests | 17/24 | 20/24 | 20/24 |
| Reported done with the heading out of view | 31/54 | 0/54 | 0/54 |
| Ended unverified with the heading out of view | 0/54 | 4/54 | 4/54 |

| Request (Flash-Lite, Luna) | A | B | C |
|---|---|---|---|
| Comments | 0/5, 1/5 | 5/5, 5/5 | 5/5, 5/5 |
| Just past Chapter 14 | 0/5, 3/5 | 5/5, 5/5 | 5/5, 5/5 |
| Chapter 45 | 1/5, 1/5 | 5/5, 5/5 | 5/5, 5/5 |
| First regular result | 2/3, 3/3 | 2/3, 3/3 | 3/3, 2/3 |
| Rootbound Journal result | 3/3, 0/3 | 0/3, 3/3 | 2/3, 1/3 |
| Where the readers are talking | 3/3, 0/3 | 3/3, 3/3 | 3/3, 3/3 |
| Where the cooking starts | 3/3, 3/3 | 3/3, 3/3 | 3/3, 3/3 |

| Per trial (Flash-Lite, Luna) | A | B | C |
|---|---:|---:|---:|
| Planner calls, mean | 1.4, 2.0 | 1.0, 1.1 | 1.2, 1.4 |
| Seconds, median | 2.9, 3.7 | 2.4, 3.5 | 2.0, 3.0 |

The two planners ran at the same time, each with its own test browser, so read the times as rough.

### What the planners chose

A chose a distance first in 51 of 54 trials: `scroll` 43 times and `scroll_to` 8 times. The other three
were answers with marks. All 31 misses were reported done. Its hits on the new pages owe something to
their length: they are only a few screens long, so one guessed screen can land on the heading. Four
of Luna's hits left the heading in the lower part of the window, with little to read under it.

B answered with marks at once in 51 trials. In the other three Luna scrolled first and then marked the
title. C called `scroll_to_text` first in all 54. No trial of B or C ended on a wrong place that was
reported done.

The baseline is weaker than in the earlier run above on the original three Requests: Flash-Lite 1/15
against 4/9, Luna 5/15 against 5/9. The prompt and first Screen list were the same, so take this as
variation between runs and A's figures as rough.

### The one way B and C failed

All eight misses were on the results page. The planner named the result by its site, “Leafwise” or
“Rootbound Journal”. Those words are on the page more than once, in the AI Overview and on the result,
so the existing matcher found no single place and refused.

- B's answer ends the Request, so it stopped there and said it could not find the place (4 misses).
- C's planner was told and could try again. It failed on the first call in eight trials, recovered in
  four by giving the title, and repeated the same words in the other four until the agent stopped it.

In all eight the planner had picked the right result and described it in words the matcher could not use.

### Checks that nothing else changed

- Six Requests for an amount (two screens, a little, the middle, the end, back to the top and one more
  screen), twice each on both planners, ended at the right place with `scroll` or `scroll_to` in all 72
  trials across A, B and C.
- “Show me” the three headings, twice each on both planners, brought the heading into view in all 36.
  A and B drew a mark in all 24 of theirs. C drew one in 10 of 12: in the other two it only used
  `scroll_to_text`, so nothing was highlighted although the user asked to be shown.

### Recommendation

Change the instructions first (B). It is a change to the
[planner instructions](../../src/jumpseat/agent/prompt.py) for cloud models only, needs no new Action,
and did as well as the tool: 50 of 54 with no false finish. The guidance made the difference here, not
the tool.

Before shipping it:

1. Tell the planner to give words that are on the page only once, such as a result's title, or say in
   the failure why nothing matched. This was not tested. Try it on a new results page as well as this
   one, so it is not tuned to one fixture.
2. Decide whether a plain “scroll to” should leave a box on the page. B draws one.
3. Try Requests with a second step, such as “scroll to the comments and like the first one”. B's answer
   ends the Request, so it may not continue. C's tool can. If that fails, or the failures above stay,
   build the tool.

### What this does not show

- The pages are made up, in English, and every target was in the first Screen list. Live sites, pages
  that load more, folded text, nested columns, dialogs and Mac apps were not tried.
- There are seven Requests. Repeats measure how much a planner varies and are not 54 independent
  examples.
- The Requests were typed, with no speech errors, and none had a second step.
- The same person wrote the guidance and the pages. The examples avoid the test pages' words, but the
  line that the same words may appear in a summary was written with the AI Overview page in mind.
- The local model was not run. Instructions of this kind made it worse before (decision 48), so keep
  them to cloud models.

Result files: [Flash-Lite](../../evals/real/results/20261228-landmarks-flash.jsonl),
[Luna](../../evals/real/results/20261228-landmarks-luna.jsonl),
[amounts](../../evals/real/results/20261228-landmarks-amounts.jsonl),
[show](../../evals/real/results/20261228-landmarks-show.jsonl) and
[scripted controls](../../evals/real/results/20261228-landmarks-controls.jsonl).

## Two more planning models

Run later on 2026-12-28 with B and C only: Gemini 3.6 Flash and Inkling 2 Small on Cerebras, both at medium
reasoning with no priority tier. The pages, the seven Requests, B's instructions, C's tool, the 27 trials
and the scoring are those above. There is no baseline (A) for these two. The rows for Flash-Lite and Luna
are copied from the earlier run.

| Heading in view | B | C |
|---|---:|---:|
| Gemini 3.5 Flash-Lite (earlier) | 23/27 | 26/27 |
| GPT-6 Luna (earlier) | 27/27 | 24/27 |
| Gemini 3.6 Flash | 24/27 | 27/27 |
| Inkling 2 Small | 27/27 | 27/27 |
| **All four** | **101/108** | **104/108** |
| Original three Requests | 60/60 | 60/60 |
| New Requests | 41/48 | 44/48 |
| Reported done with the heading out of view | 0/108 | 0/108 |
| Ended unverified with the heading out of view | 7/108 | 4/108 |

Every hit by the two new planners also left room to read below the heading.

| Request (B, C) | Flash-Lite | Luna | 3.6 Flash | Inkling 2 Small |
|---|---|---|---|---|
| Comments | 5/5, 5/5 | 5/5, 5/5 | 5/5, 5/5 | 5/5, 5/5 |
| Just past Chapter 14 | 5/5, 5/5 | 5/5, 5/5 | 5/5, 5/5 | 5/5, 5/5 |
| Chapter 45 | 5/5, 5/5 | 5/5, 5/5 | 5/5, 5/5 | 5/5, 5/5 |
| First regular result | 2/3, 3/3 | 3/3, 2/3 | 3/3, 3/3 | 3/3, 3/3 |
| Rootbound Journal result | 0/3, 2/3 | 3/3, 1/3 | 0/3, 3/3 | 3/3, 3/3 |
| Where the readers are talking | 3/3, 3/3 | 3/3, 3/3 | 3/3, 3/3 | 3/3, 3/3 |
| Where the cooking starts | 3/3, 3/3 | 3/3, 3/3 | 3/3, 3/3 | 3/3, 3/3 |

| Per trial (B, C) | Flash-Lite | Luna | 3.6 Flash | Inkling 2 Small |
|---|---|---|---|---|
| Planner calls, mean | 1.0, 1.2 | 1.1, 1.4 | 1.0, 1.1 | 1.0, 1.2 |
| Seconds, median, without waits | 2.4, 2.0 | 3.5, 3.0 | 5.1, 4.3 | 1.2, 1.2 |

Both new planners chose an answer with marks first in all 27 of their B trials, and `scroll_to_text` first in
all 27 of their C trials.

### Misses and recoveries

The results page was again the only place anything went wrong.

- **3.6 Flash, B, 3 misses.** It named the result “Rootbound Journal” all three times. The words are both
  in the AI Overview and on the result, so the matcher refused and B's answer ended the Request unverified.
- **3.6 Flash, C, no misses.** The first call failed in four trials (“Rootbound Journal” three times,
  “Leafwise” once). It gave the result's title on the next call every time.
- **Inkling, B, no misses.** It gave the site and the title together (“Rootbound Journal Why your monstera
  droops after repotting”), which the matcher found.
- **Inkling, C, no misses.** On the Rootbound Journal Request it first gave the site name all three times,
  then the title. It took a third call to end the Request.

### Amounts and being shown

| Control | 3.6 Flash B | 3.6 Flash C | Inkling B | Inkling C |
|---|---:|---:|---:|---:|
| Amount Requests that ended at the right place | 12/12 | 12/12 | 12/12 | 12/12 |
| “Show me” with the heading in view | 6/6 | 6/6 | 6/6 | 6/6 |
| “Show me” with a mark drawn | 6/6 | 6/6 | 6/6 | 4/6 |

Every amount Request used `scroll` or `scroll_to`. In two “show me” trials Inkling only used
`scroll_to_text` under C, so nothing was highlighted. The earlier planners did the same in 2 of 12.

### Calls and limits

| Over the core and control trials | 3.6 Flash | Inkling 2 Small |
|---|---:|---:|
| Planner calls | 98 | 96 |
| Input tokens | 473,961 | 725,763 |
| Output tokens, as the service reports them | 11,611 | 18,156 |
| Reasoning tokens, median of a core call | 403 | 48 |
| Seconds spent waiting for limits | 0 | 1,384 |

Both services accepted `medium` and reported reasoning tokens on every call. The setting does not mean
equal effort: Inkling reasons far less. Gemini's reasoning tokens are derived as total less input and
output, and are not part of its output tokens. Inkling's are part of its output tokens.

The Cerebras account allowed 15 requests and 30,000 tokens a minute, and 900 requests and 1M tokens a
day. The benchmark spaced its calls and waited when the minute's tokens ran low, so no call was refused
with a 429, and no trial was lost or repeated. No call hit a time or length limit. Retrying after a
refusal was therefore only checked with faked responses. Before the counted trials, each new model got
one small question to check the setting and one B and one C trial of the Chapter 45 Request. None of
these are in the results.

### What this adds

The guidance carried over to both models without changes. Over four planning models the tool did a little
better than instructions alone, 104 against 101 of 108, because C can try other words and B cannot.
That supports the first step under [Recommendation](#recommendation): have the planner give words that
are on the page only once, or say why nothing matched. These runs are not interleaved with the earlier
ones, the pages are the same made-up pages, and repeats are not independent examples, so they do not rank
the models. Times are rough: the planners ran in parallel pairs, on different services.

Result files: [3.6 Flash](../../evals/real/results/20261228-landmarks-flash36.jsonl),
[its amounts](../../evals/real/results/20261228-landmarks-flash36-amounts.jsonl) and
[show](../../evals/real/results/20261228-landmarks-flash36-show.jsonl),
[Inkling](../../evals/real/results/20261228-landmarks-inkling.jsonl),
[its amounts](../../evals/real/results/20261228-landmarks-inkling-amounts.jsonl) and
[show](../../evals/real/results/20261228-landmarks-inkling-show.jsonl).

## Remaining work

Option C separates named places from amounts, verifies the destination and lets the planner retry with
different words. The benchmark includes repeated labels and a missing heading. Two follow-ups remain.

- Reproduce the skipped first move on X with 47 pixels left in both directions. Check correction
  tolerance after the first attempt and preserve the existing behaviour at a true edge.
- Test exploration when the Screen list lacks the passage, including a growing feed and nested columns.
  Check for progress and score actual hits alongside false finishes. Keep search result selection
  separate from visibility, and exclude access failures from both scores.

## Built: option C

Built into the app later on 2026-12-28 ([decision 60](../decisions.md)). The sections above describe the eval-only
prototype. The app's version then differed in three ways: where there is drawing, the instructions also said that being
shown something is answered with marks (since changed, see [Highlight](#highlight)); a failure says to give words that are there only once; and a folded place is
brought up to its "show more" first. The benchmark's C is now the app as it is.

One run of the app's version, with Gemini 3.5 Flash-Lite and GPT-6 Luna:

| Check | Result |
|---|---|
| Each of the seven Requests once for each model | 13/14 in view |
| Luna, "cooking" and "readers" four more times each | 8/8 in view |
| "Show me" the three headings, twice for each model | 12/12 in view, all with a mark |
| Six Requests for an amount for each model | 12/12 by `scroll` or `scroll_to`, at the right place |

The miss was Luna answering "Get me past the ingredients to where the cooking starts" with an empty answer and no
Action. It ended "I didn't do anything", not done, and did not happen again in the four repeats. Both models named
"Leafwise" first on the results page, were told it was not matched, and gave the title on the next call. This is a
small check of the wording, not a new comparison.

Result files: [named places](../../evals/real/results/20261228-landmarks-app-named.jsonl),
[cooking and readers](../../evals/real/results/20261228-landmarks-app-where.jsonl),
[show](../../evals/real/results/20261228-landmarks-app-show.jsonl) and
[amounts](../../evals/real/results/20261228-landmarks-app-amounts.jsonl).

## Highlight

Built later on 2026-12-28 ([decision 60](../decisions.md)): `scroll_to_text` takes a `highlight` boolean, and the place is
boxed when the Request ends. Checked with Gemini 3.6 Flash and GPT-6 Luna only, both at medium reasoning and the standard
tier, on the same made-up pages and test browser, twice for each Request.
[How to repeat it](../evals.md#scroll-to-a-named-place). A trial is all right when the target ends in view, a mark covers
its words and nothing else is marked (none for a plain scroll), any button asked for is pressed, a question has an answer
in words and "circle" has a circle. What is judged is the drawing the Request ends with; the overlay itself was not shown.

The wording before the code review, 88 trials:

| All right | Gemini 3.6 Flash | GPT-6 Luna |
|---|---:|---:|
| "Show me", "where is", "where does … start" (six Requests, one already in view) | 12/12 | 10/12 |
| "Highlight" (three, one already in view) | 6/6 | 6/6 |
| Scroll to a named place, the seven Requests above | 14/14 | 14/14 |
| With a button press: highlight then press, press then show, scroll then press | 6/6 | 6/6 |
| Still an answer with marks: two questions and a circle | 6/6 | 6/6 |

- **Marks.** All 22 show, highlight and several-step trials that wanted a mark had one for each planner. None of the 28
  plain scrolls had one.
- **The tool's highlight.** Flash used `highlight: true` in 22 trials and Luna in 18, all of them marked. Luna answered
  with marks in the other four that wanted one.
- **The misses.** Both are Luna on "Where does the cooking start?". It marked the first cooking step instead of the
  "Method" heading, which the judge counts as wrong and a person might not.
- **Already in view.** All 8 trials for each planner that named something in view left the page where it was and marked it.
- **Named twice.** On the results page the first call sometimes named the site, which is there twice. The planner was told
  and gave the title.
- **Amounts.** Six Requests for an amount, once each, ended at the right place by `scroll` or `scroll_to`: 12/12.
- **Calls and times.** Flash made 54 calls, median 5.3 s a trial; Luna 52, median 3.3 s. No call failed or waited.

The wording took three tries, and the earlier two are kept:

| Run | What it showed | Changed to |
|---|---|---|
| First, 76 trials and 8 more | All 76 right except the cooking step (2). In the 8, Luna used a highlight for a question once, so there was no answer, and for "circle" twice, so it got a box | Say that the tool says nothing and only draws a box |
| Second, 88 trials | Those 8 were right. Luna answered "highlight, then press" with a mark first, which ends the Request: not pressed, 2 of 2, and reported done | Say that an answer ends the Request, with an example |
| Final | The table above | |

Because the wording was fitted to these Requests, they do not show how it does on others. "How many allspice berries" was
added after the first change and was right. The overlay, spoken Requests, real sites, folded or very long places and Mac
apps were not tried. A drawn highlight that a later Action moves away is only covered by tests with a pretend page.

Result files: [final](../../evals/real/results/20261228-highlights.jsonl) and
[its amounts](../../evals/real/results/20261228-highlights-amounts.jsonl);
[second](../../evals/real/results/20261228-highlights-second.jsonl) and
[its amounts](../../evals/real/results/20261228-highlights-second-amounts.jsonl);
[first](../../evals/real/results/20261228-highlights-first.jsonl) and
[its questions](../../evals/real/results/20261228-highlights-first-answers.jsonl).

### Review checks

After clarifying the cloud instructions, both planners passed one trial each of “show me”, highlight then press,
circle and a question with marks. In a new fifth case, “Highlight the Reviews heading, then press Dark mode”,
the page has no Reviews heading. Gemini 3.6 Flash pressed the button and left the Request unverified.
Luna first tried Reviews, then marked Comments and reported success. A stronger retry instruction alone failed
the same way. After adding a check for missing names supplied in the Request, one Luna retest pressed the
button without marking anything and returned unverified. The 88 earlier trials were not repeated after review.

In a separate Chromium control, a scripted planner highlighted Comments and pressed Dark mode.
The box appeared in the returned drawing when the heading stayed the same. When the button changed
the same text node to “Cookie settings”, Jumpseat returned unverified with no box.

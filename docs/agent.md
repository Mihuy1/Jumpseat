# The agent

The part of Jumpseat that turns a request into actions: it shows the model the screen, checks the action the model picks, does it
and looks again. Code: `src/jumpseat/agent/`. Why it is built this way: entry 15 in [decisions.md](decisions.md). "The model" is the
cloud or the local one, whichever is chosen; Holo is the local one. The agent is deliberately small. Don't add a rule for one phrase or
one app; the 6,000 lines before it failed that way.

## The loop (`loop.py`)

A Request that is one [Instant Action](instant-actions.md) as a whole skips the model: it is checked, done and verified as
below, once. Without a planning model (`model=None`) any other Request ends as `needs_planner`, with nothing done.
When the model becomes available, the app and CLI resume that Request with `instant_actions=False` so it
goes directly to planning even if the Current window changed while waiting.

1. **Look.** `desktop.observe()` reads the Current window. For the first look, a reading made
   [while the user spoke or typed](#reading-the-window-ahead) is used if it still holds. `listing.describe()` writes the [Screen list](screen-list.md).
2. **Decide.** The model gets the user's exact words, its earlier actions with what each changed, and the screen now. It
   answers a short Note (`note`, at most 400 characters) with a cloud model or a short `thought` (at most 200 characters)
   with Holo, one action, and whether that action completes the request (`request_complete`), as JSON under a
   schema. Cloud requests send the action schema through the API. Holo also gets a generic copy in the system prompt. Only ids on the list can be answered.
3. **Check** (`approval.py`): blocked, or ask first, or go on. After a yes the screen is read again. If the target, the
   window or the text in a field changed, nothing is sent and the model decides anew.
4. **Do it**, after showing the outline. All input goes through [the gate](#the-gate-gatepy).
5. **Verify** the result. When a control can confirm the final action directly, the request can end here. Otherwise the agent
   reads the window again. It normally waits for two readings to agree, up to 4 s or 10 s after opening something. A new page
   also gets time to load, as described below.
6. **End, or back to 2.** If the model set `request_complete` and the Action visibly worked, the Request can end without
   another call. On a later decision, a cloud model uses `finish` to end completed work or `answer` to deliver facts or
   marks. Holo uses `answer` in both cases. The model can also ask the user a question, and the limits below can end the Request.

The model's word is not enough (`_finished`), and it looks again, when nothing changed but the keyboard focus, it
is unclear whether the action worked, the user interrupted it, a dialog or a blocked window is in front, it clicked by sight, or it
only clicked a field. A verified `type_in_field` without Return can finish in one Decision when the model set `request_complete`,
the field holds the exact text, and no new control, popup or message appeared (comboboxes and search fields still look again). Once `open`, `search_web` or `double_click` has
visibly worked, `request_complete` alone decides, whatever the wording or language of the Request. Earlier Decisions are shown
with `request_complete` set to false, so the model judges completion from the tool outputs and Current window.

The final message is made from the actions that were taken, never from what the model claims. Up to six are told one by one. For more
it says how many of each kind, the last two, and those that were interrupted or unclear. That is `Outcome.message`, kept
in the run log and printed by `jumpseat do`. The panel shows only `Outcome.reason`: why the Request ended or what to
check, without the Actions. An answer to a question is shown apart from both, see below. "Done" means that the model
called it finished and the agent saw evidence of the result. An app already in front or a slider already at the requested
value can satisfy a request without a visible change. Otherwise it says "Please check".
It also says so when a click by sight hit something else than the text it looked for, although that text is on the page (`missed_words`):
half of the words or fewer in the name of what was clicked, and the click not on the words. No later step takes that back.
The same action on an unchanged screen is not sent twice. The model hears why once; the second time the request ends.

### Reading the window ahead

The app reads the Current window as soon as the user presses the talk key or opens the typing panel, also by "Run again…"
(`ui/precapture.py`), and gives `Agent.run` the result as `Precaptured`. Recognizing an Instant Action and the first
Decision then need no reading of their own. It is used once, and only if all of this holds (`_miss`):

- Nothing has discarded it since it began, also while it still goes on: a mouse click outside the panel, cancelling the recording, closing
  the typing panel, or loading the Blocked rules or the model anew. Typing and clicks in the panel keep it. Scrolling does too.
  If a password was seen, the trace is concealed also for a discarded reading, but not for one the user cancelled or closed.
- It was complete at most 25 s ago. Of 560 real Requests the longest took about 20 s to say.
- No password field had the keyboard and the OS reported no secure input. Otherwise the trace is concealed too.
- The page had told its address and was not loading, and the window was not Blocked.
- `desktop.front_window()` says that the same window with the same title is in front. It doesn't read what is in the window. A
  backend that lacks it or can't tell gives None, and then the window is read anew.

Otherwise the window is read anew, as without it. The third and fourth points (`unfit` in `agent/ahead.py`) are also checked right
after the reading, which is dropped at once if they don't hold. Blocked windows and tabs of Blocked sites go by the rules as they
are when the Request starts. Something in the same window may still have changed, so nothing is sent on this reading alone: the target recheck,
the gate and the Approval mode work as for any other Decision.

With a cloud planning model there is a second stage on the same thread: the text out of view (`column`, 0.25 s) and the scroll
position (`scrolling.where`), which only such a model is told. `has_column` and `has_position` say that they were read, also when
there was nothing to find, so the first Decision doesn't read them again. `read_page` still reads for its full 1.5 s. The second
stage is dropped if another window or title is in front after it, or if the page no longer answers. The first stage may still hold then.

An Instant Action and a local model never wait for the second stage. If it still goes on, a cloud model's first Decision waits for
it (`precapture_rest`); Esc or a pause ends that wait. What discards a reading discards both stages. If that happens before the
second has started, it is skipped. If it happens during that wait, the window is read anew (`Discarded`): a click just after the
Request started doesn't pause it.

Nothing is read ahead while another Request runs or waits for the planning model (when the user starts recording to interrupt a
running Request, reading ahead starts as soon as that Request ends if they are still recording), and a Request that waited for the
model gets no such reading. Nor do Requests from the command line. Two taps of the talk key share one reading. A Request that starts
while the window itself is still being read waits for it; Esc ends that wait. Only one reading goes on at a time, so the next Request
waits for an abandoned one as well. Each Request writes a `precapture` line to the trace ([contracts.md](contracts.md#trace)).

### When a request ends by itself

There is no guess beforehand whether a request is long. The ceiling is high, and code ends it early when it gets nowhere:

| What | Ends after |
|---|---|
| Actions / time | 40 actions, 300 s, not counting questions and pauses |
| Tries in a row that change nothing visible, refused ones included | 5 |
| The same action on the same screen, after having been elsewhere (A, B, A, B) | the third time; the second time the model is warned |

What changes between two looks while nothing was done, twice or more on the same page, such as a clock, doesn't count when screens are
compared. It is known by its place, not by its accessibility handle: many pages make a new text for every tick (`_watch`). From 10
steps on, the model is asked at every step to stop and ask the user if it is only searching around. An answer that is cut
off or unusable is asked for once more, because over many steps one is likely; other model errors still end the request at once.
The first try is also given up after 3 s with a Flash-Lite model at thinking `minimal` or `none`, as it is probably lost in thought. The second
try thinks at `low` and has the normal 20 s, in case the connection is slow. After an answer that was cut off for its length, the second try
to a cloud model may be 4,000 tokens long instead of 2,000. Other Chat Completions calls get 20 s per attempt.

With ChatGPT sign-in, a Responses stream has 60 s across attempts. After 20 s without a data event or a connection
timeout, Jumpseat retries the same model input once on a fresh connection if time and attempts remain. Keep-alive
comments do not count as progress. The panel shows a waiting message after 5 s and announces a retry. Each
`stream` trace entry records the attempt, HTTP status, elapsed time, first, first argument delta, arguments-done and
last event times, last event type and outcome. It omits the event payload.

Except for timeout and stale-connection recovery, each cloud `Model` keeps one persistent HTTP client across Requests
(up to 90 s idle, also checked by wall clock across sleep) and warms its connection while the user speaks or types,
closing it on settings swap, sign-out or quit. Completed Responses streams finish draining in the background (up to 250 ms)
so the answer returns immediately without dropping the connection. Each call applies its own credentials and clears cookies.
Cancelling an unfinished response discards its connection.

### Waiting for a new page

A page often sends its header first, which then stands still. So `_settle` also asks whether more is coming (`_coming`). Only for a
page with another address than before the action, or when the browser began to load something. At most 5 s:

| The page | The wait goes on |
|---|---|
| Asked for, no answer yet: the old page still shows | Until the new one is there |
| Loading, fewer than 15 things on it | Until it is loaded |
| Loading, 15 things or more | Until it is loaded, or 1.5 s without a change |
| Loaded, fewer than 15 things in view and fewer than 100 pieces of text in the whole page: a script may still bring the content | Until 1 s without a change |
| Loaded, but its main content has only things to click from before in the same order, or nothing to click with fewer than 100 pieces of text in the page | Until that changes, at most 1 s |
| Loaded, more than that | Not at all |

The fifth row is for pages that change their address first and their content later, such as search results that replace each other in the same
page (`_unfilled`). It needs a top bar, sidebar or footer to tell the main content apart. Suggestions and details in those areas don't count.
A new text in the main content ends this wait if it has at least two runs of two or more letters, or six such runs when it ends in
`…` or `...`. Changes in digits alone don't count. This can delay a one-word confirmation or text without spaces, and a loading message
of two words can end the wait early. When the main content still looks unfinished the model hears "The main content may still be loading".

A tab that was open before doesn't get the 1 s. A page that was there before the action is never waited for again, even if it never
finishes loading. The same with every model, and without the sign ([macos.md](macos.md)) nothing changes. Without a count of the texts, only the things in view
decide. Why these numbers: [page-loading.md](research/page-loading.md). Each wait leaves a line in the trace ([contracts.md](contracts.md)).

When the address stays the same and loading starts, the agent waits for the old page to give way. At least 15 new
distinct page entries and 1.5 s of calm are enough to continue even if the browser still reports loading. An unreadable
address shares the page wait instead of starting another five seconds of polling.

While Chrome swaps the old page for the new one, it can say nothing about loading for about 0.2 s and still give the old address. Once it
said that it was loading, the agent waits up to 1 s through such a gap. A browser that never says anything is not waited for.

### Checking the result

- After a checkbox press, the agent first reads that checkbox by its accessibility reference, starting about 60 ms
  after input. The reference read and the fallback by name share about 1.2 s. A final native checkbox with the same
  name can finish from that read alone. On a web page the agent also reads the Current window to check the address.
  The same check applies to `click`, `set_checked` and each press in `set_checked_many`.
- A final radio button or window tab can report its state directly. The agent checks at about 30, 90, 200, 400, 600
  and 800 ms after input and stops at the first confirming read. A missing or ambiguous control falls back to reading
  the window. With user-defined exclusions the agent always checks the full observation. Verified scroll positions
  and slider values need no extra read for a final Action.
- Full reads start after 60 ms when one reading could suffice, otherwise 120 ms. The interval doubles up to 240 ms
  and includes time spent reading. Early focus changes alone cannot end the wait. Return and shortcuts that can close
  a window keep their extra checks. A change to passive text alone cannot confirm a generic click.
- After a click three changes don't end the wait, as what the click is for may still come (`_reacted`): the focus moving, unless to another
  field; a text that changed by itself between the Decision and the click in at least half of the clicks on this page so far, such as a
  clock; and the clicked button turning itself off, unless this is the last Action. When nothing else changes within the usual 1.2 s, the
  wait ends as before. While that button is still off it can last until 2 s. The words of the texts are compared, not how they are divided:
  Chrome lists the same words as one text or as two. A button that was off for a moment confirms the click, and the model hears about it.
- When a wait ended without proof, the next looks can still bring it: another address after a click on a link, the opened app, tab or website
  in front, the closed tab gone, or the control switched. With `finish` the agent looks once more for this. Any other late change proves nothing,
  and after a pause, an error or a new Action the earlier one is no longer checked. Double-clicks are left out.
- A clicked control transitioning from enabled to disabled in the same window and page confirms that click when it is
  matched to the clicked control itself (by handle identity or a unique match). Unrelated controls becoming disabled
  do not confirm a click, and the result reports only the observed disabled state rather than claiming submission.
- A control that went from closed to open, or from open to closed, confirms the click on it, also when what it holds is out of view. Only
  "open" is compared, as "closed" can be missing from a reading that ran out of time. The result says that it is open.
- Opening checks the resolved app ID and a ready window, the intended selected tab in the same window, or the requested
  web address. A bare change of window title cannot confirm a launch. A final request for the app already in front
  gets a fresh check and can skip launching it. When more work remains the model still sees the resulting screen.
- Each click in a group can reuse the window read immediately after its predecessor. The agent finds the next target
  again and checks approvals and the current window. A retry or a confirmation question requires another fresh read.

### What it knows of earlier steps

Its own answers and what each action changed. A cloud model starts every Decision with a short Note (`note`, at most 400
characters): whether its last Action worked, what it found and what is left. Earlier Notes stay in the history for later
Decisions, and are in the run log and not in the panel. Cloud requests reserve up to 14,000 characters for earlier
actions, Notes and results, including the surrounding tags.
Jumpseat keeps recent steps first. When a step would exceed the remaining space, it can shorten text, sample the first
targets in a group and keep the beginning and end of the result. The Note stays whole. Older steps may drop out entirely, with their Notes. This budget excludes
the original request, the current screen and the pages that were read with `read_page`, which [stay](#actions) until the
Request ends. Holo keeps `thought` (at most 200 characters), gets a reminder from the third step on that old screens are
left out, and shortens older steps in groups of five.

When a cloud model changes a checkbox, switch, option button, slider or dropdown and code confirms the change, code adds
the old value read just before it (`from …`) to the tool output, the run log, and the record kept for later Requests
(decision 72). For an option button it names the option that was selected before in the same group; for `set_checked_many`
only the controls that actually changed are named. It is left out when the old value could not be read or the change could
not be confirmed, such as when no option button of the group is seen to be deselected, and never recorded for text fields or password
fields. Nor for `click_all`, which only says what was clicked. Cloud models are told that Jumpseat's recorded
line counts if something they wrote disagrees. What the user sees and Holo's messages stay unchanged.

## Actions

Cloud models and Holo have different names for five tools. Holo's names, prompt and schema stay as they were measured. Code
still understands Holo's names from a cloud model (`CLOUD_NAMES` in `prompt.py`), for a service that ignores the schema.

| Cloud | Holo |
|---|---|
| `click_by_sight` | `look` |
| `inspect_screen` | none (`screenshot` before the rename) |
| `type_in_field` | `type` |
| `type_without_field` | `type_keys` |
| `scroll_to_percent` | `scroll_to`, only with drawing |

A cloud model is offered some tools only when the Screen list has something for them (`special.offered`, `special.targets`):

- `close_tabs` is offered for listed tabs with exactly one listed Close button. The schema lists the eligible tab IDs
  when there are at most 32. Both `click` and `double_click` omit those tabs' Close buttons (`special.tab_closers`)
  from their ID lists. Other Close buttons stay clickable. With more than 32 remaining targets, `double_click`
  accepts any nonnegative integer.
- `click_all`: at least two enabled, numbered things, texts included, that are not tabs, Close buttons of tabs or controls without a name.
- `type_in_field`: a listed field, and its `id` can only be one of those. A dropdown counts too, as some take text and not
  every app says so.
- `read_page`: a web page whose text doesn't all fit in the list, or could not all be read in the time.
- `set_slider`, `set_checked`, `set_checked_many` and `select_option`: see below.

In a window that was only partly read, the first three go by what is listed. The table has the cloud names.

| | |
|---|---|
| `click(element, id)` | Press one listed link, button, tab or other control. Cloud: also a text, by its own number |
| `double_click(element, id)` | One double-click on a named item. Use its number, or `0` to find by sight what is not in the list. Cloud only |
| `close_tabs(targets)` | Close one or more browser tabs by tab title and tab ID. Cloud only, offered when a tab can be closed |
| `click_all(targets)` | Several things, one after the other. Cloud only, see "Several in one action" |
| `set_checked_many(targets, checked)` | Set two or more listed checkboxes or switches to the same state, skipping already-correct ones. Cloud only |
| `type_in_field(id, existing, text, submit)` | `existing`: replace what is in the field, or add to it. See below |
| `type_without_field(text, submit)` | A word as key presses, where no field has the keyboard. See below |
| `set_slider(id, value)` | A number in its range, or a percentage. Offered only when a slider is on the list |
| `press_keys(keys)` | On `InvalidKeyCombo`, the agent tells the model to use `type_in_field` or `type_without_field` (local: `type`) |
| `scroll(direction, screens, id)` | By `screens` heights of what the part shows, or 70% of it without a number, and checked. See "Scrolling by screens" |
| `scroll_to_percent(percent, id)` | To a place in the whole length, 0 the top and 100 the bottom. See "Scrolling to a place" |
| `scroll_to_text(on, highlight)` | A named place of the page into view. `highlight` also marks it. Cloud only, see "Scrolling to a named place" |
| `open(name, url)` | Code picks the place, see below |
| `search_web(query, engine)` | Search the web via the browser address bar (`default`) or Google (`google`). Cloud only, see below |
| `click_by_sight(target)` | Screenshot, the model points, `element_at` says what is there, then the same checks as a click |
| `inspect_screen()` | Captures only the Current window and attaches the image to the single next decision turn alongside the Screen list. Cloud only; not counted as an Action |
| `read_page()` | Gives the next decision up to 30,000 characters of the page's text, not 8,000, and keeps the text until the Request ends. Cloud only, offered while the list leaves some out; not counted as an Action. See below |
| `ask(question)` | Ends the Request with a question for the user |
| `finish()` | Ends completed work and reports the verified result. Cloud only, offered once an Action has run. See "Answers" below |
| `answer(content, marks)` | Ends with facts, marks, or both. Cloud only. `marks` is offered when drawing is available |
| `answer(asked_to_know, asked_to_show, content, marks)` | Holo's form also ends completed work. See "Drawing" below for the mark fields |

**What is named and what is numbered.** A click says in words what it means and gives a number; some services write the words under `text`, the name typing uses,
and they count the same. When the two disagree, code takes what is named if exactly one thing on the list has exactly that
name (`means_named`): a control, or else a text with a number. Otherwise the number counts, also when the words resemble a text
in view or are those of a text out of view.

**A click on a text's or picture's number** (cloud only) goes to where it is on screen, without a picture or another call to the model. The
app says where: the words the model named, or the whole text or picture when it gave its name (`Agent._written`, `drawing.written`). When
the words are not in it, or the app can't tell where it is, it is searched for by sight, as with `click_by_sight`.
Either way `element_at` then says what is really at that point, and the Blocked list and the questions go by that. So a text or picture "Delete" on
a Delete button is asked about like the button. If only a text or picture is reported there, it is judged by itself (see "some" under Approvals).

**Double-clicking an item.** Use this Action for an item that opens with a double-click, such as a Finder file, folder or search result,
or when the Request calls for the gesture. The agent checks the name against the current Screen list or the element at
the point where a text or picture is, or that was found by sight. If the model gives no number (`id` 0) for something listed uniquely by name, the agent resolves it from the list instead of refusing. It checks the Current window, focus and target again just before dispatching both presses in
one input call. The same picture and Blocked-tab checks used by `click_by_sight` apply when the target is a text, picture or found by sight. A dry
run stops before taking a picture or sending input.

A double-click requires a named target. What a single click would ask about in "some" is refused in either Approval mode, by the
same check (`approval._by_click`). So are controls such as toggles, fields, tab close buttons, and "Close" and "Reply". A row
such as "Send list.pdf" can be double-clicked, as its title doesn't count. The agent checks known link destinations and app names in Finder
against the Blocked list. Spotlight results must be opened manually. To confirm that the double-click worked, it looks for the matching destination,
such as the app or document coming to the front, a folder opening, or the matching link address. If Finder only
selects the result, the Action stays unverified. So does a double-click on a link that gives no address: where it leads is unknown,
and its name is no evidence. The agent skips another double-click on the same item in the same
place while it still lacks confirmation. It can check the screen and continue with other Actions in the Request.
A later successful Action on a different item leaves the original double-click unverified.

**Reading more of a page** (`read_page`, cloud only). The Screen list has room for 8,000 characters of long texts and text out of view, at
every step. For a summary of a long page, or a passage the user only describes, the model can ask for more. Nothing is
scrolled or clicked. Words the user gives are left to `scroll_to_text`, which looks through the whole loaded page.

- The page is read again for the next decision, for up to 1.5 s instead of 0.25 s, and the list gets up to 30,000 characters (`READ` in `listing.py`).
  Later decisions get the usual list.
- The text is kept for all later decisions of the Request (`pages.py`). It stands in the history where it was read, in place of
  "old screen left out", so the start of the prompt stays the same for the service's cache. With it come the page's title and address, and
  that it is from an earlier decision. Only texts and the names of links are kept, without numbers: old ones must not be clicked.
- One page is kept with at most 30,000 characters, what was in view included, so of a very long page what is furthest away can be missing. Then it says `(there is more)`.
- All pages together have 60,000 characters, apart from the 14,000 for earlier steps. Over that, whole pages are dropped, the oldest first,
  and one line in its place says which. A page stays also when the step it was read with is too old for the history.
- A page that is read again is there once, with the newest text. It is the same page when the window, its title, address and dialog are the same.
- Nothing of a page is kept after the Request. The log has the text with the decision that first got it.
- It isn't offered in the decision that gets the text. If even that wasn't all, the list says `(there is more)` and the model has to scroll on.
- When the window, its title, page or dialog is another one by then, the usual list comes and the model is told that it did not get the text.
- When the user interrupts that decision, it is made again, with the text read again.
- It has only what the page has loaded: comments that load while scrolling are not in it.

**Seeing the window** (`inspect_screen`, cloud only). For what the Screen list can't say, such as what a photo or chart shows. It only reads, so
it never asks, and a Request that only needed it ends as an answer without actions.

- The image comes with the next decision only, also with a second try after a bad answer. Later ones keep the note that it was taken, not the image.
- It is dropped when a Pause comes, when the window, its title, page or dialog is another one by then, or when the window has become Blocked or a
  password is being entered. The model is told that it did not get to see it, and may take another.
- A second one in a row on an unchanged screen isn't taken. "Unchanged" goes by the Screen list: a slideshow whose next photo changes nothing
  in the list looks unchanged.
- If the picture can't be taken, such as without the Screen Recording permission, or Blocked tabs can't be covered for sure, the Request ends with the
  reason and the model isn't asked again. If only the window changed meanwhile, the loop looks again. A dry run stops before the picture.
- The log says for each decision whether an image came with it (`screenshot`), never the image.
- With drawing, what only the image shows can't be marked by itself, as only the list says where words are. The whole picture can, if it has a
  number. An answer from a screenshot counts as done also when its mark finds no place.

**Further on in the page** (cloud only). What is out of view has no number, and a picture shows only what is in view. To click
something listed under "not on screen", such as the title of a post further down, the model first brings it into view with
`scroll_to_text` and then picks its number. Code doesn't turn a click into a scroll.

`open` goes to the first of: a tab in the current window with that name, a running app, an installed app with exactly
that name (`desktop/macos_apps.py`; only a maker's name or an edition in brackets may be missing, so "Chrome" works and
"Gmail" is never Mail), a site known by name (those marked `planned` in `sites.json`), the address the model guessed.
"My browser" is the default one. [Instant Actions](instant-actions.md#differences-from-the-planning-models-open) differ
in some cases.
The installed app catalog also recognizes “Apple Podcasts” for `com.apple.podcasts` on both the Instant Action
and planner paths. [Spotlight](spotlight.md) supports search only. Use its focused, numbered field with
`submit` false and leave the choice of result to the user.

**Searching the web** (`search_web`, cloud only). `engine` is `"default"` or `"google"`. For `"default"`, Jumpseat uses
the allowed browser already in front or activates the default browser, focuses the address bar with `Cmd+L`, verifies
that the browser address bar has focus, types the query, verifies that the field holds only that query while still
focused, and presses Return. For `"google"`, it uses the unique editable Google search field when already on Google,
otherwise opens an explicit `https://www.google.com/search?q=...` URL in the allowed browser (falling back to that URL
only if nothing was sent). Address-like input (URLs, bare domains, `localhost`, IP addresses, paths, and schemes) is
never typed into the address bar: dangerous schemes/paths and Blocked sites are refused, and ordinary addresses tell the
model to use `open`. `search_web` respects Blocked places and apps, password fields, `secure_input`, Approval mode,
confirmation questions, dry runs, Pause and Stop. A search counts as done only when the resulting page is loaded,
unblocked, dialog-free and carries the requested query (and is on `google.com/search` for `engine: "google"`). Local
models (Holo) do not receive `search_web`.
If the model names a browser but gives the address of something else ("Safari", youtube.com), the address counts. An address that has the
browser's name in it (apple.com/safari) was made up and is ignored. A website opens in the browser that was named, else in the one in front,
else in the default one. What counts as a browser: see "Opening" in [macos.md](macos.md). Never one that is off limits, such as a
terminal that can show websites.

If `click_by_sight` finds something called nothing like what was looked for, while the page has these very words further up or down, it isn't clicked, and the
model is told to scroll. Only for cloud models, as only for them the text out of view is read.

If the model names one thing exactly but gives the number of something called nothing like it, the thing it named is clicked.

**A control that is partly out of view.** Some native apps ignore a press on a control whose middle is out of view. The agent
scrolls to such a control once (`_uncover`), finds the same one again, and only then asks for approval, moves the Assistant
pointer to where it is now and presses once: a second press could make a slow button act twice. If it can't tell which one it is any more, nothing is pressed. If the control can't be
scrolled to or doesn't move, it is pressed as it is. This also goes for `click_all`, `set_checked`, `set_checked_many` and `select_option`, but not for web
pages, Instant Actions, or controls whose middle can be seen, which cost nothing extra.

### Links, checkboxes and dropdowns

Cloud models press a link with `click`, as anything else in the Screen list. Code sees that it is a link and does the rest. Holo's
clicks stay as they were.

- **Before the press** the link's own address is checked (`Agent._blocked`). The Request ends as refused if it leads to a Blocked website, a
  password manager or a Blocked app, or if it would open in a Blocked default browser. `click_by_sight` and `click_all` check the same.
  A redirect can't be known before the press: a Blocked page that opens is not read, and the model can only open something else.
  A link that gives no address leads somewhere unknown, which alone doesn't stop the press. If its name is written as an address
  that would be refused, it is refused too, as a warning sign only (`special.warning_address`). An address the link does give
  is the only one checked, whatever the link is called.
- **Still the same link?** The ordinary check before a click looks for one match in the same window and page, with the same name,
  near the same spot. The address must match, although the part after "?" may change on the same control.
- **After the press** another address in the Current window is evidence enough. It doesn't have to be the link's own, so redirects count. If
  the address stays the same, as with a link that opens a menu or a dialog, a tab in the background or another app, it is judged by what else changed, as for
  any click. The model then goes on in a dialog.
- **The wait** is the one of every click (`Agent._settle`). If the click ends the Request, it stops at the first look that shows another
  address. If more follows, it goes on until the new page's content is there.

Cloud models can set checkboxes and dropdowns when eligible controls have numbers in the Screen list.

- `set_checked(id, checked)` sets one checkbox or switch with a known state. A fresh read can skip the click if the
  control is already in the requested state. Names are checked before a click, as a reference can stay the same when “Archive” becomes “Delete all”. After the press the same control must
  report the requested state in the same window and page, at the same spot within 12 points, with the same role and
  native ID. If its name changes, a full read must find it by reference. At least one other checkbox must be found
  by reference in both reads, and all such checkboxes must keep their names. If the original reference is gone,
  one matching checkbox with the original name can confirm the result.
- `set_checked_many(targets, checked)` sets two or more eligible checkboxes or switches with a known state to the same
  boolean state (cloud only, offered only when at least two are eligible). Each target gives its `id` and `title`. It
  validates all names and numbers before any click, skips controls already in the requested state (including racing
  changes), re-identifies each control after earlier changes, checks Approval mode and Blocked rules per control,
  stops on partial failure, Pause, Stop, or a new dialog, and reports what was set, already correct, unverified, or left
  untouched. The model is told to name every control the user means, whatever its state, as code skips those already right,
  and to use it instead of `click_all`, which would flip them.
- `select_option(id, value)` handles supported dropdowns in one decision. It reads a newly isolated native menu or
  a popup explicitly associated with the control, looks for one complete label match (ignoring case and extra spaces),
  and rechecks the list before choosing. It verifies the choice from the dropdown's current value after the menu closes.
  A clipped, incomplete, unassociated, or ambiguous list is left open without choosing an option. Editable comboboxes
  use the existing tools. Controls that do not report the resulting value stay unverified.

Checkboxes and dropdowns follow the same rules as other clicks: what is Blocked, Approval mode and desktop checks. They also work while a
password field elsewhere has the keyboard, and on a page whose address can't be read unless sites are Blocked. On such a page, a result
only counts while the window title stays the same. Each press and each wait for its result is in the run log, and choosing from a dropdown
counts as one Action. If a press may have gone through but its result can't be seen, code never sends it again. When it was the last
Action, the Request ends as `unverified`. Otherwise the model is told what could not be confirmed and decides from the new screen. An
ambiguous or disabled option, a new dialog, a Blocked window, or a Pause after a press ends the Request.

For fixtures, use a stable accessible name and a separately readable current value for a dropdown. In the headless
browser, put `aria-expanded` and `aria-controls` on the combobox and put the `option` or `menuitem` entries in the
associated `listbox` or `menu`. The Settings fixture is an example. Use a delayed fake observation to test web URL,
tab, and app transitions independently of a live browser or model.

### Several in one action

`click_all` names each thing (`title`) and its number. Code clicks them one after the other without asking the model
(`agent/actions/click_all.py`, `agent/several.py`). It is for mails and similar things; checkboxes with a known state have `set_checked_many`.
`close_tabs` takes the same target format. The schema allows only tab IDs, or any integer when there are more than 32 eligible tabs.
Code also accepts the ID of the tab's listed Close button if a service ignores the schema. It resolves all targets before
the first click, then uses the same checks and verifies that each tab disappears. If `click_all` names tab
bodies, Jumpseat asks the model to correct the action before clicking anything. A single `click` can switch tabs.

- **A name and a number that don't go together** click nothing at all. The model hears which and decides again.
- **Nor does a group with a button or link without a name.** Alone, one follows the ordinary questions: it is asked about
  only when what the model says of it is serious, such as "Delete". Just before the click it must be the very same control, with the same address and
  the same text around it. What the model says of it is a guess at what it does, so it is not corrected to another control of
  that name.
- **Each one gets every check of a single click** when its turn comes, so "Delete" asks each time. No ends the whole group.
- **A text** is clicked where it is written, and judged by what is there. It has to be given by its whole name: words out of a
  longer text click nothing, and the model is told to click it on its own.
- **Found again on a fresh screen:** the very same thing to the app (`Desktop.same`) that still shows the same, else the only one
  of that name both before and now. Two of one name that can't be told apart are not clicked. The same means the same name,
  context, and title and details of what it belongs to, numbers included, as lists reuse their rows.
  These come from the [outline](screen-list.md#what-a-control-belongs-to). Only a tab may be renamed a little: unread counts,
  "playing".
- **It stops** at a dialog or question that wasn't there, another window, another page (for things in a page), a thing it can't find,
  a tab that stays, the stop key or the user's input. After a dialog the request ends as "Please check" and the dialog stays open:
  neither code nor the model answers it. After the user's input the model decides again, as for any action.
- **What is told** is what code saw: what was closed or clicked, and what wasn't. A tick box has to be changed. A press the app
  didn't confirm counts when it can be seen to have worked. Also a stop, the user's input or a screen that can't be read any more
  ends with this list. What was clicked right before that, or before a dialog, is told as clicked.
- **Which tab was in front** is told to the model when others had to be selected, for "all but this one".
- **It doesn't end the request by itself** while some tabs did not fit in the list: the model looks again.
- **There is no question before closing several tabs.** The user chose to try it this way first.

For `click_all` each number is only an integer for the service, not one of the ids: with the ids a third time, Google refused the
whole request on a page with many things (400). Code checks the numbers.

### Closing tabs

The close button of each tab is listed under it ([screen-list.md](screen-list.md)).

- **With `close_tabs`.** A cloud model closes tabs by their own IDs, one too. The rest here is also for a single `click` on a Close button: by Holo,
  or by a cloud model where the schema allows or ignores it.
- **Which tab.** They are all called "Close", so the model says the tab's name. A single click on one goes to the tab it named in
  full. When its words fit another tab better than the numbered one, but name none, nothing is closed and it is asked again.
  Nor when it says one tab's whole name with the number of another that has these words too.
- **The tab in front** gets cmd+w, so "close this tab" is one key press. Whether to ask is decided on the button first.
  Not while several tabs are selected, as cmd+w would close them all: then the button is pressed, or the tab selected alone first.
- **Without a button,** code selects the tab, checks that it is in front, and closes it by the button it has then, else with cmd+w
  (`select_and_close` in `agent/actions/click_all.py`). It asks once. After a question it looks again before the key, and "no" ends it as stopped.
- **Closed means** that there is one tab fewer and that one is not there, not only that its name is gone. When another window is
  in front, the app is asked about the tab itself. A single tab that stays is told as "Tried to close", and never as done.
- **A dialog that comes up after a tab or window was closed,** by a button, also one found by sight, or by cmd+w and the like, ends the request as "Please
  check" and stays open, until another action has been sent. Whatever it says: leaving and losing something is the user's to answer.

### Text that is already in a field

- **A cloud model says whether to replace it or add to it** (`existing`). If it doesn't, and for Holo, which isn't asked, code decides
  (`approval.replaces`): only a larger box that isn't there to search is added to. A box is there to search if the page or macOS marks it so
  (`Element.search`), or its name has the word "search".
- **An address is always replaced:** the check of blocked sites sees only the new text.
- **Replacing what is written in a larger box asks first**, unless it is a search box or the new text begins with the old. With "nothing" it doesn't ask.
- **Return only if the field holds what was typed.** The backend compares them and distinguishes a confirmed match, a mismatch, and an
  unavailable reading (absent or masked). When replacement cannot be verified, Return isn't pressed automatically, the Action is reported
  as tried without false success, later duplicate typing or Return on that field (including retrying Google's search field or falling back
  to a search URL) is blocked, and the Request ends as `unverified`.
- **Added text goes to the end**, or to where the caret is if the field has the keyboard already.

### Letters without a field

For windows that take letters themselves, such as a word game. In many apps single letters are commands (Gmail archives and
deletes with them), so:

- **Never** while a text field has the keyboard, in blocked places, or near passwords. At most 30 characters.
- **"some" asks**, also for a single character with `press_keys`. A yes also counts for more letters and digits in the same window,
  page and dialog until the request ends. Not for other characters such as "#", not elsewhere, and not for a Return that may do
  something serious.
- **Before the Return** it looks again. If a dialog, a field, another window or another button came up, Return is not pressed.
- After it, the screen must be still for 0.6 s, because games turn their tiles over one by one.

### Sliders

Code works out the value from the percentage and the range. The message says where the slider ended up: "Set “Volume” to 75%", or "Tried
to set “Volume” to 75%, but it is at 80", and then it is "Please check". Within 1% of the range counts as there. "Slide to pay" asks like a button.

### Scrolling to a place

`agent/scrolling.py` does it, by the position the page itself tells ([research/scrolling.md](research/scrolling.md), decision 48). `id` is any
numbered thing in the part to scroll, 0 for the main part: the one with the main text, or the whole page when that is in a box lower than 40% of
the page, such as a box of code. With a dialog in front, 0 is the dialog, and the line and the messages say "of the dialog".

**Which part an `id` means** on a web page (`desktop/macos_scroll.py`): going out from the numbered thing, the first box that hides some of its own texts, as
boxes that scroll do, however small. From there out as long as the box around ends at the same edge and is at most 80 points wider: an entry of a
list ends where the list ends, but the box around both columns is far wider. Without such a box, the page; in a dialog, the box in it that scrolls,
or the dialog. A box lower than 40% of the page is moved by the wheel only, as it may be a fold, which the wheel doesn't move. A box with nothing
numbered in it, such as a box of code, can't be chosen. A text of a box that is also out of the page's view is squeezed to the edge of the
page's view instead of the box's, so both edges count. The box found is kept for 5 s, its place is read anew each time.

In a native window it is different, see the last point below.

- A browser popover listed beside a page counts as a web dialog for scrolling only if it contains page elements.
- **The line.** Before every question the main part's position is read, for a cloud model only, and the list begins with
  `Scrolled to: 40% of the main part, 2.1 screens left below`. No line when it isn't known, or when nothing was found
  further on. None either when the length is in doubt.
- **Texts nothing can scroll to,** such as links for screen readers 9999 points above the page (`macos_scroll.Part`). At either end, a single text
  over one view beyond the next, or a gap of over five views between groups of texts, puts the length in doubt. When fewer than 25 texts are
  out of view there, the edge of the view also counts in measuring the gaps. A real title over tall pictures can look the same.
  A percentage in between is refused, and if the doubt arises during a move it stops correcting toward that percentage. Going to the top or
  bottom still tries. An end with no text further on can still be reached. If nothing moves and the end remains in doubt the model hears that.
- **Bars that stay in place:** texts in view don't end the look for the first or last 25, until the other side of the view begins.
- **Moving.** Up to three moves. Each asks the page to show the text nearest to where the middle should be, or the one furthest out for an end,
  never one in a fold; else the wheel by what is left, and after a text always the wheel. Before each: the stop key, the same window, the
  limits. After each: until the part stands still, 0.3 s, or 0.7 s where the page animates. A wheel move that has gone about as far as
  asked needs only the 0.3 s. A partial wheel movement on the very first reading and a page that jumps to the top get 0.7 s.
  The first reading comes after 50 ms, then at most 100 ms of waiting between readings. The screen isn't waited for again afterwards: it is read once, or not at all when the request ends there.
- **The check.** Within 5 points of the goal, or exactly at the end for 0 and 100, is "Scrolled to 50% of the main part" and counts as done,
  also when the model said that this completes the request. Otherwise "Tried to scroll to 50% of the main part, but it is at 41%": the request
  goes on, and if the model ends it, it is unverified. Before saying so it waits once more for the part to stand still, as a page that
  animates tells its last place late.
- Where the position can't be read, nothing is done and the model is told to use `scroll`. Where nothing was found further on, "top" and
  "bottom" try one move by the wheel: if nothing moved, it was there already.
- **No main text** and a box of its own that scrolls, such as a side list beside empty space: the page seems to fit, but a text out of view is
  hidden by a box at least 40% of the page high. Then the position is not known, rather than "at the bottom already".
- **Pages that load more at the end** (`agent/feeds.py`, web pages only). Once "the bottom" is reached it waits for the part to grow: 1 s after the move landed,
  2 s once it has loaded more in this request, as it is a feed then. If it grew by a quarter of a screen or more, it goes to the end again. At
  most 5 moves to the end, the first ones too, and 10 s from the first move, waits and moves together. Then:
  - still growing: "Scrolled to the bottom of the main part 5 times, and each time more loaded. It keeps loading more as it is scrolled, so it
    has no end to get to." That is done as asked, so that the model doesn't try again;
  - it stopped growing: "Scrolled to the bottom of the main part. It loaded more on the way, then no more came: this is the end of what has
    loaded". A percentage in a message is "of what has loaded";
  - it never grew: "Scrolled to the bottom of the main part", as before, 0.8 s later than without the wait.
  Esc and the user taking over stop it at once, also while it waits. Before every move the window and limits are checked; when the tab goes to
  another page, its texts are gone, the position can't be read and it stops with "could not check where it is now". A page that only changes
  its address, as feeds do, goes on.
- **Native windows** (`desktop/macos_scroll.py`, `native`). The part is a scroll area: the one around the numbered thing, or for 0 the largest of
  the window, or of the dialog in front. A thing in a dialog that is in no scroll area, such as its Close button, means the dialog's largest too. When two are about as large (less than 1.5 times), the one with the main text in it; if neither has it,
  no line and no move. The position is the scroll bar's value times what the content is longer than the view; without a bar, where the content
  is. If the bar says it is in the middle of something that seems to fit, as a list that only has what is in view would, no line. A move sets the
  bar and reads it back; if it didn't move, the wheel. `scroll` up or down goes by the same bar, so the pointer stays where it is. An app gets
  0.1 s for each question and 0.15 s in all, so a slow one gives no line rather than a wait. The bar says where the end is, so "the bottom"
  doesn't wait for more here.

### Scrolling by screens

The same, for `scroll(direction, screens, id)` (`scrolling.go_by`): the distance is `screens` heights of what the part shows, 0.7 without a number.

- **Moving.** On a page, up to half a screen by the wheel, which is exact, as a page doesn't move for a text already in view. More as to a place:
  the text nearest the goal, then the wheel for the rest. A wheel move to an end goes half a screen past it, as there may be space after the last
  text. A native window goes by its bar, however small the distance. Never further than the end. At the end already, one turn of the wheel, also
  in a native window, as more may come.
- **How far it went** is the larger of the changes of what is above and what is below: empty space before the first text, such as under a bar
  that stays, isn't counted, so near the top the change above falls short, and near the bottom the one below. When the length changed, the change
  above tells it: always in a native window, whose text is laid out as it comes into view, and on a page that loaded more on the way down.
- **The check.** Within 15% of the distance (at least 10 points) is "Scrolled down 3 screens in the main part". The end before that is fine too:
  "Scrolled down 0.7 screens in the main part, to the bottom: that is as far as it goes". Both count as done. Not done: "Tried to scroll down in
  the main part, but it is at the bottom already", "… but it did not move", "… but it moved 0.4 screens".
- Where the position can't be read or nothing was found further on, it goes as before (in a native window by its scroll bar, else by the wheel),
  and is judged by whether the screen changed.

### Scrolling to a named place

`scroll_to_text(on, highlight)`, cloud only (decision 60). For a Request that names a place by what is there ("scroll
to the comments", "take me past the introduction") and not by an amount. `on` is what a mark is on: an id, the words and the
heading they are under. The planning model is told to use `scroll` and `scroll_to_percent` only for amounts.

`highlight` is there only where there is drawing. The planning model is told to set it when the user asks to be shown one
section, heading, result or passage, asks where it is, or wants it highlighted, and to leave it off for "scroll to" or "take
me there". Answering with marks stays for the answer to a question, several things, controls, and other shapes and labels. An answer
ends the Request, so when more is to be done after showing a place, the model is told to use `highlight`.

`scroll_to_text` in `agent/actions/marking.py` finds the place and moves there with the same code as a mark (see "Drawing" below), folds included,
after the same checks as any scroll: the window and page, Blocked, the limits, Stop, Pause and a dry run. Then:

- **Done** only when the start of the place is in view on the same page, with nothing over it: "Scrolled to “Comments”", or
  "“Comments” was in view already". The Request goes on when the model says more is to be done.
- **A highlight is drawn when the Request ends** (`highlighted` in the same file), on the very thing that was scrolled to, so that a later
  Action can't leave a box where it was. Jumpseat checks the text again in case the page reused the same control for
  different words. After a Pause during this check it reads the Current window again without repeating the Action.
  Nothing is scrolled back for it. The marks of a final answer go in the same drawing,
  and one place gets one mark. If the place is out of view or another page is in front by then: "I could not mark “Comments”,
  as the screen changed", and "Please check". Nothing is drawn after Stop, a refusal or a failure.
- **Otherwise the model is told and may go on:** not found (also when the same words are in several places: give a text that
  is there once), could not be brought into view, folded away (open it first) or the screen changed. It can try other words,
  scroll on or open "show more". The same call on the same screen is not repeated.
- **A failed search stays unverified** through a later click, relative scroll or text answer. A successful
  `scroll_to_text` or an answer that draws a mark clears the miss. The model is told to keep the same destination and
  never to use another heading for one the user named. Jumpseat does not check that from the wording of the Request,
  so a retry can use the page’s wording or another language. Clicking a link to the right section
  alone can also leave the Request at "Please check".

## Answers

The cloud model uses `finish` when the tool outputs confirm that the work is complete and no facts or marks are still
needed. It is offered, and named in the reminder after the Screen list, only once the Request has an Action on record
(`self._did`, passed as `can_finish`). An unclear or interrupted Action counts. `inspect_screen`, `read_page` and an
Action that was not possible don't. Jumpseat reports what it observed and can return "Please check" when a result is
unresolved. Jumpseat uses its own observations to verify what happened.

The cloud model uses `answer(content, marks)` for a factual response, for showing something, for both, or to say that
no Action is needed when the Screen list shows that what the user asked for is already in place. It leaves
`content` empty when it supplies marks alone. Holo uses `asked_to_know` to control whether its `content` is used.
`Outcome.answer` carries the model's words, `Outcome.message` reports what Jumpseat did and observed, and `Outcome.reason`
is the same without the Actions (`None` when the message names none).

- The "Done" panel shows the answer as it is, with no "Answer:" in front, also when no Action was needed.
  Open **••• → Recent requests** for the Actions.
- "Please check" and "Couldn’t do it" show the reason above the answer. When only the last Action tells what went
  wrong, such as one that did not work out as asked or a group of several, the reason is what was said of that Action.
  With nothing more to say and no answer it is "I’m not sure it worked."
- With a blocked Current window, the reason is shown too. The model answers without having seen the window.

### Drawing

Drawing on screen (`marks` in `answer`, `agent/drawing.py`) is used in two cases: show/locate requests ("where is", "where do I find",
circle, highlight, underline, box, number or point at something), and questions whose answer appears as text or items
anywhere on the page (including under "not on screen"). For questions answered by the page, the cloud model gives both
a short text answer and marks on the exact text or items that answer it. A Request to show or locate an item draws a
mark without clicking the item. The model leaves `marks` empty for general knowledge, missing information or answers
without a specific place to mark. For showing one section, heading, result or passage, the cloud model can use
`scroll_to_text` with `highlight`. Drawing requires an app that can display the marks.

- **It names, code places.** A mark has a shape, an id with perhaps the exact words, or an area; never a coordinate. Only ids it was shown count.
- **Words win over an area.** A whole area is marked only without words. With words the area only says which of several is meant, and
  may be named loosely ("main" for "main content") if just one area fits. Words that aren't on the screen are a mark without a place,
  also with an id, unless they are what the list says of that thing.
- **Marks** cover the named control or text. An area can use a section kind such as `navigation`, its title, or an
  inferred area such as `sidebar`. A section mark spans its visible descendants. A section title can distinguish repeated
  kinds or narrow a text search. Words near a number are looked for in the same card or section first. Without another mark to guide it,
  Jumpseat prefers an exact name over a longer caption. Equally good matches are left unmarked. Text out of view is brought into view as below.
- **Words may go on over several texts** that follow each other in one area and column (`spans.py`), such as a heading and its lines. Never
  across entries, columns or large gaps. Spaces, line breaks and capitals don't count.
- **Words on the screen twice**, with no id to go by: the one more than twice as close to the other sure marks than any other. Else none.
- **Two marks with the same words** go to two places, if there are two. The same mark twice counts once.
- **The screen is read again first**, and the marks go where the things are then. In another window, or a blocked one, nothing is drawn.
- **Words, not columns.** `Desktop.written` gives one place per line of the words. An underline follows the lines, other shapes go around
  them. If the exact place isn't known, nothing is drawn: never a larger box instead.
- **Code says what was drawn** ("Marked 2 things on the screen."), and how many places it didn't find. The panel leaves out the first, as
  the marks are on the screen. If nothing could be drawn, it says why and the result is "Please check". An answer to a question is still shown.
- **When an unusable answer is asked for again**, marks are still allowed, but Flash-Lite may leave them out then.

### Bringing it into view

The model chooses what to show. Code brings cloud `answer` marks into view (`_bring` in `agent/actions/marking.py`, with geometry
in `agent/reveal.py`). A cloud answer with an empty `marks` list leaves the page in place. Holo still uses its
`asked_to_show` field or a marks-only answer to request bringing a mark into view.

1. What is comfortably in view (from 10% to 75% of the column's height) stays where it is.
2. Else the page scrolls until it is about 30% from the top. An app can be asked to bring a text into view, but not where to. So we ask
   for another text, one that lies as far away as needed. This needs no mouse. The wheel is only used when that does nothing.
3. Wait until it stands still, read again, find the words again, and see if anything covers them, such as a bar. At most three moves.
4. At the start or end of a page, being readable is enough. When nothing moves, it stops and says so.

- **Before each move:** the stop key, the limits, the same window and page, and the blocked places, as for any other action.
- **Several marks too far apart:** those that fit together are shown, and it says how many more are further up or down.
- **Folded text is never drawn on, and never scrolled to.** That would scroll inside the fold and push its "show more" out of sight. The page is
  scrolled to the end of the fold instead, and the model is told once, so that it can open it. If it doesn't, the user is told that it is folded away.
- **If a fold was scrolled inside after all**, because nothing showed before that it is one, it is scrolled back to its start.
- **Words that weren't read:** in a long page there is one longer search, up to 1.5 s.

Cloud models are asked for one or two short sentences, up to four for a summary, under 500 characters.
The cloud schema allows 680 and Holo’s allows 300. If a service goes over 680, Jumpseat keeps through the
last sentence that fits. If none fits, such as in a long list, it cuts there and ends with “…”. The next Request
gets the same cleaned answer the panel showed.
It can be wrong, and a page can influence it. If a password first comes up in a reply or during an action,
the log loses the earlier words too.

## Earlier Requests (`memory.py`)

For "no, the other one", "change it back", or a reply to a question of ours. Every Request gets a new `Agent`, so the `Memory` is made once in
`app.py` and given to each. `jumpseat do` runs one Request and remembers nothing.

| | Cloud model | Holo |
|---|---|---|
| Which | up to `remember_requests` Requests and as many Instant Actions, counted apart (5 of each by default, 0–10) | only the very last one, a Request or an Instant Action |
| How long | `remember_minutes` after each one ended (10 by default, 1–60) | `remember_seconds` after it ended, 2 minutes by default |
| When a new Request starts | they stay | it is taken out |

- **What:** the user's words, the actions as told by code (of more than six only the numbers and the last four), how it ended, and the answer, our question or the action the user said no to.
  Also when it was stopped, denied or failed: that is when "the other one" is said.
- **In the model's own words,** with a cloud model only: its last Note. One that came with an Action is marked as being from before that Action,
  one that came with `finish`, `answer` or `ask` isn't. Notes are in the run log as part of the model's answers, and not in the panel.
- **The number and the time** for a cloud model are `remember_requests` (0 to 10, default 5) and `remember_minutes` (1 to 60, default 10) at the top of `config.toml`,
  also adjusted with the two **Memory** sliders on **Settings → Model** when Cloud is chosen. Changes save at once, apply from the next Request without reloading the model,
  and a lower value trims what is already remembered. Both limits apply to Requests and Instant Actions. Setting **Requests to remember** to 0 turns Memory between Requests off. “Again” still works.
  `remember_seconds` in `config.toml` (0 to 3600, at the top level) stays for Holo and for “again”.
- **Never on disk as Memory**, and gone on quitting. But the run log has the exact text that went to the model, as `earlier`.
- **Where in the prompt:** in the message with the new Request, in front of it, oldest first, each as `<earlier_request>`. After them the model is told that they are
  over, are only for understanding the new Request and must not be repeated or continued. With nothing remembered the message is only the Request.
- **After an Instant Action:** what it did and how it ended, not the words of the Request.
- **A closed tab:** a cloud model is told its name, also when the planning model closed it: `Pressed cmd+w to close the tab “News”`. The panel and Holo only
  get "Pressed cmd+w".
- **The same Instant Action several times in a row** takes one place, the newest. It is the same when the model would be told the same of it. The model isn't told how
  often. With a Request in between that is remembered, it takes another place.
- **Once more:** for “again” and “a little more” it also keeps the Action and where it was done, only after **Done**, and only for the very last Request, within
  `remember_seconds`, with any model. See [instant-actions.md](instant-actions.md#again-and-a-little-more). A Request that only needed the planning model and couldn't
  have it leaves the Memory as it was.
- **Not kept:** a refused Request, as its words may name what the user has blocked, and anything where a password may be involved.
  A blocked app, site or tab name anywhere in the words to keep, including the last Note, rules out the whole Request.
  Otherwise, a word such as "password" or "PIN" in the last Note leaves out only that Note. The page may just say "Forgot password?".
  If a cloud service still sends the old `summary` field with such a word, Jumpseat conceals the run log and keeps nothing from that Request.
  The final message is never passed on, because it can name an entry of `[never]`.
- **All cleared** when a Request goes to another service than the ones before it, to Holo or from it, or when `[never]` changed.
- **No check looks at it.** "Yes" after "Shall I send it?" still gets the question with Allow and Don't allow.

## What is out of view

Only things in view have a number, for cloud models texts too. A cloud model also gets the text of the main column that is further up, further down or folded, under headings
of its own ([screen-list.md](screen-list.md)). It is told (`CLOUD_RULES` in `prompt.py`): answer only from what the list
says about the thing asked, scroll or open "show more" if it is likely there, else say it can't be seen, and never claim that something
doesn't exist or make it up. For questions not about the open window, cloud models are told to answer simple, timeless facts directly
without opening anything, and to use `search_web` for current or live information,
recent events, specific prices, hours, specs, or anything uncertain instead of guessing or claiming no access. Holo isn't told, as it
couldn't be tested. The model doesn't always follow this. A cloud model gets long texts of a page nearly in full ([screen-list.md](screen-list.md)).

A closed section may not be in the accessibility tree at all. The control that opens it is listed as `closed`
([screen-list.md](screen-list.md#the-screen-list)), and `CLOUD_RULES` says that such a control may hold what neither the list nor `read_page` has:
click it first if what is needed is not in the list and is likely inside, and leave unrelated ones alone. Clicking an `open` one usually closes
it; that isn't forbidden, as a link or a row that is open can still be what the user wants clicked. Holo's list says `closed` too, but its
prompt is as before.

## What the model is told (`prompt.py`)

Holo and cloud models have separate rules. `RULES` (with `SCROLLING`, `IN_VIEW` and `DRAWING` when it can draw) is Holo's and
includes the schema; a test holds it to the exact text that was measured. `CLOUD_RULES` is for cloud models and says each choice
once, by what the user wants: opening or searching, listed controls, typing, what the list does not show, answering, ending and
scrolling. `TEXT_TOOL`, `NAMED_PLACES`, `HIGHLIGHT` and `DRAWING_CLOUD` follow it.

A cloud model also gets the Mac's date and time with every look at the Current window, right after the open app. It can't know them itself,
and took the date on a page for another day than today. Holo's prompt has no such line, as it is kept as measured.

Holo's training layout starts with the Request and records each Action as an `<observation>`, model reply and
`<tool_output>`. Holo ends with `answer`. The cloud planner uses the same history layout and a reminder that directs
it to `finish` for verified work, once that is offered, or to `answer` when facts or marks are still due.
[Holo's agent loop guide](https://hub.hcompany.ai/agent-loop)
Measured 2026-12-22 on 26 made-up situations, 21 finished and 5 not, "finished or go on?":

| Layout | Right |
|---|---|
| One message with a "Done so far" list | almost never noticed it was finished (2 of 18 requests right) |
| Same, with a yes/no "fulfilled" first | 18 of 26 |
| Trained layout | 21 of 26 |
| Trained layout and one reminder line after the screen | 25 of 26 |

The thought costs about 1.1 s per Action (2.2 instead of 1.1 s). On 7 of the harder cases it got 6 right instead of 3. Holo
writes until it is cut off, whatever it is told. The table measures Holo's own completion judgments on 50 new first
Decisions. In 27 cases the first Action left the Request incomplete.

| Thought, at most | Called complete too early | Needless look | Tokens per answer |
|---|---|---|---|
| 120 characters | 3 of 27 | 14 of 23 | 72 |
| 160 | 3 | 10 | 75 |
| **200** | 1 | 7 | 76 |
| 250 | 2 | 10 | 77 |

Saying in words what is left to do, instead of yes or no, was much worse: too early in 10 of 17.

## Approvals (`approval.py`)

- **Blocked in both modes, by every route:** password fields and password managers, permission and login prompts, security
  settings, terminals, our own window, addresses other than http(s). Prompts include a browser's question whether a site may know the
  location or use the camera (`Observation.asks_permission`). All are recognised by their English words only. The model doesn't see what is in a blocked window. It
  can still open something else from there.
- **The user's own list** (`[never]` in the settings, `never.py`) is blocked the same way, on top of that. Apps match by whole name
  or id, sites by host and everything under it. The model isn't told which app or site it is, only that the window is blocked. The user is told
  which entry of the list it was.
  - With `click_by_sight` and `inspect_screen`, the window is checked before the picture and again before it is sent; with `click_by_sight` once more before the name
    of what was found is used. The picture has only this window and its menus in it, not what lies over or beside it. For `inspect_screen` that
    also goes without a list, and it is refused while a password is being entered or a password field has the keyboard.
  - If sites are listed and a browser doesn't tell the address of its page, the window is blocked until it does. It gets 5 s first. New tabs,
    settings pages and files are not websites and go on working. `jumpseat see` prints what is known about the address.
  - Tabs whose name has the main part of a listed site's address in it, or one of `tab_words`, are left out (`tabs.py`), right after
    the screen is read, so that the list, the notes, `open` and the log never have them. Their pages are blocked by address once in front.
    What isn't in a page and matches also goes from the browser's list of tabs and its previews. Bookmarks and text in pages stay.
  - They are covered in the picture, for `click_by_sight` and `inspect_screen`. If a menu hides where the tabs are, or part of the browser's own window could not be read, no
    picture is taken; if the tabs moved meanwhile, it isn't sent. A spot on such a tab is not clicked.
- **"some"** asks before serious actions only: sending or posting, buying, deleting, shutting down or restarting.
  It goes by whole words in the control, by the dialog when the control only says "OK", and by Return in a message field.
  Opening a row or tab never asks, whatever its title. Closing doesn't ask either: a dialog that comes up after closing a tab, or after a
  closing shortcut, is left to the user. "Don't Save" and "Discard" ask.
  - The words are written lists in English, Finnish and Swedish (`serious.py`), all checked whatever language the Request is in. They are
    fixed: the model can only add a question by naming what it clicks, never remove one. "Reply" and the like ask only when something is written that they could send.
  - A short name (up to four words) asks if it contains a serious word, except for instructions such as "How to buy"
    outside dialogs. A longer button also asks if a serious word is in its first two words outside explanatory titles.
  - Further in a long button, and anywhere in a long link, the word has to be told as what to do: at the start, after words
    such as "Yes, I want to" or "Click here to", after a conjunction such as "and", or for a button also after a comma or colon. A long link without
    such words must also say to what ("Delete your account", not "Post office closures hit rural towns"). Addresses in the name
    and an icon or bullet before it are left out of this, and a name that starts like an explanation ("How to …", "Play video …", "Miten …", "Hur …") doesn't count.
  - Some pages and apps report only a text where something can be pressed. Outside dialogs a text of any length is judged as a long link
    is, but needs to say to what only if it has more than four words: "Delete" and "Send this message" ask, "Apple Pay" and
    "Re: please send the report" don't. "OK" goes by the text around it, and a text that is only "Reply" asks if something is
    written. In a dialog a text is judged like a button.
  - What is found at a point gets the number of the one thing on the Screen list that it is (`several.on_list`), so that the text around it
    is known. If none or several fit, only its own container's name and the dialog count. Everything else is judged by what was found at the point.
  - One text can hold several things to press, such as "Edit Delete Share". If the words the model wants to click are next to each other in the text,
    they are judged too. Words such as "the", "button" and "file" don't count for that (`part_named`).
  - A yes to typing with Return covers Return in that field only. If the keyboard has left the field by then and Return would ask
    on the new screen, it isn't pressed. The model is told so and decides anew, and a serious action it then chooses asks as usual.
- **"nothing"** never asks.
- **In both modes** the Return after typing into a field isn't pressed when a new dialog opened and the keyboard is no longer in that field
  (`Gate.return_after_typing`). While the keyboard is still in the field, or a list of suggestions took it without a new dialog, Return is pressed.
  - It is still the same field if the desktop says so, or if one with the same name or place holds the typed text. The name and role
    decide only if the text can't be read. Return isn't pressed in another field that came up in the same place.
  - A dialog whose text changed is still the same one while the field is in it and there are no more dialogs on the Screen list than before.

### The gate (`gate.py`)

`Gate` is the only way for the agent to send input. Everything else in `agent/` gets a `DesktopView`, which can only read: the input
methods of `Desktop` are missing from it. `tests/test_lint.py` also fails when other agent code calls one. Right before each input, the
gate checks that:

1. the user hasn't stopped or paused the Request
2. it isn't a dry run. Each kind of Action still says itself what it would have done
3. what the input lands on isn't Blocked
4. no question is needed, or only the one the user said yes to for this Action, by the Approval mode at that moment

If not, it raises `Refused` and sends nothing. The model then looks again, and is told what the Action had already sent.

The caller passes `Judged`: the Action, its latest reading of the screen, the target and the approved question. The gate doesn't read the
screen, look for the target, ask or check the time limit. The rules stay in `approval.py`, and the checks of the backend come after it.

A web search by address or address bar is judged as that search at every input: bringing the browser to the front, `Cmd+L`, the query and
Return. In Google's own search field it is judged as typing with Return. A refused input never makes it try another route.

Each thing in a group is judged when its turn comes, with the question asked for that one. A refusal ends the group and isn't tried
again. Selecting a tab to close it is judged as closing it. So is its close button afterwards, and cmd+w as that key, both on the
screen after selecting. Quitting is judged by the app that is closed.

A checkbox is judged as a click on it. Opening a dropdown and choosing its option are two clicks, and the option is judged as a menu item.

Scrolling and bringing things into view send many small moves and never ask, so only 1 to 3 are checked. Other checks
while scrolling, such as of the time limit, stay outside the gate.

### Several that look the same

Right before input the target is looked for again by its kind, name and place. If several fit, the one with the same accessibility
handle and destination counts. If they all have one handle, they are one thing listed twice and it is clicked. Otherwise nothing is
done, and the model is told that several things there look the same (`SEVERAL_FIT`) instead of that the screen changed, as
choosing the same one again would fail again.

### Moved-button recheck

The ordinary proximity check allows up to 12 points of drift per axis (`SAME_SPOT`). When it misses a named, enabled,
visible button targeted by a single click, the agent can confirm a small move with one extra observation. Tab closes
and clicks chosen by sight use their existing checks.

- The original, fresh, and extra views must be complete and free of secure input or secure focus. Page buttons require
  a known address, and an unreadable address prevents recovery.
- The button must have a unique `desktop.same` match in each view and be distinguishable from same-name buttons by
  context, area, and card. Matching native IDs are an additional check. Distinct IDs alone cannot disambiguate controls.
- Both new views must preserve button state, what the button belongs to, app, window and title, page addresses,
  dialog, and editable-field context, focus, and non-secure values. Each view is checked against the safety rules and
  must produce the exact same approval question.
- The button needs valid geometry. Its center may move up to 36 points per axis (`RECHECK_DRIFT`) from the original and
  up to 2 points per axis (`STABLE_SPOT`) between the fresh and extra views.

The extra observation uses `patient=False`, so it does not wait for an unreadable page to load. On success the agent
sends one click using the settled element with no new model decision or approval. A changed or ambiguous view goes
through the usual changed-screen handling without a click. Read errors follow the usual desktop error handling. A stop
or pause during the extra read propagates before input.

## Pausing

Mouse or keyboard input makes `stop.check()` raise `Paused`. Whatever was being sent ends the way it does for a stop. After
2 s of quiet the loop looks and decides again; a decision made before the pause is thrown away, and a first try
that failed meanwhile isn't asked for again.

## Tests

`tests/agent` uses a pretend desktop and model. Waiting takes no time there or in `tests/macos`: the code that waits is the real one, but its clock jumps ahead
(`pretend_time` in `tests/conftest.py`). A test marked `real_time` really waits, for one with threads of its own. The scrolling tests set the clock themselves (`clock`). `uv run pytest tests/model -m model -s` runs the real model on made-up
screens; `HELD_OUT=1` for the set the prompt was not tuned on, `PART=1/2` for half of them. `test_talk.py` there has questions and follow-ups.

## Known limits

- A request that wanders over ever new pages is only stopped by the model itself or after 40 actions, about a minute with the cloud model.
- The delete key outside a field doesn't ask, although it may delete something. It never did.
- A game with a hidden text field can't be typed into: a field that isn't on the list has the keyboard.
- Letters clicked on an on-screen keyboard don't get the longer wait for tiles.
- Only tabs of the window in front are found, and only if the browser lists them. A tab in another window is opened anew.
- Of a blocked site, still sent are: a background tab whose name matches nothing (its icon in a picture too), bookmarks, links to it, and
  parts of it embedded in another page. See entry 23 in [decisions.md](decisions.md).
- Serious buttons are recognised by written words in English, Finnish and Swedish only, and not every form of them. Another
  language, another wording ("Slett") or an icon goes unasked. "Delete" also asks where it only moves
  something to the trash, and "Poista", "Ta bort", "Sammuta" and "Stäng av" may only remove or turn off something small.
- Finnish "Tilaa" alone means both "order" and "subscribe" and isn't asked about. "Tilaa nyt" and "Tee tilaus" are.
- A headline that starts as an order ("Delete your history before it is too late") is asked about although it only opens an article.
- A text with the serious word after something else ("Klarna - Maksa heti") isn't asked about when no control is reported there.
  Nor is a serious word in a text that holds several, when the model describes it with other words than are written there.
- Shortcuts that send in one app only, such as Mail's cmd+shift+d, are not recognised.
- A change on screen that has nothing to do with the action, such as an advert, can count as "it worked" and end the request.
- A page that looks calm while it still loads can be judged too early.
- Holo only knows the last Request: after "A", "no, B", "go back" knows B and not A.
- The names in it are of things that may no longer be on the screen.
- Holo sometimes opens a website for a question it could answer itself.
- Words that are in view and also further down, such as an entry in a table of contents and its heading: the one in view is marked,
  unless the model says that it means the one further down.
- Very long pages are read only as far as the time allows, so words far down may not be found.
- Holo sees no screenshot when deciding; sight only finds something it already asked for. A cloud model sees one only when it asks for it, and
  can't compare two: the earlier image is gone by then, and only what it wrote in its Note is left.

# The agent

How a request becomes actions. Code: `src/openskydive/agent/`. Why it is built this way: entry 15 in
[decisions.md](decisions.md). It is deliberately small: the question is whether Holo-3.1-4B with a grouped list, and
sight as backup, is good enough. Don't add a rule for one phrase or one app; the 6,000 lines before it failed that way.

## The loop (`loop.py`)

1. **Look.** `desktop.observe()`, written out by `listing.describe()` ([screen-list.md](screen-list.md)).
2. **Decide.** Holo gets the user's exact words, its earlier actions with what each changed, and the screen now. It
   answers a short thought, one action, and whether that action completes the request (`request_complete`), as JSON under a
   schema. Only ids on the list can be answered.
3. **Check** (`approval.py`): blocked, or ask first, or go on. After a yes the screen is read again. If the target, the
   window or the text in a field changed, nothing is sent and the model decides anew.
4. **Do it**, after showing the outline.
5. **Wait** until two looks in a row agree and something changed: up to 4 s, or 10 s after opening something.
6. **End, or back to 2.** If Holo said that the action completes the request and it visibly worked, the request ends there,
   without another call. Otherwise it goes on until Holo answers `answer`. At most 8 actions and 120 s, not counting questions
   and pauses.

Holo's word is not enough (`_finished`), and it looks again, when nothing changed but the keyboard focus or the text in a field, it
is unclear whether the action worked, the user interrupted it, a dialog or a blocked window is in front, it clicked by sight, or it
only clicked or filled in a field without Return. After `open` also when the request has words that are not about what was opened
("the first **post** on Reddit", `_wants_more_than`): that is where Holo is wrong most often. The words that don't count are a
short English list. A word missing there costs one more call, nothing else. In the earlier answers it is shown,
`request_complete` is always false: otherwise it believes its own claim.

The final message is made from the actions that were taken, never from what the model claims. An answer to a question is
shown apart from it, see below. "Done" means that Holo
called it finished, before or after seeing the result, and the last action visibly changed something; otherwise it says "Please check".
The same action on an unchanged screen is not sent twice. The model hears why once; the second time the request ends.

## Actions

| | |
|---|---|
| `click(id)`, `type(id, text, submit)` | Longer text that is already in a multi-line field is added to, not replaced |
| `press_keys(keys)`, `scroll(direction)` | |
| `open(name, url)` | Code picks the place, see below |
| `look(target)` | Screenshot, Holo points, `element_at` says what is there, then the same checks as a click |
| `ask(question)`, `answer(asked_to_know, content)` | Both end the request |

`open` goes to the first of: a tab in the current window with that name, a running app, an installed app with exactly
that name (`desktop/macos_apps.py`; only a maker's name or an edition in brackets may be missing, so "Chrome" works and
"Gmail" is never Mail), a site known by name (`addresses.py`), the address Holo guessed. "My browser" is the default one.
If Holo names a browser but gives the address of something else ("Safari", youtube.com), the address counts. An address that has the
browser's name in it (apple.com/safari) was made up and is ignored. A website opens in the browser that was named, else in the one in front,
else in the default one. What counts as a browser: see "Opening" in [macos.md](macos.md). Never one that is off limits, such as a
terminal that can show websites.

## Answers

With `answer` the model says whether the user asked to know something (`asked_to_know`). Only then is `content` used; otherwise it is
thrown away, because it is a claim about what was done ("Opened Reddit"). `Outcome.answer` has the model's words and `Outcome.message` what
code says, and they are never mixed:

- **Only a question:** done, under the title "Answer, no actions". So even a claim passed off as an answer is not taken for something done.
- **After actions:** what was done, then "Answer: …". Whether it is "Done" or "Please check" depends on the actions, as always.
- **With a blocked window in front**, the reason is shown too. The model answers without having seen the window.

At most 600 characters are kept (the schema allows 300, which a cloud service may ignore). It is plain text, cleaned like everything in the panel.
It can be wrong, and a page can influence it. If a password first comes up in a reply or during an action,
the log loses the earlier words too.

## The last request (`memory.py`)

For "no, the other one", "go back", or a reply to a question of ours. Every request gets a new `Agent`, so the `Memory` is made once in
`app.py` and given to each. `openskydive do` runs one request and remembers nothing.

- **What:** the user's words, the actions as told by code, how it ended, and the answer, our question or the action the user said no to. Only
  of the last request, also when it was stopped, denied or failed: that is when "the other one" is said.
- **How long:** 2 minutes after it ended, in memory only. It is taken out when the next request starts; if none comes, it stays unused in
  memory until quitting. The log only says whether there was one.
- **Where in the prompt:** in the message with the request, in front of it, as `<earlier_request>`. Everything else stays the same, and
  without a memory the message is only the request.
- **Not kept:** a refused request, as its words may name what the user has blocked, and anything where a password may be involved.
  A blocked app, site or tab name in any of the words to keep also rules out the whole request.
  The final message is never passed on, because it can name an entry of `[never]`.
- **Not used** when the model is at another service than the one that got the request (or local then and cloud now), or when `[never]` changed.
- **No check looks at it.** "Yes" after "Shall I send it?" still gets the question with Allow and Don't allow.

## What Holo is told (`prompt.py`)

The layout is the one it was trained on ([guide](https://hub.hcompany.ai/agent-loop)): request, then per action an
`<observation>`, its answer and a `<tool_output>`, and a tool called `answer` to end. This matters more than wording.
Measured 2026-12-22 on 26 made-up situations, 21 finished and 5 not, "finished or go on?":

| Layout | Right |
|---|---|
| One message with a "Done so far" list | almost never noticed it was finished (2 of 18 requests right) |
| Same, with a yes/no "fulfilled" first | 18 of 26 |
| Trained layout | 21 of 26 |
| Trained layout and one reminder line after the screen | 25 of 26 |

The thought costs about 1.1 s per action (2.2 instead of 1.1 s). On 7 of the harder cases it got 6 right instead of 3. Holo
writes until it is cut off, whatever it is told. The length was measured on 50 new first steps, 27 of which don't complete the request
(before the check of the words after `open`):

| Thought, at most | Called complete too early | Needless look | Tokens per answer |
|---|---|---|---|
| 120 characters | 3 of 27 | 14 of 23 | 72 |
| 160 | 3 | 10 | 75 |
| **200** | 1 | 7 | 76 |
| 250 | 2 | 10 | 77 |

Saying in words what is left to do, instead of yes or no, was much worse: too early in 10 of 17.

## Approvals (`approval.py`)

- **Blocked in both modes, by every route:** password fields and password managers, permission and login prompts, security
  settings, terminals, our own window, addresses other than http(s). The model doesn't see what is in a blocked window. It
  can still open something else from there.
- **The user's own list** (`[never]` in the settings, `never.py`) is blocked the same way, on top of that. Apps match by whole name
  or id, sites by host and everything under it. The model isn't told which app or site it is, only that the window is blocked. The user is told
  which entry of the list it was.
  - With `look`, the window is checked before the picture, again before it is sent, and again before the name of what was found is
    used. The picture has only this window and its menus in it, not what lies over or beside it.
  - If sites are listed and a browser doesn't tell the address of its page, the window is blocked until it does. It gets 5 s first. New tabs,
    settings pages and files are not websites and go on working. `openskydive see` prints what is known about the address.
  - Tabs whose name has the main part of a listed site's address in it, or one of `tab_words`, are left out (`tabs.py`), right after
    the screen is read, so that the list, the notes, `open` and the log never have them. Their pages are blocked by address once in front.
    What isn't in a page and matches also goes from the browser's list of tabs and its previews. Bookmarks and text in pages stay.
  - For `look` they are covered in the picture. If a menu hides where the tabs are, or part of the browser's own window could not be read, no
    picture is taken; if the tabs moved meanwhile, it isn't sent. A spot on such a tab is not clicked.
- **"some"** asks before serious actions only: sending or posting, buying, deleting, closing with unsaved work, shutting
  down or restarting. It goes by whole words in the control, by the dialog when the control only says "OK", and by Return in
  a message field. Opening an item never asks, whatever its title.
- **"nothing"** never asks.

## Pausing

Mouse or keyboard input makes `stop.check()` raise `Paused`. Whatever was being sent ends the way it does for a stop. After
2 s of quiet the loop looks and decides again; a decision made before the pause is thrown away.

## Tests

`tests/agent` uses a pretend desktop and model. `uv run pytest tests/model -m model -s` runs the real model on made-up
screens; `HELD_OUT=1` for the set the prompt was not tuned on, `PART=1/2` for half of them. `test_talk.py` there has questions and follow-ups.

## Known limits

- Only tabs of the window in front are found, and only if the browser lists them. A tab in another window is opened anew.
- Of a blocked site, still sent are: a background tab whose name matches nothing (its icon in a picture too), bookmarks, links to it, and
  parts of it embedded in another page. See entry 25 in [decisions.md](decisions.md).
- Serious buttons are recognised by English words. "Delete" also asks where it only moves something to the trash.
- Shortcuts that send in one app only, such as Mail's cmd+shift+d, are not recognised.
- A change on screen that has nothing to do with the action, such as an advert, can count as "it worked" and end the request.
- A page that looks calm while it still loads can be judged too early.
- Only the last request is known: after "A", "no, B", "go back" knows B and not A.
- The names in it are of things that may no longer be on the screen.
- Holo sometimes opens a website for a question it could answer itself.
- Holo sees no screenshot when deciding; sight only finds something it already asked for.

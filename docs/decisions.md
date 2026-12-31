# Decisions

Newest at the bottom. Each entry: what was decided, why, and what would change it.
Measurements are from a MacBook Pro M3 Pro (18-core GPU, 18 GB) on 2026-12-22 unless noted.
What is still open is in [later.md](later.md). Entries keep their numbers, as other pages refer to them.

## 1. Not POINTS-GUI-G
The original idea named POINTS-GUI-G for pointing. It was dropped before testing because its licence allows
academic use only, no GGUF or MLX build exists, and the weights are 17.8 GB on an 18 GB machine.

## 2. One model, Holo-3.1-4B, for deciding and pointing
Apache-2.0, 3.7 GB on disk at Q4 including vision. A planner plus a separate pointing model would
use about 6.5 GB. Results on our own small tests:

| Test | Holo-3.1-4B | Qwen3.5-4B |
|---|---|---|
| Pick the next action from an element list (12 cases) | 10/12, 0.52 s median | 8/12, 0.58 s |
| Same, writing a reason first | 8/12, 1.14 s | 9/12, 1.13 s |
| Point at an element in a 1280 px screenshot (12 targets) | 11/12, 3.5 s median | not tested |

Twelve cases is a small sample: enough to choose a starting point, not to rank the models. For the
16 GB Windows GPU, Holo-3.1-9B uses the same prompts.

## 3. Accessibility list first, screenshots only when needed
Reading elements from the OS gives exact positions, and deciding from text takes about 0.5 s against
3.5 s for a screenshot. Sight is the fallback for things the OS doesn't list.

## 4. Short commands under a strict grammar
With a loose JSON format, Holo got 5/12 at 1.56 s because it could omit required fields. A one-line
command (`click 14`, `type 6 "library"`) under a grammar that only permits ids on screen got 10/12 at
0.52 s. Both misses were the same mistake: not noticing the task was finished.

## 5. llama.cpp as the runtime
One HTTP API on macOS (Metal) and Windows (CUDA, Vulkan), with image input and grammars. MLX may be
faster but is Mac-only. Pinned to build b13584. `--cache-ram` is lowered from its 8 GB default,
which would be dangerous on this machine.

## 6. Speech: Parakeet Unified 0.6B through transcribe-cpp
25–57 ms per short command and about 1 GB including the model file. Same package on Windows.
Measured on synthetic voices; since used with a real one, without measuring. English only. Now the default of several
(entry 54).

## 7. Safety is plain code outside the model
The model reads whatever is on screen, so text on screen can try to steer it. A prompt asking it to
ignore that is not a defence. A policy it cannot influence checks every action.

## 8. Code decides when a task is finished, not the model
Tested alternatives with Holo-3.1-4B: answering `done` itself failed both times it mattered; a separate
yes/no "is it fulfilled?" question got 8/11, with probabilities too poorly calibrated to threshold.
Free-form checklists invent steps ("Locate the invoice"). So the model translates the request once into
a small language of checkable steps, and code tests each against the live screen:

    fill "Subject" with "Dinner"      met when that field holds that text
    turn on "Dark mode"               met when that toggle is on
    open "Safari"                     met when that app is in front
    do "archive" to "invoice Tom"     met when an Archive control was used on that item and the screen changed
    never "send"                      a standing prohibition, enforced on every route

GPT-6.3 Astra (medium), asked for an independent opinion, argued for the same approach and for
removing choices that would undo finished steps. When a step can't be checked, the app says so
rather than claiming success.

## 9. What came out of the design reviews
GPT-6.3 Astra and Gemini 4 Neon (both medium) reviewed the design before any code existed.

Adopted: checkable steps owned by code (both); re-check the target window right before input (both);
stable element identity (both); distinct errors for "nothing sent" and "maybe sent" (Astra); prohibitions
enforced on every route, not just the button (Astra); limits on `open` and on dangerous shortcuts, a
timeout on accessibility presses that open dialogs, and a step-by-step trace file (Neon).

Not adopted: cutting voice and the plain-command router (Neon), because speaking and instant response
to simple commands are the point of the project; cutting clicks chosen by sight (Astra), kept as a
fallback that always asks first when the target can't be identified.

## 10. First run on a real Mac window
2026-12-22, whole agent with the real model, driving a native AppKit test app with real clicks and keys.
All 8 tasks reached the right state, in 0.4–3.8 s: toggle, two text fields, notes, pop-up menu, a button
in a named table row, a menu bar item and a plain button. Four of them ended `unverified` because the test
app shows nothing after the action, which is the intended honest answer and costs about 3 s of waiting.
It refused the password field, and a denied confirmation changed nothing.

This is one small, well-labelled app we wrote ourselves. Other people's apps are still untested.
Repeat with `uv run pytest tests/macos/test_live_agent.py -m live -s` (idle Mac, model server on 8080).

## 11. Five rules for acting, after the agent-loop review
GPT-6.3 Astra (medium) reviewed the agent loop and reproduced, on a fake desktop, cases where it sent a
message to the wrong person, archived the wrong email, or repeated an uncertain click. 27/30 in the
sandbox hid this, because nothing there changes the screen at the worst moment. Most of the 18
findings come from the same few gaps, so the loop is built around these rules instead of separate patches:

1. **What was approved is what happens.** Just before any input, observe again and compare everything
   the action depends on: target, selection, focus, toggle state and, for a form, its field values. Any
   difference cancels the action and its approval. The question to the user names those things.
2. **Effects are judged, not labels alone.** Every action, by any route, is turned into its effects
   (changes this field, answers this dialog, submits this form). Prohibitions are checked first, then
   confirmation. When it is unclear what Return or OK does, assume the riskier meaning.
3. **One record for the whole run.** Everything sent is remembered until the task ends. Something that
   may have been sent is never sent again, and errors after sending never count as "nothing happened".
4. **No consequence on an unproven basis.** Sending, deleting, saving and the like wait until the steps
   they build on are verified. Otherwise the agent stops and says what it couldn't check.
5. **Only what the user asked for.** Each step must trace back to the user's own words. The model's
   plan is a proposal, not permission.

## 12. Ask unless it is known to be harmless
Claude Opus 5.6 (medium) reviewed the reworked loop. The earlier findings held, but it reproduced new ways
to hit the wrong or extra items: selected rows scrolled out of view, "Archive all" used for one item,
a button's name taken as proof of its item, and labels missing from the list of risky words ("Move to
Bin"). Two changes follow.

- **The list is turned around.** Commands known to be harmless and easy to undo (open, select, search,
  scroll, new, play, star, sort, switch a setting the user named...) run at once. Any other command asks
  first and names every item it would touch, how many, and what is unknown. A label nobody thought of
  now costs a question instead of a deleted mail. The list of risky words remains only to word the
  question and to enforce `never`.
- **Not seeing is not evidence.** The backends report what they left out: rows out of view, how many items
  are selected in all, whether a list was shortened. An item command needs exactly one selected item in
  that list, counted by the app, not by what is visible.

The cost is more questions, for example before archiving. For a prototype on someone's own machine that is
the right side to err on, and a later version can learn what a user always allows.

## 13. Plan from the words, match names in code
2026-12-22. On 24 unseen tasks the agent got 9 right and once reported "done" for a colour the user had taken back.
The model had been given the names of the controls on screen and made steps out of them. Changes:

- The model no longer sees the controls. Code matches the user's words to the screen afterwards.
- It first restates the request in one line, which is thrown away and never counts as said by the user.
- Corrections made while speaking are applied by code when clear. Otherwise the user is shown the plan and asked.

| | Success | False "done" | Side effects | Questions | Median |
|---|---|---|---|---|---|
| Fresh, before | 9/24 | 1 | 1 | 9 | 0.97 s |
| Fresh, now | 23/24 | 0 | 0 | 11 | 1.86 s |
| Fresh, now, without the restatement | 21/24 | 0 | 0 | 10 | 1.41 s |
| Dev, before | 27/30 | 0 | 0 | 15 | 1.62 s |
| Dev, now | 26/30 | 0 | 0 | 16 | 1.88 s |
| Dev, now, without the restatement | 25/30 | 0 | 0 | 15 | 1.46 s |

The fresh tasks were used while making these changes, so 23/24 says little about new requests. A new unseen
set has to show that. The restatement gains one to two tasks for about 0.45 s, a small difference on so few tasks.
Dev lost one task because a sidebar button called Trash now asks first (a review finding).

## 14. Paused after the first real try
2026-12-22. A second set of 24 unseen tasks (`--split blind`), run once with the planner of entry 13: **6/24**, 0 false
"done", 2 side effects, median 6.0 s. One of the side effects replaced a recipe's notes instead of adding to them,
without asking. The set is now seen. The old version was not run on it, so whether the new planner is better on
unseen requests is unknown. `vendor/before-entry-12` (not in git) holds an
earlier version, from before entry 12, but not the exact one that scored 9/24.

The user then tried the app on their own Mac and found it quite bad, for two reasons:

- It doesn't understand that a request is about the app that is open, and looks for another one.
- It asks for confirmation far too often.

Rules added failure by failure did not carry over to new apps. The rebuild followed (entry 15).

## 15. The rebuild: agreed so far
2026-12-22, decided with the user, who answered every question. Built in entry 16; the limit of 8 actions was raised in entry 32.
Why it was needed: the reader took linked titles, such as videos on YouTube, for plain text, and the list was then cut to 45 things, so the right
answer was often not on offer. Words: [GLOSSARY.md](../GLOSSARY.md).

- **Test.** The user's 25 real requests are the main test. The rebuild counts as better at 20 of 25 or more, plus about
  10 new requests from the user that nobody building it has seen.
- **The current window comes first.** "Open X" looks there, then at open tabs and apps, then installed apps, then a
  website. A similar app is never used instead ("Gmail" is not Mail).
- **No translating first.** Holo gets the user's own words and the screen list, with items grouped, and picks one action
  at a time. A screenshot only when the list doesn't have the answer. A second model only if the test shows the need.
  Replaces entries 8 and 13.
- **Approval modes.** "Approve some" asks only before sending or posting, buying, deleting for good, closing something
  with unsaved work, and shutting down or restarting. Another mode asks nothing. Replaces entry 12.
- **Unsure which one is meant:** take the likeliest and say which, if that is easy to undo. Ask if it leads to a serious
  action.
- **Mouse and keyboard pause** a request. It goes on after about 2 s without input. Esc stops it.
- **First version:** the browser, and opening, closing and switching apps, up to about 3 actions. Email, calendar and
  files come later.

Second round, same day, all agreed:

- **Two approval modes.** "Approve some" (above) and "Approve nothing", which asks nothing. Passwords, permission pop-ups,
  security settings and Terminal stay blocked in both, because text on a page could mislead the model with nobody
  checking. The app always starts in "Approve some".
- **The decision part (`agent/`, about 6,000 lines) is replaced**, not patched. Voice, panel, screen reading and clicking stay.
- **One general way of grouping**, no rules for single sites. A list that is too long loses menus and sidebars first, never
  the main content. If a page doesn't group well, a screenshot is used.
- **Finished:** Holo looks at the screen again after each action and decides whether to go on, up to 8 actions. The app
  then says what it did, not just "Done". Stopping too early or too late counts as a failure in the test.
- **Speed goal:** about 2 s per action from the list, at most 10 s with a screenshot.
- **The last request is remembered** for about 2 minutes, for "no, the other one" or "go back".
- **"Close this browser"** quits the app. "Close this window" and "close this tab" close only that.
- **Barebones first.** The user wants to know soon whether Holo with a grouped list, and screenshots as backup, is good
  enough at all. So the first build has simple approval rules, and whatever that question doesn't need waits.

## 16. The rebuild works in the test
2026-12-22. Built as entry 15 says: grouped list (`desktop/grouping.py`, `runs.py`, `listing.py`) and a decision part of about
1,100 lines instead of 6,000. Measured with `evals/real` (see [evals.md](evals.md)), Holo-3.1-4B Q4:

| | Old version | New |
|---|---|---|
| The user's 24 recorded requests | 7 | 22–24 (three runs: 24, 22, 22) |
| 12 other requests | not run | 12, 11, 12 |
| Questions asked in the user's 24 | 7 | 0 |
| Painted page, no list: used for fixing / new | not run | 4 of 4 / 4 of 5 |

- The bar of 20 is met, so Holo stays and no second model is added for now. The pages are made up and simpler than real ones,
  so the user's own try decides, with about 10 requests nobody here has seen.
- The first of the three runs was before the screenshot fix. The two misses after it are "Snazi Labs video" (opens the channel)
  and "Open my browser" (asks which). They were left alone, to avoid tuning on the test again.
- **Holo must give a number, so when it means a text without one, it gives a wrong one.** Telling it not to didn't help. It now
  also says what it means, and if that fits such a text and not its target, code searches for it on a screenshot. This
  doesn't cover things that are in no list at all ("the orange triangle" became the Back button).
- **Finishing** works only in the chat layout Holo was trained on. A one-sentence reason before each action was worth the
  second it costs (6 of 7 against 3 of 7 on hard cases).
- **Speed misses the goal:** about 3.3 s until the first action instead of 2, then 3 s more to see that it is finished.
- GPT-6.3 Astra (medium) reviewed it: nine findings to fix first and one that could wait. All were fixed except one half: a tab of
  a blocked site can still be selected, but nothing can be done there. Most were one gap: the screen was not checked again
  right before input. `_still` in `loop.py` does that now. The fixes were not reviewed again.

## 17. Tried on real websites
2026-12-22, at the user's request, with `evals/real/live.py`: real sites, in a browser of its own that is signed in nowhere.
The right answer was read from each page before the start.

| | Right |
|---|---|
| 20 requests, first run | 14 (the script said 15, but "History" on Wikipedia led to the edit log) |
| 10 new requests on other pages, after two fixes | 9 |

- Fixed, both general: Holo says an item's title but gives the number of a button inside it (now the item is opened); it
  clicked a filled search box again and again (the result now says that it is a field). A check from the review also held
  back Return when a search box grew on use. That was changed after the 10 new requests, and is not confirmed on YouTube.
- **Searching on YouTube is unreliable:** "lofi music" failed in all three runs and "sourdough bread" worked once in two. In the
  last run Holo typed into the browser's address field instead. A real browser would then search the web; the test can't.
- Still wrong: counting far down a list ("the third story" on Hacker News was wrong twice, in two ways), "the history
  section", and what counts as "the first result" when a weather box comes first. X needs a login to open a post.
- **It accepts cookie banners by itself** ("Accept all", "I agree") when they are in the way. Whether it should is open.
- Real pages have longer lists: about 13 s for a whole request, 35 s at worst, against 7 s on the made-up pages.
- Not tried: Reddit (asks for proof of being human), Safari itself, signed-in pages, the panel, voice, pausing.

## 18. No rules for single sites
2026-12-22. No rules for single sites or phrases, and no tuning on the user's 24 requests or on whatever they try next.

## 19. The user's first try of the rebuild
2026-12-22, 12 requests by voice and keyboard in their own Safari and Chrome. Found in `runs/`, the model server's log and
macOS's audio log.

**Where the time went** (168.7 s in all): model 123.5 s, half reading the screen (about 550 tokens/s), half writing the answer (about
40 tokens/s); acting and waiting for the page 24.8 s; reading and re-checking the screen 9.9 s; paused 8.1 s. The rest is small. 50.4 s of
the model time was the last call of a request, which only says "I am finished": 5 s each, after the user already saw the result.
Without it the median of the 9 requests that got that far would have been 7.1 s, not 12.6 s.

**Fixed**

- *Esc seemed dead.* It was noticed at once but only acted on when the model had finished its answer, and ignored while speech was
  turned into text. Now the request to the model is cut off (0.02 s measured with the real model). If the model is still
  reading the screen, the server finishes that first, so a new request can start up to about 3 s later.
- *Voice stopped working.* The 13th recording started at 18:07:18.955 and macOS never reported it stopped; the 12 before it were.
  The call that turns the microphone off did not return, and all later voice work waited behind it. Why it hangs is
  unknown. The microphone is now in a process that can be killed. Tested with made-up audio only.

**Not fixed yet**

- "Open YouTube" in Safari: Holo answered Safari with youtube.com, but the address is only used when the named browser is the default
  one, so just Safari was opened. After that the address field was missing from the list, and it clicked New Tab instead.
- Gmail: opened older mails as the latest and as the latest unread, while a newer unread one was on top of the list. Every mail is listed four or five times (checkbox, star, link, row), which is the likely reason, not a proven one.

## 20. Faster, and compared with a cloud model
2026-12-22. The user asked for the speed fixes, then for the same tasks with Gemini 3.5 Flash-Lite (free plan, minimal thinking) and Holo.

**Changed**
- The model says with its action whether that completes the request (`request_complete`). If the screen then changed, no further call is
  made. See `docs/agent.md` for when it looks again anyway.
- A row of a web table (a mail, a file) is one item in the list (`docs/screen-list.md`). The made-up inbox: 5,906 characters, cut off → 3,749.
- A website opens in the browser that was named, else the one in front, else the default one.
- "I'm not a robot" boxes may be clicked, like anything else. Holo ticked one on Reddit; a block for that was added and removed again
  the same day, because the user is the one asking. Our own tests on real sites (`evals/real`) still don't click them.

**Both models, same tasks, final code** (right / median seconds; waiting for the free plan's limits not counted)

| | Flash-Lite | Holo |
|---|---|---|
| Made-up pages, 43 | 43 / 3.8 | 41 / 5.3 |
| Real websites, signed out, 14 | 14 / 8.6 | 12 / 13.0 |
| Discord and System Settings, 7 | 7 / 8.0 | 7 / 6.1 |

- Holo before the changes: 22 of the user's 24, 7.4 s. After: 24, 4.8 s.
- Holo's misses: starring the second mail (opened it), "red button", Reddit (typed only "Reddit" as address, which the test browser can't
  search for), comments of the first story (opened an old one). It also clicked the accent colour Blue on the way to dark mode.
- Not counted: opening a post on X. Signed out, a login window is in the way.
- Flash-Lite's time is mostly waiting for Google: the same small request took 0.7 to 6.7 s. Helium allows 5 calls a minute for free and,
  like 3.8 and 3.6 Flash, was mostly overloaded. Whether paying makes it steadier is unknown.
- `evals/real/cloud.py` runs any set with a Google model, `live.py --wide` the user's websites, `apps.py` real apps.

**Decided after this:** the cloud model becomes the default and a local one stays possible. Built in
entries 21–27.

## 21. The cloud model is the default: first slice
2026-12-22. First part of the cloud version: settings, the key, one client for both, and no local server with the cloud.
Tested with a fake service and a fake `security` only, not with the real service or the real Keychain.

- **Settings are a TOML file, read with `tomllib`.** No new dependency. Any mistake stops the start and names the line, because a
  setting that silently does nothing is worse than none. `tomllib` gives no line for a wrong value, so the file is read again, one
  line more each time, until the setting appears.
- **`[never]` is refused as unknown** until blocking is built. Accepting it now would look like protection.
- **The key is stored per host.** Changing the address can't send Google's key to someone else; the new service asks for its own.
- **`security -i` with the command on stdin**, because any program can read the arguments of another. It cuts lines at about 4,000
  characters and treats quotes specially, so keys with spaces, quotes or backslashes, or over 2,000 characters, are refused. The key
  is read back after storing. Known weakness: macOS lets `security` itself read the key without asking, so any program running
  as the user can get it that way. An app of our own with a signature would be needed to prevent that.
- **Only `https`**, except to this Mac. Redirects are not followed, as the key would go along.
- **`thinking = ""` leaves the field out**, for services that don't know it.
- **20 s is for the whole answer.** httpx only limits the time between two pieces, so an answer that trickles in could take forever.
- **Settings and key are read again at every try**, so Retry in the panel is enough after a correction.
- **The local model gets the same request as before**, to the letter; a test compares it.

## 22. A failing cloud model is explained
2026-12-22. Second part of the cloud version: a message for each failure, and trying again. The table is in
[contracts.md](contracts.md). Tested against a fake service on this Mac. A wrong key, model
and thinking setting were also tried with Google; a wrong key gave 400 with words we didn't expect, now added.

- **Only busy (503) and too many calls (429) are tried again.** After a timeout or a broken connection the user has
  waited already, and the rest doesn't change by asking again.
- **3 tries, and none starts after 25 s**, so a call ends within 45 s. Without a bound, a service that keeps saying
  "in 9 seconds" would hold the request.
- **A used-up day is not tried again**, even if Google suggests a wait of seconds with it. That time is not shown
  either: a few seconds can't be right for a daily limit.
- **400 can mean a wrong key.** Google answers that way, so the body is searched for its words. Bodies are only searched,
  never parsed or shown: they may be anything and may repeat what was sent.
- **Errors carry no chained exception.** httpx's errors hold the request with the key, and the reader of an answer
  holds the answer.
- **Not `asyncio.run` any more.** It waits for the thread that looks up the server's name, so Esc took 10 s in a test
  with a name that hung.
- **A failure in the middle says what was done**, then why it stopped. Before, only the reason was shown, as if nothing
  had happened.

The panel shows nothing special while it waits, at most 20 s.

## 23. The user's own blocked apps and sites
2026-12-22. `[never]` with `apps` and `sites`, slice 3 of the cloud version. The rules were tested with a pretend desktop and model.

- **The model isn't told what was blocked**, only that something was. The name of a site or app on the list already says which bank the user has.
  The user is told the entry and the file.
- **Pasted addresses are accepted** and cut down to the host, and `www.` is dropped. Otherwise listing `www.mybank.example` would leave
  `login.mybank.example` open. A word without a dot is refused, because it would never match.
- **An app is compared by all its names.** Visual Studio Code calls itself "Code" and is called something else in the Dock. A name that no app
  has can't be reported: the app may not be installed yet.
- **A page whose address can't be read is blocked, if sites are listed** (agreed with the user, unless it gives constant false
  alarms). It gets 5 s first, as it is usually only loading. Pages known not to be websites are never blocked for this. Measured in a
  test Chromium with the real reader: 30 visits to 12 sites, Chrome's own pages, an error page, a PDF and an image, 0 refused, slowest
  1.1 s. Only `about:blank` stayed unreadable. Not measured: Safari, signed-in pages, slow connections.
- **A menu over a page hid its address**, so a blocked site would have been open to `look` then. Now the page behind it is searched for.
- **A picture has only the window and its menus in it when there is a list.** It used to include whatever lay over or beside the window.
  Without a list that is unchanged, because the new way was not tried on a real screen yet.
- **An address typed into the address field is refused before Return**, when the field is recognised by its English name. Elsewhere the
  page opens, and is blocked before anything of it is read.
- **When a request ends in a blocked window, it says so** and is not called done. This now also goes for the built-in list.
- **`tab_words` is still refused as unknown**, as tabs are not hidden yet.

Not covered: names of background tabs (next slice), links to a blocked site, a blocked site embedded in another page, a site shown by a
translation or archive service under that service's address, and a tab that is named after a site while its page is still blank.

## 24. `doctor` tries the cloud model with one call
2026-12-22. Fourth slice of the cloud version. Tested with a fake service and a fake `security` only.

- **One real call, through the client that requests use.** A wrong key, address, model or thinking setting shows only when the
  service is asked, and a second way of asking could work where requests fail. The message shown is the client's own. The call
  asks for one yes or no and holds nothing from the screen. It costs next to nothing, but counts towards the free limit.
- **No key, no call.**
- **A mistake in the settings skips the model checks**, as it isn't known which model is meant. The other checks still run.
- **Memory is checked for speech alone with the cloud**, about 1 GB, as a warning. The local model keeps the 5 GB.
  Since entry 54 the numbers follow the chosen Speech model.
- **The Keychain may ask to be unlocked.** `doctor` shows no window of its own, but it can't prevent that one.

## 25. Tabs of blocked sites are hidden
2026-12-22. Fifth slice of the cloud version, with `tab_words`. Tested with a pretend desktop and model, and the reading part with a test
Chromium in the background. The picture was tested with made-up images only.

- **The main part of the address** is what stands before the ending: `mybank` in `login.mybank.example`, `mybank.co.uk` and `mybank.github.io`.
  The two-part endings are a short list. A missing one hides too little or too much by name; the page is blocked by its address anyway.
- **Accents, hyphens and spaces don't count**, because addresses have none: `bankofpaper` hides "Bank of Paper". Names under 5 letters must be there
  as written, or `ing` would hide "Symphony in G major".
- **For Google, Microsoft and the like, a part before the name must match too.** Blocking `mail.google.com` would otherwise hide every Google
  search. It hides "Google Mail" but not "Inbox - Gmail": that needs `tab_words`.
- **Hidden in one place**, right after the screen is read. Everything else is made from that, so nothing can forget it.
- **The tab in front is hidden like the others when its name matches, and so is the window's title.** If its page is not blocked, the page works as
  usual and the model still gets its address. A tab gets its title before its address can be read, so the title alone could tell.
- **Only browser tabs, and what shows them:** groups, the list behind "Tab search", previews. Not tabs inside pages. In other apps a tab with
  a matching name is hidden too, as an app doesn't say whether it is a browser's.
- **A picture is only sent when the tabs are at the same place** when the model chose, before it was taken and after. They are painted over
  with 4 points around them. It is not taken when a menu or sheet is open in a browser, because then the tabs can't be read.
- **A long page doesn't stop `look`.** Only what is missing outside the page counts. To make that work, pages are now read last. Before, one page
  with 3,000 blocks used up the limit, and the list had no tabs or buttons of the browser at all.
- **Tooltips and tab previews are not in the picture.** They have nothing to click, and Chrome's preview shows an image of the page.

Not covered: a tab whose name matches nothing, and its icon in a picture; menus that list tabs, and suggestions under the address field;
Safari's sidebar; browsers that don't mark their tabs as tabs (perhaps Arc), also in pictures; names in languages without spaces, unless
they stand alone; `ü` written as `ue`. Safari was not tried.

## 26. The evals use the model the app uses
2026-12-22. Last slice of the cloud version. `evals/real` reads the settings and the key as the app does
([evals.md](evals.md)), and `cloud.py` is gone. Tested with a fake service and a fake `security` only.

- **The app's own client, made patient.** A small subclass changes how long it waits for limits and counts the calls, so what
  is measured is what the app sends.
- **The waiting is taken out of the agent's clock.** Before, a run needed a longer time limit, and waiting could still use it up.
- **A service that fails is neither right nor wrong.** It is shown as `FAIL` and left out of the score. A refused key or a used-up
  day ends the run, instead of counting every request after it as a miss.
- **Each call still gets 20 s**, as in the app. The old script gave 60.
- **The `[never]` list is left out**, so that results don't depend on the user's own.

## 27. What the review of the cloud slices found
2026-12-22. One review of entries 21–26 together, by a fresh agent. No way out for a blocked site or the key was found. Fixed:

- **The browser's own password page is blocked** (`chrome://password-manager` and the like), like password managers. It never was, but
  the screen used to stay on this Mac.
- **After a failed request the next one reads the settings and the key again.** Before, a corrected key only worked after a restart.
- **What lies under a window of another app isn't named any more** when something is found by sight. Its text could get into the log.
- **Text deep in a page was taken for a tab** and refused when it named a blocked site.
- **A refusal or error in the middle says what was done before it**, as model failures did already.
- **A name look-up that hangs no longer keeps the program open** after Esc or quitting.
- `evals/real/apps.py` could count a request the service never answered as right.

Left as it is: a browser window without any page, such as Safari's Settings, counts as unreadable when sites are blocked. It can't be told
from a page that is not readable yet, and a picture of that could show the bank.

## 28. The cloud and the local model after all six slices
2026-12-22. Same tasks as entry 20 (right / median seconds; waiting for the free plan's limits not counted).

| | Flash-Lite | Holo |
|---|---|---|
| The user's requests, 24 | 24 / 1.9 | 24 |
| Extra, 15 | 15 / 2.0 | 14 |
| By sight, 4 and 5 | 4 and 5 | 4 and 5 |
| Real websites (`live --wide`), 14 | 13 | not run |

- Holo's median over all 48 was 5.6 s, with other tests running at the same time. Its miss: starring a mail (opened it), as before.
- Real websites: at the BBC an advert's address stood in for the story. Not counted, as in entry 20: a post on X, signed out.
- The other set, `live` without `--wide`: 15 of 20. Twice "open the first/third story" on Hacker News clicked the name of the site
  beside it; the list for that page is the same as before the slices. Also an advert at the BBC, "the history section" of an article
  taken for its edit history, and a post on X.
- **Blocking with the real model**: wikipedia.org and a tab word were listed, everything sent was noted, five requests. No name or text got out.
  Asked for the hidden tab by its name, the model switched to another tab and called it done: it can't know that something is hidden.
  It never chose to use a picture there, so covered pictures were checked by eye only, not with the real model.

## 29. The user's own try of the cloud version
2026-12-22. "It's pretty good." The logs: 30 calls of the model, median 3.2 s, 17 over 3 s. Fixed:

- **Quitting asks the app to quit** (`NSRunningApplication.terminate`), as from the Dock. Chrome only answers cmd+q with "Hold ⌘Q to
  Quit", so it stayed open and we said "done". The app can still ask about unsaved work. Finder still gets the keys, as does an app
  that can't be asked. Tested with fakes, not yet with the real Chrome.
- **Long text fits in the panel.** The inner layout kept the height of the text before it. Results may be 700 characters, not 280.
- **The model isn't asked before the page is there.** Three times it got only a browser's toolbar, asked for a picture, and the page
  came meanwhile. That cost 4 to 8 s each. A page that can't be read now gets up to 5 s, also without blocked sites, but once per window.
- **Google's priority tier can be turned on** with `tier = "priority"`. It is off by default (the user's decision). Same made-up screen, free plan, two rounds: median 3.1 → 0.9 s and 2.4 → 1.2 s (9 to 11 calls each).
  Free on the free plan, about 1.8 times the price when paid.
  In the 24 replayed requests there was no gain (24 right; 1.21 s per call, 1.25 s without it 40 minutes earlier), so it seems to help
  mostly when the service is busy.
- **The free plan allows 500 requests a day**, both tiers together, until midnight in California. This day's testing
  used them up: 7 of the 15 extra tasks ran (all right), the other 8 did not.
- Keeping the connection open between calls gained nothing (1.4 against 1.15 s), so that stays as it was.
- The log now says how often a call was tried, because waiting for a busy service looked like a slow model.

Seen, not changed: a question ("what's 2 plus 2?") ends with "I didn't do anything", although the model knew the answer. "Right below this
one" couldn't work, because earlier requests weren't remembered (both changed in entry 30). A server described by its icon was
chosen by name, without a look.

Google's Live audio models: not now. They cost more, can't be held to our answer format, and the voice would leave the Mac.

## 30. Answers are shown, and the last request is remembered
2026-12-22. Both came from the user's own try (entry 29). How they work: "Answers" and "The last request" in [agent.md](agent.md).

**Answers**

- **The model says whether the user asked to know something**, and only then are its words shown. Otherwise they are a claim about what was
  done, and dropped as before. That is a question about the request, not about its own work.
- **It can still be wrong there**, so its words never mix with what code says. With nothing done, the title says "Answer, no actions".
- **A question alone is "done"**, also with a blocked window in front: "what's 2 plus 2?" from a terminal used to be "Not allowed".

**The last request**

- **Kept outside the agent**, which is new for every request.
- **What code told, not the final message**, because that can name an entry of `[never]`. A refused request is forgotten, as its words may.
  A stopped, denied or failed one is kept: that is when "the other one" is said.
- **Tied to the service and the `[never]` list it was made with.** So nothing said to the local model goes to the cloud later.
- **In front of the new request, in the same message.** The trained layout stays, and without a memory nothing is added.
- **The clock on the wall, not the monotonic one**, which stands still while the Mac sleeps.

**Measured on made-up screens**, one run each. Flash-Lite with a paid key, after the review below; Holo before it.

| | Holo before | Holo after | Flash-Lite after |
|---|---|---|---|
| Standard requests, 21 | 17 | 19 | 19 |
| Held out, 10 | 10 | 10 | 9 |
| Standard, with an unrelated request in memory, 21 | – | 17 | 20 |
| Held out, with an unrelated request in memory, 10 | – | – | 9 |
| Questions and follow-ups, 21 (`tests/model/test_talk.py`) | – | 18 | 21 |
| The user's requests, 24, and extra, 15 (`evals.real.run`) | – | – | 24 and 15 |

- **Flash-Lite**: median 0.85 s per call, 1.7 s per request of the user, no waiting for limits. All its misses reached the goal by a detour, such as
  typing an address and then opening it too. An unrelated memory did no harm. The rest is about Holo.

- A few answers flip between runs, so a difference of two says little. But with the unrelated memory two requests of
  several steps were called complete after the first ("search for green lamp and open the clip one"). They were right without it, so it may be the
  memory.
- The three misses among the questions: the capital of Norway (opened a website, then answered), "and times three?" (asked what was meant; right
  in two of four runs), and a claim passed off as an answer: "Clicked “Leek and potato”. Answer: Opened 'Leek and potato'…".
- Telling it not to open anything for a question didn't help and was taken out again. The tag was first called `previous_request`, and "skip this
  song" then clicked Previous twice in three runs. With `earlier_request` it was right in its one run.
- The first two rows were run before the tag was renamed, which they don't use, as they have no memory.
- Not run with Holo, to spare the user's Mac: the held-out requests with an unrelated memory, and any repeats. Not tried: the real panel and real apps.

**The review** (Astra) found and fixed: a stopped or failed request naming a blocked site reached the next prompt; a password that first came
up in a reply left earlier words in the log; invisible characters counted as an answer; long results with an answer didn't fit on a small
screen; the last screen stayed in memory after a request. One fix went too far and was narrowed: any "Pin" button or "Forgot password?" on the
screen emptied the log and the memory. Now only the request, the model's own words and password fields count.

## 31. The user's second try of the cloud version
2026-12-22. "Seems to work fine." 39 calls of the model, median 0.94 s, max 3.4 s. Fixed:

- **A folder in VS Code could not be clicked**: "the row shows something else now", eight times. Only 150 things on a screen are asked whether they
  can be pressed. Past that the row's text was its name; read again on its own, just before the click, the same text was a button and the
  name was empty. A row now also counts as the same when its text is, whatever can be pressed in it. Tested with fakes, not yet in VS Code.
- **An action that can't be done is tried twice**, not until the request runs out of tries.

Seen, not changed:

- **Wordle.** "Can you try to solve" got "I cannot", and "Why not?" a reason the model made up: nothing in the prompt is about games. But it would
  not have got far: 8 actions a request, a click or key per letter, and earlier screens are left out.
- **A volume in percent**: there is no action for a slider, so it clicked the slider and pressed the right arrow once.
- "No wordle" (a correction of "Wardle") closed the tab.

Longer tasks and sliders came in entry 32.

## 32. Longer tasks and sliders
2026-12-23. Both came from the user's second try (entry 31). How they work: [agent.md](agent.md) and "Acting" in [macos.md](macos.md).

**Longer tasks**

- **A high ceiling that ends early**, not a guess by keywords whether a request is long: 40 actions and 300 s instead of 8 and 120 s, but it
  ends after five tries without a visible change, or when it goes in circles. Going back several pages or pressing "+" ten times is no circle.
- **Wandering over new pages looks like progress to code.** So from 10 steps on the model is asked whether it still gets closer. In the endless
  archive it went on for 22 actions with a mild reminder, and with the final one asked the user after 10 (one run each).
- **A tool of its own for letters without a field.** `type` with number 0 was tried first: the model clicked the letters of the on-screen keyboard one
  by one, 40 actions for five guesses. With `type_keys` a guess is one action.
- **It asks once per window**, not per word. Six questions in a game would be unusable, and no question would let it press Gmail's
  letters. A single letter with `press_keys` was never asked about and now is.
- **Tiles were read wrongly**: repeated labels were dropped, so rows of a board got mixed up. Now they are told line by line.
- **An unusable answer is asked for once more.** Flash-Lite sometimes writes until it is cut off (3 times in about 250 calls). That ended the form after
  one field.
- **Hints for long tasks come only from the third step on**, so that the prompt of short requests hardly grows.

**Sliders**

- **The value is always read back**, because Chromium accepts a new `AXValue` without an error and ignores it.
- **Steps before the mouse**, as they also work on a knob whose track isn't known.

**Measured** with Flash-Lite, on made-up pages. The user asked to spare the credits, so most have one run, and the prompt
was still changed after some of them:

| | Result | Version |
|---|---|---|
| The user's requests, 24 | 24, 33 calls, median 1.8 s (before: 24, 28 calls, 1.7 s) | final |
| Extra, 15 | 15, 20 calls (before: 15, 16 calls) | before the last shortening of the prompt |
| Questions and follow-ups, 21 | 21 (before 21) | the same |
| Standard, 21 / held out, 10 | 18 / 10 (before 19 / 9) | the same |
| Sliders, 7 | 7, one call each, median 2.0 s | first |
| Word game, 3 | played to the end 3 of 3, won 1, about 20 s each | before the last shortening |
| Form with 11 entries | 1 of 1, 12 actions, 23 s | earlier; the run before it failed on a cut-off answer |
| Comparing pages, 2 | 2 of 2 | earlier; the run before it 1 of 2 |

- **Short requests take a little longer**: a needless look in three more of the 24, and one detour through a search. Not looked into further.
- **The standard misses**: the known detour to Wikipedia; clicking on after the owl story was open; and "Björk" typed without its ö, which the model garbled.
- **420 calls in all**, about 1.1 million tokens in and 50,000 out, roughly $0.45 at the prices of that day.
- **Not measured:** Holo, whose prompt changed too; the long tasks and sliders with the final prompt, or often enough for a rate; the made-up screens with
  an unrelated memory; `sight`; anything on real sites or apps.

## 33. The list against screenshots alone
2026-12-23. The user asked how Flash-Lite does with screenshots alone. `evals/real/sight_only.py` runs both on the same requests,
through the same loop, checks and clicks; only what the model is given differs. Real input in the user's Chrome, Discord and
System Settings, one run each.

| Right / seconds in all / model calls | List | Screenshots alone |
|---|---|---|
| Five websites | 5/5, 16.0, 6 | 5/5, 34.6, 11 |
| Discord (2), dark mode, Chrome's security settings | 3/4, 16.5, 7 | 3/4, 32.4, 11 |
| Gmail, open the latest mail and say what it is about | 1/1, 15.4, 4 | 1/1, 14.0, 3 |

- **The list stays.** Both got the same requests right. Without Gmail, screenshots took twice as long.
- A decision took 0.87 s (median) from the list and 1.81 s from a picture.
- A click by position is always checked with one more call, and four times it was not done as "the screen changed" (one on
  YouTube, three in Discord; why is not known). `look` uses the same path.
- In Gmail the list's time includes an answer that was cut off and asked for again.
- The list never needed its screenshot backup here.
- **Both failed on Chrome's security settings:** they typed `chrome://settings/security` into the address field, which is refused
  (only http and https), and a refusal ends the request.

## 34. Drawing on the screen
2026-12-23. The user liked the prototype and asked for it in the app, with drawings that go away when the screen changes and an x. How it works:
[agent.md](agent.md) and [ui.md](ui.md); what led to it: [research/drawing.md](research/drawing.md).

- **Marks are part of `answer`**, not an action: an action waits for the screen to change and would count as doing nothing.
- **Small looks instead of reading the window again.** The user would have accepted 5 s; a look at the marked things takes 1 to 3 ms, so it
  happens four times a second.
- **No estimate of the width of words.** The pieces of text inside an element have their exact places. `AXBoundsForRange` works on such a piece only.
- **Only for cloud models**, as Holo was not tried with it.

**Measured** with Flash-Lite on made-up pages, with real reading and no real screen:

| | Result |
|---|---|
| The user's requests, 24, with the drawing prompt | 24, then 23 with a slightly changed prompt; median 1.9 s (1.8 s before) |
| Drawing and questions, 8, two rounds | all marked the right thing in the second; the first circled the sidebar instead of "History" (fixed) |
| Text sent per call | about 450 tokens more |

- **The miss was a cut-off answer, twice in a row**: hidden thinking up to the limit of 2000. "Open Reddit" repeated: 4 in 80 calls with the prompt for
  drawing, 0 in 23 without. Too few to be sure of the rate. Handled in entry 36.
- **It also marks when only asked a price**, against the prompt. Left so: it shows where the answer comes from.
- **Not tried:** the overlay, the x and scrolling on a real screen, real websites, several displays, Safari.

## 35. Highlighting the wrong thing, and guessing
2026-12-23. The user tried drawing on a job site. A highlight boxed the whole page, or nothing. And the model said there was no language
requirement when it was just below, and twice made up what a job description says.

- **Words win over the area** ([agent.md](agent.md)). The model sends id 0, the words and an area; code took only the area.
- **A doubtful mark is left out**, unless other marks in the same answer show clearly which place is meant.
- **The model is told that the list is only what is in view.** Cloud only. Reading further and scrolling to marks were put off then, and
  came with entry 38.

**Replayed** on saved screens with Flash-Lite, one decision each, so it shows the next step and not where a request ends:

| | Before | After |
|---|---|---|
| Language requirement not in view | 2 of 3 said there is none | 0 of 4; 3 scrolled, 1 couldn't find it |
| "It's above", after scrolling up | 3 of 3 made it up | 1 of 4; 3 looked for more, once at the wrong button |
| After a scroll that did nothing | 0 of 3 answered (they clicked) | 3 of 4 answered from the company's text |
| Click, scroll, and answers that were in view | fine | the same |

The last two rows of guessing are not solved. A shorter rule did worse (6 runs). One likely reason: a job description is one long text,
and it was cut after 160 characters.

**So a cloud model now gets long texts in full** ([screen-list.md](screen-list.md)). The 160 was there to fit 6000 characters, so the
extra room comes on top and pushes nothing out. It costs at most 8000 characters, about 2000 tokens, per decision. On made-up job
descriptions and emails with the answer after the cut, 4 of 4 answered it (cut: 0 of 4, they scrolled or clicked). Where the text didn't
have the answer, 4 of 4 said it isn't mentioned, though there could be more out of view. Not tried on a real page. Since entry 38 the list also
says when such a text is partly out of view or folded.

## 36. Giving up early on a model lost in thought
2026-12-23. Answers were cut off now and then: 4 to 7 s each, and two in a row ended a request. The cause is hidden thinking up to the limit:
on three saved screens it happened in 14 of 30 calls at `minimal`, and in 0 of 5 at `low` on one of them. The second try without marks (entry 34) didn't prevent it.

- **3 s for the first try, then once more at `low`** with the normal time. The time starts when the question is sent, so connecting doesn't count.
- **Only for Flash-Lite.** A bigger model may need longer for a normal answer: `gemini-3.6-flash` took 8 s for a highlight.
- **The first try stays at `minimal`:** in two tries at `low`, Flash-Lite answered a highlight request without marks. So a retried drawing may
  come without them.
- **Complete JSON at the limit counts.** It was thrown away before.
- **Not seen live yet:** giving up and then asking again is tested only against a pretend service.

## 37. The panel hides, and the x works
2026-12-23. The user: the x beside a drawing does nothing, and the panel at the bottom is in the way of the Dock.

- **The x:** Qt had made its window resizable, and macOS keeps clicks near the edge of such a window for resizing. On 26 points that was
  all of it. Measured by sending events to our own window: no point of the x answered before, all but the outermost row after. The panel's edges
  had the same fault. Tests that call the x directly couldn't see it.
- **Found on the way:** our windows were not marked for the window server as "don't come to the front", so a click that arrives could
  have taken the user's app out of front. Fixed with a private method, as there is no public one for a window that Qt made.
- **Hidden unless there is something to show,** and at the top. Times and states: [ui.md](ui.md).
- **No list of steps while working.** The ring still shows each target. The price: a misheard request is only noticed by what happens.
- **A menu bar icon,** as a hidden panel can't be clicked. The approval switch moved there, so the mode is no longer always in sight.
- **A position saved before is forgotten once,** because it was at the bottom. Dragging is remembered as before.

## 38. Scrolling to what is marked
2026-12-23. The user tried again: it hardly scrolled, and the highlights were odd. The logs showed why: quotes over several lines weren't found, a
box around a whole area was drawn instead, and marks were drawn at the very edge of the window.

- **The model chooses what to show, code how.** Code scrolls, checks and draws, and says what really happened ([agent.md](agent.md)).
- **No larger box as a way out.** The exact place, or nothing and the reason.
- **Without the mouse if possible.** `AXScrollToVisible` in Chrome puts a text in the middle and does nothing when it is in view. By asking for a
  text further on, the marked one ends up where we want it. The wheel is the second choice, as it needs the pointer in the right place.
- **Only when asked to be shown something.** The model says so in a field of its own, `asked_to_show`.
- **Cloud models get text out of view**, so that "scroll down to the requirements" is one step. Holo's list stays as it was, except that
  slivers of text and what is behind the Dock are gone for both.
- **Where a click would land is asked twice.** Chrome's first answer is only a guess; the right one comes about 30 ms later.

**Measured** in the test browser:

| | Result |
|---|---|
| Made-up pages, written answers, 18 cases | 18, also with the pretended wheel. Boxes within 4 points of the words |
| Time to bring into view and draw | 0.4 to 0.6 s in all; wheel 0.7 to 1.5 s |
| Reading the text out of view | 0.02 to 0.04 s on made-up pages; 0.2 to 0.25 s, the limit, on four real sites |
| Length of the list on those four sites | 8400 to 11,400 characters; 2200 to 5600 without that text |

**With Flash-Lite,** 16 calls on one made-up page: "scroll down to … and highlight it" took one step, a plain question was answered from text out of view
without moving, and the three fields were right each time. "Highlight the requirements" marked only one line of them. Folded text went
wrong: it scrolled, or tried to open it and our own check refused. That check is fixed, but only tried with written answers.

**On real sites** (no model): a contents link in view with the same words was marked instead of the heading, and on two pages the words weren't found.
**Not tried:** a signed-in site, the real mouse wheel, Safari.

## 39. "Show more" that disappeared, and two searches in one
2026-12-23. The user tried it in their own Chrome and Safari. Found in the logs, then repeated on made-up pages in the test browser.

**A folded job description didn't open, and its "… more" was gone.** Nobody had clicked it. To mark a text in the fold, we asked Chrome to bring
a text into view that was in the fold too. Chrome then scrolls inside the box, although it has no scroll bar. The button at its end goes out of
sight, and the text stays folded. After that, `look` for "show more" could only find something else. We hadn't seen that it was a fold: when the
fold itself is out of view, all frames are squeezed to the edge of the window.

- **A fold out of view is known by what comes after it:** that begins further up than the hidden text. Its first line tells it apart from text around a caption.
- **The page goes to the end of the fold,** where the button is, and the model is told to open it. If a fold was scrolled inside anyway, that is undone.
- **Told also when it only turns out after scrolling.** Before, the request ended there.

**A new search was added to the old one.** Google's search box is a larger text box to macOS, and in those we always added, to protect messages.

- **The model now says "replace" or "add"**, and code decides when it doesn't. Details: [agent.md](agent.md).
- **A wrong "replace" must not cost anybody a draft,** so replacing text in a larger box asks first. The user's setting "nothing" still means no question.
- **The field is compared with what was typed** before Return.
- **Added text went into the middle,** where the click before it had put the caret. It goes to the end now.

**"Circle them" showed one circle.** The model gave three marks. By the log and the code, two went to the same word, as the nearest one was taken each
time, and the third had words that couldn't be placed for sure. Now the same words go to another place. A mark without a number whose words are there several times still isn't drawn.

**`look` clicked "Forums"** for a search result that was further down. Sight only sees what is in view, but always points at something.

| Test browser, written answers | Before | After |
|---|---|---|
| Folds, 6 (half in view, below, above, clamped by lines, `overflow: clip`, at the end of the page) | 1 | 6 |
| All cases of `scrolling` | – | 24 of 24 |
| New search in a larger box that has text | mixed | replaced |

**Not tested:** the real LinkedIn and Google; whether Flash-Lite fills in `existing` well (no calls were made); real key presses, as the test browser
pretends them. **Not solved:** Safari's address field was not on the list, also after cmd+l, so the model typed into "Search Bookmarks".

## 40. Compared with Skyfall
2026-12-24. At the user's wish: [Skyfall](https://github.com/PycKamil/skyfall) 0.3.1 with its own local model against us with Flash-Lite. 30 requests
to each, one try, on the same real screens with real input (`evals/real/versus.py`): System Settings, and nine websites in a Chrome signed in nowhere.

| | Jumpseat | Skyfall |
|---|---|---|
| Ended in the right place | 22 of 30 | 6 of 30 |
| System Settings | 5 of 7 | 3 of 7 |
| Websites | 17 of 23 | 3 of 23 |
| Median time, the 5 actions both got right | 3.1 s | 1.7 s |

- **Skyfall is faster, but rarely knows what "the first story" is.** Of its 24 misses most ended with a question or "nothing matches".
- **All 8 of our misses were reported as done.** That is worse than saying no.
- **"Dark mode" with YouTube in front** changed YouTube's theme, also after "open settings and ...". Skyfall set the icon style to dark in Settings.
- **Reddit 0 of 3:** the link in a post instead of the post, the first instead of the third, a click by sight that did nothing.
- **Corrected afterwards:** "What articles are on this page?" was first counted as a miss (21 of 30, 9 falsely done), because the test saved only
  what code told, the click on "I agree" to cookies. The trace shows an answer naming headlines too. The answer was not checked against the page.
- One miss was an advert that came between, after the right click.

Limits: one try each, so single results may change; "dark mode" on YouTube worked once in a try before. Skyfall's questions were not answered; with a
yes it would have got at least one more. Its field was filled by the test, and it used the terminal's permissions.

## 41. Opening the post that is meant
2026-12-24. On Reddit, signed out, "open the first post" opened an outside article, "open the third post" the first one, and a post further
down by its title ended in the search box.

- **The model often names a click `text`, not `element`,** so the name was not checked against the number. Both count now.
- **An outside address spells out the title.** A link that only repeats the title gives way to the post, and an address is listed as its site.
- **Sight shows only what is in view.** A title that is only further down is scrolled to, and then picked by its number.
- **Two prompt lines on posts and counting were tried and left out:** with and without them showed no clear difference.

**Results.** Signed-out test browser, final code: a post by its title 10 of 10; "the first post" and "the third post" are still unreliable.
The user's own signed-in Chrome with an adblocker, two tries per request: 10 of 10, 7 of 10 before.

Drawing didn't cause it: the commit before it failed the third post too. But refusing to click by sight what is further down (entry 39),
built the same day, made a title further down worse, and this fixes that.
**Open:** "Community highlights" is listed as an item. A crosspost's inner post was opened once (old version, not tried with the fix).
Misses are still reported as done. Once "open the post" was taken as "show me", and only a box was drawn.

## 42. Whose settings
2026-12-24. With YouTube in front, "open settings and change the appearance to dark mode" uses YouTube's own settings.

| Test browser, YouTube in front, gemini-3.5-flash-lite | Passed |
|---|---|
| "change my Mac's theme to dark mode" | 3 of 3 |
| "open System Settings and …" | 3 of 3 |
| "open settings and …" | 0 of 3 |

- **No rule.** A line in the prompt fixed it, but the user wants no special rules.
- The requests stay as the `whose` set ([evals.md](evals.md)).

## 43. Doubting a click by sight
2026-12-24. Of the 8 false "done" in entry 40, 5 ended with the action and 3 with an answer after another look. A separate call to check the
work would have caught only 2 of them, and dropping the shortcut saves few, so neither was built.

**Built: sight that clicked something else than the text it looked for is "Please check"** (`missed_words` in `loop.py`). All of these hold:

- What it looked for is written on the screen, or is exactly a text of the page further on.
- What was clicked has half of the words or fewer in its name. The click was not on the words either: a button may be called otherwise.

Later steps don't take the doubt back, also not ones that may have put it right: telling that apart wasn't simple.

- In the traces there are 48 clicks by sight. By name and text the rule flags 5, four different ones, all wrong: "Show more" clicked "Show all"
  (twice), "Russians" the search field, a Reddit result Google's "Forums" filter, and the third video. The traces don't have the click
  position, so that part is only tested on made-up screens.
- Of the 8, it catches "Open the third video". Today's code would probably first scroll to that title (entry 41).

**Tried and left out: the model says whether it is done** (`done_as_asked` in `answer`, false only lowering "done"). The last step of the 16
requests of entry 40 that ended with an answer was replayed 3 times with and 3 times without it, on Flash-Lite:

| | With the field | Without |
|---|---|---|
| 13 right results: answered | 38 of 39, all "true" | 39 of 39 |
| 3 wrong results: answered | 3 of 9, all "true" | 3 of 9 |

It never said false. In the other 6 replays of the wrong ones the model went on acting, with and without. Once it typed something where it had
answered before. So it isn't there.

`versus.py` now saves the answer too.

**Open:** the other 7 are still "done". An advert over a page, a list that only has its search box in focus, and a wrong item picked by its
number all look like success to code.

## 44. Closing several tabs in one go
2026-12-24. "Close all of my tabs except Reddit" took 33 s, clicked tabs that only switched to them, and ended with "all closed" while
two were open. The list had no close buttons: they lie inside the tabs.

- **The close button of each tab is listed** under it, on top of the list's limit ([screen-list.md](screen-list.md)).
- **One action for several things**, `click_all`, for tabs, mails, tick boxes and so on. Code does them one by one, finds each again,
  stops at a dialog or any doubt, and tells what it saw ([agent.md](agent.md)).
- **No question before closing several tabs.** The user's choice, to be tried first. What asked before still asks, each time.
- **A single close of the tab in front is cmd+w**, decided by code, as the model started to click the button for "close this tab".
  The question about the button comes first, as only that knows the tab's name, and with it "unsaved changes".
- **Cloud only.** Holo's list and prompt are as before.

**Chrome doesn't show all close buttons.** In a window 1500 points wide: every tab up to 10, only the front one from 11, none with 40.
For the others code selects the tab and then closes it, about 0.9 s each. With written answers on the real test browser: 5 of 6 tabs
closed in 3 s, 16 of 20 in 14 s, a "Leave site?" dialog stopped it and stayed open, and closing all closed the window.

**A background tab's website can't be read** from accessibility, so it isn't shown. AppleScript could, but needs a new permission.

**What a review of the first version changed,** the same day. Each case was reproduced first and is now a test:

- **One shared word moved a single close to another tab** ("Close the current tab" closed "Current affairs - News"). The number
  now gives way only to a tab's whole name. Words that fit another tab better, without naming one, close nothing.
- **A list that reuses its rows got the wrong mail**, as numbers were left out when comparing: "Order 1002" was taken for 1003.
  Only tabs are compared loosely now.
- **A button without a name is not clicked in a group.** On its own the model calls it "Delete" and is asked about; in a group it
  only says what the button belongs to.
- **After closing, a new dialog ends the request,** also after a single close or cmd+w. Before, the model could agree to "Leave site?".
- **One question, then a new look.** A tab without a button could be asked about twice, "no" was told as done, and a tab that came
  to the front meanwhile was closed instead.
- **The report was wrong** for a tab that only changed its title ("closed"), a last tab that stayed while another window came up
  ("closed"), a press the app didn't confirm ("not closed"), and a stop while the next page loaded (nothing told).
- **No limit of 30 in one group:** an answer cut there still said that the request was complete. Asked about 40 tabs, the model
  named 39 in 2 s. A group also doesn't end the request while some tabs did not fit in the list.

A suspected refusal by Google on a full list with 40 tabs did not happen: 627 ids, more than the reader lists, went through.

**What a second review changed,** the same day, each with a test that failed before:

- **cmd+w with several tabs selected** would have closed all of them. It is only used when one is.
- **"Reddit" with the number of "Bread at home : Reddit"** closed the tab called just "Reddit". Now nothing is closed and it is asked again.
- **Mails of one sender** in reused rows were told apart by their title only, so the wrong one was archived. Now by their details too.
- **One number given with two names** lost the first without a word. Now nothing is clicked.
- **"Leave site?" after a close button found by sight** could still be agreed to.
- **The report was wrong** for a mail that was clicked right before a dialog or an interrupt ("not clicked"), a single tab that stayed
  ("done"), and a screen that could not be read any more (what was closed was not told).
- **After tabs had to be selected,** the model didn't know which one "this one" was.
- **For ordinary requests:** the close buttons could look like scrolling, and hide a page's own "Close" from the correction by name.

**Measured** with gemini-3.5-flash-lite in the test browser, made-up pages:

| Request | Right | Tabs wrongly closed | Left open | Seconds |
|---|---|---|---|---|
| all but Reddit, 6 tabs | 8 of 10 | 2 | 0 | 4–5 |
| all but this one, 6 tabs | 2 of 2 | 0 | 0 | 5 |
| two named tabs | 2 of 2 | 0 | 0 | 3 |
| all, then open YouTube, 4 tabs | 2 of 5 | 0 | 3 (the one in front) | 6–10 |
| all but Reddit, 12 tabs | 2 of 2 | 0 | 0 | 9 |
| archive three mails | 2 of 2 | 0 mails | 0 mails | 6 |

**"All but Reddit" is not reliable.** Two of the six tabs are Reddit threads whose names say "r/…" only, and the model often keeps
one and closes the other ("except the Reddit one"). On other rounds the same day: 3 of 10, 3 of 10 and 5 of 10, the last with the
first version. One screen asked again and again: right 2 of 18 with the first version's prompt. So 8 of 10 was a good round.

**More thinking** ("low" instead of "minimal"), one screen with these six tabs, 10 times each, taking turns: 10 right against 9, median
1.6 against 1.1 s a call. Minimal closed a Reddit tab once. Too few to tell them apart, as minimal had a good round, so nothing was changed.

After the second review, once each: all but this one, two named tabs, three mails and 12 tabs, 4 of 4.

**17 requests of the user set,** without and with all of this, taking turns: 17 of 17 both, median 2.4 and 2.0 s, a call 1.16 and
1.13 s, about 240 tokens more a call.

**Tried and left out:** saying that `open` goes there "in a tab of its own, so no tab has to be opened or kept for it", for "close
all, then open …". It is what the code does, but one screen asked again and again got all four tabs picked 1 of 14 times with it and
0 of 14 without, and live 2 of 5 both ways. In the first version, a sentence that `request_complete` is true after the group and names
with each pick helped; naming the tabs that were left out did not.

**Open:**
- "All but one site's" can close one of that site's tabs, and nothing is asked first.
- "Close all, then open …" mostly keeps the front tab.
- Only closing a tab, or cmd+w and the like, makes a new dialog end the request. Not a page's own "Close" button.
- Mails that look exactly alike, in rows that are reused: after the first, the wrong one of them can be clicked.
- `_moved` compares things of one name with the last of that name, so a page with many "Reply" buttons always counts as scrolled. Older
  than this change.
- Of several alike buttons, the last can lose the text that told it apart once the others are gone. Then it isn't clicked.
- "Close all" also closes pinned tabs, which have no button and get cmd+w.
- In a browser in another language, every tab is selected first and closed with cmd+w.
- Tabs that don't fit in a full list can't be picked until others are gone.
- Not tried: the user's own Chrome, Safari, real mail sites, Holo itself.

## 45. Waiting until a new page is there
2026-12-24. After "zen browser" and Return, the model saw only Google's header and searched for the result on a screenshot. The page had
stood still for two looks, which counted as ready after 0.9 s. The traces have more such starts, on Gmail, YouTube and Perplexity.

**What tells the truth.** Test Chromium, made-up pages with the rest 0.3, 1 or 3 s after the header, and 22 real pages:

| Sign | Slow answer | No answer yet | Content by script |
|---|---|---|---|
| `AXLoaded`, `AXElementBusy` | Right, to within 0.1 s | Wrong: says the old page is loaded | Wrong: says loaded |
| `AXLoadingProgress` | Right, but the steps between mean little | Wrong | Wrong |
| `AXLoadComplete` notification | Right, same moment as `AXLoaded` | Doesn't come, which is right | Comes too early |
| Reload button, name | Always "Reload" | Always "Reload" | Always "Reload" |
| Reload button, tooltip | Right | **Right**, after about 0.1 s | Wrong |
| Number of things | Stands still in between | Stands still | Stands still |

A slow frame or a script fetching data on the same page sets off neither the tooltip nor `AXLoaded`, so clicks there don't wait.

**Built:** `AXLoaded` and the tooltip together. The notification would need a listener and says nothing more. The rules are in
[agent.md](agent.md).

**Why these numbers.**
- **5 s at most:** the slowest of the real pages was loaded after 3.3 s.
- **1.5 s without a change** is enough for a page with content that goes on loading: real ones stood still for up to 1.2 s in between.
- **1 s more for a loaded page with fewer than 15 things:** the only fixed delay, as no sign knows about scripts. X was empty for 0.9 s
  after "loaded", Twitch had 12 of 56 things. Google's header in the trace had 10.

**Before and after,** taking turns, 4 times each. Content there, and median seconds until the agent went on:

| Page | Before | After |
|---|---|---|
| There at once | 4 of 4, 0.6 s | 4 of 4, 0.6 s |
| Rest 0.3 s later, any way | 12 of 12, 0.8 s | 12 of 12, 0.8 s |
| Rest 1 s later, slow answer or script | 0 of 12, 0.5 s | 12 of 12, 1.4 s |
| No answer for 1 s / 3 s | 0 of 8, 0.5 s | 8 of 8, 1.6 s / 3.7 s |
| Rest 3 s later, slow answer | 0 of 4, 0.5 s | 4 of 4, 3.4 s |
| Rest 3 s later, by script | 0 of 8, 0.5 s | **0 of 8**, 1.3 s |
| Never ends, content there | 4 of 4, 0.6 s | 4 of 4, 2.0 s |
| Never ends, header only | 0 of 4, 0.5 s | 0 of 4, 5.2 s |
| A clock and an advert | 4 of 4, 0.6 s | 4 of 4, 0.6 s |

The two rows with "any way" and "slow answer or script" are the slow answer, the fetch and the timer together.

13 real pages, twice each. Things in the first list, of those there 4 s later:

| Page | Before | After |
|---|---|---|
| DuckDuckGo | 0 and 0 of 57, 0.8 s | 57 and 57, 1.6 s |
| Hacker News | 3 (the old page) and 179 of 179, 1.0 s | 179 and 179, 1.4 s |
| GitHub Trending | 3 (the old page) and 63 of 63, 0.6 s | 63 and 63, 1.0 s |
| X | 0 and 60 of 60, 1.4 s | 60 and 60 of 62, 2.1 s |
| Twitch | 12 and 0 of 56, 0.7 s | 55 and 56, 2.7 s |
| New York Times | 1 of 55 and 42 of 59, 0.8 s | 44 and 44 of 60, 2.6 s |
| Reddit | 9 and 73, 1.7 s | 74 and 73, 2.1 s |
| example.com, 7 things | all, 0.5 s | all, 1.4 s |

Google, YouTube, Wikipedia, BBC and The Verge were complete both ways, within 0.7 s of each other either way. Google showed only 17
things there, so its results page as in the trace was not seen again.

**The user set,** gemini-3.5-flash-lite, in halves taking turns, 61 calls: 24 of 24 both, median 2.1 s before and 2.7 s after. The made-up
video pages have fewer than 15 things, so they get the 1 s.

**Open:**
- Content that a script brings more than about 1 s after "loaded" is still missed.
- Small pages take 0.7 to 0.9 s longer.
- In a browser in another language, a page that doesn't answer for about 1 s is still taken for the old one.
- A click while the old page is still loading: until the new page answers, it is as before.
- A page that is still loading when a request starts is not waited for.
- Not tried: the user's own Chrome, Safari, Holo.

## 46. A small page with a lot of text is finished
2026-12-24. DuckDuckGo's finished front page shows 14 things, so it got the 1 s meant for headers. All measurements: [page-loading.md](research/page-loading.md).

**Built:**
- A loaded page counts as small only if it also has fewer than 100 pieces of text, out of view included. They are in the read already.
- A `wait` line in the trace: why each wait took as long as it did. It costs well under 1 ms.

**Why pieces:** the words of texts out of view aren't read, so characters can't be counted.

**Why 100:** loaded but unfinished pages with fewer than 15 things in view had at most 62 pieces, finished long ones 127 or more. 133 openings of 68 pages.

**Why only once loaded:** s-kaupat.fi had 189 pieces of menu and footer with 13 of 36 things in view, in 4 of 4 openings, but still said it was loading.
Using the check there too would save nothing more.

**Before and after,** the real code taking turns, twice each. Content there both ways, median seconds:

| Page | Before | After |
|---|---|---|
| DuckDuckGo | 1.7 s | 0.6 s |
| gov.uk, mozilla.org | 1.7 s | 0.8 s |
| example.com, 7 texts | 1.4 s | 1.3 s |

Played back on all samples: the same pages complete before and after, 57 of 63 fast and 14 of 16 at 50 Mbps. Only these three pages got quicker.

**Not built: a wait that grows with the load time.** The load time doesn't predict how late the content comes. Pages that load fastest are often empty
shells that a script fills. No formula beat the fixed 1 s.

**Open:** a loaded page with a long footer whose content comes by script more than about 0.5 s later is now read too early. Made up, 0.8 s later: 3 of 3
before, 0 of 3 after. No real page did this.

## 47. Half the unit tests are gone
2026-12-25. The user asked for it: the tests had piled up, and many couldn't fail or repeated each other.

**How:**
- 87 test functions stayed untouched, because old sessions show that they failed on a real mistake, or reproduced one before it was fixed.
- 14 Haiku agents marked the other 665 as keep, trim or delete. They kept 412, so a second, stricter pass moved 140 more to delete.
- The live and model tests, skipped in a normal run, were left out.

**Checked with planted bugs:** 160 random ones in a copy of `src`. The old tests caught 114, the new ones 105. Of the 9 missed, 5 mattered (tabs of
blocked sites, long speech, the highlight, marks left out). Four deleted tests and one case came back for them.

| | Before | After |
|---|---|---|
| Tests that run | 1569 | 837 |
| Time | 4 min 13 s | 1 min 29 s |

Some of the time was only waiting: pretend servers took 0.5 s to close, and blocked pages were waited for longer than needed.

**Before adding a test:** which mistake would it catch that no other test does? One case per path through the code, not per wording.

## 48. Scrolling to a place, and saying where it is
2026-12-25. The user asked for scrolling that understands "all the way down", "half way", "a bit", and which part to scroll. Today the model
could only say up or down, each scroll was 70% of the view, and "Scrolled down" counted as done wherever it ended. The research and the
measurements behind this: [research/scrolling.md](research/scrolling.md). Built in four parts.

**Decided for all four:**
- Two tools: `scroll(direction, screens, id)` and `scroll_to(percent, id)`. `id` is any numbered thing in the part to scroll, 0 for the main
  part. One text field for both ("50%", "+1") broke 9 of 16 answers in the research; two tools broke none of 17.
- The model sees one line at the top of the list, such as `Scrolled to: 40% of the main part, 2.1 screens left below`. With no line when it
  isn't known: never a guess. The screens left, not the length, as "4 screens long" made "half way" into "2 screens".
- Code moves, reads the position again and says the truth, as for sliders: "Tried to scroll to 50% of the main part, but it is at 41%".
- Only the cloud model gets the tools and the line, in 639 more characters. Holo was to have them too, but got worse, see "Local model" below.
- No rule for a phrase, a site or an app.

**Built (part 1, going to a place on web pages):**
- **Where the main part is** (`Desktop.position`, `desktop/macos_scroll.py`): Chrome gives all texts of a page in one question, with their real
  places also out of view. The first and last 25 texts of the part tell how much is above and below. A part lower than 40% of the page, such
  as a box of code that has the main text, doesn't count: then it is the page itself. 0.04 s per reading in the test browser.
- **Moving** (`Desktop.move`): the page is asked to show the text nearest to where the middle of the view should be, never one in a fold;
  for an end, the text furthest out there. The wheel by the distance left when no text gets within half of it.
- **Up to three moves** (`agent/scrolling.py`), each after the stop key, the window and the limits were checked, and each followed by waiting
  until the part stands still. After a move by a text the next is by the wheel.
- **Done** only when it ended within 5 points of the goal, or exactly at the end for 0 and 100, also when the model called the request complete
  with that action. Otherwise the request goes on, and if the model then ends it, it is unverified with the message above.
- **Nothing could be found further on:** it may be all there is. For "top" or "bottom" one move by the wheel is tried; if nothing moved, "It was
  at the bottom of the main part already" counts as done.
- In part 1 alone `scroll` with a number of screens still went by the wheel, by that many heights of what the part shows.

**Measured (part 1):**
- `evals/real/scrolling.py --places`, 15 moves on made-up pages in the background test browser, the truth from the page itself: 15 of 15 within
  5 points (most within 1), ends exact, the other column unmoved, the line agreeing with the page within 3 points. 1.3 to 3 s each, the whole
  request; 3.5 s where the page animates its scrolling. All 24 cases with marks still right.
- `evals/real/scroll_choice.py`, Flash-Lite, one question each, 12 calls: 10 of 10 requests right in effect, "go back up to the top" broken
  once (a `scroll_to` without its percent, which the agent asks again for) and then right twice. "Two thirds" from the top came as 2 of the 3
  screens left, which lands on 67% too. Holo was not tried.

**Why the wait is longer on animating pages:** while a page animates, Chrome tells new places only about every 0.5 s. So a part counts as still
after 0.3 s when the move showed at once, after 0.7 s when it showed later, and a move gets 1 s to show.

**Built (part 2, how much and where):**
- **`scroll` is checked too** (`scrolling.go_by`): up to half a screen by the wheel, which is exact, as a page doesn't move for a text already in
  view; more by the text nearest the goal and then the wheel. Done when it moved within 15% of what was asked, or reached the end before that
  ("Scrolled down 0.7 screens in the main part, to the bottom: that is as far as it goes"). Not done when it was at the end already, didn't move
  or moved less. Where the position can't be read, as before.
- **How far it moved** is the larger change of what is above and what is below. Empty space before the first text (under a bar that stays in the
  column) isn't in the reading, so the change above fell 75 points short from the top, and a correction overshot by as much.
- **`id` picks the box that scrolls**, read from the boxes themselves: going out from the numbered thing, the first box that hides some of its own
  texts, then out while the box around ends at the same edge and is at most 80 points wider. Chrome tells no scroll box in accessibility, but it
  answers the search for texts in one box alone. A box lower than 40% of the page goes by the wheel only: it may be a fold, which the wheel doesn't
  move and asking for a text would (decision 39).
- **A dialog in front is the main part**, for the line, 0 and the messages ("of the dialog"). Anything numbered in it means its box that scrolls,
  as there often only the Close button is numbered.
- **No main text and a column of its own:** when the page seems to fit but a text out of view is hidden by a box at least 40% of the page high,
  the position is unknown instead. Before, "to the bottom" said "It was at the bottom already" with the list at its top.
- A wheel move to an end goes half a screen past it: a list in a dialog stopped 19 points short, at the end of its last text.

**Measured (part 2):**
- `evals/real/scrolling.py --by`, 17 cases in the background test browser, the truth from the page: 17 of 17, about 1.3 s each (2 s with a
  correction). Nothing else moved. The whole file on the final code: 56 of 56 (24 with marks, 15 places, 17 by screens). In one earlier run the
  page that animates its scrolling was read at 98% while it ended at the bottom; right in the three runs since.
- `evals/real/scroll_choice.py`, Flash-Lite, 11 calls: "three screens down" 2 of 2; "the list on the left down a bit" 2 of 2 in the list, once
  with 1 screen instead of a bit; "down in the dialog a little" 3 of 3 by its Close button, which works; "scroll the opening hours down" 0 of 3,
  marked instead, "scroll down in the list of opening hours" 1 of 1. The list doesn't say that a box scrolls on its own.

**Built (part 3, pages that load more at the end):** `agent/feeds.py`, called by `go_to` once "the bottom" is reached.
- It waits for the part to grow: 1 s after the move landed, 2 s once it has loaded more in this request, as it is a feed then. If the length
  grew by a quarter of a screen or more, it goes to the end again. Less doesn't count: a long page read at its top and at its bottom differed
  by 68 points, and once that was taken for more.
- At most 5 moves to the end, those before the first wait too, and 10 s from the first move, waits and moves together. The waits for a part to
  stand still stop at that limit as well.
- Still growing at the limit is done as asked, with "Scrolled to the bottom of the main part 5 times, and each time more loaded. It keeps
  loading more as it is scrolled, so it has no end to get to." With the old "Scrolled to the bottom" a model would go on. One that stopped
  growing says "It loaded more on the way, then no more came: this is the end of what has loaded"; a percentage is "of what has loaded".
- Esc and the user taking over stop it at once, while it waits too. When the tab goes to another page, the texts it reads are gone, so the
  position can't be read and it stops there. A page that only changes its address with each load goes on, as it is the same page.
- **Why not shorter on ordinary pages:** no sign tells a feed beforehand. Chrome showed no busy or progress element and no `aria-busy` while
  dev.to and Bluesky loaded more, and the page doesn't say that it will. So every "to the bottom" waits: 0.8 s more, 1.2 to 1.3 s becoming 2.0
  to 2.1 s on made-up pages. Shorter misses feeds: dev.to grew within 0.5 s, the made-up feed of 0.9 s needs the full second, Bluesky took
  about 1.1 s. A feed slower than 1 s at first is taken to have ended.

**Measured (part 3):**
- `evals/real/scrolling.py --feeds`, 18 made-up pages in the background test browser, the truth from the page itself: 18 of 18 as expected.
  Feeds of 0.3 and 0.9 s that end after 3 loads: all loaded, at the very end, 6.0 to 6.4 s. Endless: 5 moves and done with the message above,
  5.8 to 6.5 s, 8.9 s where the page animates its scrolling. The feed of 2 s: stopped after the first move, as expected. Esc 1.6 s in, while
  waiting and between moves: stopped at once, nothing sent afterwards. One that goes to another page after two loads: stopped with "could not
  check where it is now", nothing sent to the new page.
- `--places` again: 15 of 15.
- Real feeds, signed in nowhere, one opening each: dev.to 5 moves in 8 s, from 6600 to 28000 points long, said that it keeps loading. A
  Bluesky profile: loaded more once, then nothing came within 2 s, and it grew afterwards. mastodon.social: the position couldn't be read after
  the first move, as the site takes away posts out of view; slice 1's reading, not this.
- Flash-Lite: told that the feed keeps loading, with "60%, 1.8 screens left below" on the screen, it ended the request 2 of 2 times
  (`scroll_choice`, ask 11). One whole request on the endless feed: one call, `scroll_to` 100, done in 7.9 s.

**Built (part 4, native windows):**
- **Where:** a native window has a scroll bar for each scroll area, whose value is how far down it is, and the content has its whole height. So
  the position is the value times what the content is longer than the view (`desktop/macos_scroll.py`, `native`). Without a bar, where the
  content is. When the bar says it is in the middle of content that seems to fit, as in a list that only keeps what is in view, no line.
- **Which part:** the scroll area around the numbered thing. For 0, the largest of the window, or of the dialog in front, if it is at least 1.5
  times the next; else the one of those with the main text in it; else none, so no line and no move. Smaller than 4% of the window never counts.
  A scroll area with a web page in it is left to the page's own reading, so a browser's sidebar never becomes its main part.
- **Moving:** the bar is set and read back, at once and without the mouse. Only if it didn't move, the wheel. `scroll` up and down uses the same
  bar, so the pointer stays where it is.
- **Cheap and never hanging:** each question to the app may take 0.1 s and all of them 0.15 s; what was found in a window is kept for 1 s, for
  the readings while a move settles. Measured in the test window: 2 to 4 ms per reading (median), at most 22 ms. While the app hangs, 0.3 s in all
  and no line: 0.1 s is this part, the rest the check of the window in front that every action makes.
- **Why a test window of our own, and how:** the earlier one came to the front for 8 s while the user typed. This one has no Dock icon and may
  never be active, its window can't take the keyboard and is ordered behind all others. Five windows that closed themselves after a second
  were watched first: none became the app in front or came in front of the user's window.

**Measured (part 4):**
- `evals/real/native_scrolling.py`, 10 whole requests with written answers in that window, the truth from the window itself: 10 of 10 right.
  50, 25, 100 and 0% of the main text, beside a list; 2 screens down and 0.3 up; the list's end by a row's number, with the text unmoved; half
  way in a dialog in front, with the window behind unmoved; half way by the wheel with the bar taken away; and two lists of the same size under a
  caption, where no line was given and nothing moved. 0.5 to 1.5 s each, the whole request. Half way took two moves, as the text view grew
  while it laid out the new place.
- `--choice`, Flash-Lite, 4 calls on that window: all 4 right in effect. "To the bottom" came with the number of the text itself instead of 0,
  which is the same part.
- The web pages were not changed: `--places` again 15 of 15.

**Fixed on the way (part 4):** a long text area (more than the reader keeps of it) broke the reading of the whole window, because this PyObjC gives a range as a pair.

**Where the parts meet (parts 2, 3 and 4 were built side by side):**
- **Small moves in a native window go by the bar.** `scroll` by up to half a screen asks for the wheel, because a web page shows nothing new for
  a text already in view. The bar is exact, so a native window uses it, and the pointer stays. At an end already it is still the wheel, once.
- **How far a native window moved is what is above.** A text view's length changed by 216 points while it was laid out, and the larger of the
  two changes then said "too far": 2 screens were taken back to 1.67 by the wheel. The same on a feed that loads during `scroll`: a jump past
  the place and back.
- **A dialog in a native window:** 0 is left to the desktop, which looks in the sheet or dialog itself, and a button there means its largest
  scroll area, as its Close button means the box that scrolls on a page.
- **No wait for more in a native window:** the bar says where the end is, and "to the bottom" stays under 1 s there. A native list that loads
  more at its end is taken to have ended.
- Measured: `native_scrolling` with 4 more cases (2 screens by the wheel with the bar taken away, down at the end, 2 screens in the dialog by 0
  and by its button): 14 of 14. `scrolling` 56 of 56, `--places` 15 of 15, `--by` 17 of 17, `--feeds` 18 of 18. A list in a dialog and a short
  box chosen by `id` that load more, tried once each in the test browser: followed to the end, or told that it keeps loading, with the right
  part named. No cloud calls: `scroll_choice` was not run on the merged asks.

**Fixed in the review after the merge:**
- Reading a native window set a 0.1 s limit on the elements it asked and left it there, so a later read of the same element, such as
  the check before a click, gave up after 0.1 s instead of 0.3: in the test window, while the app was busy for 0.25 s, it failed after 0.11 s.
  The limit is now put back after each question.
- A box chosen by `id` was kept with its place for 5 s, so after the page around it moved it was read where it had been (at 405 instead of
  255, "0 above" with 200 above). Now only the box is kept and its place read each time.
- When such a box is near the top or bottom of the window, Chrome squeezes its texts out of view to the edge of the page's view, not of the
  box, and they didn't count: "Tried to scroll to 25%, but it is at 1%" where it was at 26%. Both edges count now: 5 of 5 places right in
  such a box, most with one move instead of two or three.
- When a scroll moved nothing, such as "down" at the bottom, the agent still waited 1.2 s for the screen to change: 2.5 s became 1.1 to 1.3 s
  in a native window, 2.6 s became 1.1 to 1.3 s on a page that fits, 2.0 s became 1.6 s at the bottom of a page.
- A page that animates was once read at 98% while it was at the bottom. Before saying that a place wasn't reached it now waits once more
  for the part to stand still, which costs up to 1 s only then.
- Reading the position before each question, in the test browser: 8 ms on a short page, about 40 ms on the usual made-up pages, 90 to
  110 ms with 2,000 to 3,400 texts, where reading the screen itself takes 330 to 400 ms. Pages so large that the screen can't be read
  in time have no main text, so no line and no cost. Native: 2 to 3 ms, 0.3 s while the app hangs.
- The scrolling unit tests wait in pretended time: 16 tests in 0.3 s instead of about 21 s.
- Afterwards: `scrolling` 56 of 56, `--feeds` 18 of 18, `native_scrolling` 14 of 14. No cloud calls, as the prompt didn't change.

**Local model (Holo-3.1-4B), each request run twice, old and new version:** the user's requests 48 of 48 both times, 5.7 and 6.3 s. The extra ones 27
and 25 of 30. "Open the latest mail" was right 7 of 7 times before and 0 of 4 after: it opened the first unread one. So it keeps the prompt it had,
letter for letter, and scrolls up or down by 0.7 screens. Only the check afterwards is new for it.

**Open:**
- A box with nothing numbered in it can't be chosen, and the model isn't told that a short box scrolls on its own.
- With no main text and a column of its own, `scroll_to` can't be used, and `scroll` goes by the wheel in the middle of the window, which may miss
  the column: then it says that it saw nothing change.
- Feeds slower than 1 s at first, sites that take away what is out of view, and the 0.8 s on ordinary pages.
- With an animating page an extra wheel move was added once, in the same direction. The real wheel moves the pointer.
- Esc between moves stops them, but the message is only "stopped", as for every action: where it got isn't told.
- Not tried on real sites, signed-in pages or the user's own Chrome, apart from the three public feeds; the research measured those ways there.
- Native windows: only AppKit's own lists and text in a test window. Not tried in real apps, SwiftUI, Catalyst or apps built like a web page
  (Slack, Discord): those may have no bar or one that can't be set, and then it is the wheel as before. Sideways is still the wheel.

## 49. Called Jumpseat, not OpenSkydive
2026-12-25. Several public projects were already called OpenSkydive. The user chose Jumpseat, after the spare seat for crew: you ride along
while it works. In the lists of Skydive alternatives we searched, and on PyPI and Homebrew, nothing had that name. Trademarks, domains and
the App Store were not checked.

**Changed:** the package, the command (`jumpseat`), the environment variables (`JUMPSEAT_*`), the name in the app, and where it keeps
things: `~/.config/jumpseat`, `~/Library/Application Support/Jumpseat`, `~/Library/Caches/jumpseat` and the Keychain service `jumpseat`.

**No code moves data from the old places**, as the only user's data was copied by hand. The old name stays only in links to other projects
and in the paths of research files outside the repo. Older entries here use the new name too.

## 50. Persisted approval mode and four Settings tabs
2026-12-26. Splitting **Permissions & System** into **Permissions** and **System** balances the top toolbar (four equal-width
centered tabs: **Model**, **Blocked**, **Permissions**, **System**) and gives **Approval mode** a home above macOS permissions.

- **Approval mode is now saved in `config.toml`** (`approve = "some"` or `"nothing"`), superseding the earlier "always starts
  in Approve some" rule. Changing it in either **Settings → Permissions** or the menu bar updates the other live, applies to
  any running task, and persists across restarts. Always-blocked protections stay enforced in both modes.
- **Terminal CLI unchanged:** `jumpseat do` ignores the saved mode and continues to default to `--approve some`.

## 51. Where a page is, and whether it is there yet
2026-12-26. Four general mistakes seen on a news page and on video search. No rule for a site, and the prompt is unchanged.

- **Texts nothing can scroll to.** "Skip to content" at -9999 px made the BBC's front page "44%" at its very top, and "scroll to the top" was
  never reached. When a text is more than one view beyond the next, or a group more than five views away, the position on that
  side is in doubt (`Position.doubt`). In doubt, the list gives no percentage and claims neither top nor end, and `scroll_to` a percentage in between
  is refused. Going to the top or bottom still tries, and if nothing moves it says that nothing moved and that it can't tell whether this is that end.
  Real long pages with evenly spread text keep their normal percentage.
- **Just dropping the stray text was not enough:** the next 25 texts can be a menu that sticks to the top. So the look goes on through
  what is in view.
- **Read too early.** YouTube changes the address first and the results 0.4 to 0.6 s later, while suggestions make the page look full. A new page now
  also waits, at most 1 s together with the wait of entry 45, while its main content has only controls from before in the same order, or none with
  fewer than 100 pieces of text in the page. Bars, sidebars and footers (including item details) are excluded; a new text of two or more words (not a
  short text ending in `…`, nor a change in digits alone) can end the wait. See [agent.md](agent.md) for the exact rule and its limits.
- **A card cut off by the edge.** The lead story's link has the frame of its headline, which was out of view, but an empty box in it lies over the photo.
  It counts as seen there now. Where only the headline is a link nothing was built: a click on the photo would do nothing.
- **Headings lost.** "Shorts" was dropped as a repeat of the menu entry beside it. A heading now goes only when the control of that name lies over it.
  On 11 sites, at most one line more each.

**GPT-6 Luna, medium,** 3 tries each, before and after, right after each other: the topmost BBC story 1 and 3 of 3 (median 22 and 11 s), the second YouTube
video 2 and 2 of 3 (14 and 14 s). The miss before was a Short taken for a video; the one after miscounted a list that was right. Three tries show no rate.

**Early measurements before the final changes, without a model:** `listed` 3 and 5 of 5, `scrolling` 56 and 63 of 63 (7 cases are new), `--feeds` 16 of 18 both times, `native_scrolling` 14 of 14 both
times, after a repair of the test itself. `smooth-100` missed once in 6 runs of the new code by a little more than 2 points.

**Open:**
- Nearer stray texts can still distort the percentage. A real gap can hide the line, as on a news page with a footer far beyond the last accessible article.
- Feeds: a page that animates and never ends isn't told as such, and Esc while waiting came too late in the test. Both as before.
- Not tried: the user's own Chrome, Safari, real native apps.

## 52. OpenAI / ChatGPT Fast mode sends `service_tier = "priority"`
2026-12-26. **Settings → Model** now exposes a **Fast mode** (`Off` / `On`) toggle for OpenAI (both **Sign in with ChatGPT** and **API key**), saving `tier = "priority"` in `config.toml` and forwarding `service_tier = "priority"` on both `/responses` and `/chat/completions`.

- **Why `"priority"` instead of `"fast"`:** OpenAI's ChatGPT-plan `/responses` endpoint rejects `service_tier = "fast"` with HTTP 400 while accepting `"priority"`, which is also accepted on API-key `/chat/completions`. If a user writes `tier = "fast"` by hand for OpenAI in `config.toml`, Settings shows Fast mode as **On** and normalizes it to `"priority"` on save (other hand-written values such as `"flex"` are still preserved).
- **Auth-mode switch safety:** switching between **Sign in with ChatGPT** and **API key** resets Fast mode to **Off** (restoring the saved tier only when returning to the saved OpenAI auth mode) so plan-limit usage never silently becomes ~2× API billing.
- **400 error guidance:** when a request included `service_tier` and returns HTTP 400, the error message mentions `tier` (Fast mode) alongside `model`, `address`, and `thinking` without silently retrying.
- **What would change it:** OpenAI changing the `service_tier` value accepted by `/responses` or `/chat/completions` for Fast mode.

## 53. The model can ask to see the window
2026-12-27. Pictures, charts and colors are not in the Screen list, so questions about them could not be answered. A cloud model now has
`screenshot`, apart from `look`, which only finds something to click. See "Seeing the window" in [agent.md](agent.md).

- **Only when the model asks,** so that ordinary Requests stay fast and send no picture. **Only once,** with the next decision, so that long ones don't grow.
- **An image that was dropped is said to be dropped.** The note first said "inspect the attached image" also when a Pause or a new page had removed it.
- **Tried with a made-up chart** and the real services, with drawing on as in the app: Gemini 3.6 Flash (medium), 3.5 Flash-Lite and GPT-6 Luna (low, with a ChatGPT
  plan) each asked for the screenshot and named the tallest bar and its color. All three also marked a word in the chart, which can't be found, and
  the right answer ended as "Please check". Now they are told to mark the whole picture or nothing, and a mark without a place no longer spoils such an answer.
  One try each before and after: that shows no rate.

**Not tried:** real apps and pages, Holo, other services.

## 54. The Speech model can be chosen
2026-12-27. Parakeet Unified 0.6B only understands English. **Settings → Speech** and a new third step of Onboarding offer eight local
Speech models or Gemini, apart from the model that plans Actions. The list is in [cloud-and-local.md](cloud-and-local.md#speech-models).

- **A fixed list, one file per model.** The pinned transcribe-cpp has to be able to run each one. Speed and Accuracy come from published benchmarks,
  not from this Mac, and are said to be approximate. Models that cover all of the user's languages come first, then those that fit
  in memory and on disk, then the best value.
- **Languages come from macOS**, preferred ones and keyboards. One language is given to the model as a hint; with more it detects.
- **Cloud means Gemini, called directly.** Silence is still trimmed on the Mac, so an accidental press sends nothing.
- **A download is one object that is handed around** (`voice/download.py`). Setup, Settings and the app show and cancel the same one, so a
  file isn't fetched twice, and a new choice cancels the old download instead of waiting for it.
- **It runs in a process of its own**, because the Hugging Face library can't stop a single transfer. Cancelling sends that process SIGINT.
- **The old Speech model is closed before the new one is fetched.** Voice is off during the download; typing works.

**Tried for real:** Gemini 3.5 Flash-Lite, one clip of a synthetic voice, right in 1.1 s. Quiet noise came back as `<noise>`, so tags are taken out
of its answers. One try each shows no rate.

**Not tried here:** the seven other local models, real voices, languages other than English, Gemini 3.6 Flash.

## 55. Closing no longer asks because of a title
2026-12-27. "Approve some" took a dot or star at either end of a title, "Edited" or "unsaved" as unsaved work and asked before closing. A chat
in front called "• Fluxer" made it ask for each of three tabs, as the title of the window counted for all of them.

- **Titles are not looked at any more.** The same dot often means unread messages. The user's choice. Replaces that part of entry 15's "Approve
  some", and the question about the button in entry 44.
- **The app's own question is what protects unsaved work.** After closing a tab, or anything with a shortcut, a dialog that comes up ends the
  Request and is left to the user.
  "Don't Save", "Discard" and "Delete" still ask first.
- **What would change it:** an app that loses work on closing without asking anything itself.

## 56. The list says where links lead
2026-12-27. On Reddit, "open the second post" opened the linked article. The photo's link repeats the post's title, the list shortens it to
"r/science - …", and Gemini 3.6 Flash (medium) took that for the post.

Compared on 14 saved screens, 29 requests, one decision each (`evals/real/parsing.py`), right first pick:

| Format | Gemini 3.6 Flash | GPT-6 Luna, 13 of them | Tokens in, Gemini |
|---|---|---|---|
| The list as it was | 26 | 10 | 4,100 |
| Minimal: the tree without clear noise, not grouped | 28 | 13 | 4,200 |
| Raw: all attributes of what is in view | 28 | 11 | 20,600 |

Three of Luna's misses with the list were first steps of another kind, such as closing a notice, not wrong picks.
On the three requests that failed, repeated: the list 3 of 16, with addresses 16 of 16, minimal 16 of 16.

- **Addresses were added to the list,** for cloud models only. The smallest change that helps, and no rule for one site.
- **Not a full fix.** The finished code, on saved screens: those three requests 10 of 10, but "open the post about lawmakers and Cuba" 5 of 7, the
  same as without addresses. Both misses were the photo. Minimal had 7 of 7.
- **Open:** `open_link` skips the correction by title that `click` gets (`means_item`). One of the two misses gave the post's exact title with
  the photo's number.
- **Open:** whether the minimal tree is better over whole Requests. Two requests more on single decisions don't show that.

**Second round, new pages.** 38 requests on 13 screens of 12 sites, such as Hacker News, the Linus Tech Tips forum, Yle and IKEA. The list with
addresses against minimal, right first pick:

| Format | Gemini 3.6 Flash | GPT-6 Luna | Tokens in, Gemini |
|---|---|---|---|
| The list with addresses | 37 | 34 | 5,300 |
| Minimal | 37 | 36 | 4,800 |

- **One clear difference: the list leaves out links and buttons without a name.** The upvote arrow of Hacker News is one: 0 of 10 with the list, 10 of 10
  with minimal. Both models asked for `look` instead, which was not tried.
- **Otherwise mixed.** Repeated five times each with Luna, two requests went better with minimal (5 against 3, 3 against 1) and one with the list (5 against 3).
- **The grouping stays for now.** Minimal is slightly ahead, but not tried with the app's real tools, text out of view and close buttons.
- Gemini's ticking of a box on IMDb says nothing about the lists: the test describes `set_checked` without offering it, and the answers were mostly
  unusable (the list 1 of 5, minimal 0 of 5). Without that request Gemini has 36 of 37 with the list and 37 of 37 with minimal.

**Not tried:** Holo, Finder, whole Requests, real clicks.

**Follow-up after these measurements** (not measured with a model yet):

- **Safer addresses.** Quoted, without login, query and fragment, at most 3000 characters together. They come after fitting, so they
  change nothing about what is listed. The full address stays on the Mac for opening and checking.
- **A link with the title of its item is kept** when its address differs from the item's.
- **Links and buttons without a name are listed**, up to 32. On the ten screens looked at that adds the arrows of Hacker News and two buttons on
  Steam, and no named control is lost. The first try let them push out the browser's buttons and links of lower stories, so the
  limit now grows by what they take. The arrow is known by its story, as `how=up` is in the query.
- **They are not asked about for having no name.** At first they always were, in the mode that asks. Removed on 2026-12-27, the user's
  choice: they saw no point in it. The ordinary questions still apply, by what the model says the control does, such as "delete",
  and so do the blocked sites. Only the model's guess says what it does, so a wrong guess can now click without a question.
- **`open_link` takes the title too** and corrects the number as `click` does. Without it a slip to the photo's number
  opens the outside article, and arriving there counts as proof. Not for links without a name: an arrow that votes opens nothing.

## 57. Gemini Transcribe 1 is the default for Cloud Speech
2026-12-27. Cloud Speech offered two general models, which wrote down every "um" and correction. Gemini Transcribe 1 is made for
speech. Replaces the Cloud choices in entry 54. Issue #41.

- **Faster, not cheapest.** One English clip of 5.7 s, three runs each: Transcribe 1 0.64 s on average and about 0.034 cents, Flash-Lite 1.06 s and
  0.011 cents, 3.6 Flash 2.10 s and 0.18 cents (at the prices of January 2027), as it thinks first. So Flash-Lite stays and 3.6 Flash is no
  longer in the list. A saved 3.6 Flash keeps working under **Other model…**.
- **Transcribe models use `mode: "VERBATIM"`, not `SMART`.** Tested live on 2026-12-27: `SMART` turns on Google's voice editing,
  so spoken editing Requests such as "Delete everything" and "Delete the second sentence" came back empty (`""`). `VERBATIM`
  transcribed both verbatim and still dropped obvious fillers ("um", "uh", "like") in testing. General Gemini models still get a
  written instruction to clean up fillers and self-corrections.
- **All languages go along as hints** to Transcribe models (tested live with `["en", "fi", "ru"]`, `["en", "haw"]`, and `["zz"]`,
  all HTTP 200). The others still get a hint only when there is one language.
- **The model ID decides how it is asked:** anything with `transcribe` in it gets only audio. An unknown model needs no list.
- **Parts are joined with a space** for Transcribe models. Google's documentation says a change of language starts a new part without one.
- **Local and Cloud look the same** in Settings and Onboarding: languages, then cards. The line about audio going to Google is gone from the
  form, the user's choice; the README still says it.

**Not tried:** real voices and several languages mixed in one clip.

## 58. Instant Actions run without the planning model

Built on 2026-12-27 for [issue #40](https://github.com/Mihuy1/Jumpseat/issues/40). See [instant-actions.md](instant-actions.md)
and [ADR 0001](adr/0001-instant-actions.md).

- **The whole Request or nothing.** Word lists and small patterns in JSON, per language. Anything else goes to the planning
  model unchanged. A wrong Action is worse than a slower one.
- **The same path as a planned Action**, so Approval mode, Blocked, Pause, Stop and verification need no second version.
- **No second try after input.** The planning model could otherwise do the same thing twice.
- **One memory, one window of time**, for the planning model's context and for “again”. The words of an Instant Action are
  not passed on: what it did is enough.
- **Without a planning model** the same `Agent` is made with no model, and the app keeps working for these Requests.

**Not measured:** how often real typed or spoken Requests are recognized, and the time it takes in real apps.

## 59. Websites, new tab and close tab without the planning model

Built on 2026-12-28. See [instant-actions.md](instant-actions.md).

- **Site names are data,** in `agent/sites.json` (88 sites, including common Finnish and Swedish ones), for Instant Actions
  only. The planned path keeps its 18-site list in `addresses.py`, so planned `open("BBC", "bbc.com/sport")` is unchanged.
- **A website comes last** in "Open": control, tab, app, then site. An unknown name is never made into a domain. A said
  domain is opened as it is.
- **Same-host arrival for Instant websites only.** A redirecting site such as Gmail (`mail.google.com` -> `/mail/u/0/#inbox`)
  counts as Done when the page in front is loaded over `https` on the same host (ignoring `www.`) and the window, tab or
  address changed (or the exact home page was already in front). A login page on another host stays "Please check", and the
  planned path's stricter check is unchanged.
- **New tab and close tab only in a browser whose tabs can all be read,** and Done only when the number of tabs shows it.
  A wrong "close" loses something, so a doubtful window goes to the planning model.
- **"Again" never closes another tab.** After closing, a different tab is in front that the user did not point at.
- **Several apps of one name is told apart from none** (`SeveralApps`), so that an unclear app name does not open a website.

**Not tried:** real browsers, real typed or spoken Requests.

## 60. A tool for scrolling to a named place

Built on 2026-12-28, for cloud models. See [agent.md](agent.md#scrolling-to-a-named-place) and the
[benchmark](research/planner-scrolling.md).

A planning model asked to scroll to a named place guessed a distance and was told it had got there: the heading was in view
in 23 of 54 trials, and 31 were reported done with it out of view.

- **A tool, not only instructions.** Instructions that reach the place with an answer with marks did as well in the first run
  (50 of 54), but they leave a box on the page, end the Request and leave no second try. With `scroll_to_text` a Request can
  go on and a place that was not matched can be tried again.
- **The same matching and moving as marks.** Nothing new about where things are or how a page is moved.
- **Done only when it is seen in view.** The model's word that the Request is complete doesn't count before that.
- **Being shown stayed marks** at first: in the benchmark's prototype two of twelve "show me" Requests used the tool, which
  then drew nothing. Changed the same day, see 61.
- **The failure says what to try.** The same words in two places are not matched; the model is told to give a text that is
  there once.
- **Local models don't get it:** instructions of this kind made Holo worse (decision 48).

**Checked once** with Gemini 3.5 Flash-Lite and GPT-6 Luna on the made-up pages: 21 of 22 named places, all 12 "show me"
drawn, all 12 amounts still by amount. **Not tried:** real sites, spoken Requests, Mac apps, and a real model on a Request
with a second step.

**Amended 2026-12-29.** A search copied from a description can miss even when the passage is there.
Allow its actual wording on a retry (see [agent.md](agent.md#scrolling-to-a-named-place)). Keep the check
against substituting another heading for a missing name.

## 61. `scroll_to_text` can highlight what it brings into view

Built on 2026-12-28, at the user's request, so that a planning model that picks the tool for "show me" still marks the place.
See [agent.md](agent.md#scrolling-to-a-named-place) and the [benchmark](research/planner-scrolling.md#highlight).

- **A required `highlight` boolean** in the tool, where there is drawing. The planning model decides whether to highlight.
- **Show, where is and highlight use it** for one section, heading, result or passage. Answers with marks stay for questions,
  several things, controls, and other shapes and labels.
- **Drawn when the Request ends**, not when the scroll does. A drawing is shown only then, and an earlier box could be left
  where the text no longer is. The exact thing that was scrolled to is measured again, not searched for again. It is not
  scrolled back to: that would undo what the user asked for afterwards.
- **A missed search no longer makes earlier Actions unverified.** It used to, so a Request where an Action worked, a search
  missed and a mark then succeeded without scrolling was "Please check".
- **The wording matters.** GPT-6 Luna first used a highlight for a question and for "circle", and then answered with a mark
  when there was still a button to press. The instructions now say both.

**Checked** with Gemini 3.6 Flash and GPT-6 Luna on the made-up pages: 86 of 88 trials right before review, the
other two a mark on the first cooking step instead of its heading. **Not tried:** the overlay on screen, spoken Requests,
real sites and Mac apps.

**After review.** A later click or scroll no longer clears a failed search. When a literal name from the Request
is missing, Jumpseat checks for that name before accepting a substitute. It rechecks the text before drawing,
resumes after a Pause and verifies the original start of tall text even if only part fits. See the
[follow-up checks](research/planner-scrolling.md#review-checks).

## 62. Fields that ignore focus, and controls partly out of view

Built on 2026-12-28, after both failed in Apple Podcasts. See [macos.md](macos.md) and [agent.md](agent.md#actions).

- **A text field that doesn't take `AXFocused` is pressed before the mouse is tried.** Podcasts accepts the focus and does nothing,
  and its hit test can name another control for its search field, so the mouse was refused. The mouse stays as the last way: in Voice
  Memos the press did nothing.
- **A click on a field stays a mouse click.** It is pressed only when the hit test alone refuses. Pressing first would change every web field.
- **The hit test is as strict as before.** It protects against what appears under the pointer.
- **A control whose middle is out of view is scrolled to first, then pressed once.** Podcasts accepts the press on such a card and
  does nothing. A second press when nothing changed was rejected: a slow button could act twice.
- **Scrolled before the question and the pointer,** so that approval, the Blocked list and the pointer apply to where it is then.
- **Native windows only.** On a page the frame can be the headline only, and the middle of a wrapped link or a very tall card says nothing.

**Checked** in Podcasts with a scripted planner, GPT-6 Luna and Gemini 3.6 Flash: the search field took text by a press, and a show card below the
window's edge was scrolled to and opened. The refused click on a field was only tested with a pretended app: the hit test
answered correctly that day. **Not tried:** other apps, group clicks, checkboxes and dropdowns that are partly out of view.

## 63. Cloud tools named for what they do, and one set of cloud rules

Built on 2026-12-29. See [agent.md](agent.md#actions) and the [benchmark](research/planner-action-splits.md#phase-3-new-names-and-one-set-of-cloud-rules).

- **New names for cloud models:** `click_by_sight` (was `look`), `inspect_screen` (`screenshot`), `type_in_field` (`type`),
  `type_without_field` (`type_keys`) and `scroll_to_percent` (`scroll_to`). "Look" clicked and "screenshot" only looked.
- **Holo keeps its names, prompt and schema** to the letter, as it was measured with them. A test holds the prompt to its hash.
- **The old names are still understood** from a cloud model, because a service may ignore the schema.
- **A tool with nothing to work on is left out:** `close_tabs`, `click_all` and `type_in_field`. In doubt it is offered: a
  dropdown counts as a field, and a window that was only partly read goes by what is listed.
- **The cloud prompt is its own text.** It was Holo's rules with replacements and additions, so some choices were told twice and
  differently: ticking boxes was an example for `click_all`, a search was to be opened as a Google address, and Cmd+W closed tabs.
  Now each choice is told once. The examples for scrolling and highlighting stay.

**Trade-offs.** Two sets of rules have to be kept up: a change for Holo no longer reaches cloud models. Leaving tools out
makes the schema differ more between screens, which a service that caches schemas may notice.

**Checked** without a model, with GPT-6 Luna (medium) on targeted cases (`disable_subset_mixed` passed with
`set_checked_many`; `google_latest_prices` passed with `search_web` and `engine: "google"` after rewording the rule
to cover "to google something"), and in Phase 4 with Gemini 3.8 Flash (`medium`) across the full 12-case
[benchmark](research/planner-action-splits.md#phase-4-gemini-38-flash-after-results) (12/12 passed, 10/10 changed
cases on the new paths, `-11.7%` prompt tokens and `-72.5%` reasoning tokens vs Phase 1).
**Not tried:** repeated attempts for variance, `search_web` with `engine: "default"` in a live benchmark case, real
apps and sites.

## 64. A second Screen list, the Plain list, to compare with the Grouped list

Started on 2026-12-29. See [screen-list.md](screen-list.md#the-plain-list).

- **Why:** joining controls into Items has caused many bugs: a control disappears, gets another name or can't be picked
  separately. The Plain list keeps every control by itself and shows by indentation what it is inside.
- **A reader of its own** (`desktop/plain.py`) makes the same elements as the Grouped list's, so clicking, typing and checking a
  control again are unchanged. The observation also carries an outline and has no Items.
- **A switch in the menu,** off by default, saved, read once when a Request starts. For cloud models and Holo.
- **Both lists and the switch stay** after the comparison, until the user decides.
- **Picture descriptions** that add something are written as lines without a number, as they were missing from the list.
- **At most 30,000 characters,** plain text and picture descriptions left out first, then controls, from the end. Addresses,
  long texts and text out of view come on top, as with the Grouped list, so that they never push a control out.
- **At most 12,000 characters for Holo,** whose context is smaller, and no addresses or text out of view. The same prompt.
- **What is in an open menu or dialog is shortened last,** as with the Grouped list: a dialog at the end of a long page would
  otherwise be the first to lose its buttons.
- **Holo sees the close buttons of tabs** in the Plain list, though not in the Grouped list. The list is meant to keep every
  control, and code already handles a click on one: it checks a tab's name that the model says, and selects a tab first when
  its button is hidden. A click that only says "Close" goes to the number given, as with any other control.

**Trade-offs.** Two readers have to be kept up. A list over the limit loses what is at its end, also a box over the page
that the page doesn't call a dialog. The saved-window coverage check counts exclusions by role and reason.

**Holo, tried once on 2026-12-29** on made-up windows with a fake desktop, plugged in, one decision each. All six picked the
right thing:

| Request | Grouped list | Plain list |
|---|---|---|
| Open a video (first question after the server started for Grouped) | 5.8 s, 1,627 tokens | 3.3 s, 1,742 tokens |
| Close a background tab | 2.6 s, 1,622 tokens: clicked the tab | 2.7 s, 1,737 tokens: clicked its close button |
| Press a button in a dialog at the end of a long page | 5.3 s, 3,161 tokens, 5,874 characters | 9.3 s, 5,395 tokens, 11,999 characters |

A full Plain list is about twice as long as a full Grouped list, so on long pages Holo is slower.

**Both cloud models on saved windows, 2026-12-29,** with personal details replaced: one decision per Request, no clicks,
without the instructions for drawing (`evals/real/parsing_compare.py`). "Picks" are Requests to use something, "questions"
ask what the window says:

| Model | List | Right | Picks | Questions | Mean input tokens | Mean / median seconds |
|---|---|---|---|---|---|---|
| Gemini 3.8 Flash | Grouped | 85/96 | 78/84 | 7/12 | 4,823 | 4.86 / 4.01 |
| Gemini 3.8 Flash | Plain | 93/96 | 81/84 | 12/12 | 5,318 | 4.65 / 4.02 |
| GPT-6 Luna | Grouped | 40/46 | 33/34 | 7/12 | 4,878 | 2.19 / 1.94 |
| GPT-6 Luna | Plain | 43/46 | 31/34 | 12/12 | 5,310 | 2.11 / 1.98 |

With the Grouped list, most missed questions ended in asking for a screenshot, scrolling or a click: an extra step, not a
wrong answer.

The misses with the Plain list:

- **Gemini, three times:** it said the right thing and gave the number of something else. It did so with the Grouped list
  too, so the list is not the cause. The [cause](#66-tool-names-that-google-holds-an-answer-to) was found later the same day.
- **Luna, a folder in a notes app:** the arrows of folders have no name, and each comes just before its folder's name. Luna took
  the arrow after the name, which is the next folder's. Fixed since: such a button now says which text it is
  [beside](screen-list.md#the-plain-list).
- **Luna, an episode to continue:** it picked the episode's picture, not its Play button. Nothing in the list ties the two
  together.
- **Luna, the newest episode of a show:** it opened the show first, although the episode was listed. A detour.

One more answer from Gemini was first counted as wrong (92/96, 80/84). It gave the right link, but used `open_link`, which is
not offered in a window that was only partly read. The app would have asked it to click instead, which takes one more
decision. The lists were not compared again after the fixes.

**Fixed after a review the same day,** only for the Plain list: a confirmation could name the first thing in a group,
or the post above a comment, instead of what the button belongs to; and "OK" was not asked about when only the text of its own
block said "delete", which the Grouped list did notice.

**After all fixes, 2026-12-29,** the same Requests and windows, with two more reviews' fixes, headings on one line, `→ same`
for a repeated address, two alike cards as `group` lines, and the tool names of decision 66:

| Model | List | Right | Picks | Questions | Mean input tokens |
|---|---|---|---|---|---|
| Gemini 3.8 Flash | Grouped | 91/96 | 84/84 | 7/12 | 4,823 |
| Gemini 3.8 Flash | Plain | 95/96 | 84/84 | 11/12 | 5,266 |

GPT-6 Luna, asked more of them than before (87) and only with the Plain list: 85 right. Its schema already had the names.

**With real clicks, 2026-12-29,** before those last changes, with the [runner](evals.md#the-screen-list-comparison) in 12 apps
and sites. Runs stopped by something else, and their partners, are left out:

| Model | Grouped list | Plain list |
|---|---|---|
| Gemini 3.8 Flash, two rounds | 44 of 46, 11.8 s | 45 of 46, 12.4 s |
| GPT-6 Luna | 12 of 12, 5.4 s | 12 of 12, 5.2 s |
| Holo, five Requests | 5 of 5, 7.3 s | 5 of 5, 6.7 s |

On four more sites the Plain list got 10 of 10 and the Grouped list 8 of 10. On one of them the search field is inside a
combobox without a name. The Grouped list leaves it out, so neither cloud model could search there.

## 65. A runner for the list comparison that refuses what it doesn't know

Built on 2026-12-29. See [evals.md](evals.md#the-screen-list-comparison).

- **Blocks in code, below the model:** each place lists what may be clicked and which keys may be pressed. The older
  benchmark partly listed what may not be clicked; here anything unknown is refused.
- **Success is read from the app or page,** and a run ends as soon as it is there, so that test runs take no longer than needed.
- **The guard reads nothing of the Mac itself,** so the dry run and the tests use the same checks as a real run.
- **Discord server names stay in a file under `runs/`,** as they are private.

**Trade-offs.** A harmless control that isn't listed is refused too, the same for both lists. **Not tried** on real apps or
sites: the start states, the names the guard expects in each app and the addresses that count as right.

**Amendment, 2026-12-29.** The owner chose to allow clicks by default and refuse those that look harmful, so ordinary
headlines and navigation can be tried without listing every harmless control in advance. Discord still allows only
approved servers and their text channels. Keys and typing remain restricted. The [current rules](evals.md#the-screen-list-comparison)
also cover destination checks, cookie banners and signed-in sites. A harmful control with an unfamiliar label can still
get through.

## 66. Tool names that Google holds an answer to

2026-12-29. Gemini often said the right thing and gave the number of something else: "Click the Hide Member List button", with
the number of the search field. The number always belonged to a field, list, checkbox or slider.

- **The cause was the schema.** Each tool's form fixes its name with `const`, which Google's service doesn't seem to enforce. An
  answer could say `click` and go on in the form of `type_in_field`, where only the numbers of fields are allowed. On saved
  windows, all 20 such answers were wrong, and 233 of 234 answers in the right form were right.
- **Cloud services now get an `enum` with one value instead.** OpenAI, OpenRouter and Cerebras already did. Holo's server gets
  the same schema as before.
- **On the six windows with most of these misses,** three times each: 76 of 81 before, 81 of 81 after. On all 96 Requests no
  number was wrong any more, with either list.

**Trade-offs.** None known. Google accepted it for all saved windows, also the largest.

## 67. Reading more of a long page only when asked

Built on 2026-12-29. See [agent.md](agent.md#actions).

- **Why not a higher limit:** the list is sent again at every step. On a long Reddit story with its comments, 17.8 screens, the list
  was 5,830 tokens for GPT-6 Luna with the limit of 8,000 characters and 12,088 without one. "Click upvote" shouldn't pay for that.
- **Why not screenshots:** one is about 1,250 tokens for Luna and 1,090 for Gemini 3.6 Flash and shows one screen. The same page
  as text is about 7,800 tokens; as screenshots about 22,500, with a scroll and a decision for each.
- **`read_page`** gives up to 30,000 characters to one decision. It is offered only while the list leaves text out.
- **A long paragraph out of view is now cut, not left out.** Before, one that was longer than the room left was missing entirely.

**Trade-offs.** One more decision when the text is needed. The model has to answer from the text at once or write down what it needs.

**Tried on 2026-12-29** with real pages in Chrome (`evals/real/reading.py`), GPT-6 Luna and Gemini 3.8 Flash, one try each:

| Reddit, BBC and CNN | With | Without |
|---|---|---|
| Highlighting a passage that was only described: right | 5 of 6 | 3 of 6, one of them only a single word of it |
| Mean seconds / input tokens in all | 10.1 / 15,400 | 20.8 / 25,800 |
| Summing up a BBC or CNN article: mean seconds / input tokens | 6.6 / 14,900 | 4.9 / 5,900 |

- Without the tool the models scrolled to look for the passage. Two of Flash's three times without it include an answer that was cut off and asked for again.
- Summaries of the articles used all of the text with the tool, and about the first half without, which the answers didn't say.
- Reddit's comments took longer to sum up with the tool, 16.7 and 19.0 s, than without, 15.7 and 11.2 s.
- The one miss, by Luna on the BBC page, was the same in kind with and without: another number that was in the list seemed to fit, so it didn't read on.
- On X the few replies that were loaded fitted in the list, so the tool wasn't offered.

**Amended 2026-12-29.** Some services drop the schema’s length limit. Ask for the main points first and
keep whole sentences within 680 characters, leaving room for the label. The Chrome runner identifies
its window before visiting the site so it can close it even on a redirect. A browser dialog taking the
place of the page as the main text stops the comparison.

**Tried again** with the same two models. All six summaries with the tool ended at a sentence. One
went over the limit and lost its last sentence. Seven of eight highlights found the right comment or
passage, two of them only the start of the comment. On CNN with the tool, Flash spent most of the
2,000 tokens on thinking twice and returned no usable mark. That limit is separate from the panel’s.

## 68. The Plain list is the default

Decided by the user on 2026-12-29, after the comparisons in [entry 64](#64-a-second-screen-list-the-plain-list-to-compare-with-the-grouped-list)
and trying it by hand.

- **For every planning model,** cloud and Holo.
- **No switch in the menu.** It was only there for comparing the two.
- **The Grouped list's code stays for now.** `screen_list = "grouped"` in `config.toml` still chooses it, and the benchmarks use it.

**Trade-offs.** On long pages the Plain list is about twice as long, so Holo is slower there.

## 69. Use nearby controls and marks to resolve Plain list names

- **Open.** An enabled control can stand for its row, article or group. An exact match for that title
  gives the Current window priority over an app. Skip containers with several cards or more than 16
  elements inside. This keeps a large section from claiming an app name and bounds the work per control.
  A large card can still match by the control's own name.
- **Drawing.** A numbered control gives its own card or section priority. With words alone, prefer an
  exact name over a longer caption. When another mark clearly identifies the nearby caption, use that
  instead. A phrase that occurs in several places cannot pick itself as the guide for other marks.

## 70. A prototype with screenshots alone, for gpt-6.1-terra

2026-12-30. The user wanted to try Terra with screenshots only, and a history the model writes itself. Tried, then removed the same day, never
committed. The model got a screenshot of the Current window with every Decision instead of the Screen list, and answered with a position.
Approvals, Blocked and typing were the normal agent's.

- **Decided: no screenshot mode, also not as a setting.** The Screen list stays, with `inspect_screen` for when the model needs to see something.
- **The memory in it is worth keeping** for the memory plan: [research/request-notes.md](research/request-notes.md).

- **A note with every Decision, not a separate question.** It costs no extra call, and it is there also when a Request is stopped.
  The summary for later Requests comes with the last answer.
- **Pixels, not 0 to 1000.** Asked for 0 to 1000 among other fields, Terra answered in pixels and clicked beside its target: 5 of 8
  sandbox tasks. With pixels, 7 of 8. `click_by_sight` asks for a position alone, from 0 to 1000, and hit 8 of 8.
- **Sandbox, one try each:** 15 different tasks, all right in the end. Three of them only once the request gave the made-up name of
  the app to open ("Jotter"), which can't be seen on a screenshot. A Decision mostly took 1 to 2 s, at medium thinking and priority tier.
- "Change the language back to what it was" worked with two other Requests in between.
- **Other models,** four of the tasks, one try each: gpt-6-luna 3 (pixels, medium thinking), gemini-3.8-flash 0 with pixels and 3 with
  0 to 1000 (low thinking). Both starred a mail instead of flagging it. qwen-3.8-27b on Cerebras 0 with either: it misses its targets.
- **The user's own try,** Terra on electricity prices in Chrome, same day. "What about 10 pm", on a page that was open: 6 Decisions and
  24 s with screenshots, 1 Decision and 2 s with the Screen list, which has the rows that are out of view. Same price. The two started from
  different views of that page.
- **It got stuck once:** a number field is a slider to the accessibility tree, so the prototype took it for no field and typed "0" as a key press,
  behind the 0.6 that was there. That made 0.60, 0.600 and so on, each a new picture, so the check for going in circles didn't see it.
  The normal agent sets such a field with `set_slider`.
- **Not tested:** the sandbox tasks with the Screen list.

## 71. Cloud models are told the date and time

2026-12-30. No model was told what day it is. Asked for today's electricity price, gpt-6-luna read the right prices but twice said that the
date on the page, 30 December 2026, was not today.

- **Every Decision has a line** such as "Date and time: Wednesday 30 December 2026, 09:23", from the Mac's clock and in its time zone.
- **Next to the Current window, not in the rules,** as it changes every minute and the rules stay the same for the service's cache.
- **Not for Holo.** Its prompt is kept to what was measured. Not with a Blocked Current window either, where only opening something is left.

## 72. Cloud models know the last 5 Requests, for 10 minutes each

2026-12-30, for [issue #66](https://github.com/Mihuy1/Jumpseat/issues/66), part of the Memory design in
[request-notes.md](research/request-notes.md). Only the last Request was known, for 2 minutes, so "change it back" failed when another one came
in between. How it works: "Earlier Requests" in [agent.md](agent.md#earlier-requests-memorypy).

- **Starting a Request doesn't use them up.** Each one goes by its own time, or when five newer ones have ended.
- **"Again" is kept apart:** still only the very last Request, for `remember_seconds`. An old Action isn't repeated by surprise.
- **`remember_seconds` no longer decides what a cloud model gets.** Settings files have it written out as 120, so using it would have left everyone at 2 minutes.
  A cloud model has [two settings of its own](#76-two-memory-sliders-on-the-model-tab-in-settings).
- **A Request that names something Blocked is dropped alone.** Another service or a changed Blocked list clears everything, also when it is changed back later.
- **Instant Actions are beside them** without taking a place, see [entry 74](#74-instant-actions-have-places-of-their-own-in-memory).
- **The run log has the exact text** that was sent along, to explain a wrong answer.
- **Holo's messages are the same as before,** as it was measured with them.

**Tried** on two real models: "change it back" worked, and unrelated Requests in front changed nothing. See
[request-notes.md](research/request-notes.md#the-app-before-and-after-with-everything-built).

## 73. Pages that were read are kept until the Request ends

Built on 2026-12-30, the first part of the [memory plan](https://github.com/Mihuy1/Jumpseat/issues/61). See [agent.md](agent.md#actions).
It changes entry 67, where the text came with one decision only.

- **Why:** when the answer needed two pages, such as both pages of a comment thread, the model went back and forth between them. It had seen
  everything, but never at the same time.
- **In the history, where it was read,** not next to the current screen. The start of the prompt stays the same, which helps the service's cache.
- **Only the text, without numbers.** Old numbers no longer point at anything. Names of links are kept, as they are often who wrote something
  or what a heading says. Buttons and fields are not.
- **60,000 characters for all pages,** apart from the limit for earlier Actions, so two of the longest fit. Over it, the oldest page goes
  whole, and one line says which, so that the model reads it again instead of guessing.
- **A page read again replaces its older text.** What was only in the older one is not merged in.
- **Not for Holo.** It has no `read_page`.

**Trade-offs.** Two long pages add up to 60,000 characters to every later Decision, which can make it slower. A page whose title changes
between two readings, such as by a count of new messages, counts as another page and is there twice.

**Tried** on two real models: of four questions about two long pages, one was right before and all four after. See
[request-notes.md](research/request-notes.md#the-app-before-and-after-with-everything-built).

## 74. Instant Actions have places of their own in Memory

2026-12-30, for [issue #67](https://github.com/Mihuy1/Jumpseat/issues/67). Only the latest Instant Action was known, so "open that tab I
closed again" failed after "scroll down".

- **As many places as for Requests, counted apart,** and the same 10 minutes. One number for both, so 0 turns both off.
- **The same one several times in a row takes one place,** or scrolling would push out a closed tab. The same means that the model would be told the same,
  so closing two tabs with different names takes two. How often it was done is not told.
- **The closed tab's name is told,** also when the planning model closed it. It was only "Pressed cmd+w". Only to cloud models: Holo's messages stay as they were measured. In the panel nothing changes.

**Not tried** on real models.

## 75. Old values written by code

2026-12-30. "Change it back to what it was" failed or had to guess when the model did not write down the value a control had before a
change, especially when a Request ended with its last Action ([research/request-notes.md](research/request-notes.md)).

- **Written by code for cloud models:** confirmed changes to checkboxes, switches, option buttons, sliders and dropdowns record
  `" from …"` with the value read just before the change (for an option button, the option that was selected before in the same group;
  for `set_checked_many`, only the controls that really changed).
- **Omitted when uncertain or private:** left out when the old value could not be read or the change could not be confirmed. An option
  button counts as the old one only when it was seen to be deselected, as another group may look like the same one. It is never
  recorded for text fields (including editable comboboxes typed into) or password fields.
- **Model and log only:** included in tool outputs, the run log, and the record passed to later Requests. Cloud models are told that
  Jumpseat's recorded line counts if something they wrote disagrees. What the user sees and Holo's messages stay unchanged.

## 76. Two Memory sliders on the Model tab in Settings

2026-12-30, for [issue #69](https://github.com/Mihuy1/Jumpseat/issues/69), part of the Memory design in
[request-notes.md](research/request-notes.md).

- **Two new top-level settings** in `config.toml`: `remember_requests` (0 to 10, default 5) and `remember_minutes` (1 to 60, default 10).
  Existing files without them get the defaults, whatever `remember_seconds` says; `remember_seconds` stays for Holo and for “again”.
- **Shown only when Cloud is chosen** on **Settings → Model**, hidden for Holo.
- **Saved at once, without reloading the model**, like Approval mode and the Blocked list. `Controller.reload_memory()` updates `ChosenModel`
  and the next Request applies the new limits to `Memory` (trimming anything already remembered when lowered).
- **The same limits apply to Requests and Instant Actions,** with a separate count for each. 0 Requests turns cloud Memory between Requests off, while “again” still works.

## 77. A Note with every Decision for cloud models

Built on 2026-12-30, for [issue #64](https://github.com/Mihuy1/Jumpseat/issues/64), part of the
[memory plan](https://github.com/Mihuy1/Jumpseat/issues/61). See [agent.md](agent.md#what-it-knows-of-earlier-steps).

- **Why:** earlier screens are left out once the model moves on, so a fact from an earlier screen could be lost. `thought`
  was limited to one short sentence (200 characters) and only loosened from the third step on.
- **`note` replaces `thought` in the cloud schema.** It comes first, allows up to 400 characters, and costs no extra call.
- **Same wording for all cloud models.** `CLOUD_RULES` tells the model that its Notes, the tool outputs and the pages it
  read with `read_page` are all it has of earlier screens, and to start every Decision with `note`: whether the last Action
  worked, every fact needed later, and what is left, without copying kept page text into `note`.
- **No `thought` in cloud instructions.** `inspect_screen` refers to `note`, and the third-step `TRACK` reminder is only
  added for Holo.
- **In the run log, not in the panel.** Each Decision's raw answer in the trace holds its `note`; nothing shows it in the
  UI.
- **Holo stays as before.** It keeps `thought` (200 characters), its prompt, its schema, and `TRACK` unchanged.

**Tried** on two real models with everything built, see [request-notes.md](research/request-notes.md#the-app-before-and-after-with-everything-built).
Not compared with the same app without Notes.

## 78. A Summary at the end of a Request, or the last Note

**Replaced the same day by [entry 81](#81-the-last-note-instead-of-a-summary):** the Summary is gone.

Built on 2026-12-30, for [issue #68](https://github.com/Mihuy1/Jumpseat/issues/68), part of the
[memory plan](https://github.com/Mihuy1/Jumpseat/issues/61). See [agent.md](agent.md#earlier-requests-memorypy).

- **`finish` and `answer` have a `summary`** of at most 400 characters in the cloud schema. The rule is one sentence, without examples. It
  comes with the last answer, so it costs no extra call.
- **Without one, the last Note is kept,** marked as being from before the last Action. More than half of finished Requests end with their last
  Action, and stopped or failed ones have no Summary either.
- **Nothing is kept when either could give something away.** A Blocked name in the Summary or Note drops that one Request, and so does a word such as
  "password" or "PIN". In a Summary that word also empties the run log, as in an answer. In a Note it doesn't: Notes say what is on screen,
  where "Forgot password?" is common.
- **In the run log, not in the panel.** What the user is told still comes from code.
- **Not for Holo.** Its messages and schema are the same as before.

**Not shown to help.** Nothing in the prototype's test depended on the Summary, nor in the comparison of the finished app, see
[request-notes.md](research/request-notes.md#the-app-before-and-after-with-everything-built).

## 79. Each thing in a table is read once

Built on 2026-12-30, after a try on a price comparison site. The model chose the right link in a table again and again, and was told each time that
the screen had changed. See [screen-list.md](screen-list.md#tables-in-web-pages).

- **The cause:** Chrome on the Mac gives a table's cells by row, again by column, and its headers once more in a group. All were followed, so
  one link had two numbers, and the check before a click found two that fit. Words in a table were "in two places" too, for `scroll_to_text` and marks.
- **Rows only, when there are rows.** The table names its columns and its header group itself. Going by that costs one short
  question per table for the lists, two for the text out of view, and saves reading all copies. Checked on Chrome's own view of its Mac tree: every cell of a column or the header group is
  also in a row, also with nested row groups and with a header that stays in view while its row is scrolled away.
- **The header group last, for what no row gave.** A review showed that a header that stays in view was lost otherwise: a row out of view is skipped
  with all its cells. It also showed that looking for the copies one by one took over a second for 2,000 rows and 200 columns, more than the whole time for a
  reading. It is a lookup now.
- **Not by leaving out what has the same name and place.** Two real things can look alike, and then neither may disappear.
- **Native tables are left as they are.** Their header is not a copy.
- **A safety net before a click:** several matches that the app says are one thing are clicked. Different ones are still refused.
- **An honest message:** "Several things there look the same" instead of "The screen changed", which made the model try the same again.
- **For Holo too.** Its prompt and schema are the same, only the copies are gone from its Screen list.

**Measured** on a product page with a small price table, read in a hidden Chromium and replayed through the old and the new reader: the table takes
565 instead of 1,498 characters of the Plain list and the whole list 27% less, with no word lost. The Grouped list was the same there, as it
already skipped columns.

**Tried on 2026-12-30 with Luna in real Chrome,** on a price comparison page, asking for one shop's offer: the shop opened in 4 of 4 Requests, 3 of
them with `click` and 1 with `open_link`, in 7 to 14 seconds. In the one with `open_link` the shop opened, but was reported as not verified.
Scrolling to the shop by name worked too. The version before, tried once, could not scroll to it, had the click refused 5 times and gave up after 30 seconds.
Marks in a table are not tried with a model yet.

## 80. Click opens links too

Built on 2026-12-30, after the try in decision 79. Cloud models had two tools for the same press, `click` and `open_link`. They had to know
whether something that looks like a button is a link, and chose differently for the same thing. `open_link` also waited 5 seconds for the link's own
address, so after a redirect it said that it could not verify where the link opened, though the page was there: 26 of 52 uses in real logs ran out of time.

- **One tool.** The model clicks any listed thing, and code looks at whether it is a link. An `open_link` in an old Decision is read as `click`.
- **Where a link leads is checked before the press,** as `open_link` did: Blocked websites and apps, password managers, a Blocked default
  browser. Now also for `click_by_sight` and `click_all`, which never checked it.
- **Another address is evidence enough.** It doesn't have to match the link's, so redirects count. A page that changes its own address just then
  counts too. That is accepted. With the same address it is judged by what else changed, as for any click.
- **One wait.** The Request ends at the first look with another address, or goes on once the new page's content is there. With a pretend
  desktop that needs 0.2 s for a look and changes its page after 0.5 s, the time after the press went from 1.0 to 0.7 s for a last click and from
  1.6 to 0.8 s when more follows. With a redirect it went from 5.0 and 5.2 s to the same 0.7 and 0.8 s.
- **What a review took out again.** The first version kept `open_link`'s reasons to end the Request, also for links that only `click` had
  pressed before. A link that opened a dialog, a password field that had the keyboard before or after the press, and an address of an
  unusual form each ended it. Now they are treated as for any click.
- **The ordinary click check for the same single thing stays.** It checks the window and page, name, location and
  address. A changing title or nearby content alone can be part of the same page. The link's own destination
  still gets checked against the Blocked rules.
- **Holo** keeps its prompt, schema and clicks.

**Tried in real Chrome.** All three Datatronic Requests reached the product after a redirect. All four Google
Requests opened the first result. Chrome exposed a direct address for that result. The three follow-up Decisions
began 1.51 to 1.72 seconds after the press and answered from the new page. A separate test with a pretend desktop
checks the follow-up after a redirect.

The local pages confirmed the dialog and its follow-up click, a new tab, a title changing every 0.3 seconds,
and refusal of a Blocked link before any press. With an empty password field focused, Luna ended the Request
without pressing the password help link. A scripted Decision for the same kind of link passed the click checks.
On the long Wikipedia article, Luna reached the parent section on retry and scrolled to the requested heading.
The requested subsection did not appear as a link in its Screen list, and Luna never clicked it.

## 81. The last Note instead of a Summary

Decided by the user on 2026-12-30, for [issue #70](https://github.com/Mihuy1/Jumpseat/issues/70). See [agent.md](agent.md#earlier-requests-memorypy).

- **`finish` and `answer` have no `summary` any more,** and the rule that asked for it is gone. The last Note always goes along to later Requests.
- **Why:** the Summary took the place of the last Note, and said what was done rather than what was found: "Compared karma on the three Hacker News
  profiles." The Note had the three numbers. In a test with three models, a follow-up question needed another look at the page 6 of 6 times with the
  Summary and was answered at once 5 of 6 times without it, see [request-notes.md](research/request-notes.md#with-and-without-the-summary).
- **Only the last Note.** A fact that is only in an earlier one is lost. The model is told to put every fact it still needs in its Notes, and in the
  test the last one had them all.
- **"From before the last action"** is now only said of a Note that came with an Action, not of one that came with the end of the Request.
- **A last Note with a word such as "password" or "PIN"** is left out, and the rest of its Request is kept. Before, the whole Request was
  dropped, but such a Note often only says that the page has "Forgot password?". It doesn't empty the run log, as before.
  A blocked name in the same Note still rules out the whole Request.
- **The parts of Memory weren't compared further.** The version with only pages and Notes from the issue was not run.

## 82. What is in view is read first

2026-12-30. Links that were in view on long pages were missing from the Screen list. See [macos.md](macos.md#reading-a-window).

- **Why:** Chrome reports almost everything out of view on a long page with a frame squeezed to a height of 0 or 1. What is out of view is only
  skipped with its contents when its frame has a size, so on long Wikipedia articles about 2,650 of the 3,000 elements read could not be seen, and
  links nested deeper were never reached. The article on Norway has 16,056 elements in all (1.8 s to read them). After "History" was opened in its
  contents, 1 of its 11 links was found. On four long articles, 8 to 12 links in view were missing without opening anything.
- **In a web page, what is inside something out of view now waits** until what is in view has been read. The headers of tables still come last.
- **It is still read when there is room,** not skipped: a flat box can hold something in view. What is then found in view has what is inside it
  read with the rest of what is in view.
- **In a trial,** all 11 links were found in the same 0.4 s.
- **The rest of a row that is partly in view** comes right after what is in view, before everything else that waits. In the first version it
  waited with the rest, and a row could lose words. A row is checked by its words before a click, so on a long page every click in such a row was
  refused as "shows something else now" (seen in Chrome on a test page, now fixed). It doesn't come before what is in view, as one row of an old
  layout table can hold a whole article.
- **Boxes 1 point high at the edge of the view** count as in view. That is left so: in the 3,000 elements read of the Norway article there were 5 of
  them with 1 element inside, on an MDN page 119 with 179 inside, of 1,692 in all.
- **Not solved:** what is out of view costs a read before it can be put off. A page with thousands of things directly beside each other (Chrome
  leaves plain `<div>`s out of the tree) can use up the budget before anything inside them is read, as before.

## 83. Open or closed

2026-12-30. What is in a closed section (`<details>`, or `aria-expanded="false"` with `display: none`, such as subsections in a table of
contents) is not in Chrome's accessibility tree at all, so neither scrolling nor `read_page` can find it. The list showed the button that
opens it the same whether open or closed, so the model couldn't know. See [screen-list.md](screen-list.md#the-screen-list).

- **Controls of web pages say `open` or `closed`,** and the cloud model is told to click a closed one when what it needs is not in the list and
  is likely inside.
- **Dropdowns don't say it.** At first they did: a `<select>`, a search field with suggestions and a menu button were all `closed`. With "click it
  first" that could pull a model away from `select_option` and from typing. That a dropdown holds more is clear from its role.
- **Closed is also looked for when the walk ran out of time,** for at most 0.03 s more. Long pages do run out, and they are where it matters most.
- **False alone means nothing.** Chrome answers `AXExpanded` with False for every element, also ordinary buttons. It counts only when the
  element names `AXExpanded` among its attributes. Checked in Chrome: named for `aria-expanded` buttons, links, tree items and comboboxes and
  for `<summary>`, not for ordinary buttons, nor for popup buttons that only have `aria-haspopup`. Asking names took about 0.07 ms per control,
  94 controls in 7 ms. A true value needs no name check. A state that isn't certain is not written.
- **A field of its own,** `Element.open_state`. `Element.expanded` steers dropdowns and refuses double-clicks, and on macOS is False for every
  combobox, so reusing it would have changed both.
- **A click that only opens or closes a control has worked,** also with nothing else to see.
- **Holo's** prompt is as before; its list says `closed` too.
- **Not covered:** "Show more" buttons that report no state still depend on their name.
- **Tried once** with Luna, before and after both changes, in a test Chrome with presses only. "Click Viking Age in the contents" on the Norway
  article failed after 5 Decisions before, and took 2 after. A question whose answer was in a closed section was answered both times, but before
  it ended with "could not see that it changed anything". Two questions that needed nothing opened led to no clicks, before or after.
- **Then in more places,** one or two tries each, presses only except for mail rows. Safari and Discord name `AXExpanded` as Chrome does. The Wikipedia
  Request worked with Gemini 3.8 Flash, Gemini 4 Helium and Inkling 2 Small in the test Chrome, and in Safari with Luna and, on the second try, 3.8 Flash.
  In Gmail "Open All Mail" and opening a sent mail worked with Luna and 3.8 Flash. Gmail's "More labels" names no state; both found it by its name.
- **Not every model opens the closed one first.** Asked in Discord for a channel in a closed category, Luna and Inkling opened the category. 3.8 Flash and
  Helium tried to scroll and to search first, which the test didn't allow, and gave up. With "under Main" added, 3.8 Flash did it in 2 Decisions.
- **Discord calls names and badges `closed`** too, as they open a popup. That is noise in the list; no model clicked one.

## 84. The panel says why, not what was done

Decided by the user on 2026-12-30. See [ui.md](ui.md#answers).

- **The panel no longer lists the Actions** after "Please check", "Couldn’t do it" or "Not allowed", only why the Request ended or what to check.
  The list was often a long block of text and the user didn't need it. **Recent requests**, the run log and `jumpseat do` keep it.
- **Answers are shown as they are,** without "Answer:", and the title "Answer, no actions" is gone: it is "Done". This replaces the marking of
  answers from [entry 30](#30-answers-are-shown-and-the-last-request-is-remembered). The reason and the answer are still separate texts, and the
  reason is still told by code.
- **`Outcome.reason`** is the message without the Actions. The message is unchanged, and so is what Memory keeps.
- **Some problems are only told by an Action itself,** such as "Set “Volume” to 75%, but it is at 80". Then that one Action is the reason.
- **With nothing else to say** and no answer, the panel says "I’m not sure it worked." With an answer it shows just the answer.

## 85. Return allows, Esc says no

2026-12-30. The user decided that an open question is answered without clicking: Return or keypad Enter allows it, Esc declines. This replaces
the rule that Return never presses Allow. As in a macOS alert, Allow is now the filled button, and the seconds on Don't allow gave way to
"Esc". See [ui.md](ui.md#questions).

- **The panel does not take the keyboard.** The app being controlled would lose key focus, and an open menu or popover could close before the
  approved click. Instead a second event tap takes the Return before the app gets it. It is on only while a question is open, and the first
  tap still only listens ([macos.md](macos.md#the-two-event-taps)).
- **Against an accidental Enter,** a Return counts only from 0.6 s after the question appeared, without Command, Shift, Option or Control, not
  as a repeat, and only after a second without another key. A Return that counts is kept from the app. One pressed for an earlier question
  does not answer a later one, and Esc, Stop or the time running out win if they came first.
- **Esc** is the same as before: it stops the task, which counts as no. Don't allow ends the task too, so Stop is hidden while a question is open.
- **What is left:** a single Return meant for another app, after a second without typing, allows.
- **Not tried** with a physical keyboard yet.

## 86. Instant Actions on long pages

2026-12-30. User's decision: an Instant Action no longer goes to the planning model because the Current window wasn't read to its end
(`truncated`). Nearly always that is a long web page. The browser's own tabs and buttons are read before the page, and `tabs` is `None`
when they were not all read, which still counts.

- **Seeing that it worked** follows the same rule. Otherwise a closed tab with a long page behind it would end with "Please check".
- **Accepted:** "open Slack" opens the app also when a link called "Slack" is in the part of the page that wasn't read.

## 87. Instant Action: closing an app

2026-12-30. Asked for by the user. "Close Slack", "sulje Slack" and "stäng Slack" now quit the app without the planning model.
See [instant-actions.md](instant-actions.md#closing-an-app).

- **"Close X" means quit.** Closing only the window would leave the app running, which is not what is meant by naming an app.
  Windows and popups stay with the planning model.
- **A tab wins.** With a tab of that name open, "close Reddit" or "close Slack" goes to the planning model, as for "open": quitting
  an app when a tab was meant loses more than one planning call.
- **Only what is certain:** the whole name, one running instance, never Finder. "This app" and "the browser" mean the one in front.
  A Finnish genitive is only read when the name as said is no app's.
- **No key press and no force.** The app is asked to quit where it is, also in the background, so that nothing has to be brought
  to the front and the app can still ask about unsaved work. If it stays open, the Request ends as "Please check".
- **Asked about like a planned cmd+q,** which is not at all, in both Approval modes. Blocked rules judge the app that would be
  closed, not the window in front.
- **The planning model is unchanged:** no new tool, prompt or schema.
- **Not tried on real apps yet,** only with a pretend desktop.

## 88. Checkboxes that change their name after a press

2026-12-30. Gmail, AG Grid and an Ant Design demo kept the same accessibility reference after a checkbox was
ticked and changed its name. Jumpseat could wait about 1.2 s and say it could not verify the change. A group of
checkboxes could stop after the first press.

- After input, ask the held reference first, starting at about 60 ms. Some controls briefly report the requested
  state before refusing it. The reference read and fallback by name share about 1.2 s. Each checkbox gets one press.
- The role, native ID, window, page address and spot within 12 points must still agree. A web control must also
  report the Current window because a background tab can still answer reads. Native controls can omit that attribute.
- For a changed name, take a full read and find the checkbox by reference. Its state must agree and every other
  checkbox found by reference in both reads must have kept its name. At least one such checkbox is required. This
  caught a reused reference that went from “Task three” to the already ticked “Task four”. If the original name was
  unique, seeing it on another checkbox is also reason to leave the result unverified.
- Names still decide before a click. A reference can stay the same when “Archive” becomes “Delete all”.
- A checkbox that turns itself back off after verification can still go unnoticed.

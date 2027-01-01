# Decisions

Newest at the bottom. Each entry: what was decided, why, and what would change it.
Measurements are from a MacBook Pro M3 Pro (18-core GPU, 18 GB) on 2026-12-22 unless noted.
What is still open is in [later.md](later.md). Entries keep their numbers, as other pages refer to them.
A missing number is an entry that was replaced or no longer mattered; git history has it.

## 3. Accessibility list first, screenshots only when needed
Reading elements from the OS gives exact positions and also has text that is out of view. Sight is the fallback for what the OS doesn't list, and
a cloud model can ask to see the window once (`inspect_screen`), for pictures, charts and colors.

Screenshots alone were tried twice:

- **2026-12-23, Flash-Lite:** the same requests right as with the list, in twice the time. A decision took 0.87 s from the list and 1.81 s from a picture.
- **2026-12-30, gpt-6.1-terra:** a follow-up question on an open page took 6 Decisions and 24 s, against 1 Decision and 2 s with the list, at the same
  price. The user decided: no screenshot mode, also not as a setting.

## 5. llama.cpp as the runtime
One HTTP API on macOS (Metal) and Windows (CUDA, Vulkan), with image input and grammars. MLX may be
faster but is Mac-only. Pinned to build b13584. `--cache-ram` is lowered from its 8 GB default,
which would be dangerous on this machine.

## 7. Safety is plain code outside the model
The model reads whatever is on screen, so text on screen can try to steer it. A prompt asking it to
ignore that is not a defence. A policy it cannot influence checks every action.

## 15. The rebuild
2026-12-22, decided with the user. Words: [GLOSSARY.md](../GLOSSARY.md). How it works now: [agent.md](agent.md).

- **The Current window comes first.** "Open X" looks there, then at open tabs and apps, then installed apps, then a website. A similar app is
  never used instead ("Gmail" is not Mail).
- **No translating first.** The model gets the user's own words and the Screen list, and picks one Action at a time. It looks at the screen again
  after each one.
- **Unsure which one is meant:** take the likeliest, if that is easy to undo. Ask if it leads to a serious Action.
- **Two Approval modes.** "Approve some" asks before serious Actions, "Approve nothing" never asks. Passwords, permission pop-ups, security settings
  and Terminal stay Blocked in both, because text on a page could mislead the model with nobody checking. The choice is saved;
  `jumpseat do` always starts in "Approve some".
- **Mouse and keyboard pause** a Request. Esc stops it.

## 18. No rules for single sites
2026-12-22. No rules for single sites or phrases to make a Request come out right, and no tuning on the user's 24 requests or on
whatever they try next. Features that name something on purpose are the exception: searching with Google when the user asks for it
(`search_web`), the phrases of [Instant Actions](instant-actions.md), and lists of names for sites and apps.

This also holds when a rule would help: with YouTube in front, "open settings and change the appearance to dark mode" uses YouTube's own
settings. A line in the prompt fixed it, and was left out.

## 20. The cloud model is the default, a local one stays possible
2026-12-22, after the same tasks with Gemini 3.5 Flash-Lite and Holo (right / median seconds):

| | Flash-Lite | Holo |
|---|---|---|
| Made-up pages, 43 | 43 / 3.8 | 41 / 5.3 |
| Real websites, signed out, 14 | 14 / 8.6 | 12 / 13.0 |
| Discord and System Settings, 7 | 7 / 8.0 | 7 / 6.1 |

**"I'm not a robot" boxes may be clicked,** like anything else, because the user is the one asking. A block for them was added and removed again the
same day. Our own tests on real sites don't click them.

## 21. The cloud model is the default: first slice
2026-12-22. Settings, the key and one client for cloud and local. Details: [contracts.md](contracts.md#the-key-of-the-cloud-service).

- **The key is stored per service.** Changing the address can't send Google's key to someone else; the new service asks for its own.
- **Only `https`**, except to this Mac. Redirects are not followed, as the key would go along.
- **Known weakness:** macOS ties a key to the Python that runs Jumpseat, not to Jumpseat. Any script run by the same Python can read it without asking.
  Other programs, `security` among them, need the user's password. Only an app of our own, signed with a paid Apple certificate, would do better.
- **After Python changes, the keys have to be entered again.** They can't be read any more, and macOS would ask for the user's password for each.
  Such a key is deleted and saved anew: changing it works without asking, but then neither Python can read it (tried on macOS 27.3).
- **A mistake in the settings file stops the start** and names the line, because a setting that silently does nothing is worse than none.

## 23. Blocked apps, sites and tabs
2026-12-22. How it works, and what is still sent of a Blocked site: [agent.md](agent.md).

- **The model isn't told what was blocked**, only that something was. A name on the list already says which bank the user has.
  The user is told the entry and the file.
- **A page whose address can't be read is blocked, if sites are listed** (agreed with the user, unless it gives constant false alarms). It gets 5 s
  first. A browser window without any page, such as Safari's Settings, counts as unreadable too: it can't be told from a page that is still loading.
- **An app is compared by all its names.** Visual Studio Code calls itself "Code" and is called something else in the Dock.
- **Tabs are hidden in one place**, right after the screen is read. Everything else is made from that, so nothing can forget it.
- **The tab in front and the window's title are hidden too** when the name matches. A tab gets its title before its address can be read, so the title
  alone could tell.
- **Names under 5 letters must be there as written**, or `ing` would hide "Symphony in G major". For Google, Microsoft and the like a part
  before the name must match too, or blocking `mail.google.com` would hide every Google search.
- **A picture is only sent when the tabs are where they were** when the model chose. They are painted over in it.

**Not covered:** a site shown by a translation or archive service under that service's address, menus that list tabs, suggestions under the address
field, Safari's sidebar, and browsers that don't mark their tabs as tabs.

## 30. Answers are shown, and the last request is remembered
2026-12-22. How it works now: "Answers" and "Earlier Requests" in [agent.md](agent.md). How much a cloud model remembers was changed in entry 72.

- **The model's words are shown only as an answer to a question, or to say that no Action is needed.** What was done is told by code,
  because a model also claims things it didn't do. A cloud model has `answer` for the first and `finish` for the second, which it gets
  only once an Action has run. So `answer` also says that what was asked for is already in place, if the Screen list shows it. Holo has
  one tool, and says which it is in `asked_to_know`.
- **Memory is tied to the service and the Blocked list it was made with.** So nothing said to the local model goes to the cloud later.
- **A Request that names something Blocked is not remembered.** A stopped, denied or failed one is: that is when "the other one" is said.

## 43. Doubting a click by sight
2026-12-24. Sight always points at something, also when what it looks for isn't in view. A click by sight on something else than the text it looked for is
"Please check" (`missed_words` in `loop.py`). Later steps don't take the doubt back, because telling whether they put it right wasn't simple.

**Tried and left out: asking the model whether it is done.** In replays it said "true" to every result, also the wrong ones. A separate call to check the
work would have caught 2 of 8 false "done".

**Open:** an advert over a page, or a wrong thing picked by its number, still looks like success to code.

## 44. Closing several tabs in one go
2026-12-24. How it works: [agent.md](agent.md).

- **One Action for several things** (`click_all`, `close_tabs`). Code does them one by one, finds each again, stops at a dialog or any doubt, and tells
  what it saw.
- **No question before closing several tabs.** The user's choice.
- **The tab in front is closed with cmd+w,** decided by code. Only when one tab is selected, as it would close all that are.
- **Tabs are compared loosely, everything else exactly.** A list that reuses its rows got the wrong mail when numbers were left out: "Order 1002" was
  taken for 1003.
- **Cloud only.** Not tried with Holo.

**A background tab's website can't be read** from accessibility, so the model goes by names. That is why "all but Reddit" is unreliable (3 to 8 of 10): a
thread's tab may only say "r/…". AppleScript could tell, but needs a new permission.

## 48. Scrolling to a place, and saying where it is
2026-12-25. How it works: [agent.md](agent.md). Research: [research/scrolling.md](research/scrolling.md).

- **Two tools,** by an amount and to a percentage. One text field for both ("50%", "+1") broke 9 of 16 answers, two tools none of 17.
- **The model is told the screens left, not the length.** "4 screens long" made "half way" into "2 screens".
- **Never a guess.** Code moves, reads the position again and says the truth. With no certain position there is no line.
- **Pages are mostly moved by their texts, not the wheel,** as Chrome tells no scroll bar or page height. Native windows go by their scroll bar.
- **"To the bottom" waits about 1 s on every page,** in case more loads. No sign tells a feed beforehand, and a shorter wait missed some. It stops after
  5 moves or 10 s, as some feeds never end.
- **Holo keeps `scroll` up and down.** With the new tools and line, "open the latest mail" went from 7 of 7 right to 0 of 4.

## 49. Called Jumpseat, not OpenSkydive
2026-12-25. Several public projects were already called OpenSkydive. The user chose Jumpseat, after the spare seat for crew: you ride along
while it works. Trademarks, domains and the App Store were not checked.

**No code moves data from the old places**, as the only user's data was copied by hand. The old name stays only in links to other projects
and in the paths of research files outside the repo.

## 52. OpenAI Fast mode is sent as `"priority"`
2026-12-26. OpenAI's endpoint for ChatGPT plans refuses `service_tier = "fast"` with HTTP 400 and accepts `"priority"`, which also works with an API key.
So `tier = "fast"` written by hand becomes `"priority"` when saved.

**Switching between ChatGPT sign-in and an API key turns Fast mode off,** so that using up a plan's limit never silently becomes double the API price.

## 54. The Speech model can be chosen
2026-12-27. The first one, Parakeet Unified 0.6B, only understands English. The list: [cloud-and-local.md](cloud-and-local.md#speech-models).

- **A fixed list, one file per model.** The pinned transcribe-cpp has to be able to run each one. It is the same package on Windows.
- **A Hugging Face download runs in a process of its own**, for a local model too, because the library can't stop a single transfer.
- **Cloud Speech uses Gemini Transcribe 1 in `VERBATIM` mode, not `SMART`.** `SMART` takes "Delete everything" for spoken editing and returns nothing.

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
2026-12-27. On Reddit, "open the second post" opened the linked article, because the photo's link repeats the post's title. With addresses in the list,
the failing requests went from 3 of 16 right to 16 of 16. For cloud models only.

- **Addresses are shown without login, query and fragment,** and come on top of the list's limit, so they push nothing out. The full one stays on the Mac.
- **Links and buttons without a name are listed.** Without them the upvote arrow of Hacker News was never found: 0 of 10, then 10 of 10.
- **They are not asked about for having no name.** The user's choice. Only the model's guess says what such a control does, so a wrong guess can click
  without a question.

## 60. A tool for scrolling to a named place
2026-12-28, for cloud models. See [agent.md](agent.md#scrolling-to-a-named-place) and the [benchmark](research/planner-scrolling.md).

Asked to scroll to a named place, a model guessed a distance and was told it had got there: the heading was in view in 23 of 54 trials.

- **A tool, not only instructions.** Instructions to answer with a mark did as well (50 of 54), but they leave a box on the page, end the Request and leave no
  second try.
- **Done only when it is seen in view.** The model's word doesn't count before that.
- **The same words in two places are not matched.** The model is told to give a text that is there once.
- **A check keeps another heading from standing in for a missing name.**
- **`highlight` is drawn when the Request ends**, not when the scroll does: an earlier box could be left where the text no longer is.

## 63. Two sets of rules, for cloud models and for Holo
2026-12-29. See the [benchmark](research/planner-action-splits.md#phase-3-new-names-and-one-set-of-cloud-rules).

- **The cloud prompt is its own text.** It was Holo's rules with replacements and additions, so some choices were told twice and differently.
- **Holo keeps its names, prompt and schema** to the letter, as it was measured with them. A test holds the prompt to its hash.
- **The old tool names are still understood** from a cloud model, because a service may ignore the schema.

**Trade-offs.** A change for Holo no longer reaches cloud models. Tools with nothing to work on are left out, so the schema differs between
screens, which a service that caches schemas may notice.

## 66. Tool names that Google holds an answer to

2026-12-29. Gemini often said the right thing and gave the number of something else: "Click the Hide Member List button", with
the number of the search field. The number always belonged to a field, list, checkbox or slider.

- **The cause was the schema.** Each tool's form fixes its name with `const`, which Google's service doesn't seem to enforce. An
  answer could say `click` and go on in the form of `type_in_field`, where only the numbers of fields are allowed. On saved
  windows, all 20 such answers were wrong, and 233 of 234 answers in the right form were right.
- **Cloud services now get an `enum` with one value instead.** OpenAI, OpenRouter and Cerebras already did. Holo's server gets
  the same schema as before.
- **On the six windows with most of these misses,** three times each: 76 of 81 before, 81 of 81 after. On all 96 Requests no
  number was wrong any more.

**Trade-offs.** None known. Google accepted it for all saved windows, also the largest.

## 67. Reading more of a long page only when asked
2026-12-29. See [agent.md](agent.md#actions).

- **Why not a higher limit:** the list is sent again at every step. "Click upvote" shouldn't pay for a whole comment thread.
- **Why not screenshots:** one long page was about 7,800 tokens as text and 22,500 as screenshots, with a scroll and a decision for each.
- **What was read is kept until the Request ends.** With one decision only, the model went back and forth between two pages it had to compare.
- **It is kept in the history, where it was read,** so that the start of the prompt stays the same for the service's cache. Without numbers, as old ones no
  longer point at anything.

**Trade-offs.** Two long pages add up to 60,000 characters to every later Decision.

## 68. The Plain list is the default

Decided by the user on 2026-12-29, after comparing it with the Grouped list and trying it by hand. Since 2026-12-31 it is the only
[Screen list](screen-list.md) and has no name of its own: the Grouped list, which joined what belongs together into items, was removed.

- **For every planning model,** cloud and Holo.
- **No switch.** `screen_list` in an old `config.toml` is ignored.

**Trade-offs.** On long pages it is about twice as long as the Grouped list was, so Holo is slower there.

## 72. Memory: Notes and earlier Requests
2026-12-30, for cloud models. How it works: [agent.md](agent.md#earlier-requests-memorypy). What was tried: [request-notes.md](research/request-notes.md).

- **A Note with every Decision, not a separate question.** It costs no extra call, and is there also when a Request is stopped.
- **The last Note goes along to later Requests, not a summary.** A summary said what was done instead of what was found: a follow-up question needed
  another look at the page 6 of 6 times with it, and was answered at once 5 of 6 times without it.
- **Old values are written by code** (`" from …"`), so that "change it back" doesn't rest on the model having written them down. Never for text or
  password fields, and not when uncertain.
- **"Again" is kept apart:** only the very last Request, for `remember_seconds`. An old Action isn't repeated by surprise.
- **`remember_seconds` doesn't decide what a cloud model gets.** Settings files have it written out as 120, so using it would have left everyone at 2 minutes.
- **Holo's messages are the same as before,** as it was measured with them.

## 80. Click opens links too
2026-12-30. Cloud models had two tools for the same press, `click` and `open_link`, and chose differently for the same thing. `open_link` also waited for
the link's own address, so a redirect ran out of time: 26 of 52 uses in real logs.

- **One tool.** Code looks at whether it is a link. An `open_link` from a model is read as `click`.
- **Another address is evidence enough.** It doesn't have to match the link's. A page that changes its own address just then counts too. That is
  accepted.
- **Holo** keeps its prompt, schema and clicks.

## 85. Return allows, Esc says no
2026-12-30, decided by the user. See [ui.md](ui.md#questions).

- **The panel does not take the keyboard.** The app being controlled would lose it, and an open menu could close before the approved click. Instead a
  second event tap takes the Return before the app gets it, only while a question is open ([macos.md](macos.md#the-two-event-taps)).
- **What is left:** a single Return meant for another app, after a second without typing, allows.

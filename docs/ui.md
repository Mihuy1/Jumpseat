# Voice, panel and command line

How the part the user touches works. The rest is in [architecture.md](architecture.md).

![Every state of the panel, dark](images/panel-dark.png)

## What the user can do

| Do this | Result |
|---|---|
| Hold right Option, speak, let go | The request runs |
| Hold right Option during a task | The task stops, the new request is recorded |
| Tap right Option twice, or choose “Type a request” in the menu | A text field opens |
| Ask for one scroll, tab, website or browser step, or to open or close an app | An [Instant Action](instant-actions.md): a yellow lightning bolt, no planning model |
| Click the wave in the menu bar | Type, stop, try again, recent requests, approval mode, settings, open logs folder, quit |
| Press `⌘,` or choose “Settings…” in the menu | Opens the Settings window |
| Press Esc, or choose Stop in the menu, during a task | The task stops, also in the middle of the model's answer |
| Press Esc while speech is turned into text | It is thrown away |
| Move the mouse or type during a task | It pauses, and goes on after 2 s without input |
| Choose “Approve some” / “Approve nothing” in the menu | Switches what is asked about first, also for the running task |
| Press Esc, or choose Stop in the menu, while a request waits | The request is cancelled |
| Click Allow or Don’t allow | Answers a question |
| Press Return or keypad Enter during a question | Allows it, also while another app has the keyboard |
| Press Esc during a question | The task stops, which means no |
| Tap right Option twice during a question | Moves the keyboard to the question, on Don’t allow. Return still allows, Space presses the focused button |
| Click the x beside a drawing, or press Esc | The drawing goes away |
| Click the x of the panel, or press Esc | What it says goes away |
| Drag the panel | It stays there, also after a restart |

## Voice

`voice/mic.py` records while the key is held, at 16 kHz or at the device's own rate followed by a
conversion. `voice/vad.py` (Silero) cuts everything before the first and after the last speech.
`voice/speech.py` uses the selected Speech model to turn the rest into text. The final full stop is removed, because it would
otherwise be typed into fields.

Set `[speech].model` in `config.toml` to an ID from the [local catalog](../src/jumpseat/voice/catalog.py).
For example, set `model = "parakeet-ultra"` for a Speech model that covers 25 European languages.
Set `languages = ["fi"]` to give the Speech model a Finnish hint where supported.
With multiple languages selected, the Speech model detects the spoken language where supported.
Omit `languages` to use the Mac's preferred languages and enabled keyboards.

When Jumpseat needs to download a local Speech model, the floating panel shows its progress.
You can type Requests while the download runs. If the download fails or is cancelled, use **Retry Speech model**
in the panel, or download the active Speech model again in **Settings → Speech**: voice turns on when it is done.
That tab shows the app's download with **Cancel**, and **Apply** hands a download started there to the app, so a file
is never fetched twice. Choosing another Speech model cancels the download of the previous one.
**Apply** in Settings waits for any current recording and transcription to finish
before releasing the previous Speech model from memory and preparing the new one.

- The microphone runs in a process of its own (`voice/mic_helper.py`, started by `voice/mic_process.py`), because
  turning it off can hang for good. After 1 s without an answer that process is replaced. What was said is kept.
- If nobody spoke, the trimmed clip is empty and the Speech model has nothing to process.
- A press shorter than 0.25 s is a tap, not speech.
- Recording ends by itself after 60 s. Longer files given to `jumpseat listen` are cut in pauses.
- The microphone opens when the key goes down, not before. The first syllable can be lost if a device
  is slow to open.
- ggml prints to stderr while the library is being imported, before its log callback can be set. Only
  that moment is muted.
- Metal aborts the process at exit if a model is still loaded, so `voice/native.py` closes them first.

### Measurements

MacBook Pro M3 Pro, 2026-12-22, while other work was running, with synthetic audio (`say`). It has since been used with a
real voice too, but accuracy with one hasn't been measured. All with Parakeet Unified 0.6B, the default Speech model.

| | |
|---|---|
| Load the Speech model, file already in the disk cache | 0.15 s |
| Trim silence from a clip of 0.7 to 6.5 s | 1 to 10 ms |
| Turn a trimmed command of 0.7 to 4.8 s into text | 26 to 58 ms |
| The very first command of 3.4 s | 230 ms |
| 166 s of speech | 1.6 s |
| Three voices saying eight short commands | 23 of 24 right ("Cancel that" became "Cancelled at") |
| Silence, and white noise at two levels | no text, as it should be |

## Panel

It is always on the screen, top centre under the menu bar of the display with the mouse unless it was dragged elsewhere. `PanelState.small`
and `lingers` decide what it shows and for how long. After that it shows “Ready” again:

| When | Shows | Goes away |
|---|---|---|
| Nothing to do | one line: “Ready” and “Hold right Option”, or that voice is loading or off | stays |
| Right Option is held | a small sound wave | when the key is let go |
| Working, or getting ready again | a small turning circle; two bars while paused | when it is done |
| Looking at a new Request | a still ring, “One moment” | at once, when it turns out what to do |
| An Instant Action | a yellow lightning bolt, without the thinking animation | like Done |
| Done without an answer, or stopped | a small tick or square | after 1.2 s |
| An answer | the text, as wide as it needs | after 3 s + 1 s per 14 characters, at least 6 s |
| Failed, or please check | why, or what to check, and the answer if there is one | after twice that, at least 10 s |
| Approval | the question | when answered, or after its time, which means no |
| A question of the model, a missing permission, a failed start | the text | with its x, Esc or a new request |
| The app was started | “Getting ready”, then “Ready” | when it is ready; “Ready” stays |

A text stays while the mouse is over it, and up to 1 s longer. It doesn't wait for the drawing it came with.

`ui/menu.py` is the menu: under an icon in the menu bar and behind the three dots of the panel. If other icons push it behind the
notch, tap right Option twice and use the three dots. Its **Recent requests** section lists up to 5 completed, non-concealed Requests read from
the run logs by `ui/history.py`; hovering one shows its short actions, why it wasn't done if it wasn't, and any answer as sanitized
plain text, along with **Copy answer** (when an answer exists), **Run again…** (opens the typing field pre-filled without sending), and **Open log**. **Open logs folder**
opens `~/Library/Application Support/Jumpseat/runs` (or `JUMPSEAT_RUNS` if set).

An [Instant Action](instant-actions.md) is marked with the bolt and "Instant Action" in Recent requests too. The Assistant
pointer pauses 0.05 s before it, not 0.25 s.

| ![The panel during an Instant Action](images/panel-instant-light.png) | ![The same in dark mode](images/panel-instant-dark.png) |
|---|---|

`ui/state.py` holds everything the panel shows as a plain value, with functions that turn one state
into the next. It knows nothing about Qt. `ui/panel.py` draws a state. `ui/controller.py` decides which
state comes next.

The panel must not take the keyboard from the app being controlled: the agent's keys would land in the
panel. So it is a non-activating macOS panel that refuses the keyboard, also while it asks a question:
menus and popovers of the app would close. The exceptions are the text field
and a question the user moved to with the keyboard. When either closes, the keyboard goes back before the
agent continues. `ui/native.py` has the window flags.

Before each action the Assistant pointer (`ui/pointer.py`) spawns at the first target (or glides smoothly from its last
spot inside the 0.25 s pause) and plays an animation for the action (`click`, `double_click`, `type`, `scroll`,
or `slide`). It stays parked between actions, dims during a Pause or confirmation question, lingers briefly (~1.8 s)
after a finished request before fading out, and fades out immediately on Stop. If the panel covers the target it jumps
to another place first, the bottom last, because a click there would otherwise hit the panel. It returns when the task
ends.

The Action waits until the UI has started the pointer and moved the panel, runs its target recheck while the 0.25 s pause
(0.05 s for Instant Actions and follow-up items in a group) elapses, and waits out only the remainder before sending input. A panel that is on its way elsewhere
moves at once if any part of its way crosses the target. A question about a checkbox or a dropdown is asked before the
pointer and the panel move, so that its card can't cover the target afterwards. If the UI doesn't answer within 3 s, the
Request ends, nothing more is done, and the panel says why. Stop and Pause don't wait for the UI.

Two things about macOS windows that `native.float_above` has to set right, both measured on 2026-12-23:

- Qt makes every window resizable, also without a frame. macOS keeps clicks near the edge of such a window for resizing.
- The style that keeps our app in the back doesn't reach the window server when it is set after the window was made. A private
  method, `_setPreventsActivation:`, tells it. If a later macOS doesn't have it, our app is forbidden to come to the front at all
  (activation policy "prohibited") except while Settings or Onboarding is open. Measured with real clicks on macOS 27.3: both ways the
  Current window keeps the focus and the panel's buttons and text field work. Without either, every click took the focus.

And one that `native.take_keyboard` has to, measured on 2026-12-24: a window shown while it refuses the keyboard has no view that gets
the keys. Making it the key window is not enough. The field looks focused, but the keys stop at the window until the user clicks
it. So Qt's view is made the first responder too.

### Drawings

`ui/pen.py` paints clean, smooth marks (with sharp-cornered boxes) and `ui/drawing.py` puts them on the screen, after the request has ended: one window per
display that lets every click through, and a small one for the x that never takes the focus. Both are under the panel, which moves to
where it covers the least of the marks, their labels and the x.

| Goes away when | Noticed by |
|---|---|
| another window is in front, the window moves, or its title changes (digits don't count) | a look four times a second |
| a marked thing moves, disappears or says something else | the same look, at those things only |
| the user scrolls in the window (our own scrolling doesn't count) | macOS tells |
| Esc, the x, a new request, or 5 minutes | |
| a look fails in a way nobody expected | the same look, at once; logged as a warning |

A look takes 1 to 3 ms (measured in a test browser) and has to say the same twice in a row. A single failed reading of the screen
changes nothing. Without a drawing nothing is looked at. Not
noticed: something that appears over the marks without moving them, and a changed picture.

### Questions

Timeout, stop, quit and Esc all mean no. As in a macOS alert, Allow is the default button: filled, marked
“↩”, and pressed with Return or keypad Enter. Don’t allow is marked “Esc”. A line below the question runs out
with the time. The question is shown as plain text with invisible and
direction-changing characters removed, because it can quote a web page.

The panel doesn't have the keyboard for this. While a question is open, the input watcher takes the Return
before the app in front gets it ([macos.md](macos.md#the-two-event-taps)). It counts only

- from 0.6 s after the question appeared (Allow is locked that long for clicks too),
- with no Command, Shift, Option or Control, and not as the repeat of a held key,
- when no other key went to an app in the last second, also before the question. Someone who types
  somewhere else doesn't answer by ending a line.

Any other Return goes to the app as usual. One that counts is kept from it, with its repeats while the key
is held. A Return pressed for one question never answers the next. A single Return pressed for another
app, after a second without typing, does allow.

After tapping right Option twice the panel has the keyboard, on Don’t allow. Return then allows whichever
button is focused, and Space presses the focused one. If the watcher couldn't make its second tap, clicking
and this way still work. `jumpseat do` asks for the word `yes`, as before.

A microphone or speech problem leaves the question alone. Holding right Option replaces the task only once
the key was held for 0.25 s and the microphone has opened; until then the question stays, and letting go
changes nothing. The problem itself goes to the log. Tapping never needs a microphone.

### Answers

The panel never lists the Actions of a Request; open **••• → Recent requests** for them. The answer to a question of the user is
shown as it is, with no "Answer:" in front, and after a task that is done nothing stands beside it. "Please check" and
"Couldn’t do it" say why, or what to check, above the answer. So does a blocked Current window that the model answered without
seeing. When there is nothing more to say than that the result is unsure, the answer stands alone, and without an answer the panel
says "I’m not sure it worked." The request isn't repeated. The panel widens if both texts together would be too tall.
An answer can take 680 characters. In the terminal `jumpseat do` prints the Actions and the reason together, as a log, and the
answer on a line of its own.

### Taking over

`ui/takeover.py` decides what touching the mouse or keyboard means. Esc stops. Anything else pauses, except in the first
0.7 s of a task (the Return that sent it), while a question is open (the way to the button), and in the 1.2 s after an
answer or a use of the switch. The panel shows two bars at once, also while the model is still thinking.

### Approval switch

It is in both the menu (with a tick at the active mode) and **Settings → Permissions** (`approve = "some"` or
`"nothing"` in `config.toml`). Changing it in either place updates the other live, applies to the running task, and is
saved for the next start. Using it from the menu during a task also ends the pause that the way to the menu caused.
[agent.md](agent.md) says what each mode asks.

### A request that waits

A missing key or a mistake in the settings is shown under “Couldn’t start”. Choose **Settings** to
correct it and **Retry** to read both again. The keyboard button still opens a typed Request.
Jumpseat needs valid settings to enforce Blocked rules. In the terminal, `jumpseat do` starts the input
watcher, waits for `--wait` if given, then tries an Instant Action before starting the planning model.

A Request that is an [Instant Action](instant-actions.md) doesn't wait for the model, and runs also when the model couldn't
start. It needs the input watcher, so that Esc works. A Request that does need the planning model is then queued as below,
or says: "That needs the planning model, which isn’t available, so nothing was done."

A new request waits while the local model loads, or while the previous task is still stopping. Stop is in the menu all
that time, and Stop or Esc cancels it. Moving the mouse or typing doesn't, in both cases: the request hasn't
touched anything yet, and people keep working while something loads. A newer request replaces it, as soon as
the key is let go after speaking. It doesn't start while the user is speaking. A tap, or right Option plus a
letter, leaves it waiting.

The input watcher starts before the model server, if there is one, so that Esc works during loading. If Accessibility is
missing, starting therefore fails before the model is downloaded.

### Look

System font, one accent colour, light and dark follow the system. Each state has its own shape as well as
its text, so colour carries nothing alone. The panel changes size in 170 ms, or at once when Reduce motion
is on. `uv run python tests/ui/render.py` draws every state into `docs/images`; look at them after a change.

## Onboarding and Settings

Unlike the floating panel, Onboarding (`ui/onboarding.py`) and Settings (`ui/settings_window.py`) are normal
interactive windows that take keyboard focus (`native.show_interactive`). While one is visible the app becomes a
regular macOS app; closing the last one puts it in the background again (`native.leave_interactive`). Both
support `⌘W` to close and `Esc` to cancel an active browser sign-in wait, inline key edit, or a download of a local model or Speech model.
All external side effects (Keychain, connection tests, browser OAuth, local downloads, system checks, Speech model downloads, and
System Settings links) go through `ui/setup_actions.py`.

### First-run Onboarding

- When `config.toml` does not exist yet at startup, `app.py` opens Onboarding instead of calling `settings.load()`
  (which would silently write a default file and fail for a missing key). `doctor.check_system()` also skips creating
  `config.toml` when none exists.
- Closing an unfinished first-run Onboarding window quits Jumpseat cleanly without creating `config.toml`.
- When `config.toml` already exists, Onboarding is skipped and Jumpseat starts normally.
- Step 1 (**Model**) compares **Cloud model** (disclosing that Requests, Current window text, and occasional
  screenshots leave the Mac) and **Local model** (on this Mac, ~5 GB disk, 16 GB+ memory), and notes
  that passwords, permission pop-ups, security settings, and Terminal stay Blocked in any Approval mode.
  If `JUMPSEAT_SERVER_URL` is set, both forms warn that the external server receives Request and Current window data.
- Step 2 (**Setup**) reuses `ui/cloud_form.py` (`allow_custom=False, show_advanced=False`) for the four named cloud services
  only (Gemini, OpenAI, OpenRouter, Cerebras — no Custom URL in Onboarding), with API key Keychain controls,
  cancellable browser OAuth (**Sign in with ChatGPT** with live model list and **Sign in with OpenRouter**), tested
  models plus live fetched models for Gemini and Cerebras and **"Other model…"**, and inline **Test connection**; or reuses `ui/local_form.py` for **Holo 3.1 4B** /
  **9B** selection, free disk space, memory and cache checks, and cancellable download with progress bar. **Cancel**
  stops the transfer. Downloading again keeps the files that had finished, and starts the cancelled one over.
  Cloud requires a saved key or sign-in before proceeding. The tray and input watcher start after **Finish setup**.
- Step 3 (**Speech**) uses the same Speech model picker as **Settings → Speech**. Local is selected on first run.
  Jumpseat uses your macOS preferred languages and enabled keyboards to preselect the top recommendation, which
  follows the languages when you edit them until you pick a model yourself. **Next** starts any needed local download while you continue to
  Permissions. The Speech step shows progress and **Cancel** if you stay there or go back. For **Cloud**, use a
  Gemini API key saved in macOS Keychain or save one here, then select **Test connection** below the models to verify the connection before continuing.
  With Cloud Speech, Jumpseat sends spoken audio to Google Gemini to turn it into text.
- Step 4 (**Permissions**) reuses `PermissionsList` from `ui/permissions_tab.py` for **Accessibility** (required),
  **Screen Recording** (recommended), and **Microphone** (optional). It offers **Open System Settings** links,
  **Re-check**, and a usage hint. **Finish setup** saves the model and `[speech]` choices to `config.toml` and opens
  the floating panel. If the Speech model is still downloading, the panel shows its progress and accepts typed Requests.

### Settings window and live reload

- Top toolbar tabs are **Model**, **Speech**, **Blocked**, **Permissions**, and **System**.
- **Model** switches between **Cloud** (`[cloud]`) and **Local (On this Mac)** (`[local]`, `model = "4b"` or `"9b"`).
  It adds **Custom (OpenAI-compatible)…** (Settings only) with `https://`/loopback enforcement, per-host Keychain keys,
  and a trust warning. **Apply** saves the selected model and reloads credentials. Keychain edits are immediate,
  even if setup is dismissed. The forms read and validate the current file before saving to protect Blocked rules.
  Going to another service and back shows the saved model again, and each applied model remembers its thinking level
  (`[cloud.thinking_levels]`) and Fast mode / Speed tier (`[cloud.tiers]`) when switching models, services, or restarting the app. Gemini shows a **Speed tier** toggle (**Standard** /
  **Priority**) and OpenAI shows a **Fast mode** toggle (**Off** / **On**, saved as `tier = "priority"`) when using an
  API key (hidden for Sign in with ChatGPT, where OpenAI ignores `service_tier`). Values written by hand that the form can't show, such as another `tier`, are kept. A `config.toml` that is a
  symlink stays one. `llama-server` is only checked while **Local** is shown.
  When the file is invalid, use **Open config.toml in text editor** to fix the indicated line and **Retry** on the panel.
  When **Cloud** is chosen, a **Memory** card below the form shows **Requests to remember** (0 to 10, default 5)
  and **Forget after** (1 to 60 minutes, default 10). The same limits apply to Requests and Instant Actions, counted apart.
  Setting **Requests to remember** to 0 turns Memory between Requests off. The mouse wheel scrolls the tab and doesn't move them. Both sliders save with **Apply**; when only Memory changed, **Apply** calls
  `Controller.reload_memory()`, so changes take effect from the next Request without reloading the model.
- With **Sign in with ChatGPT**, Settings and Onboarding show the account’s last successful model list
  while checking for changes in the background. The picker updates only when IDs, names, or order change.
  GPT-6 Luna (default), GPT-6.1 Terra, and GPT-6.1 Sol appear first when available. As with Gemini, selecting a model
  under **Untested models** shows a caution about vision and structured output.
  If the check fails, the saved list stays available, and the line under **Model** says why. Before the first successful check,
  Jumpseat shows its tested models. If the sign-in can’t be read from Keychain, the sign-in line says so and why,
  instead of showing you as signed out. The cache next to `config.toml` contains only model IDs and names. Credentials stay in Keychain.
- A **Local model** status that can’t be checked (files or memory) says so, with the type of the error. A download that
  fails for lack of disk space says that, for the local model, its `llama-server` and the Speech model alike.
- **Speech** (`ui/speech_form.py`) lets you choose a Speech model independently of the model that handles Requests.
  **Local** and **Cloud** share one layout: spoken languages, then models as cards. **Local** keeps the current
  model first, followed by **Recommended** and **Other Speech models**.
  Removing the last spoken language restores the languages inferred from macOS.
  Each Local card shows download status, language coverage, download size, approximate
  Speed and Accuracy, and available memory and disk fit. You can download models and remove cached models that
  are inactive. **Cloud** uses Gemini with a saved or newly entered API key. It recommends
  Gemini Transcribe 1 and lists Gemini 3.5 Flash-Lite and **Other model…** for another model ID. **Test connection** is in the
  footer next to **Apply**, as on the **Model** tab, with the result in green or the accent color.
  **Apply** saves `[speech]` and switches Speech models after any active recording and transcription finish.
- **Blocked** (`ui/blocked_tab.py`) lists always-blocked protections alongside user lists (`apps`, `sites`,
  `tab_words`) that validate inline and save immediately, calling `Controller.reload_never()` so rules update live.
- **Permissions** (`ui/permissions_tab.py`) lets you choose the **Approval mode** (**Approve some** or **Approve
  nothing**, saved to `config.toml` and synced live with the menu bar) and shows live macOS permission checks
  (**Accessibility**, **Screen Recording**, **Microphone**), **Re-check**, and System Settings links.
- **System** (`ui/system_tab.py`) shows speech and memory diagnostics, **Re-check**, **Open config.toml in text
  editor**, and **Run setup again…**. Re-entering Onboarding from Settings preserves
  existing settings if closed early and keeps the app running; finishing writes the updated file (preserving `[never]`),
  reloads live, and refreshes Settings.
- `ui/doctor.py` gives each `Check` its state in fields of its own (`ok`, `state`, `free_gb`), and the status badges
  go by those, never by the words of `detail`. If the check itself raises, `doctor.run_checks` logs the error and
  returns a `CheckFailure` in place of the list. **Permissions**, **System**, and step 4 of Onboarding then show
  **Couldn’t check:** with the first line of the error, mark every row **Unknown**, and leave **Re-check** enabled.
- `Controller.reload_model()` reloads settings and swaps or stops the local `ModelServer` without restarting. If a
  Request is running, the reload waits until it finishes. A completed answer stays visible during the swap.

## Threads

| Thread | Does |
|---|---|
| main | Qt, all state |
| `load` / `reload-model` | starts the input watcher if needed, reads settings and credentials or starts the local model server |
| setup workers | connection tests, browser sign-in, model listing, downloads and permission checks report to Qt through signals; a local model downloads in a process of its own |
| `voice` | downloads (in a process of its own, so that it can be cancelled), loads and closes the Speech model, opens and closes the microphone, transcribes; one job at a time |
| `speech-download` | a download started in Onboarding or Settings, or following the app's |
| `agent` | one per task; blocks in `confirm` until there is an answer |
| input watcher | reports keys and mouse; stops or pauses the token itself, so that never waits for the UI; takes the Return that answers a question |
| audio | hands over sound and its level |

Threads talk to the main one through Qt signals only. A new request waits until the previous agent thread
has ended, so two never act at once.

Every request has its own stop token from the moment it is made, and the task takes it over. A stop from the
watcher thread carries the token it was meant for, so one that arrives late can't stop the next task. Progress,
questions and the end of a task need no such mark: they come from one thread, in order, and the next task
starts only after the end was handled.

Quitting, Ctrl-C and `kill` take the same path: stop token, server, watcher, threads. If a thread is still
stuck after 4 s the process leaves anyway, with the server already stopped. A lock file allows one
Jumpseat at a time, the app and `jumpseat do` together.

## Command line

`cli.py` imports nothing heavy until a command runs. `ui/terminal.py` runs one request with the same stop rules; only
the whole word `yes` allows. `ui/doctor.py` shows no window of its own and never downloads. With the cloud model it
reads the key, for which macOS may ask to unlock the Keychain, and makes one tiny call to the service; the local model,
its server and its memory are not checked. `jumpseat key` asks for the key of the cloud service without showing it,
or takes it from a pipe.

## Known limits

- When a task ends with a question, the answer starts a new request. It knows the old one for 2 minutes by default ([agent.md](agent.md)).
- When a long task ended well but some actions were unclear, its message says so, but a task that is done shows only the tick or the answer. The message
  is in the log in `~/Library/Application Support/Jumpseat/runs` (or `JUMPSEAT_RUNS`), and `jumpseat do` prints it.
- While a request to the model is under way, Stop takes effect when it returns. Nothing is clicked or typed
  in between, but "Stopping" can stay for a few seconds.
- A panel that covers a large part of the screen, or a target as large as a whole page, can't be fully cleared: the panel
  goes where it covers the least.
- The first headless/automatic download shows no percentage; downloads started inside Onboarding or Settings show
  progress and can be cancelled.
- `kill -9` on the app leaves the model server running.
- The talk key is fixed.

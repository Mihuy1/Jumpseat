# What works with the cloud model and with the local one

As of 2026-12-27. The goal for later is that both can do the same. Until then this page keeps track of the difference.

**Adding or changing something that only one of them gets? Add it here in the same change**, with where the code decides it and why the
other one doesn't have it.

Cloud: tuned with `gemini-3.5-flash-lite`. Other cloud models get the same features, but are hardly tested. Local supports Holo 3.1 4B (default) and 9B.

Choose Cloud or Local in Onboarding or Settings → Model. Cloud uses a Keychain API key or browser sign-in.
Only Settings offers Custom OpenAI-compatible cloud servers. Local uses `[local].model` (`"4b"` or `"9b"`),
unless a model environment override is set. Both forms show local memory, cache and disk checks and offer
a cancellable download. **Apply** waits for any running Request before changing models. Blocked rules and
recent Requests work with either choice. The Local column assumes the built-in server. Setting
`JUMPSEAT_SERVER_URL` sends data to the chosen server, which can run on a different computer.

## Instant Actions with either choice

Jumpseat checks for [Instant Actions](instant-actions.md) locally before asking either planning model.
A whole Request such as “scroll down three screens” or “scroll to the middle” works with either choice,
even while the planning model is unavailable. The same applies to app switching, browser navigation,
tabs and eligible repeats. The tables below describe Requests that need planning.

An Instant Action sends no screen or Request to the planning service. A later Request can include a summary
of the Action and its outcome for the same service and Blocked rules. Set `remember_seconds` at the top
of `config.toml` to change the default 120 seconds for Holo and for “again”, or use 0 to turn those off. A cloud
model uses `remember_requests` (0 to 10, default 5) as a separate limit for Requests and Instant Actions and
`remember_minutes` (1 to 60, default 10) for both. The **Memory** sliders on **Settings → Model** adjust both limits when
Cloud is chosen. Setting **Requests to remember** to 0 turns Memory between Requests off. Cloud Speech still
receives audio when selected. Typed Requests need no Speech model.

Both models use the [Plain list](screen-list.md#the-plain-list) by default. Both see tab close buttons and
unnamed links and buttons. The base limit is 30,000 characters for cloud models and 12,000 for Holo.

## Only with a cloud model

| Feature | What the local model does instead | Where | Why not local yet |
|---|---|---|---|
| **Double-clicking a named Item** in the Screen list or by sight | Can send a single click | `double_click` in `prompt.py` and `loop.py` | Local tool choice untested |
| **Drawing on the screen**: circle, box, underline, arrow | Can't. It can only answer in words | `draws` in `app.py`, `DRAWING` in `prompt.py` | Not tried |
| **Reading text of a web page that is out of view**, further up, down or folded | Knows only what is in view, and has to scroll | `_decide` in `loop.py` (`obs.column`) | Not tried; makes the prompt longer |
| **Reading long texts of a web page in full**, up to 4000 characters each, 8000 together | Each text is cut after 160 characters | `MORE` in `listing.py` | The same |
| **Asking for more of a long page's text** (`read_page`, decision 67), up to 30,000 characters, and keeping it until the Request ends (decision 73) | Has to scroll | `READ` and `page_text` in `listing.py`, `_read_page` and `_decide` in `loop.py`, `pages.py`, `CLOUD_RULES` in `prompt.py` | Would not fit its context |
| **Being told to open what is `closed`** when what it needs is likely inside (decision 83) | Its list says `open` and `closed` too, but it isn't told what to do with it | `CLOUD_RULES` in `prompt.py` | Its prompt stays as it was measured |
| **Writing a Note with every Decision** (`note`, at most 400 characters, decision 77) | Keeps `thought` (at most 200 characters) and the third-step reminder | `NOTE`, `CLOUD_RULES`, `schema` and `messages` in `prompt.py` | Holo was measured with `thought` |
| **Passing on the last Note to later Requests** (decision 81) | Gets only what code tells | `last_note` in `prompt.py`, `_remember` in `loop.py`, `memory.py` | Holo's messages stay as they were measured |
| **Seeing the host and path of web links** (decision 56), up to 3000 extra characters | Knows only the name | `destination` in `listing.py` | Longer prompt, untested locally |
| **Grouped list only** — up to 32 unnamed links and buttons with their Item or nearby text | Isn't told of them | `_icons` in `macos_tree.py`, set by `include_unnamed` | Longer prompt, untested locally |
| **Checking where a link leads before a click, and taking another address as evidence after it** (decision 80) | Checks this only for links without a name, and judges by what changed on screen | `_blocked`, `_on_link` and `navigated` in `loop.py` | Its clicks stay as they were measured |
| **Scrolling to a named place** such as “the comments”, and marking it when asked (`scroll_to_text`, decisions 59 and 60) | Scrolls up or down and looks again | `TEXT_TOOL`, `NAMED_PLACES`, `HIGHLIGHT` and `schema` in `prompt.py`, `_scroll_to_text` and `_highlighted` in `loop.py` | Needs the text out of view. Instructions of this kind made the local model worse before (decision 48) |
| **Scrolling to a post or title that is only further down** | May pick something else that is in view | `means_further`, `_out_of_view` in `loop.py` | Needs the text out of view |
| **"Please check" when sight missed a text that is out of view** | Only when the text is in view | `missed_words` in `loop.py` | Needs the text out of view |
| **Saying whether to replace or add to text in a field** | Isn't asked; code decides | `existing` in `prompt.py` | Not tried |
| **Clicking several things in one go**, such as closing tabs or archiving mails (decision 44) | One thing per step | `close_tabs` and `click_all` in `schema` and `CLOUD_RULES`, `prompt.py`; `targets` in `special.py`; `several.py` | Not tried |
| **Setting several checkboxes to the same state** (`set_checked_many`) | One thing per step | `set_checked_many` in `special.py`, `prompt.py`, `several.py`, `loop.py` | Not tried |
| **Searching the web directly** (`search_web`) via the browser address bar or Google | Uses `open` or types into a search field | `search_web` in `search.py`, `approval.py`, `prompt.py`, `loop.py` | Local tool choice untested |
| **Clearer tool names** (`click_by_sight`, `inspect_screen`, `type_in_field`, `type_without_field`, `scroll_to_percent`), and tools left out when the Screen list has nothing for them | Keeps `look`, `type`, `type_keys` and `scroll_to` | `schema` and `CLOUD_NAMES` in `prompt.py`, `targets` in `special.py` | Holo was measured with its own names |
| **Separate completion (`finish`) and facts/marks (`answer`)** | Uses `answer` with `asked_to_know` / `asked_to_show` for both | `finish` and `answer` in `prompt.py` and `loop.py` | Holo was trained on `answer` alone |
| **Grouped list only** — seeing the close button of each tab | Closes a tab with cmd+w | `describe` in `listing.py`, `_decide` in `loop.py` | Not tried |
| **Scrolling by an amount, to a place or in a chosen part**, and seeing how far down the main part is (decision 48) | Only `scroll(direction)`, up or down by 0.7 screens in the main part. The check of how far it went is the same | `CLOUD_RULES` and `schema` in `prompt.py`, `_decide` in `loop.py` | Tried 2026-12-25: "open the latest mail" went from 7 of 7 to 0 of 4, with the user's requests still 48 of 48. It chose the right scroll in 18 of 32: half way, top, bottom and three screens yes; a chosen part no, and it went on after a feed said that it has no end. To try again: a shorter wording |
| **Being told not to guess** about what it can't see, and to look further | Isn't told | `CLOUD_RULES` in `prompt.py` | Couldn't be tested |
| **Requesting a screenshot of the Current window** (`inspect_screen`) to inspect images, charts, diagrams, colors or layout | Sees only the Screen list when deciding; `look` only finds a target to click | `schema`, `CLOUD_RULES` and `SCREENSHOT_MARKS` in `prompt.py`, `_decide` and `_perform` in `loop.py` | Not tried |

## Different on purpose

These need no matching.

| | Cloud | Local |
|---|---|---|
| Internet and key | Needed | Not needed after the first download |
| What leaves the Mac | The request, the text of the window, sometimes a picture of it | Nothing goes to a model on the internet |
| Start | Right away | Downloads the model once, then loads it at every start |
| Busy or slow service | Asked again (`client.py`) | Doesn't apply |
| Thinking level | `thinking` in the settings; the second try after a bad answer thinks more | No such setting |

## Speech models

The Speech model turns spoken words into text independently of the model that plans Actions.
Choose one in Onboarding or **Settings → Speech**. Without a choice, `[speech].use = "local"` keeps audio on the Mac
and uses Parakeet Unified 0.6B.

| Local Speech model | `[speech].model` | Languages | Download | Memory, about |
|---|---|---|---|---|
| Parakeet Unified 0.6B | `parakeet-unified-en-0.6b` | English only | 731 MB | 1 GB |
| Parakeet Ultra | `parakeet-ultra` | 25 European | 740 MB | 1 GB |
| Cohere Transcribe 2.0 Nano | `cohere-transcribe-2.0-nano` | 14 | 528 MB | 0.9 GB |
| Cohere Transcribe 2.0 | `cohere-transcribe-2.0` | 14 | 1.7 GB | 2.5 GB |
| Qwen3 0.6B | `qwen3-asr-0.6b` | 30 | 850 MB | 1.4 GB |
| Qwen3 1.7B | `qwen3-asr-1.7b` | 30 | 1.5 GB | 2.3 GB |
| Whisper Large v3 Turbo | `whisper-large-v3-turbo` | 100 | 886 MB | 1.5 GB |
| Moonshine Small | `moonshine-streaming-small` | English only | 199 MB | 0.4 GB |

[`voice/catalog.py`](../src/jumpseat/voice/catalog.py) has the exact languages.

To send spoken audio to Google Gemini for transcription, set this in `config.toml`:

```toml
[speech]
use = "cloud"
model = "gemini-transcribe-1"
# languages = ["en"]
```

Cloud Speech reuses the saved Gemini API key in macOS Keychain and works with any main model.
Save a Gemini key under **Settings → Speech** or **Settings → Model**. The built-in choices are:

| Speech model | `model` | |
|---|---|---|
| Gemini Transcribe 1 | `gemini-transcribe-1` | Recommended. Made for speech, up to 93 languages |
| Gemini 3.5 Flash-Lite | `gemini-3.5-flash-lite` | Costs less |

**Other model…** takes another Gemini model ID that supports recorded audio input and text output, such as `gemini-3.6-flash`.

A model with `transcribe` in its ID gets only the audio, using Google's `VERBATIM` mode so spoken editing Requests such as
"Delete everything" are transcribed instead of swallowed by voice editing. Other Gemini models get the audio with a written
instruction to leave out filler words such as "um" and keep only corrected wording.

Jumpseat uses Silero on the Mac to trim silence before sending a clip to Google. Empty and silent
recordings are dropped locally. Transcribe models get all your languages as hints. For other Gemini models,
one language is a hint, and with several the model detects which one is spoken. Omit `languages` to use your Mac’s language settings.

**Settings → System** checks the silence detector cache and estimated memory. Cloud Speech only
needs the small local silence detector. `jumpseat doctor` also checks the Gemini key and model
connection without sending a recording. `jumpseat listen <file.wav>` uses the same Speech settings.

## The same with both

- Spoken and typed Requests; the Speech model is chosen separately
- Click, type, press keys, scroll, open apps and websites, set sliders
- Finding something on a screenshot when it isn't in the list
- Requests with several steps, answers to questions
- Remembering earlier Requests and Instant Actions. Cloud defaults to 5 of each for 10 minutes each, with limits set in **Settings → Model**. Holo defaults to the last one for 2 minutes.
- Questions before sending, deleting or buying, and the apps and websites it must stay out of
- Opening the post instead of a link inside it, when both are in view

The same feature doesn't mean the same quality: the latest changes were only measured with Flash-Lite. The last comparison of both is
[decision 28](decisions.md).

## Making them equal later

1. Text out of view and long texts first, as two other features need them. Check what the longer prompt does to Holo's speed.
2. Then replace or add, and several things in one go.
3. Drawing last: it has the longest instructions, and a small model may not follow them.

Try each with Holo on the sets in [evals.md](evals.md) before switching it on. Most of it is switched by one check, whether the model has a `host`.

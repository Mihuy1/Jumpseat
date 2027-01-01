# Jumpseat

Say or type what you want done on your Mac, and watch it happen. Jumpseat recognizes common
[Instant Actions](docs/instant-actions.md) on your Mac. For other Requests, a cloud model plans each Action
by default. You can choose a local planning model instead. A separate Speech model turns voice into text.

## Instant Actions

Try “scroll down half a screen”, “Öö, tota, avaa Chrome.”, “mene Redditiin”, “stäng den här fliken” or “quit Spotify”. A lightning bolt marks an
Instant Action in the panel and in Recent requests. Jumpseat checks the whole Request and the Current window
before scrolling, navigating, switching, opening or closing tabs, opening or closing an app, or opening a website. Blocked rules and Approval
mode still apply.

Typed Requests work without a Speech model. Instant Actions also work while the planning model is loading
or unavailable, provided Jumpseat can read its settings and watch for Stop. If a Request needs planning,
Jumpseat waits or explains why it couldn't start. `jumpseat do` starts the planning model only when needed.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/settings-dark.png">
  <img src="docs/images/settings-light.png" width="620" alt="The Speech tab in Jumpseat Settings with Cloud selected and Gemini Transcribe 1 as the current Speech model">
</picture>

**Status: prototype.** It controls the real mouse and keyboard and it makes mistakes. Use it on things you
can undo, and stay at the computer while it works. macOS on Apple silicon only; Windows is planned.

## Quick start

You need [uv](https://docs.astral.sh/uv/) and about 1 GB of disk space, more for the larger Speech models. Starting Jumpseat without an existing
configuration file opens guided setup (**Onboarding**) automatically so you can choose a cloud service (Gemini, OpenAI,
OpenRouter, or Cerebras) or a local model on your Mac (`4b` or `9b`), sign in or save an API key in macOS Keychain,
pick a Speech model for your languages, and check permissions.

```sh
uv sync
uv run jumpseat          # opens Onboarding on first run; later, look for the wave in the menu bar
```

If you prefer the terminal, you can still store a cloud key with `uv run jumpseat key` (for Google's Gemini, a key
comes from [AI Studio](https://aistudio.google.com/apikey)) or use `uv run jumpseat login chatgpt` or `uv run jumpseat login openrouter`
with the matching service settings below.

A local Speech model downloads in the background, and you can type Requests meanwhile. `uv run jumpseat doctor` checks the
permissions and the Speech model. With a cloud model it also tries your key and the model with one tiny call, with nothing
from the screen in it. With Cloud Speech it checks access to the Gemini model without sending audio.

## Settings

`~/.config/jumpseat/config.toml` is the single source of truth for your configuration and never stores API keys or
sign-in tokens. On first launch, **Finish setup** creates the file. Closing setup early quits without creating it.
Terminal commands such as `doctor` and `key` can create the default file before the first launch. Set
`JUMPSEAT_CONFIG` to use another path. Saving from the app replaces the file with a commented template,
so custom comments and formatting are lost. Keychain edits take effect immediately, even if you close setup.

After setup, open **Settings…** (`⌘,` or the wave in the menu bar) to adjust options across five tabs, with live reload
so you do not need to restart Jumpseat:

- **Model**: switch between **Cloud** and **Local (On this Mac)**, manage per-host API keys in
  macOS Keychain, sign in with ChatGPT or OpenRouter in your browser, pick a tested model (or **"Other model…"** with a
  caution note), run **Test connection**, and apply changes with **Apply**. With ChatGPT, GPT-6 Luna, GPT-6.1 Terra, and GPT-6.1 Sol
  appear above **Untested models** when available. If a Request is running when you apply, the
  model swap waits until it finishes. Settings also includes **Custom (OpenAI-compatible)…** (not shown in Onboarding),
  which requires `https://` except on loopback addresses. When **Cloud** is chosen, the **Memory** sliders
  **Requests to remember** (0–10, default 5) and **Forget after** (1–60 minutes, default 10) save with **Apply** and
  take effect from the next Request without reloading the model.
- **Speech**: pick a Speech model, separately from the model above. **Local** recommends one of eight for the
  languages you speak, and shows download size, approximate Speed and Accuracy, and whether it fits your Mac. **Cloud** sends
  what you say to Google Gemini and uses your Gemini API key, with Gemini Transcribe 1 unless you pick another model;
  **Test connection** checks the key. **Apply** switches without a restart, and **Remove** deletes a
  downloaded model you don't use.
- **Blocked**: view always-blocked protections and edit your own blocked apps, websites, and extra tab
  words. Changes validate inline and save immediately.
- **Permissions**: choose the **Approval mode** (**Approve some** or **Approve nothing**, saved in `config.toml` and
  synced live with the menu bar), check live macOS permission status (Accessibility, Screen Recording, Microphone),
  click **Re-check**, and jump straight to System Settings.
- **System**: check Speech model and memory status, click **Re-check**, **Run setup again…** (closing early keeps your
  existing settings and leaves Jumpseat running), or open `config.toml` directly.

If the planning model fails to start, use **Settings**, **Retry** or the keyboard button to type a Request.
A mistake in `config.toml` is reported with its line.

Cloud models and Holo read the Current window as a [Screen list](docs/screen-list.md).

- **Another cloud model or service:** in Settings or `config.toml`, change `model`, `thinking`, or `address` for
  OpenAI (`https://api.openai.com/v1`), OpenRouter (`https://openrouter.ai/api/v1`), Cerebras
  (`https://api.cerebras.ai/v1`), or another OpenAI-compatible service. Choose a model with vision support for
  screenshots. Each host and explicit port has its own Keychain entry. A custom path on a named
  service host uses a separate key. If you previously used the named service’s key there, add it again for that path.
- **Sign in with ChatGPT or OpenRouter:** instead of pasting an API key, sign in through your browser in Onboarding,
  Settings, or from the terminal.
  - For terminal setup with your ChatGPT plan: set `address = "https://api.openai.com/v1"`, `auth = "chatgpt"`, and a supported `model`
    under `[cloud]`, then run `jumpseat login`.
  - For terminal setup with OpenRouter, set `address = "https://openrouter.ai/api/v1"` and `auth = "key"` under `[cloud]` and run
    `jumpseat login openrouter` (stores a key for `openrouter.ai` in the Keychain).
  - Run `jumpseat logout` to remove tokens or the OpenRouter key from the Keychain.
  - After an update of Python, macOS no longer lets Jumpseat read its keys. Enter them, or sign in, again.
    ChatGPT logout also requests remote revocation and keeps the registration for the next sign-in.
- **A model on your Mac:** choose **Local** in Onboarding or Settings, or set `use = "local"` and `[local]` with
  `model = "4b"` (default, ~4 GB download) or `"9b"` (~7 GB download). That needs about 5 GB of disk space (more for
  `9b`) and preferably 16 GB of memory or more. Onboarding and Settings show readiness checks and a cancellable download
  progress bar; after the download no internet connection is needed. `JUMPSEAT_MODEL` and `JUMPSEAT_MODEL_REPO`
  override `[local]`. A custom repository takes precedence and needs both `JUMPSEAT_MODEL_FILE` and
  `JUMPSEAT_MMPROJ_FILE`. The download buttons prepare the named presets. An external
  `JUMPSEAT_SERVER_URL` directs Requests to that server instead of starting one on this Mac.

- **A Speech model by hand:** `[speech]` has `use` (`"local"` or `"cloud"`), `model`, and optionally `languages`, such as
  `["en", "fi"]`. Without `languages`, Jumpseat uses the languages and keyboards set on your Mac. See
  [Speech models](docs/cloud-and-local.md#speech-models).
- **Apps and websites it must stay out of**, such as your bank: list them under `[never]`.

```toml
[never]
apps = ["Discord"]           # the name as in the Dock
sites = ["mybank.example"]   # also covers login.mybank.example
tab_words = ["Netbank"]      # hides tabs with Netbank in the title
```

What they show isn't sent, and nothing is opened, clicked or typed there. Tabs of blocked sites are hidden from the model. A
bookmark, a link or a page that mentions the site is still sent. If a browser doesn't tell the address of its page, that window
is left alone too. An app name that is misspelled blocks nothing, so try it once after adding it.

## What is sent

An Instant Action sends no Request or screen to a planning model. A later planned Request can include a
summary of the Action and its outcome without the original wording.

When cloud planning is needed, the service receives your Request and the Screen list for the Current window. That can include messages and
open tab titles. It may also receive a screenshot of that window. If the service host and Blocked rules still match, it may
receive what you said and what was done in recent Requests, including the model's last Note. It may also
receive what recent Instant Actions did. By default, Jumpseat remembers up to 5 of each, keeping each entry for 10 minutes.
Use the **Memory** sliders on **Settings → Model** to adjust the limits or turn Memory between Requests off. Jumpseat
filters matching Blocked tabs and skips Blocked windows. A password you say in the Request itself is sent.

With a local Speech model, which is the default, voice audio stays on your Mac. With Cloud Speech, each recording goes to
Google Gemini after silence is trimmed on your Mac, also when the model that plans Actions is local.

## Permissions

macOS gives these to the app you start Jumpseat from, such as Terminal. They are in System Settings >
Privacy & Security.

| Permission | Why | Needed |
|---|---|---|
| Accessibility | Read what is on screen, click and type, notice the talk key and Esc | yes |
| Screen & System Audio Recording | Find things that apps don't describe, look at pictures and charts | for some apps |
| Microphone | Hear you; macOS asks the first time you talk | only for voice |
| Automation | Tell when Chrome and similar browsers are waiting for a website to answer. macOS may ask after a Request finishes. | no |

An app with these permissions passes them on to everything started from it. Consider a separate terminal app
for Jumpseat.

## Use it

- **Talk:** hold the right Option key, speak, let go.
- **Type:** tap right Option twice, or choose it in the menu.
- **Stop:** press Esc.
- **Answer a question:** press Return to allow it, or Esc to say no and stop. Clicking works too.
- **Menu** — click the wave in the menu bar or the three dots on the panel. Hover over one of the five most
  recent Requests to see its Actions and answer. Choose **Copy answer**, **Open log** or **Run again…**.
  Run again opens the Request for editing. Press Return to send it. The menu also includes **Settings…**,
  **Open logs folder** and **Quit Jumpseat**.
- **Ask:** "What's this mail about?" is answered at the top of the screen. Answers come from the model and can be wrong.
- **Open an app:** “Open Apple Podcasts” and “Open Podcasts” both work for Apple's Podcasts app.
- **Double-click:** with a cloud model, try “Double-click Podcasts in Finder.” Jumpseat checks the
  named item before clicking. Selecting the item alone does not confirm that it opened.
- **Search [Spotlight](docs/spotlight.md):** try “Search Spotlight for Microsoft Edge.” Jumpseat verifies
  the focused search field before typing and reads the query back to confirm it. You choose and open any result.
  If Jumpseat cannot verify the field or the query, it reports the Request as unverified.
- **Go to a place:** with a cloud model, “scroll to the comments” brings that part of a page into view. “Show me the
  comments”, “where is…” or “highlight the comments” also puts a box on it, once the Request is done.
- After a verified Action, try “again” or, after scrolling by a distance, “a little more” in the same window and page.
  This only works right after that Request. Set `remember_seconds = 120` at the top of `config.toml` to change for how
  long, from 0 (off) to 3600 seconds. With a local model it is also how long the last Request is remembered.
- **Refer back:** with a cloud model, “change it back” or “no, the other one” can mean any of the last 5 Requests, for 10
  minutes each by default. “Open that tab I closed again” can refer to any of the last 5 Instant Actions for the same time.
  The **Memory** sliders on **Settings → Model** (or `remember_requests` and `remember_minutes` in `config.toml`) set both limits.
  Set **Requests to remember** to 0 to turn Memory between Requests off. “Again” still works. A local model knows only the very last one.
- **Longer tasks:** filling in a form or playing a word game may take up to 40 actions. It stops by itself when it gets nowhere.
- **Sliders:** "volume to 75 percent" or "a bit louder" works where an app describes its sliders to macOS.
- **Pause:** use the mouse or keyboard. It goes on 2 seconds after you stop.
- **Approve some / Approve nothing:** in the menu bar or **Settings → Permissions**. Your choice is saved in `config.toml`
  (rewriting custom comments, like other Settings edits) and synced live. From the terminal, `jumpseat do` still defaults
  to `--approve some`.

From a terminal:

```sh
uv run jumpseat do "open Safari"
uv run jumpseat do "click Save" --wait 3    # three seconds to switch to the right app
uv run jumpseat do "send it" --approve nothing  # never asks
uv run jumpseat --dry-run do "open Safari"  # shows the first thing it would do
uv run jumpseat key                         # stores or replaces the key of the cloud service
uv run jumpseat login                       # signs in with ChatGPT or OpenRouter in your browser
uv run jumpseat logout                      # removes stored sign-in credentials from the Keychain
uv run jumpseat listen recording.wav        # only turns speech into text, with your Speech model
```

## Safety

- With “Approve some”, sending, buying, deleting and shutting down ask first. No answer means no.
- Letters typed where there is no text field ask too, because they may be commands. One yes covers that window until the request ends.
- Password managers, permission prompts, security settings and terminals are never touched, also with “Approve nothing”.
- Those rules are ordinary code. The model reads text from the screen, which may try to mislead it, so it
  has no say in them.
- Password fields are never read or typed into.
- A coloured outline shows the target before each action.
- `~/Library/Application Support/Jumpseat/runs` (or the folder `JUMPSEAT_RUNS` names) keeps a detailed log of each request on your computer, including text that was on screen. Delete it whenever you like. Requests involving passwords or PINs are concealed and left out of the Recent requests menu.

None of this makes it safe to leave alone. The rules can miss a risky button with an unusual name.

## Limits

- The default Speech model only understands English. Others cover up to 100 languages; their Speed and Accuracy are approximate.
- Apps that describe themselves poorly to macOS are slower and less reliable to control.
- Expect short, concrete requests to work better than long tasks with many steps. It is not a good puzzle solver.

Measured results are in [docs/evals.md](docs/evals.md) and [docs/research](docs/research/README.md).

## Layout

| Folder | What it does |
|---|---|
| `src/jumpseat/agent` | Recognizes Instant Actions, asks the planning model when needed, checks and executes Actions |
| `src/jumpseat/desktop` | Reads and controls the computer |
| `src/jumpseat/model` | Talks to the model, runs the local one, keeps the key |
| `src/jumpseat/voice` | Records, and turns speech into text with a local or cloud Speech model |
| `src/jumpseat/ui` | Onboarding, Settings, panel, menu bar, outline, terminal, doctor |
| `evals` | Tests with real tasks in a sandboxed browser |

[Architecture](docs/architecture.md) · [How a request becomes actions](docs/agent.md) · [Decisions](docs/decisions.md) · [Contracts](docs/contracts.md) ·
[Voice and UI](docs/ui.md) · [Cloud and local compared](docs/cloud-and-local.md) · [Later](docs/later.md)

Tests: `uv run pytest -n 6` runs all of them in six processes, in about 20 seconds, and needs no microphone, model or screen, only `uv run playwright install chromium` once. For one file, leave out `-n 6`.

# OpenSkydive

Say or type what you want done on your Mac, and watch it happen. A cloud model decides each step, so your
request and the text of the window in front are sent to it. Your voice is turned into text on your Mac. You can
also choose a model that runs on your Mac; then nothing is sent.

![The panel asking before it sends an email](docs/images/panel-confirm-light.png)

**Status: prototype.** It controls the real mouse and keyboard and it makes mistakes. Use it on things you
can undo, and stay at the computer while it works. macOS on Apple silicon only; Windows is planned.

## Quick start

You need [uv](https://docs.astral.sh/uv/), about 1 GB of disk space, and a key for the cloud model. For the default, Google's
Gemini, a key comes from [AI Studio](https://aistudio.google.com/apikey).

```sh
uv sync
uv run openskydive key      # asks for the key and stores it in the macOS Keychain
uv run openskydive          # starts it; look for the wave in the menu bar
```

The first start downloads the speech model. `uv run openskydive doctor` checks the permissions and speech. With the
cloud model it also tries your key and the model with one tiny call, with nothing from the screen in it.

## Settings

`~/.config/openskydive/config.toml` is made at the first start, with explanations in it. Restart OpenSkydive after a
change. A mistake in it is reported with its line.

- **Another cloud model or service:** change `model`, `thinking`, or `address` for OpenAI (`https://api.openai.com/v1`),
  OpenRouter (`https://openrouter.ai/api/v1`), Cerebras (`https://api.cerebras.ai/v1`), or another OpenAI-style service.
  Choose a model with vision support for screenshot clicking. Each service has its own key: run `openskydive key` again
  after changing the address.
- **Sign in with ChatGPT or OpenRouter:** instead of pasting an API key, you can sign in through your browser.
  - For your ChatGPT plan: set `address = "https://api.openai.com/v1"`, `auth = "chatgpt"`, and a supported `model`
    under `[cloud]`, then run `openskydive login`.
  - For OpenRouter: set `address = "https://openrouter.ai/api/v1"` and `auth = "key"` under `[cloud]` and run `openskydive login openrouter`
    (stores a key for `openrouter.ai` in the Keychain).
  - Run `openskydive logout` to remove tokens or the OpenRouter key from the Keychain.
    ChatGPT logout also requests remote revocation and keeps the registration for the next sign-in.
- **A model on your Mac:** set `use = "local"`. That needs about 5 GB of disk space and preferably 16 GB of memory or
  more. The first start downloads the model; after that no internet connection is needed.

- **Apps and websites it must stay out of**, such as your bank: list them under `[never]`.

```toml
[never]
apps = ["Discord"]           # the name as in the Dock
sites = ["mybank.example"]   # also covers login.mybank.example
tab_words = ["Netbank"]      # hides tabs whose name doesn't have the site's name in it
```

What they show isn't sent, and nothing is opened, clicked or typed there. Tabs of blocked sites are hidden from the model. A
bookmark, a link or a page that mentions the site is still sent. If a browser doesn't tell the address of its page, that window
is left alone too. An app name that is misspelled blocks nothing, so try it once after adding it.

## What is sent

With the cloud model, at every step: your request, the one before it if that ended less than 2 minutes ago, and the text of the window in front, including mails or messages in
it and the names of open tabs, except those of sites you blocked. Sometimes also a picture of that window. Not sent: other windows, sound, what is in password
fields, and the content of password managers, terminals, permission prompts and what you blocked. A password you say in the request itself is sent.

## Permissions

macOS gives these to the app you start OpenSkydive from, such as Terminal. They are in System Settings >
Privacy & Security.

| Permission | Why | Needed |
|---|---|---|
| Accessibility | Read what is on screen, click and type, notice the talk key and Esc | yes |
| Screen & System Audio Recording | Find things that apps don't describe | for some apps |
| Microphone | Hear you; macOS asks the first time you talk | only for voice |

An app with these permissions passes them on to everything started from it. Consider a separate terminal app
for OpenSkydive.

## Use it

- **Talk:** hold the right Option key, speak, let go.
- **Type:** tap right Option twice, or choose it in the menu.
- **Stop:** press Esc.
- **Menu:** the wave in the menu bar has typing, recent requests (hover one to see its actions and answer, copy an answer, run it again, or open its log), settings, Open logs folder and quit. The panel itself shows up only when there is something to show.
- **Ask:** "What's this mail about?" is answered at the top of the screen. Answers come from the model and can be wrong.
- **Follow up:** "no, the other one" or "go back" works for 2 minutes after a request. Only the last request is known.
- **Longer tasks:** filling in a form or playing a word game may take up to 40 actions. It stops by itself when it gets nowhere.
- **Sliders:** "volume to 75 percent" or "a bit louder" works where an app describes its sliders to macOS.
- **Pause:** use the mouse or keyboard. It goes on 2 seconds after you stop.
- **Approve some / Approve nothing:** in the menu. It is back on “some” at every start.

From a terminal:

```sh
uv run openskydive do "open Safari"
uv run openskydive do "click Save" --wait 3    # three seconds to switch to the right app
uv run openskydive do "send it" --approve nothing  # never asks
uv run openskydive --dry-run do "open Safari"  # shows the first thing it would do
uv run openskydive key                         # stores or replaces the key of the cloud service
uv run openskydive login                       # signs in with ChatGPT or OpenRouter in your browser
uv run openskydive logout                      # removes stored sign-in credentials from the Keychain
uv run openskydive listen recording.wav        # only turns speech into text
```

## Safety

- With “Approve some”, sending, buying, deleting, closing unsaved work and shutting down ask first. No answer means no.
- Letters typed where there is no text field ask too, because they may be commands. One yes covers that window until the request ends.
- Password managers, permission prompts, security settings and terminals are never touched, also with “Approve nothing”.
- Those rules are ordinary code. The model reads text from the screen, which may try to mislead it, so it
  has no say in them.
- Password fields are never read or typed into.
- A coloured outline shows the target before each action.
- `~/Library/Application Support/OpenSkydive/runs` (or the folder `OPENSKYDIVE_RUNS` names) keeps a detailed log of each request on your computer, including text that was on screen. Delete it whenever you like. Requests involving passwords or PINs are concealed and left out of the Recent requests menu.

None of this makes it safe to leave alone. The rules can miss a risky button with an unusual name.

## Limits

- Speech is English only and has been tested with synthetic voices, not yet with people.
- Apps that describe themselves poorly to macOS are slower and less reliable to control.
- Expect short, concrete requests to work better than long tasks with many steps. It is not a good puzzle solver.

Measured results are in [docs/decisions.md](docs/decisions.md) and, for speech, [docs/ui.md](docs/ui.md).

## Layout

| Folder | What it does |
|---|---|
| `src/openskydive/agent` | Lets the model pick one action at a time, checks it and does it |
| `src/openskydive/desktop` | Reads and controls the computer |
| `src/openskydive/model` | Talks to the model, runs the local one, keeps the key |
| `src/openskydive/voice` | Turns speech into text |
| `src/openskydive/ui` | Panel, outline, terminal, doctor |
| `evals` | Tests with real tasks in a sandboxed browser |

[Architecture](docs/architecture.md) · [Decisions](docs/decisions.md) · [Contracts](docs/contracts.md) ·
[Voice and UI](docs/ui.md) · [Cloud and local compared](docs/cloud-and-local.md) · [Later](docs/later.md)

Tests: `uv run pytest tests/ui tests/voice` needs no microphone, model or screen.

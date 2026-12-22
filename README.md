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
uv run openskydive          # starts the floating panel
```

The first start downloads the speech model. `uv run openskydive doctor` checks the permissions and speech. Its lines
about the model, the model server and memory are about the local model so far; ignore them when you use the cloud.

## Settings

`~/.config/openskydive/config.toml` is made at the first start, with explanations in it. Restart OpenSkydive after a
change. A mistake in it is reported with its line.

- **Another cloud model or service:** change `model`, or `address` for any service with an OpenAI-style interface. Each
  service has its own key: run `openskydive key` again after changing the address.
- **A model on your Mac:** set `use = "local"`. That needs about 5 GB of disk space and preferably 16 GB of memory or
  more. The first start downloads the model; after that no internet connection is needed.

## What is sent

With the cloud model, at every step: your request, and the text of the window in front, including mails or messages in
it and the names of open tabs. Sometimes also a picture of that window. Not sent: other windows, sound, what is in password
fields, and the content of password managers, terminals and permission prompts. A password you say in the request itself is sent.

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
- **Type:** tap right Option twice, or click the keyboard icon.
- **Stop:** press Esc or click Stop.
- **Pause:** use the mouse or keyboard. It goes on 2 seconds after you stop.
- **Approve some / Approve nothing:** the switch in the panel. It is back on “some” at every start.

From a terminal:

```sh
uv run openskydive do "open Safari"
uv run openskydive do "click Save" --wait 3    # three seconds to switch to the right app
uv run openskydive do "send it" --approve nothing  # never asks
uv run openskydive --dry-run do "open Safari"  # shows the first thing it would do
uv run openskydive key                         # stores or replaces the key of the cloud service
uv run openskydive listen recording.wav        # only turns speech into text
```

## Safety

- With “Approve some”, sending, buying, deleting, closing unsaved work and shutting down ask first. No answer means no.
- Password managers, permission prompts, security settings and terminals are never touched, also with “Approve nothing”.
- Those rules are ordinary code. The model reads text from the screen, which may try to mislead it, so it
  has no say in them.
- Password fields are never read or typed into.
- A coloured outline shows the target before each action.
- `runs/` keeps a step-by-step log of each task on your computer, including text that was on screen. Delete
  it whenever you like.

None of this makes it safe to leave alone. The rules can miss a risky button with an unusual name.

## Limits

- Speech is English only and has been tested with synthetic voices, not yet with people.
- Apps that describe themselves poorly to macOS are slower and less reliable to control.
- Expect short, concrete requests to work better than long tasks with many steps.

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
[Voice and UI](docs/ui.md)

Tests: `uv run pytest tests/ui tests/voice` needs no microphone, model or screen.

# Architecture

Jumpseat lets you say or type what you want done on your computer and does it. It checks for
[Instant Actions](instant-actions.md) locally. Other Requests use cloud planning by default or a local model
with [fewer features](cloud-and-local.md). A separately chosen [Speech model](cloud-and-local.md#speech-models) turns speech into text, on the same machine unless the user picks Gemini. This page explains how the parts fit. [decisions.md](decisions.md) says why.

```
 hold hotkey + speak ─→ Speech model ───┐
 typed request ─────────────────────────┤
                                        ▼
                    Instant Action? (whole Request, on this computer) ── yes ─→ 3, 4, 5 once ─→ done
                                        │ no
                                        ▼
      ┌──────────→ 1. Look: the Current window as a Screen list
      │                                 ▼
      │            2. Decide: the model picks one action, e.g. click 14, or says it is finished ─→ done
      │                 └─ click_by_sight "red button" (Holo: look) → screenshot → model points at it
      │                 └─ inspect_screen → image of the window comes with the next decision (cloud only)
      │                 └─ read_page → more of the page's text comes with the next decision and is kept (cloud only)
      │                                 ▼
      │            3. Approvals (plain code): go on / ask / blocked
      │                                 ▼
      │            4. Act: accessibility action, or mouse and keyboard
      │                                 ▼
      └─────────── 5. Wait until the screen settles, note what changed
```

The Current window is read in the background while the user still speaks or types, for a cloud planning model with the text out
of view and the scroll position. The first look uses that reading when the same window is still in front and nothing else, such as
a click in it, speaks against it ([agent.md](agent.md#reading-the-window-ahead)).

[agent.md](agent.md) has the details, and [instant-actions.md](instant-actions.md) the part without a model.

## Parts

| Folder | Job | Knows about |
|---|---|---|
| `types.py` | Shared vocabulary: Element, Observation, Action, StopToken | nothing |
| `desktop/` | Reads and controls one platform behind the `Desktop` interface | the OS |
| `settings.py` | Validates settings, defines cloud services and atomically saves commented TOML | `never.py` |
| `never.py` | The user's blocked apps and sites, and what matches them | `types.py` |
| `diagnostics.py` | What may be logged about an unexpected error, and telling a full disk from other failures | nothing |
| `download_process.py` | Runs a Hugging Face download in a process of its own, so that it can be cancelled | nothing |
| `model/` | Sends prompts to the cloud or local model, returns text or a point; keeps the key; starts `llama-server` for the local one | the model |
| `listing.py` | Writes the Screen list from the outline that `desktop/plain.py` reads | `types.py` |
| `agent/instant/` | Recognizes a whole Request as one Action from JSON word lists and patterns; nothing is sent from here | `types.py`, `desktop.resolve_app` |
| `agent/` | The loop, the prompt, where "open" goes, approvals, the gate that checks them right before input, the log | `model` and `DesktopView`, the part of `Desktop` that only reads. Only the gate (`agent/gate.py`) sends input |
| `voice/` | Microphone to text: trims silence, then runs the chosen local Speech model or asks Gemini; the catalog, languages and downloads. The microphone itself is in a helper process | audio, the `[speech]` settings |
| `ui/` | Onboarding, Settings, floating panel, menu bar icon, Assistant pointer, drawings, hotkeys | events from the agent |
| `evals/` | Pointing and full-task tests in a sandboxed browser | everything |

`agent/` never imports an operating system API, so moving to Windows means writing
`desktop/windows.py` and changing which model files are loaded.

## Backends

- `desktop/macos.py`: accessibility tree, ScreenCaptureKit, Quartz events.
- `desktop/browser.py`: a headless Chromium page pretending to be a desktop. Tests run the real
  agent and real model against it without touching the user's screen.
- `desktop/windows.py`: not written yet. [windows.md](windows.md) has the mapping.

## Cloud or local

`ChosenModel` in `app.py` reads the settings and returns a `Model` that is ready to use. The loop, the approvals and the
panel don't know which one it is. Settings changes apply live via `Controller.reload_settings()`, which swaps the Speech model (deferred while
recording or transcribing) and calls `Controller.reload_model()` (deferred while a request runs), and via
`Controller.reload_never()`. The latter updates Blocked rules for subsequent Requests without
restarting the server. First-run Onboarding writes the file before starting the controller. Settings and
Onboarding share the forms and the `SetupActions` boundary described in [ui.md](ui.md).

- `use = "cloud"`: the API key or ChatGPT session is read from Keychain. No `ModelServer` is made, and nothing is
  downloaded for it or started. A key or setting that is missing or wrong is said at once, and trying again reads both anew.
- `use = "local"`: `ModelServer` downloads and starts `llama-server` using `[local].model` (`"4b"` or `"9b"`, unless
  overridden by `JUMPSEAT_MODEL` / `JUMPSEAT_MODEL_REPO`), or uses `JUMPSEAT_SERVER_URL`. Each missing model file
  downloads in a process of its own, as a Speech model does, so that cancelling or quitting stops that transfer.

There is no switch from one to the other by itself.

## Errors and logs

A failure that is expected (Keychain locked, service unreachable, disk full) has a message for the user. One that is not is
logged as a warning on stderr with its type and stack, through `diagnostics.redacted`, which leaves out its message:
that can hold a key, a token or a signed download address. For the same reason the query string is cut from the addresses
Hugging Face logs. A trace that can't be written is logged once, and the Request goes on without it.

## Coordinates

Everything uses global screen points, origin at the top left of the primary display. The model
answers 0–1000 relative to the image it was given; `Capture.to_screen` converts.

## Stopping and pausing

A question before an Action is answered with a click, or with Return (allow) and Esc (no), while the app in
front keeps the keyboard ([ui.md](ui.md#questions)).

One `StopToken` per request. Esc, the Stop button and a new request stop it; mouse and keyboard input pauses it until 2 s
after the last touch. Backends check it before every input event, so both take effect between two keystrokes.

## Lint checks

Run these from the repository root before submitting a change.

```sh
uv run ruff check .
uv run python scripts/check_suppressions.py
```

No check may be turned off, and CI fails when one is. The second command looks at every Python file, also untracked
ones, for:

- comments such as `noqa`, `ruff: ignore`, `isort: skip`, `type: ignore` and `pragma: no cover`
- `suppress(Exception)`, which hides any error without Ruff noticing
- Ruff settings that drop rules or files, and files that Ruff doesn't check

Every Ruff configuration must keep the rules listed in the root `lint.extend-select`.
CI rejects `fix` and `fix-only` settings so that it reports findings without editing the checkout.

Fix the finding instead. Where any error has to be caught, log it with `exc_info=redacted(error)`
([diagnostics.py](../src/jumpseat/diagnostics.py)), which leaves out its message.

`StyledComboBox` replaces Qt's `QComboBox` in the app; `tests/test_lint.py` checks that.

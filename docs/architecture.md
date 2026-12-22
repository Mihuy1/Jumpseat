# Architecture

OpenSkydive lets you say or type what you want done on your computer and does it with models that
run on the same machine. This page explains how the parts fit. [decisions.md](decisions.md) says why.

```
 hold hotkey + speak ─→ speech-to-text ─┐
 typed request ─────────────────────────┤
                                        ▼
      ┌──────────→ 1. Look: the front window as a grouped list
      │                                 ▼
      │            2. Decide: the model picks one action, e.g. click 14, or says it is finished ─→ done
      │                 └─ look "red button" → screenshot → model points at it
      │                                 ▼
      │            3. Approvals (plain code): go on / ask / blocked
      │                                 ▼
      │            4. Act: accessibility action, or mouse and keyboard
      │                                 ▼
      └─────────── 5. Wait until the screen settles, note what changed
```

[agent.md](agent.md) has the details.

## Parts

| Folder | Job | Knows about |
|---|---|---|
| `types.py` | Shared vocabulary: Element, Observation, Action, StopToken | nothing |
| `desktop/` | Reads and controls one platform behind the `Desktop` interface | the OS |
| `model/` | Starts `llama-server`, sends prompts, returns text or a point | the model |
| `listing.py` | Writes the screen as a grouped list for the model | `types.py` |
| `agent/` | The loop, the prompt, where "open" goes, approvals, the log | `Desktop` and `model` interfaces only |
| `voice/` | Microphone to text; the microphone itself is in a helper process | audio |
| `ui/` | Floating panel, highlight ring, hotkeys | events from the agent |
| `evals/` | Pointing and full-task tests in a sandboxed browser | everything |

`agent/` never imports an operating system API, so moving to Windows means writing
`desktop/windows.py` and changing which model files are loaded.

## Backends

- `desktop/macos.py`: accessibility tree, ScreenCaptureKit, Quartz events.
- `desktop/browser.py`: a headless Chromium page pretending to be a desktop. Tests run the real
  agent and real model against it without touching the user's screen.
- `desktop/windows.py`: not written yet. [windows.md](windows.md) has the mapping.

## Coordinates

Everything uses global screen points, origin at the top left of the primary display. The model
answers 0–1000 relative to the image it was given; `Capture.to_screen` converts.

## Stopping and pausing

One `StopToken` per request. Esc, the Stop button and a new request stop it; mouse and keyboard input pauses it until 2 s
after the last touch. Backends check it before every input event, so both take effect between two keystrokes.

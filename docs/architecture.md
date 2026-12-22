# Architecture

OpenSkydive lets you say or type what you want done on your computer and does it with models that
run on the same machine. This page explains how the parts fit. [decisions.md](decisions.md) says why.

```
 hold hotkey + speak ─→ speech-to-text ─┐
 typed command ─────────────────────────┤
                                        ▼
                                   1. Router ── plain command? ("open Safari", "click Save")
                                        │ no                         │ yes: no model needed
                                        ▼                            │
                                   2. Checklist (model, once)        │
                                        ▼                            │
      ┌──────────→ 3. Observe: list the front window's elements      │
      │                                 ▼                            │
      │            4. Decide: model picks one command, e.g. click 14 │
      │                 └─ look "red button" → screenshot → model points at it
      │                                 ▼                            ▼
      │            5. Safety policy (plain code): allow / confirm / refuse
      │                                 ▼
      │            6. Act: accessibility action, or mouse and keyboard
      │                                 ▼
      └─ not done ─ 7. Verify: did the screen change the way it should?
                                        ▼
                                      done
```

## Parts

| Folder | Job | Knows about |
|---|---|---|
| `types.py` | Shared vocabulary: Element, Observation, Action, StopToken | nothing |
| `desktop/` | Reads and controls one platform behind the `Desktop` interface | the OS |
| `model/` | Starts `llama-server`, sends prompts, returns text or a point | the model |
| `agent/` | Router, checklist, decisions, safety, verification, the loop | `Desktop` and `model` interfaces only |
| `voice/` | Microphone to text | audio |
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

## Stopping

One `StopToken` per task. The hotkey thread, the Stop button and user mouse movement set it, and
backends check it before every input event, so a stop takes effect between two keystrokes.

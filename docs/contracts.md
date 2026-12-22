# Contracts between the parts

`types.py` and `desktop/base.py` are the source of truth for the desktop side. The rest:

```python
# model/server.py
class ModelServer:                      # owns one llama-server on a free loopback port
    def __init__(self, ..., url="", api_key=""): ...   # url: use a server someone else runs instead
    def start(self) -> str: ...         # base URL; downloads the model on first use
    def stop(self) -> None: ...         # final; stops the process only if this object started it

# model/client.py
class Model:
    def __init__(self, base_url: str, api_key: str = ""): ...  # finds the key of our own server
    def complete(self, messages: list[dict], schema: dict, max_tokens: int = 400) -> str: ...  # JSON
    def point(self, capture: Capture, target: str) -> tuple[float, float]: ...   # screen point

# agent/loop.py
class Agent:
    def __init__(self, desktop: Desktop, model: Model, *,
                 on_event: Callable[[Event], None],
                 confirm: Callable[[str], bool],        # blocks; False on timeout
                 dry_run: bool = False, mode: str = "some",    # or "nothing"; may change while running
                 max_actions: int = 8, max_seconds: float = 120): ...
    def run(self, request: str) -> Outcome: ...         # blocking; stops through desktop.stop

# voice/stt.py
class Transcriber:
    def load(self) -> None: ...
    def transcribe(self, pcm: np.ndarray) -> str: ...   # float32 mono 16 kHz
# voice/mic.py
class Recorder:
    def start(self) -> None: ...
    def stop(self) -> np.ndarray: ...                   # float32 mono 16 kHz, silence trimmed
```

`desktop.stop` is replaced with a fresh `StopToken` before each task. `Agent.run` is called on a
worker thread; `on_event` and `confirm` are called on that thread and the UI marshals them.

`StopToken`: `stop()` ends the request, `pause()` holds it until 2 s after the last call. `check()` raises `Stopped` or its
subclass `Paused`; backends let both through. Only the agent calls `wait_for_quiet()`, and looks at the screen afterwards.

```python
# desktop/hotkeys.py                    # picks the platform implementation
class InputWatcher:
    def __init__(self, on_ptt: Callable[[bool], None],      # push-to-talk key down / up
                 on_takeover: Callable[[str], None]): ...    # "esc", "mouse" or "keyboard"
    def start(self) -> None: ...        # own thread and run loop; ignores our synthetic events
    def stop(self) -> None: ...
```

## What an observation leaves out

A backend must say what it didn't list; the agent never takes silence for "nothing there".

- `truncated`: part of the window could not be read. `shortened`: it was read, but some elements were left out because
  there were too many. Rows, fields, and whatever is selected or focused are never left out for that reason.
- `Element.list`: an opaque id of the list a row is in, the same in the next observation.
- `Observation.lists[id]`: `ListInfo(selected, unseen, focused)`. `selected` counts all selected rows, also those out of
  view, and `unseen` the rows out of view. `None` means the app doesn't say. A list that was not read completely has no
  entry.

## Trace

`agent/trace.py` writes one JSON object per line to `runs/<timestamp>.jsonl`: `request` (the user's words), then per action
`decision` (the screen as shown to the model, its raw answer, seconds), `question`, `blocked`, `action`, `result` (what
changed), and `paused` and `outcome`. When a password may be involved, all words are left out. `runs/` is git-ignored
because traces contain whatever was on screen.

## Events the UI depends on

- Before every click or press the agent emits `Event("highlight", data={"rect": (x, y, w, h)})` or
  `{"point": (x, y)}`. The UI blocks that callback for 0.25 s and moves the panel if it covers the
  target, so a click can't land on the panel. After it, the agent re-checks the target as usual.
- `status` and `action` carry plain-language `text`, shown as written. `paused` has none; the next event ends it.
- `Agent.run` never replaces `desktop.stop`. The app does that just before calling it.

## Model server access

Our own server gets a random key through `LLAMA_API_KEY`, so other programs on this machine can't use
it and nothing but a server we started ever receives screenshots. Another server is used only when
asked for: `url=`/`OPENSKYDIVE_SERVER_URL`, with `api_key=`/`OPENSKYDIVE_API_KEY` if it needs one.

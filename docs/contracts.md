# Contracts between the parts

`types.py` and `desktop/base.py` are the source of truth for the desktop side. The rest:

```python
# settings.py                           # ~/.config/openskydive/config.toml, or OPENSKYDIVE_CONFIG
def load() -> Settings: ...             # makes the file if needed; SettingsError names the line
class Settings: use: str; cloud: Cloud; never: Never    # use: "cloud" or "local"
class Cloud: address: str; model: str; thinking: str; host: str   # host: what the key is stored for

# never.py                              # frozen; empty when the user blocked nothing
class Never:
    apps: tuple[str, ...]; sites: tuple[str, ...]; file: str
    def app(self, *names: str) -> str: ...      # the entry that matches, or ""
    def site(self, address: str) -> str: ...    # the same, for a web address
    def place(self, obs: Observation) -> str: ...       # why the window is blocked, for the user only

# app.py
def make_agent(..., *, never: Never): ...       # must be given, so that it can't be forgotten
class ChosenModel:                      # what the controller and `do` start and stop
    def start(self) -> Model: ...       # reads settings and key each time; a ModelServer only for "local"
    def stop(self) -> None: ...
    never: Never                        # from the same reading; an error before start()

# model/key.py                          # macOS Keychain, one key per host
def store(host: str, key: str) -> None: ...
def read(host: str) -> str: ...         # ModelError when there is none

# model/server.py
class ModelServer:                      # owns one llama-server on a free loopback port
    def __init__(self, ..., url="", api_key=""): ...   # url: use a server someone else runs instead
    def start(self) -> str: ...         # base URL; downloads the model on first use
    def stop(self) -> None: ...         # final; stops the process only if this object started it

# model/client.py
class Model:
    def __init__(self, base_url: str, api_key: str | None = None): ...  # llama-server; finds our own key
    @classmethod
    def cloud(cls, service: Cloud, api_key: str) -> Model: ...
    def complete(self, messages: list[dict], schema: dict, max_tokens: int = 400) -> str: ...  # JSON
    def point(self, capture: Capture, target: str) -> tuple[float, float]: ...   # screen point

# agent/loop.py
class Agent:
    def __init__(self, desktop: Desktop, model: Model, *,
                 on_event: Callable[[Event], None],
                 confirm: Callable[[str], bool],        # blocks; False on timeout
                 dry_run: bool = False, mode: str = "some",    # or "nothing"; may change while running
                 max_actions: int = 8, max_seconds: float = 120,
                 never: Never = Never()): ...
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

## Which page is open

- `Observation.address` says what is known: `WEBSITE` (`url` has it), `OTHER` (a new tab, settings, a file), `UNREADABLE` (a browser with a
  page that doesn't tell, or a window without a page), `NONE` (no page and no browser). A backend must not guess.
- `addresses` has every page in the window, as a browser can show two side by side. `app_names` and `AppRef.names` have the app's other
  names, such as the one in the Dock.
- `desktop.base.observe_page` looks again for up to 2 s while the address is `UNREADABLE`.
- `capture(alone=True)` leaves out all other windows, or raises `DesktopError`. The agent asks for that when the user has a list.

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

## What differs between cloud and local

| | Cloud | Local |
|---|---|---|
| URL | `<address>/chat/completions` | `<base>/v1/chat/completions` |
| Also in the request | `model`, `reasoning_effort` (left out when `thinking` is `""`) | `chat_template_kwargs` |
| `max_tokens` | always 2000 | what the caller asks for |
| Gives up after | 20 s | 90 s |
| Error messages | host and status code, never the answer | with the start of the answer |

## The key of the cloud service

It is in the Keychain under the service `openskydive`, with the host of the address (and its port, if given) as account.
It goes to macOS's `security` on stdin, never as an argument. It is sent to that host only: redirects are not followed and
proxies are not used. No message, log or `repr` may contain it. The address must be `https`, except on this machine.

Tests never see the user's settings or Keychain: `tests/conftest.py` puts others in their place.

## Model server access

Our own server gets a random key through `LLAMA_API_KEY`, so other programs on this machine can't use
it and nothing but a server we started ever receives screenshots. Another server is used only when
asked for: `url=`/`OPENSKYDIVE_SERVER_URL`, with `api_key=`/`OPENSKYDIVE_API_KEY` if it needs one.

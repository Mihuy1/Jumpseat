# Contracts between the parts

`types.py` and `desktop/base.py` are the source of truth for the desktop side. The rest:

```python
# settings.py                           # ~/.config/jumpseat/config.toml, or JUMPSEAT_CONFIG
def load(*, create: bool = True) -> Settings: ...  # CLI defaults to creating a missing file
def read_existing() -> Settings: ...    # defaults in memory if absent, SettingsError for a broken file
def save(settings: Settings) -> Path: ...  # validates and atomically replaces the commented TOML; follows a symlink
class Local: model: str                 # "4b" by default, or "9b"
class Settings: use: str; cloud: Cloud; never: Never; local: Local; speech: Speech; approve: str; remember_seconds: int; remember_requests: int; remember_minutes: int    # use: "cloud" or "local"; an old `screen_list` in the file is ignored
class Speech: use: str; model: str; languages: tuple[str, ...] | None    # None: the Mac's languages
class Cloud: address: str; model: str; thinking: str; tier: str; auth: str; host: str; key_account: str

# never.py                              # frozen; empty when the user blocked nothing
class Never:
    apps: tuple[str, ...]; sites: tuple[str, ...]; file: str; tab_words: tuple[str, ...]
    def app(self, *names: str) -> str: ...      # the entry that matches, or ""
    def site(self, address: str) -> str: ...    # the same, for a web address
    def place(self, obs: Observation) -> str: ...       # why the window is blocked, for the user only
    def tab(self, name: str) -> bool: ...       # whether a tab with this name is hidden

# agent/tabs.py                         # Agent._observe applies it to everything it reads
def hide(obs: Observation, never: Never) -> Observation: ...    # a copy without tabs of blocked sites

# app.py
def make_agent(..., *, never: Never, memory=None, draws=False, host=None): ...   # never must be given, so that it can't be forgotten
class ChosenModel:                      # what the controller and `do` start and stop
    def start(self) -> Model: ...       # reads settings and key each time; a ModelServer only for "local"
    def stop(self) -> None: ...
    def reload_never(self) -> Never: ...  # updates rules independently of model startup
    def reload_memory(self) -> None: ...  # updates cloud Memory limits independently of model startup
    never: Never
    host: str
    remember_seconds: int
    remember_requests: int
    remember_minutes: int

# model/key.py                          # macOS Keychain, one key per host
def store(host: str, key: str) -> None: ...
def has(host: str) -> bool: ...
def read(host: str) -> str: ...         # ModelError when there is none, Unreadable when another Python made it
def delete(account: str) -> bool: ...   # False when there was none

# model/server.py
class ModelServer:                      # owns one llama-server on a free loopback port
    def __init__(self, ..., url="", api_key=""): ...   # url: use a server someone else runs instead
    def start(self) -> str: ...         # base URL; downloads the model on first use
    def stop(self) -> None: ...         # final; stops the process only if this object started it

# model/client.py
class Model:
    def __init__(self, base_url: str, api_key: str | None = None): ...  # llama-server; finds our own key
    @classmethod
    def open_cloud(cls, service: Cloud) -> Model: ...  # API key or ChatGPT session
    @classmethod
    def cloud(cls, service: Cloud, api_key: str) -> Model: ...
    host: str                           # of the cloud service, "" for a llama-server
    def complete(self, messages: list[dict], schema: dict, max_tokens: int = 400, *,
                 thinking: str | None = None, patience: float | None = None) -> str: ...  # JSON
    def point(self, capture: Capture, target: str) -> tuple[float, float]: ...   # screen point
    # thinking: instead of the setting, for this question. Only for a cloud model set to "minimal" or "none"
    # patience: seconds after sending, then it hangs up. The same, and only with "flash-lite" in the model's name
    # complete raises Garbled, a ModelError, when the answer was cut off or given up on: the agent asks once more
    # cut off for its length it is CutOff, a Garbled: then the agent asks a cloud model with max_tokens=4000
    # an answer at the token limit counts if it is a complete JSON object (cloud only)
    # both take stop: StopToken | None and raise Stopped; a pause doesn't interrupt them

# agent/loop.py
class Agent:
    def __init__(self, desktop: Desktop, model: Model | None, *,
                 on_event: Callable[[Event], None],
                 confirm: Callable[[str], bool],        # blocks; False on timeout
                 dry_run: bool = False, mode: str = "some",    # or "nothing"; may change while running
                 max_actions: int = 40, max_seconds: float = 300,
                 never: Never = Never(),
                 memory: Memory | None = None,          # the same one for every agent; None: remembers nothing
                 draws: bool = False, host: str | None = None): ...  # host identifies the service while offline
    def run(self, request: str, *, instant_actions: bool = True) -> Outcome: ...         # blocking; stops through desktop.stop
# Outcome.message and .reason are told by code, Outcome.answer by the model: untrusted, and always shown apart.
# The panel shows .reason, the message without the Actions, and .message when .reason is None

# agent/memory.py                       # recent Requests and Instant Actions for a cloud model, the last one for Holo and "again"
class Memory:
    places: int                         # remember_requests, counted separately for Requests and Instant Actions
    known: float                        # remember_minutes converted to seconds
    def __init__(self, seconds: float = 120) -> None: ...  # remember_seconds in config.toml
    def keep(self, last: Last, host: str, never: Never) -> None: ...   # host: Model.host, "" when local
    def take(self, host: str, never: Never, *, peek: bool = False) -> Last | None: ...  # the very last one; peek keeps it
    def recall(self, host: str, never: Never) -> list[Last]: ...  # for a cloud model, oldest first; uses nothing up

# voice/speech.py
def open_speech_model(speech: Speech, *, inferred_languages=None) -> LocalSpeechModel | GeminiSpeechModel: ...
class LocalSpeechModel:                 # voice/gemini.py: GeminiSpeechModel has the same methods, and probe()
    def load(self) -> None: ...
    def transcribe(self, pcm: np.ndarray) -> str: ...   # float32 mono 16 kHz
    def close(self) -> None: ...        # after a transcription in progress; frees the memory

# voice/download.py                     # one transfer, shared by Settings, Onboarding and the controller
class SpeechDownload:
    model: str; cancel: Event; finished: bool; failed: bool
    def run(self, download, on_progress) -> str: ...    # the owner's thread; an error message, or ""
    def wait(self, on_progress) -> bool: ...            # any other thread; False when cancelled, VoiceError when it failed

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
                 on_takeover: Callable[[str], None],         # "esc", "mouse" or "keyboard"
                 on_return: Callable[[], bool] | None = None,  # a Return during a question; True: keep it from the app
                 on_click: Callable[[float, float], None] | None = None): ...  # where a mouse button went down, after which on_takeover("mouse") comes too
    def ask(self, open_: bool) -> None: ...             # a question is open or not; any thread, also before start
    def start(self) -> None: ...        # own thread and run loop; ignores our synthetic events
    def stop(self) -> None: ...
```

## Input

- `double_click(element, id)` parses to `Kind.DOUBLE_CLICK`. `Action.text` holds the target name. A numbered control is
  dispatched as `Desktop.click(element, count=2)`. With `id=0`, `Action.id` is `None`. For that, and for a text's number, the checked point is dispatched
  as `Desktop.click_at(x, y, count=2, window_key=..., target=element)`. In either case the backend receives one call for the gesture.
  The ordinary `click` and `click_by_sight` (Holo: `look`) Actions use the default count of one.
- `Desktop.type_keys(text)`: one real key press per character. `DesktopError` when a field has the keyboard, checked before every key;
  `Uncertain` once a key was sent.
- `Desktop.key(combo)`: sends one shortcut or key press. Raises `InvalidKeyCombo` (a `DesktopError` subtype) with the parse
  diagnostic and no tool advice when `combo` cannot be parsed, having sent no keys. The agent formats typing tool advice
  (`type_in_field` or `type_without_field` for cloud models; `type` for local models) from that error type rather than
  rewriting backend text.
- `Desktop.set_slider(element, to, share=False)` returns the value the slider has afterwards, which may be another one, or `None` when it can't
  be read. The agent tells that value and never assumes. `share`: `to` is a part of the track, 0 to 1, for a slider without a known range.
- `Element.low` and `high`: a slider's range, both or neither. `said`: its value as the app words it.
- `Desktop.running(app)`: how many instances of an `AppRef` from `resolve_app` run now. `Desktop.quit(app)`: asks that app to
  quit, also one in the background, without bringing it to the front or pressing keys, and never by force. `DesktopError` when
  not exactly one instance runs or it can't be asked; `Uncertain` when the request may have been sent. That it closed is seen
  with `running`.
- `Kind.QUIT` (`quit_app`): only for the Instant Action that closes an app, with the vetted `AppRef` pinned on it. It is in no
  schema or prompt, and `parse` has no tool for it. `approval.blocked` judges it by the app given as `target`.

## Listed links and dropdowns

- `Element.href` holds a link or tab address when the backend provides one. The agent uses it for verification and
  blocked-site checks. The cloud list can include a quoted HTTP(S) host, port and path. It leaves out credentials,
  queries and fragments. The full destination stays local for verification.
- `click` takes `element` (the name, stored in `Action.text`) and `id` for any numbered control or, for cloud models, text or named picture. A link uses
  the ordinary click target checks, plus the check for a Blocked destination. `prompt.parse` reads an old cloud
  Decision using `open_link` as `Kind.CLICK`.
- A `click` on a text's or picture's number becomes `Kind.LOOK` that keeps its `id`. When its place is known, `_act` clicks there and checks the
  result as for a click on the control at that point. Otherwise the `id` is dropped and it is found by sight, so the screen is
  looked at once more before the Request ends as done.
- `Listing.ids` are the numbered controls and `Listing.texts` the numbered texts and pictures. `schema(ids, texts=…)` allows `texts` only for
  `click`, `double_click` and `click_all`. A place to mark can name either. `tab_closers` are the Close buttons that `click` and
  `double_click` leave out of their ID lists while `close_tabs` is offered. With more than 32 remaining targets,
  `double_click` accepts any nonnegative integer instead.
- `Element.nameless` marks a button or link without a name. The Screen list includes them for both models.
- `Element.cut`: it would be pressed, but its middle is out of view. The agent scrolls to it first. Only `MacDesktop` sets it, never on a web page.
- `Observation.outline` is what the Screen list is written from: a tree of `Line`s, each writing one element (including named pictures,
  with `role == types.PICTURE`) or naming a container (`kind`, `name`). For a control without a name, `Line.name` is
  the text beside it. An element without a line isn't listed, so every backend has to give an outline. `Area.entries` holds
  element IDs and excludes tab close buttons.
- `listing.describe(obs, limit, more)`: `limit` is 30,000 unless given. The agent gives `LOCAL_LIMIT` (12,000) for a local
  model. `more` adds what only a cloud model gets; tab close buttons are listed without it.
- `plain.Read.where` maps each real element ID to its ancestors and its source node. The tree keeps the original children,
  including siblings outside the view. A synthetic tab close button has a line and a tab ID in `Element.closes`.
- `Element.expanded` is the observed dropdown state, or `None` if unknown. A control and its explicitly associated web
  options share `Element.popup`. The control's `option_count` includes all options, so a partially visible list cannot
  establish a unique choice. `Observation.menu_items` is the count of named items in a single isolated native menu, or `None`
  when its full list cannot be accounted for.
- `Element.open_state`: whether what a control of a web page folds away is open (`True`) or closed (`False`); `None` when that isn't
  certain or it folds nothing. The Screen list writes it. Always `None` for a `combobox`: that is `expanded`, which on macOS is `False` for every
  combobox that doesn't say otherwise. `open_state` doesn't affect double-clicks or `select_option`.
- `Action.checked` is the requested boolean for `set_checked` and `set_checked_many`. `set_checked_many` also stores
  its `(id, title)` targets in `Action.picks`. `Action.text` holds the desired option label for
  `select_option`.
- `Desktop.control_state(element)` reads a checkbox, radio button or tab by its held reference. On macOS it returns
  `None` if the control has changed name, lost its window or can no longer be identified. A reference inside a web
  page must report the Current window. A native control may omit its window attribute. When a checkbox changes
  name after input, the agent checks the Current window and reads the state using the same reference with the
  newly observed name.

## Places and scrolling

- `Desktop.written(element, words, last=False)`: `Written(lines, shown)`, one rect per line, also out of view. `None` when it can't be told
  exactly; never something larger.
- `Desktop.column(element, seconds=0.25)`: `Column(view, passages, more_above, more_below)`. A `Passage` has the text, its real place and
  whether it is in view, above, below or folded. `None` outside web pages. `Observation.column` is read only for cloud models, by the agent or [ahead of the Request](agent.md#reading-the-window-ahead).
- `Passage.tucked`: it is in a fold that is out of view too, known by what comes after it. Scrolling to it would scroll inside the fold.
- `Desktop.reveal(element)`: brings it into view without the mouse. Where it lands is up to the app, so look again.
- `Desktop.caret_to_end(element)`: in a field that has the keyboard, so that typing adds to what is there. `Action.add`: the model said to add (`True`),
  to replace (`False`), or nothing (`None`). `Element.search`: the page or the app marks the field as one to search.
- `Desktop.covered(element, x, y)`: whether something else, such as a bar, is over it there.
- `Desktop.scroll(direction, element=None, by=None)`: in the column of `element`, 70% of what it shows, or `by` points. Up and down in a native
  window by the scroll bar of the scroll area around `element`, or of the main one without `element`; else with the wheel, at a checked point.
- `Desktop.position(element, main=True)`: `Position(view, above, below)` of the part `element` is in, in points, read from that part. `main`: a box
  lower than 40% of the page doesn't count, then it is the page. `main=False`: the box around `element` that scrolls, however small; in a dialog at
  most the dialog. `share` is 0 to 1, `top`, `bottom` and `fits` say whether less than 2 points are further on. `None` when it can't be told,
  also when the page seems to fit but a box in it scrolls on its own; never a guess. In a native window: the scroll area around `element`, by its
  scroll bar, in a dialog the dialog's largest when `element` is in none; with `main` the largest of the window or of the dialog in front, and of two about as large the one around `element`, else `None`.
  `None` too when the app is slow to answer (0.15 s). `doubt`: true when an isolated text or group puts the length in doubt (see [agent.md](agent.md)).
- `Desktop.move(element, far, main=True, wheel=False)`: one move of that part by about `far` points, down when positive, to the end when it is that
  far or further. In a native window by setting the scroll bar; on a page by the text nearest the goal where it can, never one in a fold, and never
  in a box lower than 40% of the page. `wheel`: by exactly that distance. On a page the wheel, half a screen past an end; in a native window still
  the bar, and the wheel only at that end already. Returns `"bar"`, `"text"` or `"wheel"`.
  Where it lands is up to the app: read the position until it stands still. `DesktopError` when nothing was sent.
- `Observation.position`: of the main part, filled in by the agent before every question to a cloud model.
- `Action.screens` and `Action.percent`: `scroll` by so many heights of the part (`None`: the usual amount), or `scroll_to_percent` (Holo: `scroll_to`) that place, 0 to 100.
  Both are `Kind.SCROLL`; `id` is the part, `None` for the main part.
- `Kind.SCROLL_TO_TEXT`: a named place of a page into view. `text` is its words, `marks` the one place, in the form of a
  mark's `on`. Its number is not in `Action.id`, so that one not on the list is a place not found rather than a refused answer.
  `Action.highlight`: mark the place too. It is drawn when the Request ends, as `Outcome.drawing`, and ignored by an agent
  without drawing.
- `Action.show`: the user asked to be shown something. Only then, or without an answer, may the agent scroll to a mark.
- `Mark.lines`: the lines of an underline.

## What an observation leaves out

A backend must say what it didn't list; the agent never takes silence for "nothing there".

- `truncated`: part of the window could not be read. `shortened`: it was read, but some elements were left out because
  there were too many. Rows, fields, and whatever is selected or focused are never left out for that reason.
- `Element.list`: an opaque id of the list a row is in, the same in the next observation.
- `Observation.lists[id]`: `ListInfo(selected, unseen, focused)`. `selected` counts all selected rows, also those out of
  view, and `unseen` the rows out of view. `None` means the app doesn't say. A list that was not read completely has no
  entry.

## Which page is open

- `Desktop.resolve_app` raises `DesktopError` when no app fits, and its subclass `SeveralApps` when more than one does. An Instant
  Action then opens neither an app nor a website of that name.

- `Observation.address` says what is known: `WEBSITE` (`url` has it), `OTHER` (a new tab, settings, a file), `UNREADABLE` (a browser with a
  page that doesn't tell, or a window without a page), `NONE` (no page and no browser). A backend must not guess.
- `asks_permission`: the browser itself asks whether a site may know the location, use the camera and so on. Words in a page never set it.
- `dialog_in_page`: whether `dialog` is an in-page web dialog rather than a window-blocking native sheet, modal window, or browser tab-list WebUI (`False` by default). `Observation.window_dialog` is `bool(dialog) and not dialog_in_page`.
- `addresses` has every page in the window, as a browser can show two side by side. `app_names` and `AppRef.names` have the app's other
  names, such as the one in the Dock.
- `loading`: whether the browser is still getting its page, or the next one while the old one still shows. `None`: it doesn't say, and then
  nothing extra is waited for, except for up to 1 s when it said during the same wait that it was loading. False doesn't promise that the content is there.
- `browser_loading`: the browser reports a busy tab while Accessibility reports a loaded page or nothing. It can extend the wait for a navigation
  that still shows the old page. Arrival checks use `loading`.
- `texts`: pieces of text in the browser's page, also out of view. The agent only needs to know whether there are at least
  100 (`MANY_TEXTS`). On macOS a lower count can be incomplete if the browser doesn't answer or time runs out. `None`: not known.
- `desktop.base.observe_page` looks again for up to 5 s while the address is `UNREADABLE`. The agent uses it before asking the model, also without blocked sites, but then
  only once for a window that stays unreadable.
- `capture(alone=True)` leaves out all other windows, or raises `DesktopError`. The agent asks for that when the user has a list, and always for `inspect_screen`.

## Tabs

- `Element.page`: in a web page. A tab in a page is not a browser tab. The browser's own list of tabs is not a page either, even if it is
  built like one.
- `Observation.tabs`: names and places of all tabs and tab groups outside the page, also those that are not among the elements, or `None`
  when some may be missing. A backend must not guess.
- `hide` empties `tabs` and sets `hidden`: the places to cover, or `None` when they are not all known. Then no picture is taken of a browser.
  `Capture.covered(places)` paints over them on a copy; `from_screen` is the opposite of `to_screen`.
- `capture(alone=True)` must not show a tab's name that `tabs` lacks, so it leaves out tooltips and previews of tabs.

## Trace

`agent/trace.py` writes one JSON object per line to `~/Library/Application Support/Jumpseat/runs/<timestamp>.jsonl` on macOS (or
`$JUMPSEAT_RUNS` when set, and `runs/` on other platforms): `request` (the user's words, and whether an earlier request was known), then per action
`instant` (the kind of Action and the seconds recognition took, instead of `decision`), `decision` (the screen as shown to the model, its raw answer, seconds, how often it was asked), `question`, `blocked`, `action`, `scroll` (going to
a place: the goal, the way of each move, the seconds, where it was before and after, all in numbers; for the bottom also `rounds`, the moves
to the end when the page loaded more there, and `grows`, whether it still did at the limit), `result` (what changed), `wait`, and `paused`
and `outcome` (with `message`, `reason`, `answer` and `instant`; the status `needs_planner` means nothing was done for want of a model, and such a run is left
out of Recent requests). When a password may be involved, all words are left out (`{"kind": "concealed"}`), and `ui/history.py` omits concealed traces
from the menu.

`precapture`: one line per Request, written by its first Decision or Instant Action, about the reading made while the user spoke or typed. Also complete in
a concealed trace, unless the trace is concealed only later.

| Field | What |
|---|---|
| `hit` | Whether it was used |
| `stage` | `obs`: only the window was read. `full`: also the text out of view and the scroll position, for a cloud model. `null`: there was no reading, or it was let go |
| `age_ms` | Since the reading was complete. `null` without one |
| `wait_ms` | How long the Request waited for a reading that still went on |
| `miss_reason` | `none` (nothing was read ahead), `incomplete` (reading failed), `expired`, `secure` (also if it was discarded as well), `blocked`, `unreadable` (the address), `loading`, `unverified` (the window in front can't be confirmed), `window_changed`, `paused` (the user touched something before the first look or while waiting for the second stage), `stopped` (the Request was stopped while waiting for the second stage), `clicked` (a mouse click outside the panel), `cancelled` (speaking), `closed` (the typing panel), `settings_changed` (Blocked rules or the model were loaded anew). `null` for a hit |

A successful direct control check writes `control` with `seconds` and `looks`. It includes no control name or value.

`revalidation` records either the first failed check when the agent rechecks a single action just before input, or the
outcome of the one bounded recheck for a moved button. Its `rule` is a fixed code. Each available observation has
`truncated`, `shortened`, and `address_unreadable` flags in `details.before`, `details.fresh`, or `details.recheck`.
The remaining details depend on the check:

- `place_changed` records which parts of the place changed. `focus_changed` records whether each observation had a focused element.
- `point_target_changed` records whether the point hit an element. `point_lookup_failed` and `point_blocked` report failures in reading or vetting the point.
- `target_not_near` counts candidates with the same role, name and secure status when the action is ineligible for a
  moved-button recheck. For candidates with finite center offsets, it gives the nearest candidate's absolute horizontal
  and vertical offsets in screen points. Nearest is measured by the larger of the two offsets, matching the per-axis tolerance.
- `target_unmatched` means that not exactly one thing nearby fits. `matches` says how many do.
  `tab_close_target_unmatched` means the target could not be resolved by its tab.
- `target_moved_recovered` records a unique button whose identity, context, state, window, fields, safety and approval
  checks passed on `fresh` and one extra `recheck` observation. The original proximity check missed, both centers stayed
  within 36 points per axis of the original, and the two reads agreed within 2 points per axis. The event precedes input
  and includes `recheck_attempted: true`, `recovered: true`, and `center_dx`, `center_dy`, `final_center_dx`,
  `final_center_dy`, `settle_dx`, and `settle_dy`.
- `target_moved_fallback` records an eligible button whose initial proximity check missed and whose recovery checks failed.
  It includes `same_name_candidates` (with nearest offsets when valid), `recheck_attempted`, `recovered: false`, a fixed
  `reason` code (such as `identity_mismatch`, `ambiguous_original`, `ambiguous_target`, `drift_too_large`,
  `invalid_geometry`, `context_changed`, `target_state_changed`, `window_title_changed`, `fields_changed`, `blocked`,
  `question_changed`, `place_changed`, `location_unstable`, `recheck_incomplete`, `recheck_secure`, or
  `observation_failed`), and available relative drift offsets.
- `instant_target_changed` means the same Request no longer yields the same Instant Action at the same place.
  `instant_destination_changed` and `instant_control_changed` identify a changed destination or control before input.
- `approved_context_changed` records editable non-secure field counts, whether the ordered field names or values
  differed, and whether the window title changed. `question_changed` records whether approval was needed before and after the check.
- `observation_failed` records a desktop error while reading the fresh screen. `blocked` records a refusal by the safety check.

These events carry only flags, counts, relative offsets and fixed reason codes alongside the rule. Concealed traces keep
the rule and omit `details`.

`wait`: one line per wait for the screen to settle, numbers and a rule only, no text of the page. None for a blocked place, or when the user interrupted it.

| Field | What |
|---|---|
| `acting` | Seconds from the start of the action to the start of the wait. `null` for a second wait after the same action |
| `seconds` | How long the wait took |
| `looks`, `looking` | How often the window was read, and the seconds that took |
| `loading` | In how many looks the page said it was loading. `null`: the browser doesn't say |
| `things`, `texts` | In the page at the end: things in view, and the page text count described above |
| `rule` | What held the wait last: `first look` (waiting for confirmation), `enough` (nothing did, one look showed that the request can end), `changing`, `address` (unreadable page), `destination` (waiting for an open action), `no answer yet`, `loading, small`, `loading`, `small`, `keys` (the longer calm after keys without a field), `nothing new` |

The specialized tools record `tool`, `seconds`, `looks`, and a `verdict` of `evidence`, `timeout`, or `interrupted`
for each verification wait. The trace also records each dispatched click and any approval question.
`search_web` records `engine` (`default` or `google`), `route` (`address_bar`, `google_field`, or `google_url`),
`verified`, and a fixed `reason` when focus or query verification stopped before Return.

## Events the UI depends on

- Before every highlighted action the agent emits `Event("highlight", data={"rect": (x, y, w, h), "action": ...})` or
  `{"point": (x, y), "action": ...}` (with optional `"direction"` for scrolls). The UI blocks that callback only until its
  main thread has started the Assistant pointer glide and moved the panel if it covered the target, so a click
  can't land on the panel. While the 0.25 s pointer pause runs, the agent re-checks the target (`_still`), then waits out
  only the remaining time via `Agent.pointer_left` before sending input. A Stop or Pause ends the wait at once. After 3 s
  without the UI, the callback stops the Request's `StopToken` and raises `Stopped`; the panel shows the Request as
  `unverified` with the reason. Questions come before the event.
- `instant` says that the Request is an Instant Action; its `highlight` events carry `"instant": true`, and the pause after the panel has moved is 0.05 s. Second and later items in a group (`click_all`, `close_tabs`) also pass `"brief": true` for the 0.05 s pause.
- `status` and `action` carry plain-language `text`, shown as written. `paused` has none; the next event ends it.
- `Agent.run` never replaces `desktop.stop`. The app does that just before calling it.

## What differs between cloud and local

| | Cloud | Local |
|---|---|---|
| URL | `<address>/chat/completions`, or `<address>/responses` with ChatGPT sign-in | `<base>/v1/chat/completions` |
| Also in the request | `model`, `reasoning_effort` (left out when `thinking` is `""`), `service_tier` (left out when `tier` is `""`, the default) | `chat_template_kwargs` |
| `max_tokens` | 2000, or what the caller asks for if that is more | what the caller asks for |
| Gives up after | 20 s per Chat Completions attempt, 60 s total for Responses | 90 s |
| Tries again | when busy, rate limited, an encrypted connection breaks or a Responses stream stalls, see below | never |
| Error messages | what happened and what to do, never the answer | with the start of the answer |

## When a call to the cloud fails

`Model` raises `ModelError` with a message for the user. For a cloud service it has no chained exception, so that
neither the request (with the key) nor the answer can end up in a log.

| What | Then |
|---|---|
| 503 | tried twice more, 1 s and 3 s later |
| 429 with a wait of up to 10 s | waited, at least 1 s, and tried again |
| 429 with a longer wait, or none | said, with the time if the service gave one |
| 429 with `PerDay` in the quota's id | never tried again; "today's free limit is used up" |
| 401, 403, or 400 saying the key is not valid | the key was refused; replace it in Settings or run `jumpseat key` |
| 402 | the credit is used up |
| 400, 404, a redirect | check the `[cloud]` settings; redirects are not followed |
| other 5xx and codes | said, not tried again |
| no connection, or it breaks off | said, not tried again |
| encrypted connection breaks (`ssl.SSLError`) | tried once more on a fresh connection; if it breaks again, reported as a broken connection |
| stale kept connection (`RemoteProtocolError`, `ReadError`) before any response began | tried once more on a fresh connection (`stale_connection`) |
| Chat Completions timeout | report the timeout |
| Responses connection timeout or 20 s without a data event | retry once on a fresh connection within the attempt and time limits |
| Responses deadline of 60 s | report the timeout |
| no answer within `patience` | `Garbled`: hung up, not tried again here; the agent asks once more |

The wait is read from the `Retry-After` header (seconds or a date), else from `retryDelay` in the body.
Busy responses allow up to 3 attempts with the last starting within 25 s of the first. Esc ends it
at once, during a try or a wait. If the user paused it, a broken connection or a stalled stream is not tried again here: the agent
reads the screen again first. After a retry on a fresh connection, later tries of that call don't share one either. Only the question to the model is repeated. If the request had done something before
the model failed, `Agent.run` says what, then why it stopped.

To be more patient, as the evals need on the free plan, a subclass changes `tries`, `longest_wait` and `latest_try`,
overrides `_wait(seconds, stop)` to count the waiting, or `_post(body, stop, patience)`, which is one try and returns the whole
response with its token counts.

## The key of the cloud service

It is in the Keychain under the service `jumpseat`, with the host of the address (and its port, if given) as account.
A custom path on a named service host uses a separate `custom:<host>` account. The ChatGPT
session is one JSON item. `model/keychain.py` calls Apple's Security framework, so no key is ever in a list of processes. macOS may
ask to unlock a locked Keychain, but never for a password to read an item: an item made by another Python counts as unreadable
(`key.Unreadable`), and saving replaces it. The API key is sent to its host only: redirects are not followed and
proxies are not used. No message, log or `repr` may contain it. The address must be `https`, except for HTTP on `localhost`, `127.0.0.1` or `[::1]`.

Tests never see the user's settings or Keychain: `tests/conftest.py` puts others in their place.

## Model server access

Our own server gets a random key through `LLAMA_API_KEY`, so other programs on this machine can't use
it and nothing but a server we started ever receives screenshots. Another server is used only when
asked for: `url=`/`JUMPSEAT_SERVER_URL`, with `api_key=`/`JUMPSEAT_API_KEY` if it needs one.

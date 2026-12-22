# Voice, panel and command line

How the part the user touches works. The rest is in [architecture.md](architecture.md).

![Every state of the panel, dark](images/panel-dark.png)

## What the user can do

| Do this | Result |
|---|---|
| Hold right Option, speak, let go | The request runs |
| Hold right Option during a task | The task stops, the new request is recorded |
| Tap right Option twice, or click the keyboard icon | A text field opens |
| Press Esc or click Stop during a task | The task stops, also in the middle of the model's answer |
| Press Esc while speech is turned into text | It is thrown away |
| Move the mouse or type during a task | It pauses, and goes on after 2 s without input |
| Click “Approve some” / “Approve nothing” | Switches what is asked about first, also for the running task |
| Press Esc or click Stop while a request waits | The request is cancelled |
| Click Allow or Don’t allow | Answers a question |
| Tap right Option twice during a question | Moves the keyboard to the question, on Don’t allow |
| Drag the panel | It stays there, also after a restart |

## Voice

`voice/mic.py` records while the key is held, at 16 kHz or at the device's own rate followed by a
conversion. `voice/vad.py` (Silero) cuts everything before the first and after the last speech.
`voice/stt.py` (Parakeet) turns the rest into text. The final full stop is removed, because it would
otherwise be typed into fields.

- The microphone runs in a process of its own (`voice/mic_helper.py`, started by `voice/mic_process.py`), because
  turning it off can hang for good. After 1 s without an answer that process is replaced. What was said is kept.
- Nobody spoke: the trimmed clip is empty and the speech model never sees it.
- A press shorter than 0.25 s is a tap, not speech.
- Recording ends by itself after 60 s. Longer files given to `openskydive listen` are cut in pauses.
- The microphone opens when the key goes down, not before. The first syllable can be lost if a device
  is slow to open.
- ggml prints to stderr while the library is being imported, before its log callback can be set. Only
  that moment is muted.
- Metal aborts the process at exit if a model is still loaded, so `voice/native.py` closes them first.

### Measurements

MacBook Pro M3 Pro, 2026-12-22, while other work was running. All audio is synthetic (`say`), so this
says nothing about accuracy with a real voice, a real microphone or a noisy room.

| | |
|---|---|
| Load the speech model, file already in the disk cache | 0.15 s |
| Trim silence from a clip of 0.7 to 6.5 s | 1 to 10 ms |
| Turn a trimmed command of 0.7 to 4.8 s into text | 26 to 58 ms |
| The very first command of 3.4 s | 230 ms |
| 166 s of speech | 1.6 s |
| Three voices saying eight short commands | 23 of 24 right ("Cancel that" became "Cancelled at") |
| Silence, and white noise at two levels | no text, as it should be |

## Panel

`ui/state.py` holds everything the panel shows as a plain value, with functions that turn one state
into the next. It knows nothing about Qt. `ui/panel.py` draws a state. `ui/controller.py` decides which
state comes next.

The panel must not take the keyboard from the app being controlled: the agent's keys would land in the
panel. So it is a non-activating macOS panel that refuses the keyboard. The exceptions are the text field
and a question the user moved to with the keyboard. When either closes, the keyboard goes back before the
agent continues. `ui/native.py` has the window flags.

Before each action the ring appears around the target and the agent waits 0.25 s. If the panel covers the
target it jumps to another edge first, because a click there would otherwise hit the panel. It returns
when the task ends.

### Questions

Timeout, stop, quit and Esc all mean no. Don’t allow is the filled button and the one that gets the
keyboard. Allow is locked for the first 0.6 s, so a click meant for something else can't hit it, and
Return never presses it: click it or press Space. The question is shown as plain text with invisible and
direction-changing characters removed, because it can quote a web page.

A microphone or speech problem leaves the question alone. Holding right Option replaces the task only once
the key was held for 0.25 s and the microphone has opened; until then the question stays, and letting go
changes nothing. The problem itself goes to the log. Tapping never needs a microphone.

### Answers

The answer to a question of the user stands below what was done and starts with "Answer:". If nothing was done, the title is
"Answer, no actions". It stays for 20 s, as it takes longer to read. The panel widens if both texts together would be too tall.
In the terminal the answer is on a line of its own.

### Taking over

`ui/takeover.py` decides what touching the mouse or keyboard means. Esc stops. Anything else pauses, except in the first
0.7 s of a task (the Return that sent it), while a question is open (the way to the button), and in the 1.2 s after an
answer or a click on the switch. The panel shows "Paused" at once, also while the model is still thinking.

### Approval switch

It shows the mode that is on. Every start begins with "Approve some"; nothing is saved. Clicking it during a task also ends
the pause that the way to the panel caused. [agent.md](agent.md) says what each mode asks.

### A request that waits

With a cloud model there is nothing to load, so a request can start as soon as the key is read. A missing key or a mistake
in the settings is shown under "Couldn’t start"; Try again reads both anew.

A new request waits while the local model loads, or while the previous task is still stopping. Stop is visible all
that time, and Stop or Esc cancels it. Moving the mouse or typing doesn't, in both cases: the request hasn't
touched anything yet, and people keep working while something loads. A newer request replaces it, as soon as
the key is let go after speaking. It doesn't start while the user is speaking. A tap, or right Option plus a
letter, leaves it waiting.

The input watcher starts before the model server, if there is one, so that Esc works during loading. If Accessibility is
missing, starting therefore fails before the model is downloaded.

### Look

System font, one accent colour, light and dark follow the system. Each state has its own shape as well as
its text, so colour carries nothing alone. The panel changes size in 170 ms, or at once when Reduce motion
is on. `uv run python tests/ui/render.py` draws every state into `docs/images`; look at them after a change.

## Threads

| Thread | Does |
|---|---|
| main | Qt, all state |
| `load` | starts the input watcher, then reads settings and key, or starts the local model server |
| `voice` | loads speech, opens and closes the microphone, transcribes; one job at a time |
| `agent` | one per task; blocks in `confirm` until there is an answer |
| input watcher | reports keys and mouse; stops or pauses the token itself, so that never waits for the UI |
| audio | hands over sound and its level |

Threads talk to the main one through Qt signals only. A new request waits until the previous agent thread
has ended, so two never act at once.

Every request has its own stop token from the moment it is made, and the task takes it over. A stop from the
watcher thread carries the token it was meant for, so one that arrives late can't stop the next task. Progress,
questions and the end of a task need no such mark: they come from one thread, in order, and the next task
starts only after the end was handled.

Quitting, Ctrl-C and `kill` take the same path: stop token, server, watcher, threads. If a thread is still
stuck after 4 s the process leaves anyway, with the server already stopped. A lock file allows one
OpenSkydive at a time, the app and `openskydive do` together.

## Command line

`cli.py` imports nothing heavy until a command runs. `ui/terminal.py` runs one request with the same stop rules; only
the whole word `yes` allows. `ui/doctor.py` shows no window of its own and never downloads. With the cloud model it
reads the key, for which macOS may ask to unlock the Keychain, and makes one tiny call to the service; the local model,
its server and its memory are not checked. `openskydive key` asks for the key of the cloud service without showing it,
or takes it from a pipe.

## Known limits

- Not yet tried on a real screen: that showing the panel leaves the user's app in front, that the keyboard
  goes back after typing, the shadow, and dragging between displays. The window flags were read back from
  macOS on a panel that was never shown, and are right.
- Not yet tried with a real microphone or a real voice.
- When a task ends with a question, the answer starts a new request. It knows the old one for 2 minutes ([agent.md](agent.md)).
- Nobody has tried pausing and the switch on a real screen yet.
- While a request to the model is under way, Stop takes effect when it returns. Nothing is clicked or typed
  in between, but "Stopping" can stay for a few seconds.
- If the app itself hangs for longer than 0.25 s, the panel may not have moved before a click.
- The first download shows no percentage.
- `kill -9` on the app leaves the model server running.
- Speech is English only. The talk key can't be changed.

## Checked on a real screen
2026-12-22: started from a terminal, the panel appears bottom centre above other windows and the app
in use stays in front. Qt activates the app at startup regardless of its accessory policy, so
`native.after_app` forbids activation for the first 0.4 s. Ready 6 s after launch with the models already
downloaded. Not checked: the real microphone, a held right Option key, and several displays.

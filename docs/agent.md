# The agent

How a request becomes actions, what is checked, and what is known not to work. Code: `src/openskydive/agent/`
and `src/openskydive/model/`. Measured on a MacBook Pro M3 Pro with Holo-3.1-4B Q4 on 2026-12-22.

## From request to outcome

1. **Router** (`router.py`). Plain requests such as "open Safari", "click Save", "press cmd s", "turn on
   dark mode", "File > New Window" become a step by pattern, without the model. Any doubt (several parts,
   a "don't", two controls with that name, an unknown app) and it stays out of the way.
2. **Corrections** (`revise.py`, before the router). "Purple, er, no, green" becomes "green" when it is clear
   what is replaced. If not, the plan is shown and needs a yes. "Never mind" ends the task.
3. **Translation** (`goal.py`). One model call turns everything else into steps. It sees only the request, not
   the screen. It first restates the request in a line that is thrown away; nothing in it counts as said.
   Code then corrects the answer: typed text and misspelled names get the user's own wording, a missing "don't"
   is added, "move X to Y" becomes one step, and names are matched to what is on screen ("tick" to a "Done"
   box). If a step was not asked for, the model gets one more try. After that the task stops.
4. For each step the **loop** (`loop.py`) asks `checks.py` whether it is already true. If not, it takes the
   obvious control when there is exactly one (`router.resolve`), or asks the model (`decide.py`). An answer that
   was not among the choices ends the task.
5. **Effects** (`effects.py`): what the action does, what it does that to, and what both depend on.
   **Policy** (`safety.py`) judges the effects. Then the checks under "Before anything is sent", then the action.
   After an app was opened, up to 4 s are spent waiting for its content before the model or sight is used.
6. Wait until two observations agree and the expected effect has shown, up to 3 s (10 s for `open`). Check again.

When nothing listed helps, the model points at the step's target in a screenshot, at most once per step.
What the system reports at that point must be something the step could use, or the click is not made.

## The step language

| Step | Finished when |
|---|---|
| `fill "FIELD" with "TEXT"` | the field holds exactly that text, apart from case and spacing. An address field may complete a name ("Anna" to "Anna Berg") if nothing else was or is in it |
| `search "TEXT"` | it was typed into a search field and results changed |
| `turn on "X"`, `turn off "X"` | that switch has that state. Mixed or unreadable counts as neither |
| `choose "OPTION" for "SETTING"` | the setting shows the option, or an option that names that setting is selected |
| `open "APP OR SITE"` | the app that the name stands for on this computer is in front, or the address matches |
| `go to "PLACE"` | the place is selected or is the window title, or was clicked and something opened |
| `do "VERB" to "ITEM"` | that command was used on that item alone, and the item changed or a message about it appeared |
| `do "VERB"` | that command was used and something it explains changed |
| `press "KEYS"`, `scroll up`, `scroll down` | it was sent |
| `never "VERB"`, `never "VERB" to "ITEM"` | a prohibition for the whole task |

`search` and `choose` were added to the planned language: searching needs Return, and pop-up menus and radio
buttons are neither fields nor switches. The router also makes `menu A > B` steps.

Something else changing at the same moment, such as new mail arriving or another switch flipping, is not evidence.

A check says satisfied, unsatisfied or unknown. If a command was sent and its effect can't be shown, the step
is never repeated and the task ends as `unverified`, naming what could not be confirmed. A row counts as gone only
if its list is known and no more rows are out of view than before. A form that appears late still counts.

## What the model may choose

The grammar contains only ids that make sense now. Left out are disabled and prohibited controls, risky ones the
user didn't mention, switches unrelated to the step, controls in unrelated rows, controls that would undo a
finished step, and a command such as Archive while another row is selected. When a step writes text and fields are
on screen, only the fields are offered first: given more, the model wandered. It never writes the text itself.

## Safety rules

Every action from every route goes through `Policy.check`, which does not involve the model. It judges effects,
not only labels: OK in "Delete all messages?" deletes, and Return outside a search field may press any risky
button on screen and any button of the same form. If the window could not be read completely, Return asks.

**Refused:** password fields, secure input, system permission and authentication dialogs, password managers,
Keychain, terminals, our own window, privacy and security settings, `open` with anything except an app name or an
http(s) address, and anything the user said not to do: by button, menu, shortcut, typing, Return, or by answering a
dialog. Refusal comes before asking, so a yes can't lift it. An app name is resolved first; the name and id of the
app found are judged, and that exact app is opened ("Termina" is Terminal).

**Asked first: every command that isn't known to be harmless** ([decisions.md](decisions.md), entry 12). The known
ones are in `HARMLESS_FIRST`, `HARMLESS_ALONE` and `HARMLESS_KEYS` in `effects.py`: open, show, search, sort, select,
new, edit, rename, reply, forward, copy, zoom, play, pause, star, flag, pin, back, next, close, cancel, undo, and
their shortcuts. "New > Folder" follows its parent, "More > Archive" does not. In a filled form, "Reply" and "Next"
ask, because they may submit it. Archive, move, save, share, mark as read, done and anything unheard of ask.
Selecting rows, scrolling, going to a named place, switching a setting the user named, picking a value from a list
opened for it, and typing given text into a field don't.

Also asked: closing with unsaved changes; apps and sites the user didn't mention; addresses carrying data; text the
user didn't say word for word; replacing text in a large field; controls without a name; clicks by sight on something
the system can't identify; a switch whose name shares no word with the request. Asking for something in your own words
does not skip the question. The words in `RISKY` only choose the wording of the question.

**`never`** covers more than its word: "never delete" also blocks bin, trash, erase, clear, forget, reset, discard,
cut and uninstall (`WIDER` in `safety.py`). Every verb of a prohibition counts ("don't delete or archive it"), and
its words never count as asking for something (`prohibitions` in `goal.py`).

Sliders are refused with a reason: a click would jump to the middle, and setting one isn't supported yet.

### Which item, and only that one

`items.py` answers this. What the desktop doesn't report counts as unknown, never as none.

- A row is recognised by its start (the sender, the file's name), then by the part after the first comma. A match only
  in later text may be somebody else's words, so it asks. So does a match while the list goes on out of view, unless
  the row has exactly the name that was said. Several equal matches end in "Which one do you mean?".
- A command from a toolbar, menu or shortcut needs exactly one selected row in that list, as counted by the app, and it
  has to be the right one. Otherwise the row is clicked first and the count checked again. If the app gives no count,
  the row is clicked in any case, and the question says that the number is unknown.
- Only the row or box a control sits in proves its item. "Archive invoice" in a toolbar archives what is selected.
- "Archive all", "Empty Trash" or "Delete 12 messages" are used only when the user asked for all of them. The question
  then says that it is for everything and names no row. "Archive" is not used for "all".
- An app that asks "Delete 3 messages?" when one was meant leaves the answer to the user.
- If the user mentioned something on screen that no step covers, nothing with consequences is done.

Fields without a name are listed as "(unnamed)". Without the model, the text of a note is typed into the only or focused
large field, and a new name into the focused one-line field. When the user asked for a new folder or a rename, Return
then keeps that name, after asking.

### Before anything is sent

The five rules of [decisions.md](decisions.md), entry 11, as the code applies them:

1. **Same as approved.** The question names the recipient, the filled fields, or every selected row (the first
   three, then a count); long text is cut and its length shown. After the question and the highlight the screen is
   read again. Window, dialog, target, cursor, selection, effect and, for a form, all its fields must be the same.
   Otherwise the action and its approval are dropped and the step starts over. A switch that got there by itself is
   left alone. A "Saved 12:01" text may change.
2. **Selection needs proof.** See above. An app that reports no selection at all must show the item as opened.
3. **Never twice.** Everything sent is remembered for the whole task. A command that may have arrived is not sent
   again, also not through a menu or shortcut. An unreadable screen after sending counts as "may have arrived".
4. **No consequence on a doubt.** Sending, saving, deleting and the like stop when an earlier step they build on
   was not confirmed or no longer holds. The row or title that "go to Anna" led to is remembered and must still be
   the open one before typing and before sending; its preview text may change. A recipient field must hold exactly
   one name, the right one; if it can't be read, or a mail shows no recipient, nothing is sent. The task ends as
   `needs_user` and says what was missing. "Archive X" in doubt does not stop "delete Y".
5. **No uninvited saving.** Filling in a form does not save it; the answer says which button was left. Only a form
   the user asked for ("new event", "rename") is saved, once, after asking, and not if a later step does it. If it can't be, the
   task ends `unverified`.

When the app asks something about a command just used, only an answer that carries out the user's own command is
given, after asking you again. Any other question ("Replace the existing file?") is left to the user.

Limits: 25 actions and 180 s per task, 8 actions per step, and the same screen at most three times per step. Time
is checked during model calls and right before sending. Time spent waiting for the user's answer does not count:
the screen is compared again afterwards, and the panel's own countdown ends the wait.

## Events, stopping, traces

Events follow [contracts.md](contracts.md). The last event carries `data["status"]` with the outcome's status.
A stop also takes effect during a model call; the server finishes that answer unheard.
Traces go to `runs/`, or `OPENSKYDIVE_RUNS`. They contain screen content, but no password field values. If a password
field has the cursor, or the request or a step mentions a password or code, the trace keeps only what happened and
when: no request, prompt, model answer or message. That also wipes what was written before. The panel still shows
messages as usual.

## Model server

`ModelServer` reuses a server on port 8080 only if it reports the expected model file, image support and enough
context; otherwise it starts its own on the next free port. Settings are listed at the top of `model/server.py`;
`OPENSKYDIVE_MODEL=9b` selects the larger model.

## Measurements

Steps and next actions, `tests/model/`, measured before the review and not repeated since. The held-out cases were run once:

| | Development | Held out | Median time |
|---|---|---|---|
| Request to steps | 20/23 | 7/11 | 0.41 s |
| Next action | 12/14 | 6/7 | 0.36 s |

Two of the four held-out translation misses are differences in wording that should still work (an extra "new note"
step, "dark theme" for "dark"). The other two would go wrong: an email with a recipient became "go to Priya", and
moving photos to the archive was split in two.

Full tasks in the sandbox, `python -m evals.run --split dev`, 30 tasks:

| Loop | Success | False "done" | Side effects | Questions | Median | p90 |
|---|---|---|---|---|---|---|
| Before the second review | 27 | 0 | 0 | 6 | 1.52 s | |
| Now | 27 | 0 | 0 | 15 | 1.62 s | 4.75 s |

The approvals in `evals/tasks.py` were widened for eight tasks, because more is asked now. The three failures are the same
as before: `checkout-no-order`, `subject-to-note`, `dark-then-notes`. This is the set the agent was developed against,
so expect less elsewhere.

| Finding | Before | After |
|---|---|---|
| Examples in the system message, where the server can reuse them | 1.33 s | 0.46 s per translation |
| Second look at a full-resolution crop when pointing (20 targets) | 19 hits, 3.5 s | 16 hits, 6.9 s, so not used |

Decision prompts were at most about 710 tokens including the system message.

With the new planner (entry 13 in decisions.md): dev 26/30, 0 false done, 0 side effects, 16 questions, median 1.88 s.

## Known limits

- Text can't be copied from one place to another ("a note titled with the subject of that mail"). It says so.
- An app must be called by its name; "my notes" does not find an app called Jotter.
- `fill` replaces a field's content. Only "add to Bo's notes that ..." adds to it, and not when the text is too long
  to be read completely.
- "Everything" works for marks such as tick and star, one item at a time, and only if the whole list is in view.
- A request to change a detail ("update Bo's number") also presses the form's save button, after asking.
- Going to Trash asks first when it is a button and something is selected.
- A partly understood request is only noticed when the forgotten word is visible on screen at the start.
- Commands that change nothing visible, such as Copy, and items found by meaning rather than by shared words
  ("train booking" for "Nordic Rail") end as `unverified` even when right.
- Deleting asks twice when the app has its own question.
- Clicks by sight can't be verified, and take about 4 s.
- Harmless commands are recognised by English words. In another language nearly every command asks. A button with a
  harmless name that does harm ("Next" that places an order without a form on screen) is not noticed.
- A setting the user names is switched without asking, also one that shares something.
- If an app gives no count of selected rows and a click adds to its selection, a selected row out of view would be taken
  along. The question says that the number is unknown, nothing more can be done.
- "All" works only through a bulk control, and such a control may reach more than was said ("Delete all" for "all
  invoices"). The question says so.
- Messages to several people at once stop: a recipient field with more than one name can't be confirmed. The same goes for
  apps that turn the recipient into plain text.
- A name that only starts a group's row ("Anna, Tom and Lea") is taken for Anna. The question shows the whole row.
- Two conversations with the same name can't be told apart.
- Between the last look and the input there are still some milliseconds. The backend checks its target again, but
  not the selection or the other fields.
- Two rows that read exactly the same are told apart by position only. If they swap places, nobody can tell.
- A field that rewrites what was typed ("3 pm" to "15:00") counts as unconfirmed, so a form with one is not saved.
- Most of this is proven on a pretend desktop (`tests/agent/`) and in the sandbox, not in other people's Mac apps.

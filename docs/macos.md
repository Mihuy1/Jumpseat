# macOS backend

`desktop/macos.py` implements `Desktop`. Measured on a MacBook Pro M3 Pro, macOS 27.2, December 2026.

| File | Job |
|---|---|
| `macos.py` | `MacDesktop`: checks, clicking, typing, menus, opening |
| `macos_read.py` | Walks the accessibility tree within a time budget |
| `macos_tree.py` | The tree, and what its nodes are: roles, names, states, tables. Pure code, testable anywhere |
| `plain.py` | Reads that tree for the [Screen list](screen-list.md): every control by itself, and what it is inside. Pure code |
| `areas.py` | Finds the [areas](screen-list.md#areas) of the window, such as its sidebar, and its main text. Pure code |
| `macos_browser.py` | Asks Chrome and its relatives whether a page is loading, and for the permission to ask |
| `macos_input.py` | Posts tagged keyboard, mouse and scroll events |
| `macos_scroll.py` | How far a part is scrolled and moving it: a page by its texts, a native window by its scroll bar (decision 48) |
| `macos_screen.py` | Screenshots through ScreenCaptureKit |
| `macos_keys.py`, `macos_apps.py` | Key names and typing pieces; finding apps by name |
| `macos_ax.py` | Thin wrapper over the accessibility C API |
| `hotkeys_macos.py` | Push-to-talk, noticing that the user takes over, and Return on a question |

## Permissions

macOS grants these to the app that starts Python (Terminal, for example), not to Python itself.

- **Accessibility**: reading windows, posting input, and watching for Esc, the mouse and push-to-talk.
- **Screen Recording**: only for `click_by_sight` (Holo: `look`) and `inspect_screen`. macOS may also ask from time to time whether the app may bypass
  the private window picker.
- **Microphone**: voice.
- **Automation**, for each browser: only to ask Chrome and its relatives whether a page is loading (see [Loading](#reading-a-window)).

`MacDesktop.permissions()` reports Accessibility, Screen Recording and Microphone without asking for any of them.

## Reading a window

1. The frontmost process comes from the window server. `NSWorkspace` only updates while a run loop turns,
   so on a worker thread it can name the wrong app.
2. The walk is breadth first and fetches 16 attributes per element in one call. It checks the 0.6 s and 3000-element
   limits between elements and sets `truncated` if it stops early. It skips the contents of boxes entirely outside the
   view, except in rows and boxes squeezed flat.
   What is in web pages is read last, so that a long page leaves time for the browser's own tabs and buttons.
   In a page, the reader gives visible content priority, including visible rows in a flat table when the browser
   reports them. Then it reads the rest of partly visible rows before other offscreen content. Chrome squeezes much of a long page flat (a frame of height 0
   or 1, above the view a line at its top edge), and a flat box is not skipped outright, as it may hold something in view.
   - **Asking the browser.** The browser is asked what is in view (`AXUIElementsForSearchPredicate` with `AXVisibleOnly`), once for
     each page (`AXWebArea`): at the 50th deferred child, or when 400 things were found in boxes and rows in view that are not, or
     not yet, seen to be in view themselves. For a table with more than ten columns, the reader can also estimate
     that count from the number of rows and the width of a visible row.
     Out of view, only what leads to something in view is then read. After that and the rest of partly visible rows come up to
     three nearby sibling blocks per role and subrole (up to 60 extra nodes each). These help identify cards. A card can lose its `group` line
     if too few similar siblings are read. Of the things in a box in view, also those already waiting, the ones that are or lead to something in view
     are read, and 20 on each side. What is skipped this way does not set `truncated`.
   - **Wide rows.** When filtering a row, the reader keeps the visible cells, one on each side and the first three.
     Offscreen cells wait until the visible texts are read. The reader finishes those cells one row at a time.
     The Screen list keeps the original cell order.
     For web rows with more than ten children, a shortened name can hide a change in a later cell. Before an Action,
     Jumpseat checks the text at every position it read, even when the browser was never asked what was visible.
     An incomplete read of those cells or a recheck that runs out of time (0.3 s) prevents the Action.
     Wide boxes deeper in a row are read whole.
   - **No reliable answer.** If the browser doesn't answer, names nothing for a page in view, or a frame or the way up to the
     page is missing, everything in that page is read as far as time allows.
   - **Time.** The search and parent lookups have a deadline halfway through the time left. The reader checks it
     between calls. A call in progress can run past it. If the check fails, the ordinary walk resumes.

   For each table, outline and list the app is also asked how many rows it has and how many are selected
   (`AXSelectedRows` or `AXSelectedChildren`), so that a selected row out of view still counts.
3. Values are fetched separately, after the role is known, so a password field's value is never requested.
   After the walk, visible controls of web pages that answered `AXExpanded` with False are asked for their attribute names: only one that names
   `AXExpanded` is closed. This gets at least 0.03 s, also when the walk used all its time ([screen-list.md](screen-list.md#the-screen-list)).
4. An open menu or sheet is listed alone, because the window under it can't be used. Popovers and floating
   panels are found through the window server's list and come first.
   Chrome asks whether a site may know the location, use the camera and so on in a small window of its own that takes the focus.
   Jumpseat blocks the question even when it appears in another visible window or inside the page window. It looks for the address
   in a different main window only when the focused window contains the question and its own page could not be found. Otherwise an
   unreadable address stays `UNREADABLE`, because the main window may show another website.
5. `macos_tree.build` picks and names elements:
   - Names come from the title, description, declared label, placeholder, text inside, tooltip, and
     for fields the text to the left or above.
   - A row is named by its text, and its buttons carry that as `context`. Identical buttons outside
     rows get the text of the block around them.
   - A link or button inside a heading or other text is listed as that control, not as text.
   - A web table row that is only links and a little text between them is not listed on top of them. A browser's
     link preview (an address over the bottom of the page) is left out.
   - A clickable post (an article with its own press action) is an element, and so are the controls in it.
   - A small group, image, web text or generic element (`AXGenericElement`, a view the app drew itself) with its
     own press action and no control in it is a button. Outside web pages only a named one is asked. A named,
     empty generic element without a press action is text.
   - A web `AXButton` that wraps a visible, non-secure editable control (such as a composer) also lists the
     editable controls (`AXTextField`, `AXTextArea`, `AXComboBox`) and named `AXButton` action buttons inside
     it, skipping secure fields and ignored roles and subroles. Other buttons still hide what is inside them.
   - A container's name is context for what is in it, except when it only repeats the window title: it starts
     with the whole title, or is part of it and the container fills at least half of the window.
   - A checkbox in a mixed or unreadable state has `checked=None`, still with the role `checkbox`.
   - A link laid over a whole card has the frame of its headline only. With that out of view, it counts as seen where something in it is seen.
   - Labels that repeat a control's name (a heading only when the control lies over it), window buttons and scroll bars are dropped. So are icons without a name for a local model; a cloud model gets up to 32.
   - At most 600 elements, of which at most 300 are plain text when controls need the room. Text may use whatever
     room controls leave. This is far more than the model sees: `listing.py` trims what it is shown.
     Rows, fields, browser tabs and whatever is selected or focused are never dropped for this, so a long list
     can go over the limit. Something left out sets `shortened`; `truncated` only means "could not be read".
   - Fields keep an empty name when nothing names them; a date above a note is not taken for its label.
6. `list_infos` reports for every list the number selected, the number of rows out of view and whether it has the
   keyboard. A list that was not read completely is left out, and a number the app doesn't give is `None`. Lists are
   told apart by an opaque id, because sidebars and content lists often have no name. One limitation on web pages is
   that the reader can skip a focused row outside the view and report the list as unfocused.

The page's address is `AXURL` of its web area. An open menu or sheet is read alone, so for browsers the window behind it is then searched for
its page only. A browser window without a page counts as unreadable. Safari's start page is recognized by its empty address field
and the field's identifier. Websites installed as apps count as browsers here.

**Loading** (`Observation.loading`). The browser's own controls and groups can report loading before the server answers.
Inside web content, only the web area's `AXLoaded` is read.

- In Chrome's WebUI toolbar (`WebUIToolbarWebView` → `AXGroup` with `AXDOMIdentifier="reload"`), the reload control is an
  `AXPopUpButton` at rest and an enabled `AXButton` while loading. In Chrome for Testing `161.0.8219.4`, it changed within
  `0.01–0.07 s` of navigation and reset within about `0.1–0.2 s` of completion or stopping in Finnish, Swedish, and English.
  Switching tabs updated it immediately. A slow iframe also triggered it.
- Safari's native `AXGroup` has the identifier `BrowserView?IsPageLoaded=false&WebViewProcessID=…` while loading. Jumpseat
  checks the group around the main page, the largest visible web area, or a visible loading group if there is no readable web area yet.
  In Safari 27.3.1 in Finnish, the identifier said `false` after `0.05 s` and returned to `true` within `0.06 s` of completion.
  Safari's start page had no such group. Error pages and `about:blank` settled at `true`.
- `AXLoaded` works in every language and describes the old page until the new page starts to arrive. Older English toolbars may
  also expose a tooltip that starts with "Stop loading".

- Chrome 159 and Brave 159.1 used the classic toolbar in new profiles. Accessibility still described the old page while the
  server was preparing a response. If Accessibility reports the page as loaded, or says nothing while the pages are swapped, Jumpseat can ask the browser for the loading
  state of its front tab (target rechecks that don't need it pass `observe(loading=False)` and record `browser_loading=None`). It uses this reply only when the Current window has a selected tab and the only page in view.
  A small bubble over it, such as the preview of a tab, doesn't matter. Chromium can report the tab as busy while a subframe
  loads, so this reply can extend the wait for navigation while the old page is still visible. Accessibility still supplies the loading state used to confirm arrival.

The browser check needs **Automation** permission for each browser. Jumpseat can ask after showing the result of a Request, when
no other Request is waiting, at most once per browser per run. A Request submitted during the macOS pop-up waits for it to
finish. `jumpseat do` prints its result before waiting for the pop-up. If the check is unavailable or times out, Jumpseat uses
Accessibility and may read the old page before the server answers.

The Screen list can be up to `0.1 s` behind a finished load. A script can add content after the browser reports completion.
See [page-loading.md](research/page-loading.md) for the measurements.

**Tabs.** Chrome's tabs are `AXRadioButton`s with the subrole `AXTabButton`, whose name also has the name of their group. A group is an
`AXTabGroup` named after itself and its tabs. It isn't an element, but `tab_places` reports it, because it is drawn with its name. "Tab search" is
a page beside the website. Jumpseat recognizes it by its internal browser address, such as `chrome://organizer-panel.top-chrome/`.
This structure was read in Chrome for Testing 161.

On native browser tabs (never web content), a tab's close button is recognized in this order:
1. `AXSubrole == "AXCloseButton"`.
2. `AXDOMClassList` containing `"TabCloseButton"` (fetched only for native `AXButton` children of native `AXTabButton`s, so web pages cannot
   spoof it and web walks incur no extra calls). Measured in Finnish and English Chrome `161.0.8219.4`: `AXSubrole` is absent, and
   `"TabCloseButton"` is present regardless of locale (`"Sulje"` / `"Close"`).
3. Button name matching `CLOSE_NAME` (`close\b`).
4. Shortcut fallback (`unshown=True`) when the browser hides close buttons, such as narrow tabs. In Finnish Chrome (`1200 px` wide):
   2 tabs (`256 px`) expose `2/2`, 8–16 tabs (`80–143 px`) expose `1` (selected tab only), and 25–30 tabs (`51–58 px`) expose `0`.
   The shortcut also worked in the Safari 27.3.1 check. Native close buttons worked in Finnish in Chrome 159 and Brave 159.1.

**A picture of the window alone** has the window and those windows of the app over it that have something to click in them. That leaves out
tooltips and the preview of a tab. Not tried on a real screen yet.

Chromium browsers and Electron apps have no tree until asked. The first `observe` of such an app switches it on
and waits up to 1 s; if the page is still empty then, `truncated` is set. For browsers the switch is `AXEnhancedUserInterface`, which can confuse window managers,
so `MacDesktop.close()` (also run at exit) turns it off again.

## Acting

Before anything is sent: the same window is in front, the element exists, is enabled, moved at most 12 points,
and a row still has the same name or matching text. In wide web rows every cell read must match.
Before a mouse click, the spot must belong to that app.
An element inside a web page must report a window through `AXWindow`. Chrome can still answer other
attribute reads on a reference in a background tab. Native controls may omit `AXWindow`.
Input that follows an observation without naming a window (`key`, `type_text`, `scroll`) requires the observed
window; after our own input the window may legitimately change, so that check is off until the next `observe`.
`element_at` can report an element of another app that covers the spot. It then carries that app's window, so
acting on it raises `StaleTarget`.

- **Reading a control's state** uses the held reference. `control_state` checks the role, name, position, native ID,
  window and any containing row it knew about. It uses the same `AXWindow` requirement for controls inside web pages.
  The agent can check a renamed checkbox by matching its reference in a full read and checking its peers' names.
- **Click**: `AXPress`, given 0.6 s. A press that opens a modal dialog doesn't answer until it closes,
  so on a timeout the backend looks for a new window or menu. If there is one the click succeeded, else
  `Uncertain`. It never presses again by itself. Some apps accept a press and do nothing, so a second click on
  the same element in a row uses the mouse. Any other input in between ends the row, except scrolling to that element.
  A native control that would be pressed while its middle is out of view is marked (`Element.cut`), because some apps accept
  that press and do nothing. The agent scrolls to it first. Controls on web pages are never marked: there the frame may be the headline only.
- **A click on a text field** uses the mouse. Some apps, such as Podcasts, name another control at that point although the field is
  there. When only this check refuses, a field that offers `AXPress` is pressed instead and has to have the keyboard
  afterwards, else it is `Uncertain`. A field that moved, is covered by another app or is in another window is not pressed.
- **Text** is typed, never written through `AXValue`: apps often don't notice such a change. The field is
  focused (by `AXFocused`; if it doesn't take that, by `AXPress` where it offers it; then by a mouse click), its content
  selected, and the text sent in pieces of up to 16 UTF-16 units, independent of the
  keyboard layout. A line break is Shift+Return, because plain Return sends the message in most chat apps;
  in one-line fields it becomes a space. Afterwards the field is read for up to 0.5 s so delayed updates can
  land. Readback distinguishes a confirmed match (including formatted numbers, literal punctuation, emoji,
  a phrase followed by a space and completion, and valid clearing), a mismatch (such as old text remaining, a wrong value, or an uncleared
  field), and an unavailable value (`None` or masking dots such as `•`, `●`, `∙`, `·`, `◦`). Absent values
  and masking dots (including a masked prefix with one visible character) never count as confirmed. Numerical
  formatting can add grouping separators but must preserve signs and digits. Other punctuation and emoji are not treated as masking dots. If the
  field becomes a password field during readback, Jumpseat stops without reading `AXValue`. Any unconfirmed
  outcome raises `Uncertain` without including the field value.
- **Letters without a field** (`type_without_field`; Holo: `type_keys`) are real key presses, one per character, because games look at the key. Every character must
  be on the keyboard layout, or nothing is sent.
- **Sliders** (`set_slider`), each tried only if the one before didn't get there, with the value read after each:
  1. `AXValue`. For true sliders and native steppers (`NSStepper`), this writes a float. Chromium says it can be set on
     `<input type=range>` and does nothing, so only the value read back counts. On web numeric inputs (`AXIncrementor`
     inside a web page, such as `<input type=number>`), Chromium ignores float `AXValue` but accepts a plain numeric
     string and fires `input` and `change`.
  2. Focus and typing, for web `AXIncrementor` only when string `AXValue` did not take effect, with the same focus,
     window and password/secure-input checks as `set_text`. If an empty numeric field stays empty (`""`) afterwards,
     `set_slider` raises `Uncertain` rather than returning `None`.
  3. `AXIncrement` and `AXDecrement`. In Chromium they work on `<input type=range>`, `role=slider`, and `role=spinbutton`.
     The size of a step is measured with the first one. More than 80 steps go by mouse first on true sliders.
  4. A click on the track, corrected up to twice, for true sliders only (`AXIncrementor` has no track and refuses
     percentage-of-track moves). The track is the slider itself if it is long, or what a knob lies in if that is thin
     and holds nothing else. Vertical ones have their high end at the top.

  Before every step: Esc and pause, and the same window in front. At most about 6 s.
- **Before every key**, including the ones that select or clear the old content, the window in front and the
  focused element are checked again. If the field had to be pressed or clicked, that may have opened another window of
  the same app, but then the field itself must have the keyboard; another app in front never gets the keys.
  If a press gave it no keyboard but opened a menu or window, no mouse click follows.
  A refusal after a press, click or key already went out is `Uncertain`, not `DesktopError`.
- **Passwords**: typing and keys are refused while a password field has focus or any app has secure input on.
- **Shortcuts** use the user's keyboard layout. macOS only reveals it on the main thread, so create
  `MacDesktop` there; elsewhere a US layout is assumed. An invalid key combination raises `InvalidKeyCombo`
  with the diagnostic from `parse_combo`, no tool advice, and no keys sent.
- **Menus** are pressed by path without being opened. The Apple menu and Services are left out.
- **Opening**: `resolve_app` turns a name into one installed app (file name and bundle id) without opening it. A
  near match counts only if it is the only one. `open` takes that result, or an http(s) address, and starts only
  an app with exactly that name and id. A plain name still works and is resolved the same way.
  The installed app catalog also lists “Apple Podcasts” for `com.apple.podcasts`. An app whose actual name
  is “Apple Podcasts” takes precedence over that alias. Both “Podcasts” and “Apple Podcasts” count when
  checking whether the Apple app is Blocked.
  An address can be opened in a given browser. A browser is an app that declares `NSUserActivityTypeBrowsingWeb`;
  just claiming http(s) is not enough, some other apps do that too.
- **Quitting**: `terminate()` on the `NSRunningApplication`, never `forceTerminate()`, for both a planned cmd+q (Chrome wants
  the key held down) and `quit`, the Instant Action that closes an app. Finder and Jumpseat's own process are not asked.
  `running` counts the processes with the app's bundle id. AppKit's list is only updated while a run loop turns, so it also
  asks whether each process is still there. Before asking the one running instance to quit, Jumpseat checks that its
  bundle filename also matches the app it checked.

Every posted event carries a tag, which is how `InputWatcher` tells ours from the user's. Its run loop turns in
steps of 0.2 s, so `stop()` right after `start()` is not lost. While push-to-talk is held, each step also ends
the talking if secure input came on, because the key-up may then never be delivered.

### The two event taps

The first only listens, so it never slows what the user does. It tells of the talk key, of takeovers and of where a mouse
button went down.

The second exists for Return on a question ([ui.md](ui.md#questions)). It can keep a key from the app, sees
key-downs only, and is off unless a question is open: `ask(True)` turns it on. Both are inserted at the head
and it is made last, so it sees a key first and the listening tap never gets a Return it kept. After such a
Return it stays on until the key is up, looked at every 0.2 s, so the repeats don't reach the app. macOS
switching it off for being slow is undone only while it is needed. If macOS refuses to make it, that is
logged and the rest works.

## Timings

| What | Time |
|---|---|
| `window_key` | 0.1 ms |
| `front_window`, one window of a real app | 0.3–0.6 ms |
| `observe`, AppKit test window with 31 elements | 15 ms |
| `observe`, small page in Chromium with 27 elements | 18 ms |
| `walk`, isolated Finnish Chrome `161.0.8219.4` (76 nodes, baseline / with native DOM attrs) | 10.7 ms / 10.7 ms |
| `AXEnabled` on cached Stop menu item / full menu bar scan (Chrome `161.0.8219.4`) | 0.07–0.11 ms / 15.5–16.5 ms |
| `observe`, page packed with several hundred visible controls (measured with the earlier cap of 200) | about 400 ms |
| `observe` in Chrome: Hacker News (198 elements) / GitHub Trending (88), median of 5 | 194 ms / 89 ms |
| First `observe` of a browser that was just started | 1.2 s |
| `observe` while the app hangs | 0.6 s |
| `menu_items`, small menu bar / 59 items | 1.5 ms / 12 ms |
| `capture`, 1240 × 1176 pixels | 56 ms |

## What has been checked for real

Checked by posting input into the test app and a separate Chromium: presses, single mouse clicks, typing (accents, emoji,
Hebrew, line breaks, web input events), shortcuts, menus, sheets, a blocking alert, popovers, pop-up menus,
scrolling down and up, reused table rows, password refusal, stopping mid-text, a hung app, capture without our own
overlay, opening an app by name, and the watcher ignoring our events but noticing others
With a list of 20 rows of which two are selected, one of them out of view: the count is 2, and "Remove Letter Tom 1"
through the whole agent removes only that one. List ids stay the same between observations.

Sliders and tiles were read and moved in a test Chromium 161 in the background, with real accessibility calls and a pretended mouse.
Not tried: sliders in native apps and Safari, letters without a field on the real keyboard, Twitch, the real Wordle.

An isolated Chromium page received two clicks with counts 1 and 2 followed by a `dblclick` event.
Automated macOS tests simulate Finder and Spotlight, including focus changes during input.

Not checked for real: lists in other people's apps (Finder's own window was not open to look at), opening a web address,
closing an app by an Instant Action, push-to-talk, Esc and Return on a question from a physical keyboard (their logic has unit
tests), Electron apps, native double-clicks, Spotlight searches, horizontal scrolling, several displays, keyboard layouts other than US,
an app that ignores `AXPress`, handing the keyboard back from our own panel, and re-enabling a disabled event tap.

## Known limits

- A slider that runs from right to left can't be set by mouse; what it ends at is still told.

- The length of a collection that is divided into sections is unknown.

- Right after a browser starts, `observe` can return only part of its window without setting `truncated`.
  Observe again if a page looks empty.

- An element hidden under another one in the same window is still listed.
- Apps that draw their own interface (games, some cross-platform toolkits) list nothing; use `click_by_sight` (Holo: `look`).
- `element_at` also reports a button without a name, with an empty name.
- A window spanning two displays is captured only on the display showing most of it.
- Terminal's "Secure Keyboard Entry", and some password managers, keep secure input on; typing is then refused.
- Push-to-talk ends after at most 0.2 s while any app has secure input on.
- Rows whose text changes every second can never be clicked, because they never match what was observed.
- `_AXUIElementGetWindow` (window numbers) is private and `GetFrontProcess` is deprecated. Both are widely used;
  without the first, two windows of the same app would look alike.

## Tests

    uv run pytest tests/macos                  # logic only, a few seconds
    uv run pytest tests/macos -m live -s       # real input, about a minute; never with -n

Live tests start their own AppKit app and a separate Chromium with a temporary profile. They refuse to
run unless the Mac is unlocked and untouched for two minutes, and stop at the first real key press or mouse
movement, or when their window isn't in front.

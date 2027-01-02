# Windows desktop backend

**Status — proposed, untested on Windows.** Microsoft UI Automation (UIA) is the Windows counterpart
to macOS Accessibility. Use it through Python’s `comtypes` to read the foreground window and operate
controls. Keep the existing [Desktop interface](../src/jumpseat/desktop/base.py), agent loop and
[Screen list](screen-list.md). Win32 handles input and hotkeys. Screenshots remain a fallback
for apps that expose little through UIA, such as custom canvases.

The Windows backend and input watcher still need to be written. The API choices below are based on
documentation. We have no Windows measurements yet.

## Coordinates

Before anything else, call `SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)`.
Without it Windows reports scaled coordinates and clicks land in the wrong place on mixed displays.

Coordinates: per-monitor aware processes see physical pixels, with the origin at the top left of the
primary display and negative values for displays left of or above it. A "screen point" in our types
is then simply a pixel, and `Capture.scale` is 1.

## Reading

Run UIA calls on a dedicated worker initialized as a COM multithreaded apartment (MTA), separate
from the Qt UI thread. Keep UIA references on the worker and return plain data. Microsoft explains
[why UIA calls can interfere with the message loop](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-threading).

Use [cache requests](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-cachingforclients)
to fetch several properties and children together. Start with the foreground window and fetch
children in batches so the reader can check its budget between calls. A single request for the
entire window could spend the budget on a long page. Measure the savings against individual reads.

| `Desktop` | Windows |
|---|---|
| `window_key` | `GetForegroundWindow` + `GetWindowThreadProcessId` → `"pid:hwnd"` |
| `front_window` | That key and `GetWindowText`. None when the window doesn't answer or a password field has focus. Optional: without it no window is read ahead |
| `observe` | Start with `ElementFromHandleBuildCache`. Cache ControlType, Name, BoundingRectangle, IsEnabled, HasKeyboardFocus, IsOffscreen, IsPassword, AutomationId and pattern availability. Defer text and values until the password check passes |
| Timeout | Set `IUIAutomation2.ConnectionTimeout` and `TransactionTimeout`. Enforce a separate deadline at the caller so even a stuck provider returns a partial observation with `truncated` within about a second. Discard late results |
| Dialogs, menus | Owned top-level windows of the same process (`GetWindow(GW_OWNER)`, class `#32768` for menus); `WindowPattern.IsModal` |
| `element_at` | `ElementFromPoint`, then walk up to something actionable |
| `menu_items`, `menu` | MenuBar and MenuItem controls; submenus appear only after `ExpandCollapsePattern.Expand`. Many modern apps have no menu bar: return `[]` |
| Chromium, Electron | Read the active document separately from tabs and browser controls. Measure the delay before the first tree appears |
| `capture` | Windows.Graphics.Capture for a window, or DXGI Desktop Duplication / `BitBlt` for a display region. Mark our own windows with `SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)` (Windows 10 2004 or later) |

`macos_tree.build` works on plain nodes, so naming, duplicates, context and reading order can be reused
by translating UIA control types into its roles. It would need a neutral name first.

### What the tree can miss

- **Lists.** [Virtualized controls](https://learn.microsoft.com/en-us/windows/desktop/WinAuto/uiauto-workingwithvirtualizeditems)
  may expose only the rows currently loaded. Ask the container for totals and selection when
  supported. Leave unknown counts as `None`. Counting visible children can miss a selection off screen.
- **Browser addresses.** [Chromium enabled native UIA by default in Chrome 138](https://developer.chrome.com/blog/windows-uia-support-update).
  This gives us a way to read page controls. Verify separately whether Chrome and Edge expose the
  committed URL of the active page, including during navigation and while the address bar contains
  an unsubmitted edit. Return `Address.UNREADABLE` when unsure so `observe_page` can retry.
  Test Electron apps individually because they bundle different Chromium versions.
- **Covered controls.** [IsOffscreen](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-automation-element-propids)
  does not account for another window covering a control. Check the window and hit-test the point
  again before a coordinate click.

### Password protection

UIA defaults [IsPassword](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-automation-element-propids)
to false even when the provider omits it. Use
[GetCurrentPropertyValueEx](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nf-uiautomationclient-iuiautomationelement-getcurrentpropertyvalueex)
with `ignoreDefaultValue=TRUE` to distinguish an explicit false from an unsupported property.
Skip field values and text ranges when protection is true or unknown. Before each piece of text,
recheck the focused element with `GetFocusedElement` and read its current protection state.
If focus or protection cannot be verified, refuse input with `DesktopError`. Measure how often
ordinary editors omit this property.

## Acting

Query the [control patterns](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-controlpatternsoverview)
each element supports. Recheck the target before acting. If an action times out after dispatch,
raise `Uncertain` and observe again. Retrying with a mouse click could perform the action twice.


| `Desktop` | Windows |
|---|---|
| `click` | `InvokePattern.Invoke`, `TogglePattern.Toggle`, `SelectionItemPattern.Select`, else the mouse. Invoke can block on modal dialogs just as AXPress does: same short timeout, then look |
| `click_at` | `SendInput` with `MOUSEEVENTF_ABSOLUTE \| MOUSEEVENTF_VIRTUALDESK`, coordinates scaled to 0–65535 over the virtual screen. Check `WindowFromPoint` first |
| `set_text` | `SetFocus`, select all with `TextPattern.DocumentRange.Select` or ctrl+a, then type. `ValuePattern.SetValue` has the same risk of not firing input events in web pages |
| `type_text` | `SendInput` with `KEYEVENTF_UNICODE`, one event per UTF-16 unit, surrogate pairs in the same call |
| `key` | `SendInput` with virtual keys from `VkKeyScanExW`; `cmd` becomes ctrl. Release held modifiers in `finally` |
| `set_slider` | `RangeValuePattern.SetValue` within the reported bounds |
| `reveal` | `ScrollItemPattern.ScrollIntoView` when supported |
| `position`, `move` | Read scroll percentage and viewport size from the intended container with [ScrollPattern](https://learn.microsoft.com/en-us/windows/win32/api/uiautomationclient/nn-uiautomationclient-iuiautomationscrollpattern). Use `SetScrollPercent` when the distance can be converted reliably. Recheck where it landed |
| `scroll` | `ScrollPattern.Scroll`, else `MOUSEEVENTF_WHEEL` / `HWHEEL` in steps of 120 |
| `open` | Names from the Start menu (`shell:AppsFolder` covers desktop and Store apps), started with `IApplicationActivationManager` or `ShellExecuteEx` on that entry only. http(s) addresses through `ShellExecuteEx`. Reject everything else, because `ShellExecute` runs files |
| `permissions` | Ordinary same-privilege UIA access has no macOS-style consent prompt. Check capture availability separately. The microphone has a privacy setting |

Tag every event by setting `dwExtraInfo` in `INPUT`, as `TAG` does on macOS.

## Hotkey and takeover

`SetWindowsHookExW(WH_KEYBOARD_LL)` and `WH_MOUSE_LL` on a thread with a message loop. Skip events whose
`dwExtraInfo` is our tag. Right Alt is AltGr on many layouts, so push-to-talk probably needs a different
default, such as right Ctrl. Windows silently removes a hook that is too slow
(`LowLevelHooksTimeout`), so return at once and work on another thread.

## Known obstacles

- Treat elevated windows as out of scope for a normal process. Compare integrity levels before
  acting and raise `DesktopError` on a higher target.
  [SendInput](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendinput)
  cannot tell us whether Windows blocked input because of the privilege difference (UIPI).
- UAC prompts and the lock screen are on the secure desktop: unreachable, by design.
- `SetForegroundWindow` is restricted; launching an app may leave it behind. Check, then raise `Uncertain`.

## First Windows test

Start with a read-only prototype. Compare cold and repeated reads against the
[macOS reader](macos.md) budget of 600 ms and 3,000 elements. Record median and 95th percentile
latency, truncation rate, missing or mislabelled controls and whether focus was identified correctly.
Use synthetic field contents and keep values out of the results.

| App or fixture | What to verify |
|---|---|
| Notepad and Word | Editable text, selection, caret and explicit password status |
| File Explorer and Settings | Large lists, off-screen selections, dialogs and nested scroll areas |
| Chrome and Edge | Active tab, committed URL, loading, password fields and first read after launch |
| VS Code and Slack or Discord | Electron startup, custom editors and gaps in the tree |
| Test app with a stalled provider | Caller returns within about a second and ignores late results |
| Two displays at different scales | UIA bounds, hit tests and screenshot pixels agree on both displays |

Only after the read-only checks, test actions in a disposable fixture. Verify that changing focus
to a password field stops typing, a delayed invocation never fires twice, and user takeover
releases held keys and mouse buttons.

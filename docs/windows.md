# Windows backend: a mapping, not an implementation

**Nothing on this page has been written or tested.** It says which Windows API should do each job
of the `Desktop` interface, so that `desktop/windows.py` can be started without new research.
Until then `openskydive.desktop.hotkeys.InputWatcher` raises `NotImplementedError` off macOS.

Before anything else, call `SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)`.
Without it Windows reports scaled coordinates and clicks land in the wrong place on mixed displays.

Coordinates: per-monitor aware processes see physical pixels, with the origin at the top left of the
primary display and negative values for displays left of or above it. A "screen point" in our types
is then simply a pixel, and `Capture.scale` is 1.

## Reading

| `Desktop` | Windows |
|---|---|
| `window_key` | `GetForegroundWindow` + `GetWindowThreadProcessId` → `"pid:hwnd"` |
| `observe` | UI Automation through `comtypes`: `ElementFromHandleBuildCache` on the foreground window, with a cache request for ControlType, Name, BoundingRectangle, IsEnabled, HasKeyboardFocus, IsOffscreen, IsPassword, AutomationId and the Value, Toggle, SelectionItem, Invoke patterns. One cached call per subtree replaces a round trip per property. Leave the Value out until IsPassword is known to be false |
| Timeout | `IUIAutomation2.ConnectionTimeout` and `TransactionTimeout`, or a worker thread that can be abandoned |
| Dialogs, menus | Owned top-level windows of the same process (`GetWindow(GW_OWNER)`, class `#32768` for menus); `WindowPattern.IsModal` |
| `element_at` | `ElementFromPoint`, then walk up to something actionable |
| `menu_items`, `menu` | MenuBar and MenuItem controls; submenus appear only after `ExpandCollapsePattern.Expand`. Many modern apps have no menu bar: return `[]` |
| Chromium, Electron | Usually build their tree when a UIA client asks; allow for a delay |
| `capture` | Windows.Graphics.Capture for a window, or DXGI Desktop Duplication / `BitBlt` for a display region. Mark our own windows with `SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)` (Windows 10 2004 or later) |

`macos_tree.build` works on plain nodes, so naming, duplicates, context and reading order can be reused
by translating UIA control types into its roles. It would need a neutral name first.

## Acting

| `Desktop` | Windows |
|---|---|
| `click` | `InvokePattern.Invoke`, `TogglePattern.Toggle`, `SelectionItemPattern.Select`, else the mouse. Invoke can block on modal dialogs just as AXPress does: same short timeout, then look |
| `click_at` | `SendInput` with `MOUSEEVENTF_ABSOLUTE \| MOUSEEVENTF_VIRTUALDESK`, coordinates scaled to 0–65535 over the virtual screen. Check `WindowFromPoint` first |
| `set_text` | `SetFocus`, select all with `TextPattern.DocumentRange.Select` or ctrl+a, then type. `ValuePattern.SetValue` has the same risk of not firing input events in web pages |
| `type_text` | `SendInput` with `KEYEVENTF_UNICODE`, one event per UTF-16 unit, surrogate pairs in the same call |
| `key` | `SendInput` with virtual keys from `VkKeyScanExW`; `cmd` becomes ctrl. Release held modifiers in `finally` |
| `scroll` | `ScrollPattern.Scroll`, else `MOUSEEVENTF_WHEEL` / `HWHEEL` in steps of 120 |
| `open` | Names from the Start menu (`shell:AppsFolder` covers desktop and Store apps), started with `IApplicationActivationManager` or `ShellExecuteEx` on that entry only. http(s) addresses through `ShellExecuteEx`. Reject everything else, because `ShellExecute` runs files |
| Passwords | No global equivalent of secure input: check `IsPassword` on the focused element before every piece of text |
| `permissions` | Accessibility and screen need none. The microphone has a privacy setting |

Tag every event by setting `dwExtraInfo` in `INPUT`, as `TAG` does on macOS.

## Hotkey and takeover

`SetWindowsHookExW(WH_KEYBOARD_LL)` and `WH_MOUSE_LL` on a thread with a message loop. Skip events whose
`dwExtraInfo` is our tag. Right Alt is AltGr on many layouts, so push-to-talk probably needs a different
default, such as right Ctrl. Windows silently removes a hook that is too slow
(`LowLevelHooksTimeout`), so return at once and work on another thread.

## Known obstacles

- UIPI: a normal process cannot read or send input to windows running as administrator. `SendInput`
  reports no useful error, so compare integrity levels and raise `DesktopError`.
- UAC prompts and the lock screen are on the secure desktop: unreachable, by design.
- `SetForegroundWindow` is restricted; launching an app may leave it behind. Check, then raise `Uncertain`.

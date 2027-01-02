# Linux desktop backend (KDE & GNOME)

**Status — proposed, untested on Linux.** AT-SPI2 over D-Bus is the Linux counterpart to macOS
Accessibility and Windows UI Automation. Unlike macOS and Windows, however, Linux splits desktop
responsibilities across the accessibility bus, XDG Desktop Portals, and the Wayland compositor.
Both GNOME (Mutter) and KDE Plasma 6 (KWin) share **AT-SPI2** and **`xdg-desktop-portal`**, but
diverge sharply on global window coordinates, click-through overlays, and capture exclusion.

Both GNOME and KDE Plasma 6 have dropped or deprecated their X11 sessions, so **Wayland** is the
primary target. X11 is noted only where it avoids a Wayland limitation.

The Linux backend and input watcher still need to be written. The API choices below are based on
documentation. We have no Linux measurements yet.

## Coordinates and window geometry

This is the largest gap on Wayland. Wayland clients do not know where the compositor placed them on
the virtual desktop. As a result, AT-SPI2’s `Component.GetExtents(ATSPI_COORD_TYPE_SCREEN)` often
returns `(0, 0)` or window-relative coordinates for native Wayland windows, breaking multi-monitor
placement, `element_at`, overlays, and `click_at`.

To recover real global coordinates and active-window identity (`window_key`, `look_at_window`):

- **KDE Plasma 6 (KWin):** KWin does not expose a direct D-Bus geometry getter, but its scripting
  API (`org.kde.kwin.Scripting`, the mechanism behind `kdotool`) can query `workspace.activeWindow`
  and its frame geometry, and Plasma exposes `org_kde_plasma_window` to privileged/desktop clients.
- **GNOME (Mutter):** `org.gnome.Shell.Eval` is locked down by default. Getting global window
  geometries and z-order on GNOME Wayland requires a small companion **GNOME Shell extension**
  exposing a session D-Bus interface.
- **X11 (legacy fallback):** Global coordinates, active window (`_NET_ACTIVE_WINDOW`), and stacking
  order (`_NET_CLIENT_LIST_STACKING`) work directly through EWMH / X11.

Fractional scaling (e.g. 125% or 150% per monitor) must be reconciled between AT-SPI2 extents,
`libei` logical pointer coordinates, and PipeWire capture buffers so that `Capture.origin` and
`Capture.scale` agree with `Element.rect`.

## Reading

Run AT-SPI2 calls on a dedicated worker thread or `asyncio` loop, separate from the Qt UI thread.
Avoid per-node synchronous D-Bus round-trips (which make naive `pyatspi` walks slow on large pages).
Use a fast async D-Bus client (such as `dbus-fast`) or `libatspi` caching via
`org.a11y.atspi.Cache.GetItems()` plus incremental `AddAccessible` / `RemoveAccessible` signals,
keeping AT-SPI references on the worker and returning plain data.

AT-SPI2 must be enabled *before* target apps start, or they may not register on the accessibility
bus (`org.a11y.Bus`):
- **GNOME:** `gsettings set org.gnome.desktop.interface toolkit-accessibility true`
- **KDE Plasma 6:** enable Screen Reader / accessibility (`kwriteconfig6 --file kaccessrc --group ScreenReader --key Enabled true`) and set `QT_ACCESSIBILITY=1` in the session environment.
- **Chromium / Electron:** trees are lazy-loaded; wake them by querying attributes on the root
  frame (or launching with `--force-renderer-accessibility`).

| `Desktop` | Linux (KDE Plasma 6 & GNOME on Wayland) |
|---|---|
| `window_key` | Compositor active-window ID (KWin script / GNOME extension) + PID, or AT-SPI2 active frame bus name + object path → `"pid:window_id"` |
| `front_window` | That key and the frame's accessible name. None when it doesn't answer or a password field has focus. Optional: without it no window is read ahead |
| `observe` | Find the active top-level frame (`STATE_ACTIVE`, filtering out `gnome-shell` / `plasmashell`), fetch nodes via `Cache.GetItems()` / breadth-first walk. Check `ROLE_PASSWORD_TEXT` before reading `Text` or `Value` |
| Timeout | Per-call D-Bus timeouts plus a caller deadline (~0.6–1.0 s) so a hung app returns a partial observation with `truncated`. Discard late results |
| Dialogs, menus | Child frames with `ROLE_DIALOG` / `STATE_MODAL`, or popup `ROLE_MENU` / `ROLE_WINDOW` of the same app |
| `element_at` | `Component.GetAccessibleAtPoint` on the active window (requires reconciled global→window coordinates on Wayland) |
| `menu_items`, `menu` | `ROLE_MENU_BAR` and `ROLE_MENU_ITEM` via AT-SPI2. Many GNOME/GTK4 headerbar apps and modern KDE apps have no menu bar (or use a hamburger popover): return `[]` |
| `written`, `column` | `org.a11y.atspi.Text.GetRangeExtents` for word/line rectangles on web documents |
| Chromium, Firefox, Electron | Read the `org.a11y.atspi.Document` node separately from browser chrome. Firefox exposes the URL via `DocURL` and Chromium via `uri` in `GetDocumentAttributes`; both set `STATE_BUSY` while loading |
| `capture` | `org.freedesktop.portal.ScreenCast` + PipeWire (supports full display or single window). Note that `ScreenCast` normally shows a user picker on first connect; persist via `restore_token` where supported |

`macos_tree.build` works on plain nodes, so naming, duplicates, context and reading order can be
reused by translating AT-SPI2 roles and states into its roles once given a neutral name.

### What the tree can miss

- **Wayland coordinates.** Native Wayland apps frequently report `(0, 0)` screen origins in AT-SPI2.
  Without compositor-provided window geometry, bounding boxes and `click_at` targets will be offset.
- **Shell false positives.** `gnome-shell`, `plasmashell`, and on-screen keyboards can report
  `STATE_ACTIVE` ahead of the real foreground app and must be filtered out.
- **Browser addresses & loading.** Verify whether `DocURL` (Firefox) and `uri` (Chromium/Electron)
  report the committed URL reliably during navigation and while the address bar holds unsubmitted
  edits. Return `Address.UNREADABLE` when unsure so `observe_page` can retry.
- **Virtualized lists & covered controls.** GTK/Qt virtualized views may expose only realized rows;
  query `Selection` / `Table` interfaces when present and leave unknown counts as `None`. AT-SPI2
  does not know whether another window covers a control, so z-order checks need compositor support.

### Password protection

Linux has **no OS-wide “secure input” flag** equivalent to macOS’s `IsSecureEventInputEnabled`.
Protection relies on AT-SPI2’s `ATSPI_ROLE_PASSWORD_TEXT` (and checking `STATE_PROTECTED` where
exposed). Never read `Text` or `Value` on a `PASSWORD_TEXT` node. Before every piece of text or
keystroke, re-query the currently focused element (`STATE_FOCUSED`) and verify its role is known
and not `PASSWORD_TEXT`. If focus or role cannot be verified (for example, an app with no AT-SPI2
tree), refuse input with `DesktopError`.

## Acting

Prefer AT-SPI2 control interfaces (`Action`, `Selection`, `Value`, `Component.ScrollTo`) where they
work cleanly, and use **`xdg-desktop-portal` `RemoteDesktop` (v2) + `libei` (EIS)** for pointer and
keyboard injection. Both `xdg-desktop-portal-gnome` and `xdg-desktop-portal-kde` support
`RemoteDesktop` with `ConnectToEIS()`, plus `persist_mode` and single-use `restore_token`s so the
user is not prompted on every restart (tokens must be rotated and saved on each `Start()` response;
Plasma 6 stores portal persistence in KWallet).

Recheck the target before acting. If an action times out after dispatch, raise `Uncertain` and
observe again.

| `Desktop` | Linux (KDE Plasma 6 & GNOME on Wayland) |
|---|---|
| `click` | `Action.DoAction` (`"click"` / `"press"` / `"activate"`), else pointer click via `libei`. Guard with a short timeout in case a modal dialog blocks the D-Bus reply |
| `click_at` | `libei` pointer motion + button press/release (absolute coordinates over the compositor’s logical desktop region, after checking active window and bounds) |
| `set_text` | Focus (`Component.GrabFocus`), select all (`Ctrl+A`), then type. `EditableText.SetTextContents` / `InsertText` works in GTK, Qt, and Firefox, but test whether web apps (React/Vue in Chromium) fire input events reliably |
| `type_text` | **Wayland limitation:** `libei` sends raw evdev keycodes against the host XKB keymap — there is no `KEYEVENTF_UNICODE` equivalent, and D-Bus `NotifyKeyboardKeysym` cannot be used alongside EIS and fails for unmapped symbols. For non-keymap Unicode (accents, emoji, RTL), fall back to `EditableText.InsertText` when supported or clipboard paste (`wl-copy` / `ext-data-control` + `Ctrl+V`) with clipboard preservation |
| `Desktop.type_keys` | `libei` raw keycodes mapped from the active XKB keymap; refuse if a character is not on the layout or a field has focus |
| `key` | `libei` keycodes via XKB; `cmd` maps to `ctrl`. Release held modifiers in `finally` |
| `set_slider` | `Value.CurrentValue` within `[MinimumValue, MaximumValue]`, else arrow keys / track click via `libei` |
| `reveal` | `Component.ScrollTo(ATSPI_SCROLL_ANYWHERE)` when supported |
| `position`, `move` | Read scroll bar `Value` (min/max/current) in native GTK/Qt windows; on web pages use text extents (`GetRangeExtents`) + `ScrollTo` or `libei` scroll |
| `scroll` | Scroll bar `Value` in native windows, else `libei` pointer scroll events |
| `resolve_app`, `open` | Parse Freedesktop `.desktop` files (`$XDG_DATA_DIRS/applications`, `~/.local/share/applications`), matching `Name` / `StartupWMClass`; identify browsers by `Categories=WebBrowser` + `http(s)` MIME handlers. Launch apps by `.desktop` ID (`gio launch` / `gtk-launch` / `kioclient`); open only `http(s)` URLs via `xdg-open` (reject files and other schemes) |
| `permissions` | Check AT-SPI2 bus enabled, active `RemoteDesktop` / `ScreenCast` portal authorization, microphone (PipeWire / PulseAudio), and `evdev` readability if used for takeover |

### Secret storage (`model/key.py`)

Use the Freedesktop **Secret Service** D-Bus API (`org.freedesktop.secrets`, e.g. via
`secretstorage`), which is backed by **GNOME Keyring** on GNOME and **KWallet** on KDE Plasma 6.

## Hotkey and pause / takeover

Wayland separates global shortcuts from raw input observation:

- **Push-to-talk:** `org.freedesktop.portal.GlobalShortcuts` is supported by both KDE Plasma 6 and
  current GNOME. The compositor prompts the user to approve/bind the shortcut and delivers press and
  release events without needing root or `evdev`. As on Windows, Right Alt is often AltGr, so
  push-to-talk should default to another key (such as Right Ctrl).
- **Pause / takeover (`InputWatcher`):** Wayland intentionally provides **no portal to globally
  sniff arbitrary keyboard or mouse activity**, and `libei` events cannot be tagged with custom
  metadata like macOS `TAG` or Windows `dwExtraInfo`.
  - **Practical option (`evdev`):** Read physical hardware devices under `/dev/input/event*`
    (requires adding the user to the `input` group or a udev rule). Because `evdev` exposes each
    input device separately, listening only to physical hardware devices naturally ignores our own
    synthetic `libei` / `uinput` events — solving synthetic-event filtering without event tags.
  - **Fallback without `evdev`:** Register `Escape` via `GlobalShortcuts` for hard stop, and rely on
    window-focus / pointer-position checks between actions (which misses mid-action user mouse
    movement).
  - **X11 fallback:** `XInput2` (`XI_RawKeyPress`, `XI_RawMotion`).

## Overlays and capture exclusion

Jumpseat draws click-through highlights and marks (`Mark`) over the screen and excludes its own
overlay from `capture()` (and hides other windows for `capture(alone=True)`).

- **KDE Plasma 6 (KWin):**
  - Click-through always-on-top overlays work natively via `wlr-layer-shell` / `ext-layer-shell`
    (`LayerShellQt`) with an empty Wayland input region (`wl_surface.set_input_region`).
  - **Hide from capture:** Plasma 6.6+ supports hiding a window from screencasts (and Plasma 6.7+
    exposes persistent KWin Window Rules for it). Single-window `ScreenCast` also isolates one
    window without other apps.
- **GNOME (Mutter):**
  - Mutter does **not** implement `layer-shell`. A click-through always-on-top overlay requires
    either the companion **GNOME Shell extension** (drawing a Clutter actor on `Main.layoutManager`)
    or an XWayland override-redirect window with an empty input shape.
  - Arbitrary Wayland apps cannot mark themselves excluded from screen capture; `capture(alone=True)`
    either uses single-window `ScreenCast` (which prompts unless persisted) or hides our panel
    briefly before capture.

## KDE Plasma 6 vs GNOME summary

| Capability | KDE Plasma 6 (KWin) | GNOME (Mutter) |
|---|---|---|
| Accessibility tree | AT-SPI2 (`kaccessrc` + `QT_ACCESSIBILITY=1`) | AT-SPI2 (`toolkit-accessibility`) |
| Input injection | `RemoteDesktop` portal + `libei` | `RemoteDesktop` portal + `libei` |
| Screen capture | `ScreenCast` portal + PipeWire | `ScreenCast` portal + PipeWire |
| Global push-to-talk | `GlobalShortcuts` portal | `GlobalShortcuts` portal |
| Global window geometry | KWin script (`org.kde.kwin.Scripting`) | Companion GNOME Shell extension |
| Click-through overlay | `LayerShellQt` + empty input region | GNOME Shell extension (or XWayland) |
| Exclude overlay from capture | KWin "Hide from ScreenCast" (Plasma 6.6+) | Extension / hide-before-capture |
| Portal persistence store | KWallet (`restore_token`) | GNOME session/portal backend |
| Secret storage (`model/key.py`) | KWallet (via Secret Service API) | GNOME Keyring (via Secret Service API) |
| User takeover / pause | `evdev` (or `GlobalShortcuts` for Esc only) | `evdev` (or `GlobalShortcuts` for Esc only) |

## Known obstacles

- **No cross-compositor Wayland window-geometry protocol.** KDE needs a KWin script; GNOME needs a
  Shell extension. Without one, AT-SPI2 coordinates on Wayland are unreliable off `(0, 0)`.
- **No unprivileged global input listener on Wayland.** Detecting user mouse/keyboard takeover
  requires either `evdev` permissions (`input` group / udev rule) or degraded stop-only behavior via
  `GlobalShortcuts`.
- **Arbitrary Unicode typing on Wayland.** `libei` only emits keycodes from the active XKB keymap,
  so non-ASCII / emoji typing needs an `EditableText` or clipboard-paste fallback.
- **Portal UX friction.** `RemoteDesktop` and `ScreenCast` require interactive consent dialogs on
  first use, and `capture(alone=True)` on arbitrary windows cannot silently switch target windows
  through `ScreenCast` without a new picker unless the compositor or extension provides capture.
- **No OS-level secure-input flag.** Password safety depends entirely on `ROLE_PASSWORD_TEXT` and
  refusing input whenever the focused element cannot be read.
- **Sandboxed apps (Flatpak / Snap).** Verify that target Flatpak apps expose AT-SPI2 cleanly and
  that Jumpseat itself runs unsandboxed on the host if it needs `evdev` or compositor hooks.

## First Linux test

Start with a read-only AT-SPI2 + geometry prototype on both **KDE Plasma 6 (Wayland)** and
**GNOME (Wayland)**. Compare cold and repeated reads against the [macOS reader](macos.md) budget of
600 ms and 3,000 elements. Record median and 95th percentile latency, truncation rate, coordinate
accuracy across monitors, and whether focus and `ROLE_PASSWORD_TEXT` were identified correctly.
Use synthetic field contents and keep values out of the results.

| App or fixture | What to verify |
|---|---|
| GNOME Text Editor (GTK4) & Kate (Qt6) | Editable text, caret, selection, `ROLE_PASSWORD_TEXT`, and `Cache.GetItems()` speed |
| Nautilus (GNOME Files) & Dolphin (KDE) | Large lists, off-screen selections, dialogs, and nested scroll areas |
| Firefox & Chromium / Chrome | Active tab, `DocURL` vs `uri`, `STATE_BUSY` loading, password fields, lazy tree wake-up |
| VS Code & Discord / Slack (Electron) | Electron AT-SPI2 startup, Wayland vs XWayland coordinates, tree gaps |
| Test app with a stalled D-Bus provider | Caller returns within about a second and discards late replies |
| Two displays with mixed fractional scaling (e.g. 100% + 150%) | Compositor geometry, AT-SPI2 extents, `libei` clicks, and PipeWire pixels agree |

Only after the read-only checks, test actions in a disposable fixture. Verify `RemoteDesktop` +
`libei` token persistence across restarts, Unicode text input (accents, emoji, RTL) in web and
native fields, password-focus refusal, and `evdev` takeover ignoring synthetic `libei` events while
immediately pausing on physical input.

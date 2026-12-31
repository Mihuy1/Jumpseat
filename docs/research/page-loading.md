# When is a new page finished?

2026-12-24. No model was asked. How the app waits now: [agent.md](../agent.md).

## The first round: which signs to trust

**What tells the truth.** Test Chromium, made-up pages with the rest 0.3, 1 or 3 s after the header, and 22 real pages:

| Sign | Slow answer | No answer yet | Content by script |
|---|---|---|---|
| `AXLoaded`, `AXElementBusy` | Right, to within 0.1 s | Wrong: says the old page is loaded | Wrong: says loaded |
| `AXLoadingProgress` | Right, but the steps between mean little | Wrong | Wrong |
| `AXLoadComplete` notification | Right, same moment as `AXLoaded` | Doesn't come, which is right | Comes too early |
| Reload button, name | Always "Reload" | Always "Reload" | Always "Reload" |
| Reload button, tooltip | Right | **Right**, after about 0.1 s | Wrong |
| Number of things | Stands still in between | Stands still | Stands still |

A slow frame or a script fetching data on the same page sets off neither the tooltip nor `AXLoaded`, so clicks there don't wait.

**Used:** `AXLoaded` and the tooltip together. The notification would need a listener and says nothing more.

**Why these numbers.**
- **5 s at most:** the slowest of the real pages was loaded after 3.3 s.
- **1.5 s without a change** is enough for a page with content that goes on loading: real ones stood still for up to 1.2 s in between.
- **1 s more for a loaded page with fewer than 15 things:** the only fixed delay, as no sign knows about scripts. X was empty for 0.9 s
  after "loaded", Twitch had 12 of 56 things. Google's header in the trace had 10.

## The questions

1. A finished page with fewer than 15 things in view waited up to 1 s for nothing. May it go ahead when the whole page holds enough text?
2. All limits (5 s at most, 1.5 s without a change while loading, 1 s for a small loaded page) were measured on one fast connection. Should the wait grow
   with the time the page took to load?

## How it was measured

Our own test browser (`evals/real`), signed out, in the background. A page is opened and the window read over and over, as the app reads it.
The samples are then played back with different rules, so all rules see the same openings.

- **Fast:** 64 pages, 115 openings, 114 usable. info.cern.ch did not open.
- **50 Mbps, 30 ms delay,** Chrome's own network emulation: 16 pages once, and s-kaupat.fi 3 times more. Frames from other sites may not be slowed down.
- **Aside, not used for any choice:** 10 pages at 1.5 Mbps, one or a few openings at 10 and 4 Mbps and 400 kbps. These runs were stopped.

"Content there": at least 80% as many things as at the end, and at least 60% of the same ones. The end is 9 s after opening, or 14 to 25 s at 50 Mbps.

**Blocked or covered:** Reddit asked to prove being human. Google (three pages), YouTube, BBC, Helsingin Sanomat and Bluesky showed a consent or welcome window
over the page, many others a cookie bar. Nothing was clicked, so for these the window counts as the content.

## Results

**1. Is there much text before the content?** Openings seen with fewer than 15 things in view and the content missing:

| | Openings | Most pieces of text |
|---|---|---|
| Still loading | 64, 38 pages | **189 (s-kaupat.fi, 4 of 4)**, 62 (Notion), 10 |
| Loaded | 37, 21 pages | 62 (Notion), 32 (Bluesky), 28 (Hacker News search) |

Finished pages with fewer than 15 things: 2 to 28 pieces, or 127 (gov.uk), 159 (mozilla.org), 251 (DuckDuckGo). So the check is safe once the page is
loaded, and not before.

**2. Quiet stretches before the content,** the longest:

| | Fast | 50 Mbps |
|---|---|---|
| Loaded, small | 1.13 s | 0.85 s |
| Loading, 15 things or more | 1.54 s | under 0.1 s |

**3. Does the load time predict how late the content is? No.** Fast connection, by the time from the click to "loaded":

| Loaded within | Openings | Content came later | By, median |
|---|---|---|---|
| 0.6 s | 37 | 13 | 0.66 s |
| 0.6 to 1 s | 44 | 18 | 0.45 s |
| 1 to 1.6 s | 20 | 7 | 0.42 s |
| more | 13 | 6 | 0.25 s |

- Rank correlation between load time and how late: -0.27 since the click, -0.31 since the page answered, -0.09 for the answer alone. At 50 Mbps: +0.06, -0.45, +0.23.
- The same page opened twice: slower load and later content went together 11 times, the opposite 12 times.
- The reason: what loads fastest is often an empty shell that a script fills.
- 50 Mbps hardly differs from fast: on 11 pages, loaded after 0.94 instead of 0.77 s, content after 1.83 instead of 1.57 s. So it can't show what a bad
  connection does.
- Aside, at 1.5 Mbps: X was quiet for 7 s after "loaded" and Discourse too. There a longer wait would help, but no limit below 7 s.

**4. Busy and progress marks** were there while content was missing, and gone afterwards, on 3 of 16 pages (Airbnb, Lego, Mastodon), always when the
other rules waited anyway.

## The ideas, played back

Each page counts once. Formulas were looked at on half of the pages; the other half was kept apart.

| Rule | Fast, half 1 (32) | Fast, kept apart (31) | 50 Mbps (8 and 8) |
|---|---|---|---|
| Today: 1 s | 30.5, 1.93 s | 26.3, 1.89 s | 8.0 and 6.0, 3.19 and 1.95 s |
| 0.5 s | 29.5, 1.79 s | 25.5, 1.73 s | 6.3 and 5.7, 2.84 and 1.82 s |
| 1 x load time, 0.5 to 3 s | 30.0, 1.86 s | 25.8, 1.79 s | 8.0 and 5.7, 3.24 and 1.90 s |
| 1.5 x load time, 0.5 to 3 s | 30.5, 1.98 s | 26.3, 1.89 s | 8.0 and 6.0, 3.28 and 1.95 s |
| 2 x load time, 1 to 3 s | 30.5, 2.02 s | 26.3, 1.94 s | 8.0 and 6.0, 3.28 and 1.95 s |
| While loading: 1 x time so far, 1 to 3 s | 30.5, 1.93 s | 26.8, 1.91 s | 8.0 and 6.0, 3.19 and 1.95 s |
| No cut at 5 s, end at 12 s | **31.5**, 2.00 s | 26.3, 1.89 s | 8.0 and 6.0, 3.21 and 1.95 s |
| Marks count as loading | not recorded | not recorded | 8.0 and 6.0, 3.19 and 1.95 s |

- **(a) Grow with the load time: not worth it.** Short waits on quick pages lose content, longer ones on slow pages win nothing. While loading, it
  completes half a page of 63, but so does a fixed 2 s.
- **(b) No cut at 5 s while loading: worth trying.** It won one page, gnu.org, whose server took 5.9 s to answer. It costs nothing on the others. The price: a page
  that never finishes loading and shows only a header takes 12 s instead of 5.
- **(c) Marks: no.** No effect.

Most early reads have 15 things or more: a page that is half there (New York Times, Zalando, archive.org, linear.app). No rule above helps those.

## Non-English Chrome check (2026-12-31)

Isolated Chrome for Testing `161.0.8219.4` (background, temporary profile, synthetic localhost pages, `-AppleLanguages '(fi)'`, `'(sv)'`, and `'(en)'`;
see [macos.md](../macos.md) for how these signals are used).

| Signal | Pre-response gap (`slow_head`, 2.5 s) | Chunked body (`slow_body`, 2.0 s) | Finished / rest | Same-page `fetch` / `pushState` |
|---|---|---|---|---|
| `AXLoaded` | Wrong: `True` (old page) | Right (`False`) | Right (`True`) | Unchanged (`True`) |
| WebUI toolbar `reload` role (`WebUIToolbarWebView` → `AXDOMIdentifier="reload"`) | **Right**: `AXPopUpButton` → `AXButton` at 0.01–0.07 s (`fi`, `sv`, `en`) | **Right**: `AXButton` at 0.01–0.03 s | **Right**: back to `AXPopUpButton` within ~0.1–0.2 s | Unchanged (`AXPopUpButton`) |
| Menu bar `Cmd+.` Stop `AXEnabled` (no menu opened) | Lagged 0.33–1.01 s (`fi`, `sv`, `en`) | Lagged ~0.9–1.0 s | Lagged 0.3–1.0 s (`True` after load done) | Unchanged (`False`) |
| Classic Views `ReloadButton` (`--disable-features=WebUIToolbar,...`) | Always `AXButton`, no `AXHelp` (`fi`, `en`) | Not tested | Always `AXButton`, no `AXHelp` | Not tested |

- A slow iframe (`<iframe src='/slow_head'>`) also turns Chrome 161's WebUI reload control into `AXButton` until the iframe finishes.
- Switching from a loading tab to an idle tab flips the WebUI reload control back to `AXPopUpButton` immediately; switching back shows `AXButton`.
- Pressing the Stop button, `about:blank`, `data:`, `chrome://version`, HTTP 500, and a fresh tab with no history all show `AXPopUpButton` at rest.
- `AXDOMClassList` is also exposed inside web pages, so both `WebUIToolbarWebView` and `TabCloseButton` are read only from native chrome (never `AXWebArea` or descendants).
- Chrome's locale-specific `.pak` resources were not used: structural AX signals already cover WebUI toolbars and tab close buttons without translation lists.
- The classic toolbar was forced with `--disable-features=WebUIToolbar,WebUIReloadButton,WebUILocationBar`.
- The Stop item was found using `AXMenuItemCmdChar="."`, `AXMenuItemCmdModifiers=0`, and `AXIdentifier="commandDispatch:"`.
  Reading `AXEnabled` took `0.07–0.11 ms` with that item cached. Scanning the menu bar took `15.5–16.5 ms`.

### Installed browsers on the same Mac

Chrome and Brave were tested with new profiles. Each trial used a server that waited 2.5 s to answer.

| Browser | Locale | Before the server answered | As the body arrived and after completion |
|---|---|---|---|
| Chrome 159.0.8154.113, classic toolbar | Finnish and English | `AXLoaded` still described the old page. The reload control gave no signal. | `AXLoaded` reported the new page's state. |
| Brave 159.1.101.68, classic toolbar | Finnish and English | `AXLoaded` still described the old page. The reload control gave no signal. | `AXLoaded` reported the new page's state. |
| Safari 27.3.1 | Finnish | `AXLoaded` still described the old page. The native group's identifier reported `IsPageLoaded=false` after 0.05 s. | The identifier returned to `IsPageLoaded=true` within 0.06 s of completion. |

- In three trials each for Chrome and Brave, the reload button, its neighbours, the tab, and the window gave no early
  accessibility signal. The page's focus changed and no notification came. The menu bar's Stop item reacted `0.29–0.93 s` late
  and usually reset late too.
- Safari was also checked with a fast page, HTTP 500, a refused connection, `about:blank`, a page with a hanging image, the start page,
  and a new tab. Jumpseat's loading flag never stayed on after the browser was done.
- Tab close buttons worked in Finnish in Chrome and Brave. Safari used the close-tab shortcut.

**AppleScript,** the same browsers and new profiles, in Finnish: `loading of active tab of front window`, asked every 0.03 to 0.05 s.

| | Chrome 159 | Brave 159.1 |
|---|---|---|
| Address opened, answer after 2.5 s | Right from 0.02 s, 3 of 3 | Right from 0.01–0.03 s, 3 of 3 |
| Link clicked, answer after 2.5 s | Right within about 0.1 s, 3 of 3 | The same, 3 of 3 |
| Body arriving for 2 s | Right, 3 of 3 | Right, 3 of 3 |
| `fetch` on the same page | Not loading, 1 of 1 | Not loading, 1 of 1 |

In the first Jumpseat implementation, Chrome 159 went on after 0.4 s with the old page using Accessibility alone. With the Apple
event it continued after 2.9 to 3.0 s with the new page. The server took 2.5 s to answer, with three trials for each version.
A quick page took 0.4 to 0.5 s either way. A link that did nothing took 1.4 s with Accessibility alone and 1.6 s with the Apple event.

The final version gave the same in Chrome and Brave, 2 of 2 each. Also tried once: a window loading behind the Current window didn't count. With
Chrome frozen a look took 0.6 s. The pop-up came only after the Request, and after Don't Allow pages were read as before.

Chromium reports loading for the whole tab, which can still be busy after the main page arrives. Jumpseat uses that signal
to wait for a response when the old page still shows. The Apple event requires Automation permission.
[Chromium source](https://chromium.googlesource.com/chromium/src/+/main/chrome/browser/ui/cocoa/applescript/tab_applescript.mm)

## Not known

- Really bad connections, the user's own Chrome profile, signed-in pages, and Safari's accessibility tree with multiple tabs loading
  or pages side by side. The user's Chrome profile may already use the WebUI toolbar.
- The Apple event with incognito windows, websites installed as apps, and other Chromium browsers than Chrome and Brave.
- 84 more pages with big menus were listed but not opened, to keep the number of openings down. s-kaupat.fi shows that the kind exists.

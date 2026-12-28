# Instant Actions

Instant Actions recognize complete, unambiguous English, Finnish, and Swedish Requests on this computer and run them through the existing `Action` path without calling the planning model. When a Request or the Current window is unclear, ambiguous, negated, compound, or incomplete, Jumpseat defers the original Request unchanged to the selected planning model.

This page covers the first batch from [issue #40](https://github.com/Mihuy1/Jumpseat/issues/40): scrolling, browser
navigation and tabs, opening and switching apps, and doing something once more. The code is in `src/jumpseat/agent/instant/`.
Why it uses written rules: [ADR 0001](adr/0001-instant-actions.md). No model was added.

## How a Request is handled

1. `Agent.run` observes the Current window, without the tabs of Blocked sites, and asks `instant.find`.
2. The text is cleaned on a copy: one Unicode form, lower case, single spaces, and commas and periods at pauses become
   spaces. Decimals, domains and names with dots stay whole. The [fillers](../src/jumpseat/agent/instant/fillers.json) are
   then stripped from the front; a second reading also drops hesitation sounds anywhere. A name is never put together from
   two sides of a comma or period.
3. Scrolling, navigation and apps each look at the whole Request. Only one result that they agree on counts.
4. The result runs on the same path as a planned Action: Blocked checks, Approval mode, Pause, Stop, the Assistant
   pointer, the target recheck and verification. There is one Action, then the Request ends.

When nothing is found, the window changed before input, or the Action can't be done that way, the planning model gets the
original Request and nothing has been sent. Once input has been sent there is no second try by the planning model: an
unclear result ends as **Please check**.

Typed Requests work without a Speech model. An Instant Action makes no planning call and uploads no screen. If the planning
model can't be used (missing key or still loading), Instant Actions still run with valid settings and
a working input watcher. Invalid settings prevent Jumpseat from checking Blocked rules. Any other Request waits
for the model, or says that it needs it and does nothing.

## Scrolling

Handled by `scroll.py` with the grammar in `scroll.json`, in English, Finnish, Swedish and a few listed mixed phrases. It
scrolls the main part of the Current window.

| Asked | Example | Action |
|---|---|---|
| Down or up | “scroll down”, “vieritä ylös”, “scrolla ner” | 0.7 screens |
| A little | “scroll down a little” | 0.25 screens |
| Half a screen, a full screen | “scroll down half a screen” | 0.5 or 1 screen |
| A count | “scroll down three screens” | that many, from 0.1 to 50 |
| A place | “scroll to the top”, “… halfway”, “… the bottom” | 0, 50 or 100 percent |

A place inside the page (“scroll to the comments”), a particular list, a corrected or negated Request and more than one
instruction defer. So does a window where nothing is listed.

“Scroll down a little more” and “scroll up a little bit more” move a quarter screen even without a previous
Request. “Scroll down more” uses the usual 0.7 screens. Finnish directions also work with the spellings
`skrolla` and `scrolla`, as in “öö, skrolla alas vähän”.

## Again and a little more

`repeat.py` knows phrases such as “again”, “a little more”, “vähän lisää” and “lite mer”. They use the last Request only:

- It ended as **Done**, within `remember_seconds` (120 by default, see [agent.md](agent.md#the-last-request-memorypy)), and was
  one Instant Action, or one planned scroll of the main part.
- The window, app, page and dialog are the same. The full URL includes its fragment. Without a URL,
  the full window title, including digits, identifies the page. Where the address can't be read, nothing is repeated.
- “A little more” or “scroll a little bit more” scrolls another 0.25 screens in the same direction. “Again” repeats the same amount or place. For other
  Instant Actions the old Request is recognized again in the window as it is now.
- The service and `[never]` are unchanged. A failed, unverified, stopped or refused Request is never replayed.

The planning model is told what an Instant Action did and how it ended, not the words of the Request.

## Browser navigation and tabs

Handled by `src/jumpseat/agent/instant/navigation.py` with vocabulary and control labels in `src/jumpseat/agent/instant/navigation.json`.

| Action | Examples (EN / FI / SV / mixed) | Current window requirement |
|---|---|---|
| Back | “go back”, “previous page” / “takaisin”, “mee takas”, “edelliselle sivulle” / “tillbaka”, “gå tillbaka” / “mee back”, “gå back” | Browser window (`obs.address` is not `NONE`) with exactly one enabled non-page toolbar button matching a known Back label |
| Forward | “go forward”, “next page” / “eteenpäin”, “mene eteenpäin” / “framåt”, “gå framåt” / “mee forward”, “gå forward” | Browser window with exactly one enabled non-page toolbar button matching a known Forward label |
| Refresh | “refresh”, “reload the page” / “päivitä”, “voitko päivittää sivun”, “lataa sivu uudelleen” / “uppdatera sidan”, “ladda om” / “refreshaa sivu”, “reloadaa” | Browser window with exactly one enabled non-page toolbar button matching a known Reload/Refresh label (not “Stop loading”) |
| Next tab | “next tab”, “switch to the next tab” / “seuraava välilehti”, “vaihda seuraavaan välilehteen” / “nästa flik”, “byt till nästa flik” / “seuraava tabi” | Complete tab strip (`obs.tabs` is not `None`, `obs.hidden == ()`, not shortened), at least 2 window tabs, exactly 1 selected, target enabled |
| Previous tab | “previous tab”, “prev tab” / “edellinen välilehti”, “vaihda edelliseen välilehteen” / “föregående flik”, “byt till föregående flik” / “edellinen tabi” | Same tab strip checks as Next tab |

### Safety and limits

- A web page button labelled “Back” (`page=True`) is never treated as browser navigation, and never overrides a disabled browser toolbar button.
- Navigation defers whenever a modal dialog is open, the tree is truncated, a password field has focus, secure input is active, matching buttons are missing/disabled/ambiguous, or tab visibility is incomplete.
- When `tabs.hide` removes a Blocked-site tab (`obs.hidden` is non-empty or `None`), next/previous tab defers instead of skipping over the hidden tab. When no tab was hidden (`obs.hidden == ()`), switching still works.
- An extra tab or group in the tab list without a corresponding control causes deferral. Next/previous tab wraps around at the ends of the tab strip and orders tabs left-to-right (or top-to-bottom for vertical tab strips).
- Ambiguous wording such as “last tab” is deferred. “Back to top” and “back to comments” are not treated as browser Back.
- All matched controls go through the normal `Agent._perform` path: Blocked checks, Approval mode, Pause, Stop, Assistant pointer, and target revalidation still apply.

## Opening and switching apps

Handled by `src/jumpseat/agent/instant/apps.py` with vocabulary, verb patterns, browser aliases, and deferral guards in `src/jumpseat/agent/instant/apps.json`.

| Intent | Examples (EN / FI / SV) | Notes |
|---|---|---|
| Open | “open Chrome”, “launch Spotify”, “start Slack”, “open my browser” / “avaa Chrome”, “käynnistä Spotify”, “voitko avata Chrome”, “avaa selain” / “öppna Chrome”, “starta Spotify”, “öppna webbläsaren” | Follows full `Open` precedence |
| Switch | “switch to Slack”, “focus Chrome” / “vaihda Slack”, “vaihda sovellukseen Slack”, “siirry Chrome” / “byt till Slack”, “växla till Chrome” | Explicit switch verbs bypass page-link deferral while still respecting tabs and apps |

### `Open` precedence

1. **Current window control or item:** For general open verbs (including “open”, “avaa”, “öppna”, “go to”), an enabled matching control or item title in the Current window defers to the planning model rather than jumping to an app or tab. Passive plain text does not block opening an app.
2. **Open window tab:** An unambiguous enabled window tab (exact title first, then title segment) wins over an installed app of the same name. Ambiguous tab matches defer even when an app is installed.
3. **Running or installed app:** Resolved through the injected `desktop.resolve_app` adapter (running apps first, then installed folders, plus `"default browser"`). Unknown or ambiguous app names defer.

### Preserved targets and limits

- App names containing dots (`Zoom.us`, `Draw.io`, `Chrome.app`), spaces (`T3 Code`, `Visual Studio Code`, `Cash App`), or filler-like words (`Dota`) are preserved intact. Only trailing sentence punctuation is removed.
- Arbitrary websites (`reddit.com`, `https://example.com`), files (`report.pdf`), filesystem paths (`/Applications/...`, `~/...`), non-app schemes, and decimal commas (`2,5`) always defer.
- Negations (“Älä avaa Chromea”, “Don't open Chrome”, “Öppna inte Chrome”), corrections (“Open Chrome, actually wait”), compound Requests (“Open Chrome and close Safari”, “Scroll down. Open Chrome.”), and quoted targets defer untouched.
- Blocked apps (such as Terminal, 1Password, or entries in the user's `[never]` list) that resolve as installed apps are still routed through `Action(Kind.OPEN)` so `approval.blocked` refuses them locally with zero planning calls.
- Opening an allowed app while a Blocked window is in front remains allowed; clicking a tab behind a modal dialog does not.
- Direct calls to `apps.recognize(text, obs)` without a `desktop` or `resolve_app` argument never inspect the live operating system; they match only unambiguous open tabs and defer app lookups.
- The recognizer gets the cleaned text described under [How a Request is handled](#how-a-request-is-handled). The English-only
  `_wants_more_than` check after `open` does not apply to Instant Actions.
- An app already in front ends at once. The same app name and bundle ID must resolve again before launch.
  A split name such as “Chro me” defers. A dotted name has to match an app name literally or have the `.app` suffix.

## Limits

- Tried only with a pretend desktop and Speech model. Nothing has been tried in real apps.
- Recognition took under 1 ms with a simulated window of 400 elements (arm64, warm). An earlier run of 20 warm
  offline Finnish app Requests measured medians of 0.26 ms for recognition, 0.22 ms from recognition to simulated
  launch and 4.54 ms from typed submission to the offscreen Qt render. These measurements predate the stricter
  target recheck. Real window reads, app lookup and on-screen latency remain unmeasured.
- Back and Forward need a changed address in the same window. Refresh can also be verified by changed page
  controls. A toolbar change alone ends as **Please check**. Jumpseat never retries that click through the planner.
- [Planner evaluations](evals.md) disable Instant Actions explicitly.

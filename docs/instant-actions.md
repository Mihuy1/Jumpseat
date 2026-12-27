# Instant Actions (Browser Navigation and Apps)

Instant Actions recognize complete, unambiguous English, Finnish, and Swedish Requests on this computer and run them through the existing `Action` path without calling the planning model. When a Request or the Current window is unclear, ambiguous, negated, compound, or incomplete, Jumpseat defers the original Request unchanged to the selected planning model.

This document covers the browser navigation and app opening slices from issue #40.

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
- Next/previous tab wraps around at the ends of the tab strip and orders tabs left-to-right (or top-to-bottom for vertical tab strips).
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
- The recognizer expects normalized input (casefolded, whitespace and pauses cleaned, leading fillers stripped while preserving names and meaningful punctuation). Integration into `Agent.run` (including bypassing the English-only `_wants_more_than` check for multilingual Instant Actions) is owned by the Instant Actions loop integration.

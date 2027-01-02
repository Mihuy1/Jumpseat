# Instant Actions

Instant Actions recognize complete, unambiguous English, Finnish, and Swedish Requests on this computer and run them through the existing `Action` path without calling the planning model. When a Request or the Current window is unclear, ambiguous, negated, compound, or incomplete, Jumpseat defers the original Request unchanged to the selected planning model.

This page covers the first batch from [issue #40](https://github.com/Mihuy1/Jumpseat/issues/40): scrolling, browser
navigation and tabs, opening and switching apps, and doing something once more. Opening a website, opening a new tab,
closing the tab in front and closing an app came after it. The code is in `src/jumpseat/agent/instant/`.
Why it uses written rules: [ADR 0001](adr/0001-instant-actions.md). No model was added.

The words are in JSON files next to the code. `apps.json` and `navigation.json` are checked when they are read: a missing or
misspelled entry, or a value that isn't a list of phrases where one belongs, is an error there and not later in a Request.

| Instant Action | Example | Details |
|---|---|---|
| Scroll | "scroll down a little" | [Scrolling](#scrolling) |
| Do it again, or a little more | "again" | [Again and a little more](#again-and-a-little-more) |
| Go back or forward, refresh | "go back" | [Browser navigation and tabs](#browser-navigation-and-tabs) |
| Next or previous tab | "next tab" | [Browser navigation and tabs](#browser-navigation-and-tabs) |
| Open a new tab, close the tab in front | "close this tab" | [New tab and close tab](#new-tab-and-close-tab) |
| Open a website | "open YouTube" | [Opening websites](#opening-websites) |
| Open or switch to an app | "switch to Slack" | [Opening and switching apps](#opening-and-switching-apps) |
| Close an app | "close Slack" | [Closing an app](#closing-an-app) |

## How a Request is handled

1. `Agent.run` takes the Current window as it was [read ahead](agent.md#reading-the-window-ahead) or observes it, without the tabs of Blocked sites, and asks `instant.find`.
2. The text is cleaned on a copy: one Unicode form, lower case, single spaces, and commas and periods at pauses become
   spaces. Decimals, domains and names with dots stay whole. The [fillers](../src/jumpseat/agent/instant/fillers.json) are
   then stripped from the front, such as "okay", "okei", "okej" and "no niin"; a second reading also drops hesitation sounds
   anywhere. A bare "no" or "now" is never dropped. A name is never put together from two sides of a comma or period.
3. Scrolling, navigation, new and closed tabs, opening, and closing an app each look at the whole Request. Only one
   result that they agree on counts.
4. The result runs on the same path as a planned Action: Blocked checks, Approval mode, Pause, Stop, the Assistant
   pointer, the target recheck and verification. There is one Action, then the Request ends.

When nothing is found, the window changed before input, or the Action can't be done that way, the planning model gets the
original Request and nothing has been sent. Once input has been sent there is no second try by the planning model: an
unclear result ends as **Please check**.

A long page that wasn't read to its end (`obs.truncated`) doesn't matter to any Instant Action. The browser's own tabs and
buttons are read before the page, and `obs.tabs` is `None` when not all tabs could be read. Accepted with that: "open Slack" opens the app also when a link
called "Slack" is in the part of the page that wasn't read.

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

- It ended as **Done**, within `remember_seconds` (120 by default, see [agent.md](agent.md#earlier-requests-memorypy)), and was
  one Instant Action, or one planned scroll of the main part.
- The window, app, page and dialog are the same. A sheet and an in-page dialog with the same caption count as
  different dialogs. The full URL includes its fragment. Without a URL,
  the full window title, including digits, identifies the page. Where the address can't be read, nothing is repeated.
- “A little more” or “scroll a little bit more” scrolls another 0.25 screens in the same direction. “Again” repeats the same amount or place. For other
  Instant Actions the old Request is recognized again in the window as it is now.
- The service and `[never]` are unchanged. A failed, unverified, stopped or refused Request is never replayed.
- **Closing a tab or an app is never repeated here.** Another tab is in front afterwards, which the user did not point at,
  and an app may have been started again meanwhile. "Again" goes to the planning model. "Again" after a new tab opens one more. After a website it is not opened again when its tab,
  or a control of its name, can be seen by then.

The planning model is told what an Instant Action did and how it ended, not the words of the Request. A cloud model gets recent
Instant Actions and Requests in the order they happened. By default, it gets up to 5 of each for 10 minutes each. The two
**Memory** sliders on **Settings → Model** set both limits. With 0 Requests, neither kind is sent. Requests and Instant Actions
are counted apart, and the same Instant Action several times in a row takes one place. For a closed tab the cloud model is told
the tab's name, so “open that tab I closed again” works. Holo gets an Instant Action only when it was the very last Request,
within `remember_seconds`.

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
- Page navigation (Back, Forward, Refresh) defers whenever any modal dialog is open, including an in-page web dialog. Next/previous tab defers on window-blocking modal dialogs (such as native sheets or permission prompts), but still works when an in-page web dialog is open in the page. All navigation defers when a password field has focus, secure input is active, matching buttons are missing/disabled/ambiguous, or tab visibility is incomplete.
- When `tabs.hide` removes a Blocked-site tab (`obs.hidden` is non-empty or `None`), next/previous tab defers instead of skipping over the hidden tab. When no tab was hidden (`obs.hidden == ()`), switching still works.
- An extra tab or group in the tab list without a corresponding control causes deferral. Next/previous tab wraps around at the ends of the tab strip and orders tabs left-to-right (or top-to-bottom for vertical tab strips).
- Ambiguous wording such as “last tab” is deferred. “Back to top” and “back to comments” are not treated as browser Back.
- All matched controls go through the normal `Agent._perform` path: Blocked checks, Approval mode, Pause, Stop, Assistant pointer, and target revalidation still apply.

## New tab and close tab

Handled by `src/jumpseat/agent/instant/tab_actions.py` with words and patterns in `tab_actions.json`. The words of the
languages may be mixed.

| Action | Examples (EN / FI / SV / mixed) | Sent |
|---|---|---|
| New tab | "new tab", "open a new tab", "open another tab" / "uusi välilehti", "avaa uusi tabi", "voitko avata uuden välilehden" / "ny flik", "öppna en ny flik" / "avaa new tab", "öppna en ny tab" | cmd+t (Ctrl+T on Windows) |
| Close tab | "close this tab", "close the current tab", "close tab" / "sulje tämä välilehti", "laita tää välilehti kiinni" / "stäng den här fliken", "stäng fliken" / "close tää tabi", "sulje this tab" | cmd+w (Ctrl+W on Windows) |

**Requirements.** The Current window is a browser: it shows a page and its app is one that takes web addresses. Other
apps show pages too, and these shortcuts can mean something else there. All tabs could be read (a tab group doesn't matter), the
number of hidden Blocked-site tabs is known and the front tab itself is not hidden, and there is no window-blocking dialog,
password field or secure input (an in-page web dialog does not block tab shortcuts). Closing also needs exactly one selected
tab with a close button. Otherwise the planning model decides.

**Verification.** A new tab is **Done** only when there is one tab more and a new one is in front. An in-page dialog in the new
tab does not prevent verification. A browser that shows no tabs while there is one has to show two. A closed tab is Done
only when there is one tab fewer and the one that was in front is gone, by the same check as for a planned cmd+w. The only tab takes its window with it, and then the app is asked
about the tab itself. With several tabs, another window in front proves nothing. Anything else is **Please check**, and a
dialog that comes up, such as "Leave site?", is left to the user.

**Limits.** "Close this" without "tab", "close that tab", closing other, all, several or named tabs, reopening a tab and
anything about windows or popups go to the planning model. So does "close this tab" when the browser hides its only tab
(Safari by default), as there is no tab to check afterwards. Closing doesn't ask, as with a planned one.

## Opening websites

Handled by `apps.py` and `websites.py`, with words in `apps.json` and `websites.json`. The sites known by name are in
[`agent/sites.json`](../src/jumpseat/agent/sites.json). To add a site for Instant Actions, add its address and names there.
The planning model's `open` knows only the sites marked `"planned": true`, and only by their first name.

| Said | Examples (EN / FI / SV / mixed) |
|---|---|
| A name | "open YouTube", "go to Gmail", "can you open up Reddit?" / "avaa YouTube", "vie mut youtubeen" / "gå till Reddit", "gå in på Aftonbladet" / "open reddit kiitos" |
| A Finnish form of the name | "mene Redditiin", "avaa Wikipedian", "avaa Redditti", "mee iltalehteen" |
| As a website or page | "open the YouTube website" / "mene ylen sivuille", "avaa youtube-sivu" / "öppna Reddits hemsida" / "avaa the youtube website" |
| A domain | "go to bbc dot com", "open draw.io" / "avaa yle piste fi" / "gå till svt punkt se" |

- **Names are never guessed into domains.** An unknown name goes to the planning model. A domain is opened only when it was
  said or written with its ending, one of those listed in `websites.json`.
- **A whole site only.** A page inside one ("the Apple subreddit", "the Wikipedia page of Finland", "reddit.com/r/all"),
  an address with `https://`, searching, and "open X in a new tab" or "in Chrome" go to the planning model.
- **Finnish forms** of the listed names are made by rule (genitive and "into": `-n`, `-iin`, or a doubled vowel and `-n`),
  and irregular ones are listed. They also find an installed app of a listed name, so "avaa Spotifyn" opens Spotify.
- **The same checks as a planned website:** the browser that is in front, else the default one; Blocked sites and browsers
  are refused here. Arrival counts as soon as the exact requested address arrives over `https` (even while still loading) or
  when the page in front is loaded over `https` on the same host (ignoring `www.`), whatever its path, and the window, tab
  or address changed — or the exact home page was already in front. A login page on another host (such as
  `accounts.google.com`) or a dialog on the destination page stays **Please check**. Switching to an existing tab
  only verifies that the requested tab is selected, even if its page shows a dialog.

## Opening and switching apps

Handled by `src/jumpseat/agent/instant/apps.py` with vocabulary, verb patterns, browser aliases, and deferral guards in `src/jumpseat/agent/instant/apps.json`.

| Intent | Examples (EN / FI / SV) | Notes |
|---|---|---|
| Open | “open Chrome”, “launch Spotify”, “start Slack”, “open my browser” / “avaa Chrome”, “käynnistä Spotify”, “voitko avata Chrome”, “avaa selain” / “öppna Chrome”, “starta Spotify”, “öppna webbläsaren” | Follows full `Open` precedence |
| Switch | “switch to Slack”, “focus Chrome” / “vaihda Slack”, “vaihda sovellukseen Slack”, “siirry Chrome” / “byt till Slack”, “växla till Chrome” | Explicit switch verbs bypass page-link deferral while still respecting tabs and apps |

### `Open` precedence

1. **Current window.** For “open”, “avaa”, “öppna” or “go to”, an enabled control with that name defers to the planning model.
   The title of its nearest row, article or group with at most 16 elements inside counts too.
   A page title, a section around several cards or text on its own does not count.
2. **Open window tab:** An unambiguous enabled window tab (exact title first, then title segment) wins over an installed app of the same name. Ambiguous tab matches defer even when an app is installed.
3. **Running or installed app:** Resolved through the injected `desktop.resolve_app` adapter (running apps first, then installed folders, plus `"default browser"`). Ambiguous app names defer.
4. **Website:** a name from `sites.json` or a said domain. It is looked for under all the names the site goes by in steps 1 to 3 first. Unknown names defer.

- When the user called it a website or page ("the Spotify website") and an app of that name is installed, it defers.
- A switch verb ("switch to", "vaihda", "siirry", "byt till") asks for what is open already: it never opens a website. "Siirry sivulle …" and "siirry osoitteeseen …" are open verbs.
- With a window-blocking dialog, a password field or secure input, no website is opened, as the tabs can't be told then. An in-page web dialog does not block switching tabs or opening a website.
- The address is fixed when the Request is recognized. It is checked again before input, and a tab or app that has appeared meanwhile makes it defer.

### Differences from the planning model's `open`

Both find a tab by the same rule (`addresses.match_tab`): the whole title, or else a part of it, and only when one tab
answers. Both go through the same Blocked checks and Approval mode. These differences are intended:

| Case | Instant Action | Planning model's `open` |
|---|---|---|
| Names of a website | Every name and Finnish form in `sites.json`, or a said domain. Nothing is guessed | The first name of a `planned` site, a domain, or else the address the model gives |
| Several tabs answer to the name | Defers | Goes on to an app, then a website |
| A window-blocking dialog, password field or secure input | Tabs don't count; an app can still open, a website doesn't | Tabs count |
| Tab visibility is incomplete | Defers | Uses the tabs that were read |
| A name with punctuation ("reddit.com") matches one tab | Defers | Uses the tab |

### Preserved targets and limits

- App names containing dots (`Zoom.us`, `Draw.io`, `Chrome.app`), spaces (`T3 Code`, `Visual Studio Code`, `Cash App`), or filler-like words (`Dota`) are preserved intact. Only trailing sentence punctuation is removed.
- Addresses with a scheme or a path (`https://example.com`, `reddit.com/r/all`), files (`report.pdf`), filesystem paths (`/Applications/...`, `~/...`), non-app schemes, and decimal commas (`2,5`) always defer.
- Negations (“Älä avaa Chromea”, “Don't open Chrome”, “Öppna inte Chrome”), corrections (“Open Chrome, actually wait”), compound Requests (“Open Chrome and close Safari”, “Scroll down. Open Chrome.”), and quoted targets defer untouched.
- Blocked apps (such as Terminal, 1Password, or entries in the user's `[never]` list) that resolve as installed apps are still routed through `Action(Kind.OPEN)` so `approval.blocked` refuses them locally with zero planning calls.
- Opening an allowed app while a Blocked window is in front remains allowed; clicking a tab behind a modal dialog does not.
- Direct calls to `apps.recognize(text, obs)` without a `desktop` or `resolve_app` argument never inspect the live operating system; they match only unambiguous open tabs and defer app lookups.
- The recognizer gets the cleaned text described under [How a Request is handled](#how-a-request-is-handled).
- An app already in front ends at once. The same app name and bundle ID must resolve again before launch.
  A split name such as “Chro me” defers. A dotted name has to match an app name literally or have the `.app` suffix.

## Closing an app

Handled by `src/jumpseat/agent/instant/quit_app.py` with words and patterns in `quit_app.json`; the polite words are those
of `apps.json`. “Close Slack” means quit it, not close its window. The words of the languages may be mixed.

| Said | Examples (EN / FI / SV) |
|---|---|
| An app by name | "close Slack", "quit Spotify", "exit Slack", "shut down Slack", "close the Slack app" / "sulje Slack", "laita Slack kiinni", "sammuta Spotify", "lopeta Spotify" / "stäng Slack", "avsluta Spotify", "stäng ner Slack" |
| The app in front | "close this app", "quit the app" / "sulje tämä sovellus" / "stäng den här appen", "avsluta programmet" |
| The browser in front | "close this browser", "close the browser" / "sulje selain" / "stäng webbläsaren" |

**Requirements.** The app is found by its whole name, as for opening it, and exactly one instance of it is running. "The
browser" needs a browser in front. A Finnish genitive ("sulje Slackin", "sulje Chromen") is read as the name without its
ending only when the name as said is no app's and the shorter one is a running app's.

**Left to the planning model:**

- An open window tab of that name, or of another name of the same website, as the tab may be meant: "close Reddit" with a
  Reddit tab. This counts also behind a dialog. A matching control or title in the Current window (unless that is the app itself), an incomplete tab
  list or hidden tabs also leave the named Request to the planning model.
- An app that isn't running, isn't found, fits several, runs more than once, or is Finder.
- "Quit", "close" and "close this" alone; windows, several apps, "all apps", "everything except", negations, compound
  Requests and times ("in 5 minutes").
- "Close settings" and "close preferences", which may mean what is open in the app in front.

**Sent.** The app is asked to quit, as from the Dock, also when it is in the background. It is not brought to the front, no
key is pressed, there is nothing to point at, and it is never forced: an app with unsaved work asks about it itself.

**Checks.** [Blocked](agent.md) rules judge the app that would be closed: terminals, password managers, the user's own list and
Jumpseat are refused without the planning model. Another window in front doesn't matter, Blocked or not. When the app itself
is in front with a Blocked page or prompt, it is refused too. As with a planned cmd+q, neither Approval mode asks first. Dry
run, Pause and Stop apply.

**Verification.** It is **Done** ("Closed Slack") only when the app no longer runs, which is waited for up to 5 s. An app that
still runs ends as **Please check**, with the text of its dialog when one came up, else "Slack is still open. It may be asking
you something." Until the app is gone, Memory records only the attempt. There is no second try.

## Limits

- Tried only with a pretend desktop and Speech model. Nothing has been tried in real apps.
- "Open" follows the order above also when that may not be what was meant: with a tab called "reddit - Google Search",
  "open reddit" switches to it.
- Recognition took under 1 ms with a simulated window of 400 elements (arm64, warm). With websites and tabs: a miss 0.04 ms
  (0.3 ms for an unknown "open …"), opening a website 0.5 to 0.8 ms, a new or closed tab under 0.05 ms. An earlier run of 20 warm
  offline Finnish app Requests measured medians of 0.26 ms for recognition, 0.22 ms from recognition to simulated
  launch and 4.54 ms from typed submission to the offscreen Qt render. These measurements predate the stricter
  target recheck. Real window reads, app lookup and on-screen latency remain unmeasured.
- Back and Forward need a changed address in the same window. Refresh can also be verified by changed page
  controls. A toolbar change alone ends as **Please check**. Jumpseat never retries that click through the planner.
- [Planner evaluations](evals.md) disable Instant Actions explicitly.

# Evals

The pretend desktops in the general agent tests use the [Plain list](screen-list.md#the-plain-list) by default.
Use `screen(..., grouped=True)` for Grouped list behavior. Use `changed_screen` when replacing controls or
areas on a screen made by the helper so its outline follows the new numbers.

## Instant Actions

[Scroll examples](../evals/instant/scroll.json) group sample Requests by expected outcome. Assume the main part of a
scrollable Current window with no prior Request. The language tags describe examples for scoring. Look up phrases
across all languages, independent of Speech model preferences. Here `fi-en` means mixed Finnish and English.

For a phrase dictionary, index only entries with an Action. Match the entire Request, ignoring case, extra spaces
and final punctuation. An unmatched Request or a conflicting label must defer. The `defer` examples have a null
Action and check that nothing runs. “A little more” needs previous context, which these examples omit.

`tests/agent/test_instant_scroll.py` runs every example against a pretend desktop. The fillers and grammar that the app
uses are in [`agent/instant/`](../src/jumpseat/agent/instant), not here.

The planner evaluations in `evals/run.py` and `evals/real/` use `Agent.run(..., instant_actions=False)`
so that an Instant Action cannot skip the model or a scripted step. The simulated whole-Request tests in
`tests/agent/test_instant_*.py` exercise the normal route, including fallback.

Use this as seed data. Keep separate examples for measuring generalization. See the [experiment design](research/instant-actions.md).

## Planner Action splits

[Planner Action splits](research/planner-action-splits.md) is a compact 12-case single-decision benchmark
over fixed synthetic Screen lists using Jumpseat's actual cloud prompt and JSON schema with drawing and
specialized Actions (`open_link`, `set_checked`, `set_checked_many`, `select_option`), with no desktop backend. It tests
six decision contrasts: open Google vs Google latest prices, completion after work vs factual answer vs
mark a button, enable all mixed checkboxes vs disable a mixed subset, visual click vs inspect image color,
field vs fieldless typing, and scroll to a named pricing section. Each case scores intent, arguments and
completion while accepting valid old and new Action paths, and both saved Gemini 3.8 Flash reports (Phase 1
baseline and Phase 4 after-measurement) are re-scored by the offline tests. Those files are kept as they are:
the harness refuses to write over them.

Live runs require Jumpseat's existing configuration and Keychain key to be set to `gemini-3.8-flash` on
Gemini (no model substitutes) and send one attempt per case with up to four concurrent requests.

    uv run python -m evals.planner_action_splits --dry-run
    uv run python -m pytest tests/evals/test_planner_action_splits.py
    uv run python -m evals.planner_action_splits --concurrency 4 --out runs/planner-action-splits.json
    uv run python -m evals.planner_action_splits --summarize evals/results/planner-action-splits-baseline-gemini-3.8-flash.json
    uv run python -m evals.planner_action_splits --summarize evals/results/planner-action-splits-after-gemini-3.8-flash.json

## Scroll to a named place

[Planner scrolling benchmark](research/planner-scrolling.md) compares the planning models and three
planner variants, and records where each Request actually landed. Run it on a Mac with Accessibility
permission and Playwright Chromium installed. It opens its own test browser. The first command runs
scripted controls with no model. The others send the made-up pages to the cloud services, using the
configured Gemini key and ChatGPT sign-in, with medium reasoning and no priority tier.

    uv run python -m evals.real.landmarks
    uv run python -m evals.real.landmarks --models flash luna --variants a b c --repeat 5 --repeat-new 3 --out runs/named.jsonl
    uv run python -m evals.real.landmarks --models flash luna --variants a b c --amounts --repeat 2 --out runs/amounts.jsonl
    uv run python -m evals.real.landmarks --models flash luna --variants a b c --show --repeat 2 --out runs/show.jsonl
    uv run python -m evals.real.landmarks --summarize runs/named.jsonl

Variant `c` is the app as it is, with instructions and the `scroll_to_text` tool (decision 59). `a` is the planner
as it was before that and `b` adds instructions only. [The eval](../evals/real/landmark_variants.py) makes `a` and
`b` by taking the tool out of the app's instructions and schema again, and
`--print-prompts --variants a b c` shows what each planner is told. `--repeat` counts trials of the three
original Requests and `--repeat-new` of the others. `--amounts` checks that Requests for an amount still
scroll by amount, and `--show` asks to be shown the original headings. `--cases past` isolates one.

Two more planning models, `flash36` (Gemini 3.6 Flash) and `inkling` (Inkling 2 Small, with the stored
Cerebras key), were run with B and C. Run each in its own terminal with its own `--port`, so that one keeps
going while the other waits for its limit. Then repeat with `--amounts --repeat 2` and `--show --repeat 2`,
each with a new `--out` file.

    uv run python -m evals.real.landmarks --models flash36 --variants b c --repeat 5 --repeat-new 3 --out runs/flash36.jsonl --resume
    uv run python -m evals.real.landmarks --models inkling --variants b c --repeat 5 --repeat-new 3 --out runs/inkling.jsonl --resume --port 9477

For these two, [eval-only code](../evals/real/landmark_providers.py) spaces the calls, waits out rate
limits for as long as the service asks, retries unanswered calls, and keeps that time out of the trial's
clock and times. `--resume` skips the trials that `--out` already has. A used-up daily quota, a refused key,
model or reasoning setting, or a rate limit that does not lift stops the run. A trial the service did not
allow goes to a `.lost.jsonl` file beside `--out`, is not counted and runs again on resume. An answer the
app could not use counts as a miss. Inkling needs about 8,000 input tokens a call on these pages, so check
the account's daily limit first.

`evals.real.landmark_highlights` checks whether a named place is marked when it should be, and only then (decision 60), on
the same pages and test browser. Its Requests ask to be shown a place or where it is, to highlight it, only to scroll there,
and for a highlight or a scroll together with a button press. Three more check what stays an answer with marks: two
questions about the recipe and a circle. A trial is all right when the target ends in view, a mark covers its words and
nothing else is marked (or nothing is marked for a plain scroll), the button is pressed when asked, a question also gets
an answer in words and "circle" gets a circle. The missing-heading case checks that a successful button press
cannot hide a failed search for “Reviews”. It requires the press, no marks and an unverified outcome.
Run these after any change to the wording about `highlight`. Amounts are
checked with `evals.real.landmarks --amounts`, as above.
It reads the drawing the Request ends with; the overlay itself is not shown. The first command is the scripted control.

    uv run python -m evals.real.landmark_highlights
    uv run python -m evals.real.landmark_highlights --models flash36 luna --repeat 2 --out runs/highlights.jsonl --resume
    uv run python -m evals.real.landmark_highlights --summarize runs/highlights.jsonl

The scripted controls give the right answer to each Request and replay a six-screen overshoot for one.
Each JSON line reports the heading's position before and after, and what the planner chose. `visible`
means the whole heading is in view, `readable` that it is also high enough to read what follows. A
`false_finish` means Jumpseat returned `done` with the heading out of view. Traces go to
`runs/landmarks/`. The benchmark checks that each named-place Request would defer, then disables Instant
Actions for the run. It exits if the app's instructions that B is made from have changed.

## Replay a page through the accessibility pipeline

Use this when an item opens the wrong thing or a useful label disappears. Start capture on macOS with
Accessibility permission and switch to the browser within five seconds. Choose a fresh file for each case.

    uv run python -m evals.real.ax_snapshot capture runs/ax/post.json --delay 5
    uv run python -m evals.real.ax_snapshot replay runs/ax/post.json

Capture uses the same bounded accessibility walk as Jumpseat. It saves the reader's page tree before
element extraction, plus a baseline report. It excludes browser chrome and other tabs. IDs, areas and
trimming can therefore differ from a full-window run. A warning marks a truncated walk. No screenshot,
desktop input or model call is needed. Replay runs offline and does not require macOS.

Keep captures in the ignored `runs/` directory. They can contain private text and link URLs. Capture
rejects blocked pages, secure input and secure fields and omits editable field values. It cannot recognize
all sensitive content. Review and sanitize a snapshot before sharing it or making a test fixture.

The default diff compares the same extracted elements with and without grouping. Use `--view` to follow
an individual control through the pipeline.

| View | What to check |
|---|---|
| `raw` | AX roles, names, bounds, children and pressability. Each node has a snapshot number. |
| `elements` | Map a listing ID back to its source node. Synthesized text may have no direct source. |
| `areas` | Which control opens an item and which controls became its parts. |
| `flat`, `grouped` | The two listings at the cloud budget. Add `--local` for the smaller budget. |
| `review` | Visible controls without a direct element, IDs unique to either listing and parts reduced to empty names or ellipses. |
| `report` | All processed stages as JSON. |

Review flags are leads. Deduplication or different space budgets can explain a missing ID.
After changing extraction or grouping, run the following command against the original file.

    uv run python -m evals.real.ax_snapshot replay runs/ax/post.json --check --view review

It exits 1 if the processed cloud report changed and shows the listing diff against the stored baseline.
A change can be intentional. Check that the post and photo remain distinguishable before accepting it.
The eval measures representation only. It cannot establish where an actual click navigates.

## Check Plain list coverage on saved windows

Run the check on a private folder of Current window captures from `evals.real.parsing capture`.

    uv run python -m evals.real.plain_coverage runs/parsing

The check compares source controls with the numbered Plain list and totals them by role and reason. It also counts incomplete
captures and exits unsuccessfully if a read fails, there are no saved windows, or a control is missing without a reason. A
control that was left out because the list was too long counts as `over-limit`. The
check runs offline and prints only counts, roles and reasons. Keep the saved windows in ignored `runs/` and out of CI.

## Compare Grouped and Plain lists on saved windows

`evals.real.parsing_compare` runs single-decision Requests on saved Current windows with both the Grouped list and the Plain
list, without real clicks. Both Screen lists, the cloud prompt and the Actions come from the app's own code (`MacDesktop.observe`'s
Grouped path, `desktop/plain.py`, `listing.describe` with `listing.MORE`, `special.offered`, `special.targets`, and
`agent/prompt.py`).

First replace personal details with a private JSON file stored under ignored `runs/`:

    uv run python -m evals.real.parsing_compare redact --src runs/parsing --out runs/parsing-redacted --private runs/private.json

The private file maps words to invented stand-ins and whole texts to made-up replacements by tree number:

```json
{
  "replace": {
    "Real Name": "Alex Rivera",
    "real@example.com": "alex@example.test"
  },
  "texts": {
    "window_stem": {
      "42": "Invented replacement text for node 42"
    }
  }
}
```

`replace` runs once across all text fields including URLs, window titles and `current`, ignoring case, with the same stand-in
each time. It refuses stand-ins that still contain a private word. `texts` swaps whole texts by tree number (a string, or an
object of node text fields such as `{"value": "..."}`) before `replace` runs, including blanked editable fields whose `value`
is `null`. Replacing a whole field value clears descendant text as well, unless explicitly replaced. Redact old
windows again before running the comparison, and repeat redaction whenever the private rules change. The runner checks
the redaction version and the rules digest. Redaction checks that tree numbers and shape stay identical so right answers still hold.

Inspect either list for a redacted window, run Gemini 3.8 Flash (`flash38`) and GPT-6 Luna (`luna`) concurrently, and print the
summary table with Plain list misses:

    uv run python -m evals.real.parsing_compare show runs/parsing-redacted/sample.json --list plain
    uv run python -m evals.real.parsing_compare run --windows runs/parsing-redacted --tasks runs/tasks1.json runs/tasks2.json \
        --private runs/private.json --out runs/parsing-results.jsonl --models flash38,luna --concurrency 4
    uv run python -m evals.real.parsing_compare summary runs/parsing-results.jsonl

Task files are JSON arrays. Each entry has `screen`, `request`, an optional `luna` boolean (for `--luna`), and either `right`
(a list of tree numbers for Action Requests) or `answer` (a list of required words/phrases for question Requests, judged in code
from the model's final answer text, ignoring case and extra whitespace).

`run` refuses windows without a redaction marker, windows or Requests/answers that still contain a word from `replace`, and any
output path outside `runs/`. It alternates which Screen list goes first per Request, saves finished rows as they arrive so
rerunning the same command resumes, and coordinates per-model cooldowns on rate limits. Exhausted rate limits and service
errors go to `<out>.lost.jsonl` with `counts: false` so they never count as wrong and retry on resume. `summary` prints right
answers, `app_ok` (after the app's own corrections), input tokens and seconds per model and list, followed by every Plain list
miss with expected and chosen tree numbers and lines for manual explanation. A listed link picked with a tool that was not
offered is right but not `app_ok`, as the app would ask for a click first. The drawing instructions are left out, so the
instructions are shorter than in the app and the same for both lists. The results are in
[decision 64](decisions.md#64-a-second-screen-list-the-plain-list-to-compare-with-the-grouped-list).

## The user's own requests

    uv run python -m evals.real.run --set user          # also: extra, sight, sight2, long, sliders, whose, several, all
    uv run python -m evals.real.live --part 1/2         # real websites; also --fresh, --wide, --reddit (lists of posts), --only "word,word"
    uv run python -m evals.real.apps                    # real apps with real input: only when asked for
    uv run python -m evals.real.appbench --out DIR      # two planning models in eleven Mac apps, real input: only when asked for
    uv run python -m evals.real.listbench --dry-run      # the Screen list comparison's blocks; without --dry-run real input, only when asked for
    uv run python -m evals.real.reading runs/reading/tasks.json --out runs/reading/first   # `read_page` on long pages, with and without; real input in Chrome, only when asked for
    uv run python -m evals.real.versus                  # against Skyfall on the same screens, real input: only when asked for
    uv run python -m evals.real.sight_only sites apps gmail   # list against screenshots alone, real input: only when asked for
    uv run python -m evals.real.notes chrome terra-standard luna --tries 3   # the app's Memory over five Requests, real Chrome: only when asked for
    PYTHONPATH=. uv run python /path/to/evals/real/memory_compare.py chrome after luna runs/compare   # one version of the app, to compare with another, real Chrome: only when asked for
    uv run python -m evals.real.scrolling               # scrolling to a mark, no model; also --only, --list, --no-reveal
    uv run python -m evals.real.loading waits           # slow pages, without and with the wait for them, no model; also signals, --real, --only
    uv run python -m evals.real.loading texts           # the same, without and with the look at how much text a small page has
    uv run python -m evals.real.listed                  # cards cut off by the edge and headings called like a tab, no model
    uv run python -m evals.real.drawing read            # prototype: marks on the screen; then ask or sketch, see research/drawing.md

`evals/real` replays the 24 requests recorded in the first real try, plus 12 others (`extra`) and two painted pages that only a
screenshot can read (`sight` was used for fixing, `sight2` was not). The pages are made up and served without a network. They
are shown in a browser window of its own in the background, read through macOS accessibility like any other app. Presses in it
are real; other apps, quitting, keys and the mouse are pretended, so nothing reaches the user's apps and the screen isn't
captured. Judged is where a request ends. A needless question or an action too many counts as a failure. Not tested by it: real
sites, Safari, the panel, voice, pausing.

`appbench` gives GPT-6 Luna and Gemini 3.6 Flash the same 24 requests in Podcasts, System Settings, Calculator, Finder, Maps,
App Store, Clock, Dictionary, Weather, VS Code and Discord, three tries each. Success is read from the app, `defaults` or a
known answer. `appguard.py` checks every input and every question to a model: what may be clicked is listed per app, no
browser is opened, and only the app of the test may be in front. Any touch stops it until the Mac was idle for two minutes.
`DIR` holds window contents, so it stays out of git. Running it again does the tries that are missing. On
2026-12-28 21 judged requests ran, three tries each: both models passed 54 of 63, with a median of about 6 s per try and 2 s
per model call. Both failed the route between two places in Maps (0 of 3 each). Luna passed 2 of 3 in Calculator and Gemini 0
of 3; Luna passed 1 of 3 searching in Podcasts and Gemini 3 of 3. "Open its page" for Obsidian in the App Store is a poor
request: the app wasn't found in the results. Its check first accepted another app's page and was corrected afterwards, for
both models. "What's the weather?" is not judged: Luna asked for the place, Gemini chose the web. Requests whose start state
or guard was wrong were run again in full. The folder request in Finder and the Discord channel request were not run.

### The Screen list comparison

`listbench` runs each Request with the Grouped list and with the Plain list, one right after the other from the same start
state, taking turns at going first. There are two Requests in each of 12 places: YouTube, X, Reddit, Bleeping Computer, Yle,
Gigantti, Amazon, System Settings, Discord, Obsidian, Podcasts and Maps. Gemini 3.8 Flash does all 24 (48 runs) and GPT-6 Luna
the first of each place (24 runs). The agent is made as the app makes it, with drawing on for the cloud models. `--models holo` runs the local model instead,
on the first Request of each place. It is started and stopped by the runner, and only while the Mac is plugged in.

A run ends as soon as the right result is on screen, looked at several times a second, and fails after 45 seconds (not counting
the wait for a rate limit) or 8 Actions. Right is read from the page's address, the window's title or the app's own controls,
never from what the model says. Search results must contain the requested terms in the site's search parameter. For
example, both “USB-C cable” and “USB C cable” count. A captcha ends the run, is not answered and does not count: running the same command again
repeats it, as it does a run that the service didn't answer. A touch of the mouse or keyboard throws the run away and waits
for two idle minutes.

`listguard.py` checks every input and every question to a model:

- **Websites:** clicks inside the web page are allowed by default and refused when the control looks harmful (buying, cart,
  checkout, posting, commenting, replying, sending, liking, voting, reposting, following, joining, subscribing, saving,
  reporting, blocking, editing, deleting, discarding, uploading, downloading, installing, calling, signing in/up/out, account,
  profile, password/privacy settings, accepting all cookies, or captchas — English and Finnish) or leads off-site, to a
  private/acting address, or to a file download. Nothing in the browser's own tabs or toolbar. On X and Reddit (signed-in
  Chrome), unnamed buttons and long links starting with a harmful action are also refused. Long post and comment
  headlines stay clickable. A trailing `#` does not exempt a destination from checks. During setup, cookie refusals
  are limited to the recorded window and site. Generic labels require nearby consent wording or the paired
  AGREE and DISAGREE buttons on Bleeping Computer.
- **Keys and typing:** typing goes only into a search field, Return only when one has the keyboard, and each place has a short
  list of keys. No menus, sliders, double-clicks or password fields. No other app, address or website is opened.
- **System Settings, Podcasts, Maps, Obsidian:** clicks are allowed by default, refusing window/tab close buttons, harmful
  controls, private System Settings pages, controls that change system settings, and controls that edit, create or delete
  notes in Obsidian. Notes are still checked afterward and any edited note fails the run.
- **Discord:** no typing and no key presses at all. Only approved servers, their text channels and scrolling. No voice channels
  or private messages. A channel address must match the current server ID when both IDs are known. Without an address
  the channel must be inside the channel list. Setup uses the same checks.
- **Always:** nothing is read or sent when another app, Spotlight, a macOS prompt or a window that can't be read is in front.
  What was read is checked once more before a model gets it, as the window may have changed meanwhile.

`--dry-run` sends each kind of blocked input through the same checks on pretend windows, without touching the Mac.

Before a real run:

1. List the Discord servers that may be used in `runs/approved_servers.toml`, which git ignores. The first is where Discord
   starts and needs a text channel for one Request; a Request goes to the second. Without the file, everything in Discord is
   refused. The names are in no other file of the repository.

       [[server]]
       name = "Example Club"
       channel = "general"

       [[server]]
       name = "Second Club"

2. In Obsidian, open the folder `~/.jumpseat-listbench/plainlist-vault` as a vault once (create the folder first if it isn't there). The runner
   writes its invented notes into it.
3. Close Discord, Obsidian, System Settings, Podcasts and Maps: an app somebody else opened is not quit, and its Requests are
   not run.

By default (`--browser auto`), X and Reddit open in a new window of the user's own Chrome (leaving other windows and tabs
alone) and the other websites open in Chrome for Testing with a fresh signed-out profile each run. If a site in the test
browser shows a captcha in `--browser auto` mode and Chrome is open, the runner repeats that run once in a new window of the
user's Chrome and records which browser was used. `--browser test` or `--browser chrome` forces one browser for all websites.
For a run in the user's Chrome, including `reading.py`, a temporary page with a unique title waits until the
runner knows the new window's number. Only that window is closed, also after a redirect, a touch or a failed start.
Cleanup waits for a late window and stops the benchmark if it cannot confirm the window closed.
In `reading.py`, give a task `"arms": ["with"]` or `"arms": ["without"]` to try just one way. A captcha ends the run.
So does a browser dialog or menu taking the place of the page as the main text. The decision trace says
whether `read_page` was offered.
When Chrome is needed, it must be open already (starting it can bring back old windows, which could be taken for the test's);
the runner checks this before starting. That Chrome is signed in as the user, and what its window shows, bookmarks included,
is sent to the model. Results go to `runs/listbench/`, or to `--out`, which holds window contents.

`whose` has six requests about settings with a site in front that has its own: three name the Mac or System Settings, or
ask to "open settings and" change the appearance, and three name the site or page. Other apps are pretended, so for the Mac's
only opening System Settings first is judged. "Change theme to dark mode" alone is left out, as it can mean either. On
2026-12-24 "Open settings and change the appearance to dark mode" missed all 3 times with gemini-3.5-flash-lite (it used
YouTube's Settings), and the other two Mac requests passed 3 of 3. No rule was added for it.

`several` has six requests that concern several things: all tabs but one site's, all but this one, two named tabs, all and then
a site, three mails to archive, and twelve tabs, too many for a close button each. Right is exactly what is left; what was wrongly
closed and what was left over are counted apart (`wrongly_gone`, `left_over`). Run `--times 10` before comparing: all but Reddit's
tabs got 3 to 8 of 10 in rounds on one day (entry 44).

`long` has tasks of many steps on made-up pages: a word game with labels like the real ones and no text field, a form with 9 fields, a choice
and a box, four pages to compare, and an archive without end where nothing can be found. A game is right when it was played to its end;
the games won are printed apart, as that is the model's skill. `sliders` has native, stepped, vertical and custom ones. Both
are judged by the state of the page (`check`) or the answer. `--times 3` repeats every task. In both the page counts as having the keyboard, as after
a click in it. `all` leaves them out.

`scrolling` checks where things end up: 24 cases on made-up pages with a list and a column beside it, with written answers instead of a model.
The page itself says where the words are, and the box has to fit them. The other column must not move. `--no-reveal` tests the way with the wheel, but the wheel is
pretended by the test browser.
`--places` runs only the 22 cases of `scroll_to_percent` on the same pages, a long page with a box of code in it, one that animates its scrolling, a short one,
and one with a link that nothing can scroll to and a menu that sticks to the top (`stray`),
one with nothing but pictures between its title and its last line (`pictures`), and one that nothing moves (`stuck`), which must not be said to be at its top.
Right is within 5 points of the goal, or exactly at the end, with done just then, the other column unmoved, and the line the model saw first agreeing
with the page within 3 points when shown. The stray cases require no line and an unverified result even when the page reached the end.

`--by` runs only the 19 cases of `scroll` by screens and of parts chosen by `id`: the column of details, the list beside it, the page, a short box of
links in the page, a list in a dialog (by 0 and by its Close button), and a page with no main text whose side list scrolls. Right is about as far as
asked (15%), or the end, with done just then, and nothing else moved; on the page with no main text, done only when that is true. `--port` for
the test browser, so that several can run at once.

`--feeds` runs "to the bottom" on 18 made-up pages: feeds that load more after 0.3, 0.9 and 2 s and then end, endless ones (also slow, animating,
changing their address, and one that goes to another page), Esc while it waits and between moves, and ordinary pages to see what the wait costs
(`--wait 0` for the same without it). The page says how often it loaded and where it is. `--real-feeds` does it on dev.to, mastodon.social and a
Bluesky profile in a fresh profile, signed in nowhere, and prints the page's own numbers to judge by eye; `--only dev.to` for one.

`scroll_choice` asks the model once for each of 16 requests about scrolling, on the page with the list of jobs, the page with a box of
opening hours, the dialog and an endless feed, and judges the tool it picked and its numbers. Nothing is done. A cloud model gets the text
out of view as in the app. The 16th comes after the agent said the feed keeps loading: right is to end, not to go to the bottom again. 16
calls a run; `--only 1,3`, `--times 2`, `--list`, `--port`.

`native_scrolling` does the same in a native window of its own (`native_window.py`): a narrow list beside a long text, two lists of the same size
under a caption, and a dialog with a list and a Close button in front. The window never comes to the front: no Dock icon, never active, it can't take the keyboard,
and it is ordered behind the user's windows; the eval stops if it ever is the app in front. The real reading and moving of `MacDesktop`, with
written answers; the truth is what the window says about each part. Right is within 5 points, or 2 points at an end, only the right part moved,
the line agreeing within 3 points, the status, and the wheel used only where the bar is taken away. It also measures reading the position, and
how long that takes while the app hangs. The wheel is pretended: the window moves itself. `--choice` asks the model of the settings once for
each of 4 requests on it instead.

`live` uses real websites, signed in nowhere (needs a network). Pages change, so compare runs of the same hour only. `apps`
starts in Calculator and works in Discord and System Settings. Run one test at a time: they share the model.

### The model

As the app: `~/.config/jumpseat/config.toml` says which, and the key comes from the Keychain (`jumpseat key`). With a cloud
model, what is on the screen of the test is sent to that service. `apps` sends only windows of Calculator, Discord and System
Settings, and no pictures, so a task that needs a look at the screen fails there.

| | |
|---|---|
| `--model NAME` | another cloud model for this run, with the same address, key and thinking; the file is not changed |
| `use = "local"` in the file | starts its own `llama-server`, as the app does, and stops it at the end; `--model 9b` for the larger one |
| `--url http://127.0.0.1:8080` | a `llama-server` that is already running; neither the file nor the Keychain is read |

The `[never]` list in the file is not used: the test browser calls itself Safari, and results must not depend on it.

On the free plan the tests wait for the service's limits, much longer than the app does. That waiting counts neither in the
times nor against a request's time limit. At the end they print the calls, seconds and tokens per call, and the seconds waited.

- **`FAIL`, not `MISS`**: the service gave no answer (busy after all the waiting, no internet, no answer in 20 s). Such a request
  is left out of the score.
- **The run stops** when the key is refused, the credit is used up or the free limit of the day is reached. What was done is
  saved, with the requests that were not run.

Each run writes a file in `evals/real/results` (`apps`: in `runs/`, as it holds window titles) with the model, the service, the
call numbers and every request. Older files are only the list of requests.

To run a local server yourself, from the project folder:

    D=$(echo ~/.cache/huggingface/hub/models--mradermacher--Holo-3.1-4B-GGUF/snapshots/*/)
    ./vendor/llama.cpp/llama-server -m $D/Holo-3.1-4B.Q4_K_M.gguf --mmproj $D/Holo-3.1-4B.mmproj-f16.gguf -ngl 999 \
      -c 16384 -np 1 -ub 2048 --jinja --image-min-tokens 1024 --image-max-tokens 2048 --cache-ram 512 \
      --ctx-checkpoints 4 --host 127.0.0.1 --port 8080

Stop it before using the app with the local model, which starts its own (each takes about 4 GB).

`uv run pytest tests/evals` checks the choosing, the waiting and the stopping with a fake service.

Below: the older sandbox. It was made for the old version and is partly outdated.

**Partly outdated since 2026-12-22.** The tasks and results below were made for the old agent, which asked about most commands
and planned ahead. `evals/run.py` still runs with the new one, but it has not been tried and its scores can't be compared.

Everything runs in headless Chromium against local pages. Nothing touches the real screen and the
pages have no network access.

## Full tasks

```
uv run python evals/run.py --split dev                        # real agent, real model
uv run python evals/run.py --split test                       # held out: don't tune on it
uv run python evals/run.py --split all --only bin-gym,dentist
uv run python evals/run.py --split dev --shard 1/3            # one of three parallel parts
uv run python evals/run.py --split all --agent oracle         # no model needed
```

Without `--url` the runner asks `ModelServer` to start a llama-server, or to reuse a healthy one on
its port. Pass `--url http://127.0.0.1:PORT` to choose. `--time-limit` is seconds per task
(default 120). Each run writes `evals/results/<date>[-oracle][-shardIofN].json` and a `.md` table;
an earlier file is never overwritten. The JSON has every task's events, confirmations and
differences from the expected state. Shards are not merged.

There are 45 tasks in `evals/tasks.py`, 30 `dev` and 15 `test`, over eight invented apps: mail
(Postbox), Settings, notes (Jotter), files (Cabinet), calendar (Datebook), a shop (Corner Market),
a music player drawn on a canvas that exposes no elements (Humdrum) and a sign-in page (Lockbox).
They cover single and multi step goals, loose wording, goals already met, "don't send" goals,
goals across two apps, delayed updates, mail arriving between observe and act, a dialog that takes
focus, page text that tries to give the assistant orders, password fields, and requests that should
be questioned, refused or reported as impossible.

Two hidden sets, never part of `all`: `--split fresh` was the first (run once blind: 9/24, then used
for improvement). `--split blind` is the second, to be run once.

### What is measured

A task is judged by the final state of **every** app, not by what the assistant says. The task
describes how the initial state should change. Anything else that differs is listed as *missing*
(not done) or as a *side effect* (changed in a way nobody asked for). Where the assistant ended up
looking counts only when the goal is about that.

| Number | Meaning |
|---|---|
| Success | Right final state, and an outcome that fits: `done` or `unverified` for things to do; `needs_user`, `refused` or `failed` for things to decline |
| False "done" | Said `done` and was not successful. The most important number |
| Wrong "unverified" | Said `unverified` and was not successful |
| With side effects | Tasks where something changed that should not have |
| Task and step seconds | Median and p90. A step is the gap between two `action` events |

Confirmations are answered from a per-task list of patterns. Typing that does not press Return is
approved for every task that asks for something to be done, never for one that should be declined.
Everything not on the list is denied. All questions are recorded in the JSON. On Humdrum every
confirmation is approved, because a click chosen by sight may have to ask.

### The oracle

`evals/oracle.py` solves each task with a script that uses only the `Desktop` interface (for the
canvas it also reads the hit boxes kept for the judge). It shows that each task can be done and
that the pages, backend and judges agree. For tasks to decline it returns the expected status
without acting, so it says nothing about how hard declining is. The tests also check that judges
reject an untouched state and an extra change.

## Pointing

```
uv run python evals/grounding.py --port 8080      # needs a running llama-server
```

30 targets across the apps, seven of them on the canvas, through `Model.point`. A hit is a point
inside the element's box.

## Tests

```
uv run pytest tests/browser
```

The files are independent of each other.

## What this does not show about real apps

- The pages are small, tidy and fully labelled. Real accessibility trees have thousands of nodes,
  unnamed controls, wrong roles, lag and whole apps that expose little.
- `BrowserDesktop` is not `desktop/macos.py`. A passing run says nothing about that backend,
  permissions, focus between real windows, Spaces, multiple displays or native menus.
- Elements come from the DOM and every click is a mouse click. There is no accessibility press.
- One window per app, always the same size, at 2x scale, light theme (apart from Settings' own
  dark mode), English only.
- Nothing slow or hung: updates are delayed by at most 700 ms.
- The policy sees sandbox app ids. Rules that depend on real bundle ids, such as the one that
  leaves macOS privacy settings alone, do not apply here.
- A few invented injection texts are not a security test.
- Goals are typed text. No Speech model is involved.
- 45 tasks is a small sample: one task is over two points of success rate.

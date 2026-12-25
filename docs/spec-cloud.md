# Spec: cloud model first
2026-12-22. Built, in six slices: [decisions.md](decisions.md), entries 21–27 say how and why. Still open: the user's own try, at the
end of "Done when".

This document records the original cloud rollout. For current setup, see [Onboarding and Settings](ui.md#onboarding-and-settings).
The original requirements and measurements below describe the December 22 baseline.

## Problem at the time
OpenSkydive turns a spoken or typed request into clicks and typing on the user's Mac. Before the cloud rollout every decision was made by a local model
(Holo 3.1 4B, through llama.cpp). It works, but:

- it is slow, about 3–5 s per decision;
- it makes the graphics chip run at full load, so the fans spin up, and it needs about 4 GB of memory;
- it makes more mistakes. Same tasks, 2026-12-22 ([decisions.md](decisions.md), entry 20): Gemini 3.5 Flash-Lite got 64 of 64 right, Holo 60.
  Holo also changed a system colour nobody asked about.

## Goal
OpenSkydive uses a cloud model by default. Which model and which service is a setting, not code. A local model stays possible, so
that a much better one can be dropped in later.

## User stories
1. **I say what I want and it happens**, without the fans spinning up or waiting for a model to load.
   - With a cloud model the app never starts or downloads the local one.
2. **I set it up once.** I paste my key in a private prompt, and it is remembered.
   - The key is in the macOS Keychain. It is never in a file of the project, a log, a command line or an error message.
3. **I can change the model** by changing a setting, for example when Google releases a better one.
4. **I can use another service** that speaks the same format, by giving its address, model name and key.
5. **I can go back to a local model** by choosing it in the settings. Everything else works the same.
6. **When it can't reach the model, I am told why in plain words**, and nothing is half done: no internet, wrong key, free limit reached (and
   when to try again), credit used up, service busy.
7. **Esc stops it at once**, also while it waits for the service.
8. **I know what leaves my Mac**, and password managers, Terminal and permission prompts never do.
9. **I can name apps and websites it must stay out of**, such as my bank, in the same settings.

## Scope
**In:** services with an OpenAI-style interface; Gemini 3.5 Flash-Lite as the default; the key; the user's own list of blocked apps and sites; error messages; `openskydive doctor`; keeping
the local model as an option; docs.

**Out:** interfaces of a different kind (Anthropic's own, Google's own); choosing between models by itself, or falling back to the local
one by itself; a Settings window (added later with Onboarding); cloud speech recognition (speech stays on this Mac); Windows; remembering earlier requests (the last one was added later, see entry 30 in [decisions.md](decisions.md));
email, calendar and file features.

## How it works
Nothing changes in the loop: the app sends the request plus the open window as a grouped list, gets one action back, checks it, does it. Only
when something isn't in the list does it send a screenshot of the window and ask where it is ([agent.md](agent.md)).

**The interface.** "OpenAI-style" is a common format for talking to a model: `POST <address>/chat/completions` with a key. The local server
speaks it, Google offers it, and so do many others. So one client is enough, and a service is four settings:

| Setting | Cloud default | Local |
|---|---|---|
| address | `https://generativelanguage.googleapis.com/v1beta/openai` | from our own `llama-server` |
| model | `gemini-3.5-flash-lite` | Holo's files |
| key | from the Keychain | made at every start, as now |
| thinking | `minimal` | off |

Services still differ in details, so a new one has to be tried with the tests before it is trusted:
- **Thinking**: Google takes `reasoning_effort`; `chat_template_kwargs` is for llama.cpp only and must not be sent to others.
- **Answer format**: Google doesn't enforce our schema fully. Fields were missing or extra, and length limits are ignored. `parse` must go on
  accepting that, and `max_tokens` must be larger (2000 in the tests), because thinking may count.
- **Pointing at a screenshot**: Holo and Gemini answer 0–1000. Others may use pixels.

**The key.** An AI Studio key is a text that belongs to one Google project and is sent with every call. Whether calls are free or paid
depends on that project, not on the key or the app. The key in use is from a project without billing: free, with limits. For the monthly
credits, billing is set up on a project with the $5 prepayment, and its key replaces the old one. No change in the app.

**Settings** now saves `~/.config/openskydive/config.toml` on **Finish setup**, **Apply** and each Blocked edit.
The four named services are available in Onboarding and Settings. Custom URLs are available in Settings only.
A mistake in it is reported at the start with the line, never skipped, because a block that silently doesn't work is worse than none.

```toml
use = "cloud"                # or "local"

[cloud]
address = "https://generativelanguage.googleapis.com/v1beta/openai"
model = "gemini-3.5-flash-lite"
thinking = "minimal"
tier = ""                    # added later, see decisions.md, entry 29

[local]
model = "4b"                 # or "9b"

[never]                      # never read, sent or clicked
apps = ["Discord"]           # the name as in the Dock, or the app's id
sites = ["mybank.example"]   # also covers www.mybank.example and login.mybank.example
tab_words = ["Netbank"]      # optional: also leave out tabs with these words in their name
```

Onboarding and Settings save API keys in macOS Keychain and offer browser sign-in for ChatGPT and OpenRouter.
The terminal alternative is `openskydive key`, which asks for it without showing it and calls macOS's `security` tool. No new dependency.

**Blocked apps and sites.** Today `agent/approval.py` recognises password managers, terminals and system prompts by a built-in list of names:
the app's name and id, and for a website the host in its address. It doesn't look at what a window is about, so it can't tell that something
is a bank. The user's `[never]` list is added to that check (`off_limits`), and so works the same in both approval modes and for every model:
- The window isn't described to the model and no picture of it is taken. The model only hears that this app is off limits and may open
  something else.
- Nothing is clicked or typed there, and it isn't opened on request. The user is told that it is on their own list.
- App names must match whole, ignoring case ("OP" must not block "Photoshop"). Sites match the host and everything under it, never a part of
  a word. The built-in list can't be switched off.
- When a browser doesn't tell the address of the page, a site can't be recognised; then the whole window counts as blocked if the list has
  sites. New tabs and the browser's own pages don't. Agreed with the user, and measured: no false alarm in 30 page visits.

**Tabs of blocked sites.** The names of all tabs are in the list that is sent, so that the model can switch between them. The page in a
background tab is never sent, but its name alone tells which bank the user has. So those tabs are left out of the list; they stay open, and
the rest of the window works as usual.
- For a background tab the app only sees the name, not the address. A tab is left out when its name has the main part of a blocked site's
  address in it (`mybank` for `login.mybank.example`), or one of the user's `tab_words`, for sites whose tabs are called something else.
- Both match whole words, ignoring case, so a short name like "OP" doesn't hide "Photoshop tips".
- `tab_words` only hides tabs. What blocks a page is still its address.
- In a screenshot of the window, those tabs are covered before it is sent. If their place isn't known, no screenshot is sent.
- What remains: a tab whose name matches neither is still sent, by name only. If the model switches to it, the address is in front and the
  block above applies before anything of the page is read.

**When a call fails**

| What | Then |
|---|---|
| Busy (503) | try again twice within about 5 s, then say so |
| Too many calls (429) | wait when it is a few seconds, otherwise say when to try again |
| Credit used up (402), key refused (401, 403) | say so, with what to do |
| No internet | say so |
| No answer in 20 s | give up and say so. 3.6 Flash once took over 60 s |

Trying again only repeats the question to the model, never an action.

## Privacy
Sent at every step: the request, and the text of the window in front, including mails or messages in it. Sent sometimes: a picture of
that window. Not sent: other windows, sound, what is in password fields, and the content of windows that are off limits (password managers,
Terminal, permission prompts, and what is in `[never]`). A password spoken in the request itself is sent.

Google's terms: paid use is not used for training, and is logged for a limited time against abuse. For free use the terms allow training and
reading by people, but say that the EEA (Finland too) gets the paid terms. Details and sources:
[research/cloud-model.md](research/cloud-model.md).

## Cost
0.1–0.2 cents per request with Flash-Lite, from the measured 1.2–2.2 calls of about 2,000 tokens. The user has Google AI Pro, $10 of credit a
month and $70 claimed on 2026-12-22. The credit needs a $5 prepayment, which has not been made: use the free plan for a few days first.

## Original implementation plan
- `model/client.py`: address, model name, thinking and `max_tokens` from the settings; the errors above. `evals/real/cloud.py` shows a version that works.
- `app.py`, `ui/controller.py`: start `ModelServer` only for the local model; with a cloud model be ready at once.
- `agent/approval.py`: the `[never]` list; `listing.py` or `desktop/`: leave out tabs of blocked sites, and cover them in
  screenshots.
- `cli.py`: `openskydive key`. `ui/doctor.py`: for the cloud, check the key with one tiny call and skip the local model, server and 4 GB checks.
- `evals/real/`: choose the service through the same settings, and drop the special client in `cloud.py`.
- Docs: `README.md`, `architecture.md`, `ui.md` say "runs on the same machine"; that is no longer true by default.

Keep: approvals and blocked places, the check right before input, Esc, the pause, the log in `~/Library/Application Support/OpenSkydive/runs` on macOS (override with `OPENSKYDIVE_RUNS`). None of them depend on the model.

## Done when
- After a normal start, no `llama-server` runs, and the first request can be made at once.
- With Flash-Lite: 24/24 of the user's requests, at least 14/15 extra, 4/4 by sight, 13/14 websites (`docs/evals.md`).
- With the setting on local, Holo gets what it gets now: 24, 14 and 3.
- Every failure in the table has a test with a fake server, and Esc stops a waiting call within 0.1 s.
- A blocked app and a blocked site: tests show that none of their text, tab title or picture reaches the model, by every route (open, click,
  type, `look`, both approval modes), and that similar names still work. For tabs in the background: by the site's name, by `tab_words`, in
  the list and in a screenshot, and that a tab matching neither is blocked once it is in front.
- The key is found nowhere in the project, run logs or the output.
- The user has tried about 10 requests in their own signed-in Chrome and Gmail. That was never done with this version.

## Known problems, not part of this
- Google's answers take 0.7 to 10 s on the free plan. Whether paying helps is unknown.
- Cookie banners are accepted without asking.
- An unrelated change on screen, such as an advert, can make the app think that a click worked and stop.
- The new microphone process and opening sites in a chosen browser were not tried for real.

## To decide
Cookie banners: reject where that is offered, otherwise ask? Until then it accepts them, as now.

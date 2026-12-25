# What works with the cloud model and with the local one

As of 2026-12-24. The goal for later is that both can do the same. Until then this page keeps track of the difference.

**Adding or changing something that only one of them gets? Add it here in the same change**, with where the code decides it and why the
other one doesn't have it.

Cloud: tuned with `gemini-3.5-flash-lite`. Other cloud models get the same features, but are hardly tested. Local: Holo-3.1-4B.

## Only with a cloud model

| Feature | What the local model does instead | Where | Why not local yet |
|---|---|---|---|
| **Drawing on the screen**: circle, box, underline, arrow | Can't. It can only answer in words | `draws` in `app.py`, `DRAWING` in `prompt.py` | Not tried |
| **Reading text of a web page that is out of view**, further up, down or folded | Knows only what is in view, and has to scroll | `_decide` in `loop.py` (`obs.column`) | Not tried; makes the prompt longer |
| **Reading long texts of a web page in full**, up to 4000 characters each, 8000 together | Each text is cut after 160 characters | `MORE` in `listing.py` | The same |
| **Scrolling to a post or title that is only further down** | May pick something else that is in view | `means_further`, `_out_of_view` in `loop.py` | Needs the text out of view |
| **"Please check" when sight missed a text that is out of view** | Only when the text is in view | `missed_words` in `loop.py` | Needs the text out of view |
| **Saying whether to replace or add to text in a field** | Isn't asked; code decides | `existing` in `prompt.py` | Not tried |
| **Clicking several things in one go**, such as closing tabs or archiving mails (decision 44) | One thing per step | `click_all` in `schema` and `IN_VIEW`, `prompt.py`; `several.py` | Not tried |
| **Seeing the close button of each tab** | Closes a tab with cmd+w | `describe` in `listing.py`, `_decide` in `loop.py` | Not tried |
| **Being told not to guess** about what it can't see, and to look further | Isn't told | `IN_VIEW` in `prompt.py` | Couldn't be tested |

## Different on purpose

These need no matching.

| | Cloud | Local |
|---|---|---|
| Internet and key | Needed | Not needed after the first download |
| What leaves the Mac | The request, the text of the window, sometimes a picture of it | Nothing goes to a model on the internet |
| Start | Right away | Downloads the model once, then loads it at every start |
| Busy or slow service | Asked again (`client.py`) | Doesn't apply |
| Thinking level | `thinking` in the settings; the second try after a bad answer thinks more | No such setting |

## The same with both

- Speech to text, which always runs on the Mac, and typed requests
- Click, type, press keys, scroll, open apps and websites, set sliders
- Scrolling by screens and to a place, and the line saying where the main part is (decision 48). Only tried with the cloud model: if Holo gets
  worse with it, it should keep the old `scroll(direction)` and be added above
- Finding something on a screenshot when it isn't in the list
- Requests with several steps, answers to questions, remembering the last request for 2 minutes
- Questions before sending, deleting or buying, and the apps and websites it must stay out of
- Opening the post instead of a link inside it, when both are in view

The same feature doesn't mean the same quality: the latest changes were only measured with Flash-Lite. The last comparison of both is
[decision 28](decisions.md).

## Making them equal later

1. Text out of view and long texts first, as two other features need them. Check what the longer prompt does to Holo's speed.
2. Then replace or add, and several things in one go.
3. Drawing last: it has the longest instructions, and a small model may not follow them.

Try each with Holo on the sets in [evals.md](evals.md) before switching it on. Most of it is switched by one check, whether the model has a `host`.

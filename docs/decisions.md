# Decisions

Newest at the bottom. Each entry: what was decided, why, and what would change it.
Measurements are from a MacBook Pro M3 Pro (18-core GPU, 18 GB) on 2026-12-22 unless noted.

## 1. Not POINTS-GUI-G
The original idea named POINTS-GUI-G for pointing. It was dropped before testing because its licence allows
academic use only, no GGUF or MLX build exists, and the weights are 17.8 GB on an 18 GB machine.

## 2. One model, Holo-3.1-4B, for deciding and pointing
Apache-2.0, 3.7 GB on disk at Q4 including vision. A planner plus a separate pointing model would
use about 6.5 GB. Results on our own small tests:

| Test | Holo-3.1-4B | Qwen3.5-4B |
|---|---|---|
| Pick the next action from an element list (12 cases) | 10/12, 0.52 s median | 8/12, 0.58 s |
| Same, writing a reason first | 8/12, 1.14 s | 9/12, 1.13 s |
| Point at an element in a 1280 px screenshot (12 targets) | 11/12, 3.5 s median | not tested |

Twelve cases is a small sample: enough to choose a starting point, not to rank the models. For the
16 GB Windows GPU, Holo-3.1-9B uses the same prompts.

## 3. Accessibility list first, screenshots only when needed
Reading elements from the OS gives exact positions, and deciding from text takes about 0.5 s against
3.5 s for a screenshot. Sight is the fallback for things the OS doesn't list.

## 4. Short commands under a strict grammar
With a loose JSON format, Holo got 5/12 at 1.56 s because it could omit required fields. A one-line
command (`click 14`, `type 6 "library"`) under a grammar that only permits ids on screen got 10/12 at
0.52 s. Both misses were the same mistake: not noticing the task was finished.

## 5. llama.cpp as the runtime
One HTTP API on macOS (Metal) and Windows (CUDA, Vulkan), with image input and grammars. MLX may be
faster but is Mac-only. Pinned to build b13584. `--cache-ram` is lowered from its 8 GB default,
which would be dangerous on this machine.

## 6. Speech: Parakeet Unified 0.6B through transcribe-cpp
25–57 ms per short command and about 1 GB including the model file. Same package on Windows.
Measured on synthetic voices only, so accuracy with a real voice is unknown. English only.

## 7. Safety is plain code outside the model
The model reads whatever is on screen, so text on screen can try to steer it. A prompt asking it to
ignore that is not a defence. A policy it cannot influence checks every action.

## 8. Code decides when a task is finished, not the model
Tested alternatives with Holo-3.1-4B: answering `done` itself failed both times it mattered; a separate
yes/no "is it fulfilled?" question got 8/11, with probabilities too poorly calibrated to threshold.
Free-form checklists invent steps ("Locate the invoice"). So the model translates the request once into
a small language of checkable steps, and code tests each against the live screen:

    fill "Subject" with "Dinner"      met when that field holds that text
    turn on "Dark mode"               met when that toggle is on
    open "Safari"                     met when that app is in front
    do "archive" to "invoice Tom"     met when an Archive control was used on that item and the screen changed
    never "send"                      a standing prohibition, enforced on every route

GPT-6.3 Astra (medium), asked for an independent opinion, argued for the same approach and for
removing choices that would undo finished steps. When a step can't be checked, the app says so
rather than claiming success.

## 9. What came out of the design reviews
GPT-6.3 Astra and Gemini 4 Neon (both medium) reviewed the design before any code existed.

Adopted: checkable steps owned by code (both); re-check the target window right before input (both);
stable element identity (both); distinct errors for "nothing sent" and "maybe sent" (Astra); prohibitions
enforced on every route, not just the button (Astra); limits on `open` and on dangerous shortcuts, a
timeout on accessibility presses that open dialogs, and a step-by-step trace file (Neon).

Not adopted: cutting voice and the plain-command router (Neon), because speaking and instant response
to simple commands are the point of the project; cutting clicks chosen by sight (Astra), kept as a
fallback that always asks first when the target can't be identified.

## 10. First run on a real Mac window
2026-12-22, whole agent with the real model, driving a native AppKit test app with real clicks and keys.
All 8 tasks reached the right state, in 0.4–3.8 s: toggle, two text fields, notes, pop-up menu, a button
in a named table row, a menu bar item and a plain button. Four of them ended `unverified` because the test
app shows nothing after the action, which is the intended honest answer and costs about 3 s of waiting.
It refused the password field, and a denied confirmation changed nothing.

This is one small, well-labelled app we wrote ourselves. Other people's apps are still untested.
Repeat with `uv run pytest tests/macos/test_live_agent.py -m live -s` (idle Mac, model server on 8080).

## 11. Five rules for acting, after the agent-loop review
GPT-6.3 Astra (medium) reviewed the agent loop and reproduced, on a fake desktop, cases where it sent a
message to the wrong person, archived the wrong email, or repeated an uncertain click. 27/30 in the
sandbox hid this, because nothing there changes the screen at the worst moment. Most of the 18
findings come from the same few gaps, so the loop is built around these rules instead of separate patches:

1. **What was approved is what happens.** Just before any input, observe again and compare everything
   the action depends on: target, selection, focus, toggle state and, for a form, its field values. Any
   difference cancels the action and its approval. The question to the user names those things.
2. **Effects are judged, not labels alone.** Every action, by any route, is turned into its effects
   (changes this field, answers this dialog, submits this form). Prohibitions are checked first, then
   confirmation. When it is unclear what Return or OK does, assume the riskier meaning.
3. **One record for the whole run.** Everything sent is remembered until the task ends. Something that
   may have been sent is never sent again, and errors after sending never count as "nothing happened".
4. **No consequence on an unproven basis.** Sending, deleting, saving and the like wait until the steps
   they build on are verified. Otherwise the agent stops and says what it couldn't check.
5. **Only what the user asked for.** Each step must trace back to the user's own words. The model's
   plan is a proposal, not permission.

## 12. Ask unless it is known to be harmless
Claude Opus 5.6 (medium) reviewed the reworked loop. The earlier findings held, but it reproduced new ways
to hit the wrong or extra items: selected rows scrolled out of view, "Archive all" used for one item,
a button's name taken as proof of its item, and labels missing from the list of risky words ("Move to
Bin"). Two changes follow.

- **The list is turned around.** Commands known to be harmless and easy to undo (open, select, search,
  scroll, new, play, star, sort, switch a setting the user named...) run at once. Any other command asks
  first and names every item it would touch, how many, and what is unknown. A label nobody thought of
  now costs a question instead of a deleted mail. The list of risky words remains only to word the
  question and to enforce `never`.
- **Not seeing is not evidence.** The backends report what they left out: rows out of view, how many items
  are selected in all, whether a list was shortened. An item command needs exactly one selected item in
  that list, counted by the app, not by what is visible.

The cost is more questions, for example before archiving. For a prototype on someone's own machine that is
the right side to err on, and a later version can learn what a user always allows.

## 13. Plan from the words, match names in code
2026-12-22. On 24 unseen tasks the agent got 9 right and once reported "done" for a colour the user had taken back.
The model had been given the names of the controls on screen and made steps out of them. Changes:

- The model no longer sees the controls. Code matches the user's words to the screen afterwards.
- It first restates the request in one line, which is thrown away and never counts as said by the user.
- Corrections made while speaking are applied by code when clear. Otherwise the user is shown the plan and asked.

| | Success | False "done" | Side effects | Questions | Median |
|---|---|---|---|---|---|
| Fresh, before | 9/24 | 1 | 1 | 9 | 0.97 s |
| Fresh, now | 23/24 | 0 | 0 | 11 | 1.86 s |
| Fresh, now, without the restatement | 21/24 | 0 | 0 | 10 | 1.41 s |
| Dev, before | 27/30 | 0 | 0 | 15 | 1.62 s |
| Dev, now | 26/30 | 0 | 0 | 16 | 1.88 s |
| Dev, now, without the restatement | 25/30 | 0 | 0 | 15 | 1.46 s |

The fresh tasks were used while making these changes, so 23/24 says little about new requests. A new unseen
set has to show that. The restatement gains one to two tasks for about 0.45 s, a small difference on so few tasks.
Dev lost one task because a sidebar button called Trash now asks first (a review finding).

## 14. Paused after the first real try
2026-12-22. A second set of 24 unseen tasks (`--split blind`), run once with the planner of entry 13: **6/24**, 0 false
"done", 2 side effects, median 6.0 s. One of the side effects replaced a recipe's notes instead of adding to them,
without asking. The set is now seen. The old version was not run on it, so whether the new planner is better on
unseen requests is unknown. `vendor/before-entry-12` (not in git) holds an
earlier version, from before entry 12, but not the exact one that scored 9/24.

The user then tried the app on their own Mac and found it quite bad, for two reasons:

- It doesn't understand that a request is about the app that is open, and looks for another one.
- It asks for confirmation far too often.

Rules added failure by failure did not carry over to new apps. If work resumes, in this order:

1. Commit a baseline, so that old and new can be compared on the same unseen tasks.
2. Take the front app as the target unless another one is clearly named.
3. Ask only before something hard to undo or that reaches others, or when it is unclear what is meant. This would
   replace entry 12.
4. Compare a freer approach, where the model sees the screen, or a bigger model, before adding more rules.

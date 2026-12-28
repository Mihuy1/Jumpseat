# Planner Action splits

Phase 1 baseline recorded on 2026-12-28 at `ea7c948` (`prompt_sha256`: `25703c836472e1bb`) with no production
edits, and Phase 4 after-measurement recorded on 2026-12-29 at `d8dd6ae` (`prompt_sha256`: `fa51b1d85bd3e80f`).
This benchmark measures single-decision planning on fixed synthetic Screen lists using Jumpseat's
actual cloud prompt and JSON schema with drawing and specialized Actions (`open_link`, `set_checked`,
`set_checked_many`, `select_option`), with no desktop backend.

Result files: [Phase 1 baseline JSON](../../evals/results/planner-action-splits-baseline-gemini-3.8-flash.json),
[Phase 4 after JSON](../../evals/results/planner-action-splits-after-gemini-3.8-flash.json).
Harness: [evals/planner_action_splits.py](../../evals/planner_action_splits.py).
Offline tests: [tests/evals/test_planner_action_splits.py](../../tests/evals/test_planner_action_splits.py).

## Settings

| Setting | Value |
|---|---|
| Provider | `gemini` (`generativelanguage.googleapis.com`) |
| Model | `gemini-3.8-flash` |
| Thinking | `medium` |
| Tier | `""` (standard) |
| Auth | Jumpseat Keychain API key |
| Prompt & schema | Cloud prompt with drawing (`draws=True`) and specialized Actions |
| `max_tokens` / `temperature` | `2000` / `0` |
| Attempts / concurrency | `1` attempt per case, `4` concurrent requests |

The harness refuses to run live if Jumpseat's existing configuration does not select
`gemini-3.8-flash` on Gemini or if the Keychain key is missing (no model substitutes). Saved reports
use an allow-listed settings object and never include API keys, headers, or `[never]` lists.

## Scoring

Each of the 12 cases is scored on three axes:

- **Intent**: chose an Action matching the Request's intent rather than a conflicting mode.
- **Arguments**: valid targets, values, URLs, marks, or checkbox subsets (for example, `click_all`
  must not include checkboxes already in the target state, while `set_checked_many` may name either the
  subset needing change or the full requested group, with matching titles and `checked`).
- **Completion**: `request_complete` matches whether the Request is finished after this Action
  (`False` when the planner still has to inspect search results or a screenshot and answer).

The scorer accepts the paths from before the splits ("old") and the current ones ("new"), so the same 12
cases can compare Phase 1 against later prompts. `open` and `scroll_to_text` did not change and keep their
"old" path names. See [Phase 3](#phase-3-new-names-and-one-set-of-cloud-rules) for what the new paths require.

## Phase 1 results (Gemini 3.8 Flash)

- **Passed**: **12/12** (`intent 12/12`, `args 12/12`, `completion 12/12`, `0` service errors, `0` parse errors)
- **Timing**: `14.72 s` wall time; call median `3.51 s`, mean `4.24 s`, min `2.56 s`, max `8.39 s`
- **Tokens (sum across 12 calls)**: `46,125` prompt (`mean 3,843.8`), `1,029` completion (`mean 85.8`),
  `1,975` reasoning (`mean 164.6`, `median 50.5`), `49,129` total

Gemini's OpenAI-compatible endpoint reports `prompt_tokens`, `completion_tokens`, and `total_tokens`;
`reasoning_tokens` is derived as `total_tokens - prompt_tokens - completion_tokens`.

| # | Case | Group | Score (I/A/C) | Action (`path`) | Seconds | Prompt | Out | Reasoning |
|---:|---|---|---|---|---:|---:|---:|---:|
| 1 | `open_google` | open vs search | PASS (Y/Y/Y) | `open` (`old_open`) | 4.20 | 3,812 | 67 | 29 |
| 2 | `google_latest_prices` | open vs search | PASS (Y/Y/Y) | `open` (`old_open_search_url`) | 2.79 | 3,800 | 88 | 27 |
| 3 | `completion_after_work` | answer modes | PASS (Y/Y/Y) | `answer` (`old_answer_done`) | 3.05 | 3,930 | 51 | 20 |
| 4 | `factual_answer` | answer modes | PASS (Y/Y/Y) | `answer` (`old_answer_factual`) | 6.03 | 3,819 | 88 | 79 |
| 5 | `mark_a_button` | answer modes | PASS (Y/Y/Y) | `answer` (`old_answer_mark`) | 2.87 | 3,816 | 160 | 29 |
| 6 | `enable_all_mixed_checkboxes` | mixed checkboxes | PASS (Y/Y/Y) | `click_all` (`old_click_all_batch`) | 4.89 | 3,834 | 128 | 309 |
| 7 | `disable_subset_mixed` | mixed checkboxes | PASS (Y/Y/Y) | `click_all` (`old_click_all_batch`) | 8.39 | 3,840 | 121 | 970 |
| 8 | `visual_click` | visual actions | PASS (Y/Y/Y) | `look` (`old_look`) | 6.49 | 3,822 | 64 | 174 |
| 9 | `inspect_image_color` | visual actions | PASS (Y/Y/Y) | `screenshot` (`old_screenshot`) | 2.56 | 3,839 | 41 | 25 |
| 10 | `field_typing` | typing modes | PASS (Y/Y/Y) | `type` (`old_type`) | 2.81 | 3,833 | 79 | 42 |
| 11 | `fieldless_typing` | typing modes | PASS (Y/Y/Y) | `type_keys` (`old_type_keys`) | 2.80 | 3,861 | 50 | 59 |
| 12 | `scroll_to_pricing_section` | named scroll | PASS (Y/Y/Y) | `scroll_to_text` (`old_scroll_to_text`) | 3.97 | 3,919 | 92 | 212 |

### Observations

- Gemini 3.8 Flash passed all 12 cases on a single attempt using the existing cloud schema and
  batched both mixed-checkbox cases cleanly with `click_all`.
- Mixed-checkbox filtering dominated reasoning cost: `disable_subset_mixed` used `970` reasoning tokens
  (`8.39 s`) and `enable_all_mixed_checkboxes` used `309` (`4.89 s`), accounting for `64.8%` of all
  reasoning tokens across the 12-case run.
- `scroll_to_pricing_section` (`212` reasoning tokens) and `visual_click` (`174` reasoning tokens)
  were the next heaviest reasoning cases; the remaining eight cases used `20`–`79` reasoning tokens each.

### What this does not show

- One attempt per case measures a baseline snapshot, not variance across repeats.
- The 12 Screen lists are small, fixed, synthetic English observations with typed Requests and no
  Speech model or desktop execution.
- Passing single-decision planning does not verify end-to-end execution or UI verification in real
  macOS apps.

## Phase 3: new names and one set of cloud rules

2026-12-29. After Phase 2 added `search_web`, `set_checked_many` and `finish`, five cloud tools were renamed, tools without
a target are left out, and the cloud prompt was written as one text (decision 63). The 12 cases, their Screen lists and
Requests are unchanged. The new paths require:

- `search_web`: MacBook Air and price terms in `query`, and `engine: "google"`, as the Request says "Google".
- `finish`: no arguments. An `answer` without the old flags is no completion.
- `answer`: Tokyo in `content` with no marks, or one right mark with empty `content`.
- `set_checked_many`: `checked`, two or more unique ids, their titles, and `request_complete: true`.
- `click_by_sight`, `inspect_screen`, `type_in_field` (`existing: "replace"`, `submit: true`) and `type_without_field`.

Names that were only guessed at in Phase 1, such as `set_checked_all`, no longer count. The saved Phase 1 answers score
12/12 with the same details as before, which a test checks.

| Characters | After Phase 2 (`d98fbc4`) | Phase 3 |
|---|---:|---:|
| Cloud prompt with drawing | 14,370 | 12,850 |
| Cloud prompt without drawing | 9,393 | 8,289 |
| Schema, mean of the 12 cases | 5,510 | 5,001 |

**Decisions with GPT-6 Luna** (medium), once each. `disable_subset_mixed` passed with `set_checked_many`.
`google_latest_prices` first used `search_web` with the right query but `engine: "default"` when the rule said
"explicitly asks for Google"; after updating the rule to also cover "to google something", a retest passed with
`search_web` and `engine: "google"` (`request_complete: false`).

**Measured in Phase 4:** see [Phase 4 results](#phase-4-gemini-38-flash-after-results) below.

## Phase 4: Gemini 3.8 Flash after results

Recorded on 2026-12-29 (`2026-12-28T23:20:45Z`) at `d8dd6ae` (`prompt_sha256`: `fa51b1d85bd3e80f`) with
the exact same Gemini 3.8 Flash settings as the Phase 1 baseline (`thinking: "medium"`, `tier: ""`,
`max_tokens: 2000`, `temperature: 0`, `1` attempt per case, `4` concurrent requests, `draws: True`,
specialized Actions enabled). Saved report:
[after JSON](../../evals/results/planner-action-splits-after-gemini-3.8-flash.json).

### Baseline vs Phase 4 summary

| Metric | Phase 1 (`ea7c948`) | Phase 4 (`d8dd6ae`) | Delta |
|---|---:|---:|---:|
| Passed (`I / A / C`) | `12/12` (`12/12/12`) | `12/12` (`12/12/12`) | `0` |
| Service / parse errors | `0 / 0` | `0 / 0` | `0` |
| Changed cases on new paths | `0/10` | `10/10` | `+10` |
| Legacy fallbacks on changed tools | n/a | `0/10` | `0` |
| Prompt tokens (sum / mean) | `46,125` / `3,843.8` | `40,728` / `3,394.0` | `-5,397` (`-11.7%`) |
| Completion tokens (sum / mean) | `1,029` / `85.8` | `859` / `71.6` | `-170` (`-16.5%`) |
| Reasoning tokens (sum / mean / median) | `1,975` / `164.6` / `50.5` | `543` / `45.2` / `24.5` | `-1,432` (`-72.5%`) |
| Mixed-checkbox reasoning (`#6 + #7`) | `1,279` (`309 + 970`) | `301` (`37 + 264`) | `-978` (`-76.5%`) |
| Total tokens (sum / mean) | `49,129` / `4,094.1` | `42,130` / `3,510.8` | `-6,999` (`-14.2%`) |
| Wall time (`concurrency=4`) | `14.72 s` | `15.46 s` | `+0.74 s` (`+5.0%`) |
| Call latency median / mean | `3.51 s` / `4.24 s` | `3.12 s` / `3.76 s` | `-0.39 s` / `-0.47 s` (`-11.2%`) |
| Call latency min / max | `2.56 s` / `8.39 s` | `2.22 s` / `7.96 s` | `-0.34 s` / `-0.43 s` |

### Per-case Phase 4 results (with deltas vs Phase 1)

| # | Case | Score (I/A/C) | Action (`path`) | Seconds (Δ) | Prompt (Δ) | Out (Δ) | Reasoning (Δ) |
|---:|---|---|---|---:|---:|---:|---:|
| 1 | `open_google` | PASS (Y/Y/Y) | `open` (`old_open`) | 3.44 (-0.76) | 3,361 (-451) | 66 (-1) | 16 (-13) |
| 2 | `google_latest_prices` | PASS (Y/Y/Y) | `search_web` (`new_search_web`) | 3.07 (+0.29) | 3,349 (-451) | 54 (-34) | 27 (0) |
| 3 | `completion_after_work` | PASS (Y/Y/Y) | `finish` (`new_finish`) | 2.62 (-0.44) | 3,494 (-436) | 39 (-12) | 8 (-12) |
| 4 | `factual_answer` | PASS (Y/Y/Y) | `answer` (`new_answer_factual`) | 6.39 (+0.35) | 3,368 (-451) | 69 (-19) | 14 (-65) |
| 5 | `mark_a_button` | PASS (Y/Y/Y) | `answer` (`new_answer_mark`) | 3.16 (+0.29) | 3,365 (-451) | 134 (-26) | 20 (-9) |
| 6 | `enable_all_mixed_checkboxes` | PASS (Y/Y/Y) | `set_checked_many` (`new_set_checked_many`) | 2.99 (-1.90) | 3,383 (-451) | 78 (-50) | 37 (-272) |
| 7 | `disable_subset_mixed` | PASS (Y/Y/Y) | `set_checked_many` (`new_set_checked_many`) | 4.06 (-4.33) | 3,389 (-451) | 79 (-42) | 264 (-706) |
| 8 | `visual_click` | PASS (Y/Y/Y) | `click_by_sight` (`new_click_by_sight`) | 3.81 (-2.68) | 3,371 (-451) | 73 (+9) | 52 (-122) |
| 9 | `inspect_image_color` | PASS (Y/Y/Y) | `inspect_screen` (`new_inspect_screen`) | 2.22 (-0.34) | 3,388 (-451) | 38 (-3) | 21 (-4) |
| 10 | `field_typing` | PASS (Y/Y/Y) | `type_in_field` (`new_type_in_field`) | 2.92 (+0.12) | 3,382 (-451) | 89 (+10) | 25 (-17) |
| 11 | `fieldless_typing` | PASS (Y/Y/Y) | `type_without_field` (`new_type_without_field`) | 7.96 (+5.16) | 3,410 (-451) | 48 (-2) | 35 (-24) |
| 12 | `scroll_to_pricing_section` | PASS (Y/Y/Y) | `scroll_to_text` (`old_scroll_to_text`) | 2.52 (-1.44) | 3,468 (-451) | 92 (0) | 24 (-188) |

### Key findings and false-positive check

- **Clean adoption of every new and renamed Action**: All `10` cases affected by the Phase 2–3 splits
  and renames used their new paths (`new_search_web`, `new_finish`, `new_answer_factual`,
  `new_answer_mark`, `new_set_checked_many` ×2, `new_click_by_sight`, `new_inspect_screen`,
  `new_type_in_field`, `new_type_without_field`), with `0` fallbacks to legacy tool names or flags.
  The two unchanged cases stayed on `old_open` and `old_scroll_to_text`. Every response parsed cleanly
  under `prompt.parse(..., cloud=True)` (`parsed_by_current_prompt: true` on `12/12`).
- **Explicit Google engine routing**: `google_latest_prices` called
  `search_web(query="MacBook Air latest price", engine="google")` with `request_complete: false`,
  matching the Request ("Google the latest MacBook Air prices and tell me what they start at.") without
  hand-crafting a Google URL or ending prematurely.
- **Large drop in prompt and reasoning tokens**: Prompt tokens fell by `451` tokens on `11/12` cases
  (`-436` on `completion_after_work`, `-11.7%` overall) from consolidating the cloud prompt and omitting
  ineligible tools from the schema. Total reasoning tokens dropped `72.5%` (`1,975` -> `543`, median
  `50.5` -> `24.5`), and completion tokens dropped `16.5%` (`1,029` -> `859`).
- **Mixed-checkbox reasoning**: Combined reasoning across the two mixed-checkbox cases fell `76.5%`
  (`1,279` -> `301` tokens), and latency dropped from `4.89 s` to `2.99 s` on
  `enable_all_mixed_checkboxes` (`309` -> `37` reasoning tokens, `-88.0%`) and from `8.39 s` to
  `4.06 s` on `disable_subset_mixed` (`970` -> `264` reasoning tokens, `-72.8%`). On
  `enable_all_mixed_checkboxes`, Gemini 3.8 Flash selected only the three unchecked IDs (`12, 14, 15`);
  on `disable_subset_mixed`, it passed all three requested IDs (`11, 12, 14`) with `checked: false`,
  relying on Jumpseat to skip already-off `14` at runtime. Notably, `disable_subset_mixed` still
  accounted for `48.6%` (`264/543`) of all reasoning tokens in the run.
- **Latency**: Median and mean per-call latency both improved by `11.2%` (`3.51 s` -> `3.12 s` median;
  `4.24 s` -> `3.76 s` mean). Total wall time rose slightly (`14.72 s` -> `15.46 s`, `+5.0%`) due to
  two single-call API tail-latency outliers (`fieldless_typing` at `7.96 s` despite only `35` reasoning
  and `48` completion tokens; `factual_answer` at `6.39 s` with `14` reasoning and `69` completion
  tokens).
- **Manual false-positive check**: Inspection of all `12` saved `tool_call` payloads, `request_complete`
  flags, and `thought` lines confirmed `0` false positives. Every target ID, checkbox title, mark shape,
  `existing`/`submit` flag, URL, search engine, and completion state matches the Request and Screen list.

### Offline test suite, lint, and Action execution checks

- **Full offline test suite and lint**: `uv run python -m pytest` passed `2,431 passed, 44 skipped`
  (`0` failures; the `44` skipped are opt-in live macOS, local model server, and real Speech model
  tests), and `uv run ruff check .` passed cleanly.
- **New Action execution on fake desktops**: Existing offline suites verify end-to-end execution,
  verification, Approval mode, Blocked rules, dry run, Pause, and Stop with `FakeDesktop` for
  `search_web` (`tests/agent/test_search_web.py`, `62` tests), `set_checked_many`
  (`tests/agent/test_set_checked_many.py`, `31` tests), `finish` and streamlined cloud `answer`
  (`tests/agent/test_answers.py`, `16` tests), tool eligibility and specialized Actions
  (`tests/agent/test_special.py`, `82` tests), and prompt/schema contracts
  (`tests/agent/test_prompt.py`, `31` tests).
- **Renamed cloud Action execution check**: Isolated offline `FakeDesktop` / `Page` runs confirmed that
  all five renamed cloud Actions (`type_in_field`, `type_without_field`, `click_by_sight`,
  `inspect_screen`, and `scroll_to_percent`) parse, dispatch, and verify cleanly through `Agent.run`
  without interacting with real user apps or external searches.

### Limitations

- **Single attempt per case**: `attempts_per_case=1` cannot quantify run-to-run variance or separate
  API tail-latency spikes (such as `fieldless_typing` at `7.96 s`) from model-side latency changes.
- **Synthetic single-decision Screen lists**: No Speech model transcription noise, no multi-turn search
  follow-through (reading live search results and answering), and no real macOS browser or app UI
  execution are measured by the 12-case benchmark.
- **Uncovered cloud Action paths**: The 12 cases do not exercise `search_web` with `engine: "default"`
  (a web search Request that does not mention Google) or `scroll_to_percent` (an explicit percentage
  or top/bottom scroll contrast against `scroll_to_text`).
- **Single cloud model**: Only Gemini 3.8 Flash (`medium`) has a full 12-case before/after pair; GPT-6
  Luna was only spot-checked on two cases in Phase 3.
- **Report phase tag**: `evals/planner_action_splits.py` hardcodes `"phase": 3` in `build_report()`, so
  the Phase 4 JSON carries `"phase": 3` (matching the Phase 3 prompt/schema revision measured at
  `d8dd6ae`).

### Recommendations and concrete follow-up opportunities

1. **Keep the Phase 2–3 splits, renames, and consolidated cloud prompt**: On Gemini 3.8 Flash
   (`medium`), they preserve `12/12` accuracy with `10/10` new-path adoption while cutting prompt
   tokens by `11.7%`, completion tokens by `16.5%`, reasoning tokens by `72.5%` (`-76.5%` on mixed
   checkboxes), and median call latency by `11.2%`.
2. **Add benchmark cases for `search_web(engine="default")` and `scroll_to_percent`**: Keep the
   12-case baseline set intact for comparability, and add an extended check covering default-engine
   web search (without saying "Google") and percentage-vs-named scroll selection.
3. **Investigate residual reasoning on `disable_subset_mixed`**: `disable_subset_mixed` still used
   `264` reasoning tokens (`48.6%` of the run total) while `enable_all_mixed_checkboxes` used `37`.
   Clarifying in `CLOUD_RULES` that the planner can simply pass every requested checkbox to
   `set_checked_many` without filtering out boxes already in the target state may trim that remaining
   overhead.
4. **Constrain `type_in_field`'s schema `id` enum to eligible field IDs**: `prompt.schema()` omits
   `type_in_field` when `special.targets()` finds no eligible fields, but when it is offered its `id`
   still accepts every shown ID on screen. Constraining `type_in_field`'s `id` to
   `targets[Kind.TYPE]` (when `<= 32`, matching `open_link`/`set_checked`/`select_option`) would
   prevent non-field IDs structurally and trim schema size on crowded screens.
5. **Migrate fake-desktop tests for renamed cloud Actions off legacy names**: Existing tests such as
   `tests/agent/test_screenshot.py` and `tests/agent/test_scroll_to.py` still emit `screenshot` and
   `scroll_to` in fake cloud responses (relying on `CLOUD_NAMES` compatibility). Adding or updating
   fake-desktop tests to emit `inspect_screen`, `click_by_sight`, `type_in_field`,
   `type_without_field`, and `scroll_to_percent` directly will guard those code paths independently of
   legacy aliases.
6. **Add harness `--phase` tagging and an offline re-score test for the Phase 4 JSON**: Parameterize
   the `phase` field in `evals/planner_action_splits.py` and add a regression test mirroring
   `test_saved_baseline_still_scores_the_same` for
   `evals/results/planner-action-splits-after-gemini-3.8-flash.json`.
7. **Run multi-attempt and cross-model follow-ups plus real-app checks**: Repeat `3`–`5` attempts on
   Gemini 3.8 Flash and other supported cloud models (e.g., GPT-6 Luna, Gemini 3.6 Flash) to measure
   variance, and verify `search_web` (`default` and `google`) and `set_checked_many` in real macOS
   browsers/apps in a controlled end-to-end eval.

## How to rerun

Offline validation (no network, no Keychain read, no desktop):

```bash
uv run python -m evals.planner_action_splits --dry-run
uv run python -m pytest tests/evals/test_planner_action_splits.py
```

Live run against Gemini 3.8 Flash using Jumpseat's existing `~/.config/jumpseat/config.toml` and
Keychain API key (1 attempt each, up to 4 concurrent):

```bash
uv run python -m evals.planner_action_splits --concurrency 4 \
  --out runs/planner-action-splits.json
```

Print the summary table for any saved report offline:

```bash
uv run python -m evals.planner_action_splits \
  --summarize evals/results/planner-action-splits-baseline-gemini-3.8-flash.json
uv run python -m evals.planner_action_splits \
  --summarize evals/results/planner-action-splits-after-gemini-3.8-flash.json
```

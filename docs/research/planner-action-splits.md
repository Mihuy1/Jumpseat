# Planner Action splits — Phase 1 baseline

Baseline recorded on 2026-12-28 at `ea7c948` (`prompt_sha256`: `25703c836472e1bb`) with no production
edits. This benchmark measures single-decision planning on fixed synthetic Screen lists using Jumpseat's
actual cloud prompt and JSON schema with drawing and specialized Actions (`open_link`, `set_checked`,
`select_option`), with no desktop backend.

Result file: [baseline JSON](../../evals/results/planner-action-splits-baseline-gemini-3.8-flash.json).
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

**Not measured yet:** Gemini 3.8 Flash with these names and rules. That is Phase 4.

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
```

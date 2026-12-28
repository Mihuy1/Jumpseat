# Guarded twelve-class MiniLM experiment

This is an offline classification experiment for the Jumpseat twelve-class MiniLM guarded arm. It
cannot perform an Action, touch the desktop, or call a planning model. The app does not load the
encoder, classifier, or guard rules.

## Frozen baseline

The guarded arm holds every learned and calibrated component from
[`docs/research/minilm.md`](minilm.md) completely fixed—no encoder changes, retraining, or cutoff
tuning:

- **Preprocessing:** `cleanup.selective(request)` (uses the last `text.variants` entry only when
  filler removal changes the normalized text; empty or whitespace-only outputs defer immediately).
- **Encoder and head:** frozen ARM64 INT8 multilingual MiniLM (`train.encoder()`) and the saved
  twelve-class logistic regression classifier (`runs/minilm/linear-nav.joblib`).
- **Rule misses:** `nav_intents.native_with_nav(request)` against the simulated scrollable browser
  window (`Safari` with `Back`, `Forward`, and `Reload` controls and twelve test apps).
- **Cutoffs:** the `action` per-Action cutoffs from `evals/instant/minilm/thresholds.py` (stored in
  `runs/minilm/thresholds.json`), accepting only non-`defer` predictions with score strictly above
  the predicted Action's cutoff.
- **Literal app-name guard:** `app_intents.target(request) is not None` for `open_app` and
  `close_app` (requires exactly one literal catalog app name in the original Request).

| Action | Per-Action cutoff (rounded) | Shared cutoff (rounded) |
| --- | ---: | ---: |
| `scroll_up` | 0.827478 | 0.920121 |
| `scroll_down` | 0.733670 | 0.920121 |
| `scroll_top` | 0.755787 | 0.920121 |
| `scroll_middle` | 0.920121 | 0.920121 |
| `scroll_bottom` | 0.747953 | 0.920121 |
| `repeat` | 0.629387 | 0.920121 |
| `scroll_more` | 0.801449 | 0.920121 |
| `open_app` | 0.899728 | 0.920121 |
| `close_app` | 0.807158 | 0.920121 |
| `back` | 0.661433 | 0.920121 |
| `forward` | 0.765093 | 0.920121 |

Use exact float values from `runs/minilm/thresholds.json`.

Without deterministic veto rules, the unguarded `action` per-Action cutoffs with the literal
app-name guard accepted **199 correct / 7 wrong** across 488 eligible Requests (728 test misses,
excluding the single relabeled scrolling Request), compared to **91 correct / 0 wrong** for the
`shared` cutoff (`0.920120894908905`) with the literal app-name guard.

## Deterministic guard layer

On top of the frozen baseline, the guarded arm adds a deterministic veto check in
[`evals/instant/minilm/guarded/rules.py`](../../evals/instant/minilm/guarded/rules.py) evaluated on
the **original** Request (before filler cleanup):

- `veto_reason(request: str, predicted: str) -> str | None`
- `is_vetoed(request: str, predicted: str) -> bool`

Any prediction where `veto_reason(request, predicted)` returns a non-`None` reason string is forced
to `defer`.

Decision pipeline inside [`entry.py`](../../evals/instant/minilm/guarded/entry.py):

1. Run `cleanup.selective(s)` on each Request `s`; if empty or whitespace-only, return `'defer'`.
2. Encode non-empty cleaned Requests one unpadded string at a time with the cached frozen encoder
   and score with the cached `runs/minilm/linear-nav.joblib` model under
   `threadpool_limits(limits=1, user_api="blas")`.
3. Reject if `pred == 'defer'` or `not (score > cutoff[pred])` using the cached `action` cutoffs.
4. Reject `open_app` and `close_app` if `app_intents.target(s) is None`.
5. Reject if `veto_reason(s, pred) is not None` (always inspecting the original Request `s`).

## Callable interface

[`evals/instant/minilm/guarded/entry.py`](../../evals/instant/minilm/guarded/entry.py) exposes:

```python
from evals.instant.minilm.guarded.entry import predict
# or, with evals/instant/minilm on PYTHONPATH:
from guarded.entry import predict

labels: list[str] = predict(texts)
```

- Safe to import without side effects; encoder, model, and cutoffs load lazily on first non-empty
  call via `@lru_cache(maxsize=1)`.
- Returns `[]` for `predict([])`.
- Loads `action` cutoffs directly from `runs/minilm/thresholds.json` when present (avoiding dataset
  loading at inference time) and falls back to computing them via `thresholds.py` if that file is
  missing.
- Expects `PYTHONPATH=src:evals/instant/minilm:.` from the repository root.

## Benchmark results

All counts below are reproduced from `runs/minilm/guarded/report.json` via
[`benchmark.py`](../../evals/instant/minilm/guarded/benchmark.py). Parity checks confirmed exact
agreement with `runs/minilm/nav-test.jsonl`, `runs/minilm/thresholds.json`, and end-to-end
`entry.predict(...)` across all 729 test rule misses (728 excluding the relabeled Request), plus
`predict([]) == []`.

### Validation (745 rule misses, 474 eligible)

| Mode | Unguarded (correct / wrong) | Guarded (correct / wrong) |
| --- | ---: | ---: |
| Fitted | 172 / 0 | 172 / 0 |
| Fitted with name guard | 162 / 0 | 162 / 0 |
| Held-out family | 172 / 11 | 172 / 5 |
| Held-out family with name guard | 162 / 11 | 162 / 5 |

On held-out validation families with the literal app-name guard, deterministic vetoes removed 6 of
11 wrong accepts (`nav_tab_or_window`: 2, `app_force_quit`: 1, `conditional_or_scheduled`: 1,
`negation`: 1, `question_how_to`: 1) with 0 correct recoveries lost. The 5 remaining held-out
validation errors are classifier direction/action confusions (`scroll_up` vs `scroll_middle`,
`repeat` vs `scroll_more`, `scroll_down` vs `scroll_up`, `close_app` vs `open_app`) and a tiny
explicit scroll amount (`0,01 ruutua`).

### Test overall and per slice (728 rule misses, 488 eligible excluding relabeled)

| Slice | n | Eligible | Shared + name guard | Action + name guard | Guarded | Gained vs shared | Lost vs action | Errors removed | Remaining errors |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Overall (excl. relabeled) | 728 | 488 | 91 / 0 | 199 / 7 | 198 / 0 | 107 | 1 | 7 | 0 |
| `scroll` | 441 | 311 | 61 / 0 | 141 / 1 | 140 / 0 | 79 | 1 | 1 | 0 |
| `apps` | 137 | 83 | 11 / 0 | 16 / 0 | 16 / 0 | 5 | 0 | 0 | 0 |
| `apps_new_wording` | 124 | 70 | 9 / 0 | 13 / 0 | 13 / 0 | 4 | 0 | 0 | 0 |
| `navigation` | 150 | 94 | 19 / 0 | 42 / 6 | 42 / 0 | 23 | 0 | 6 | 0 |
| `navigation_new_wording` | 148 | 92 | 19 / 0 | 42 / 6 | 42 / 0 | 23 | 0 | 6 | 0 |
| `relabeled` | 1 | 1 | 0 / 0 | 1 / 0 | 1 / 0 | 1 | 0 | 0 | 0 |

### Test per Action (excluding relabeled)

| Action | Shared + name guard | Action + name guard | Guarded | Gained vs shared | Lost vs action | Errors removed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `scroll_up` | 6 / 0 | 11 / 0 | 11 / 0 | 5 | 0 | 0 |
| `scroll_down` | 3 / 0 | 20 / 1 | 20 / 0 | 17 | 0 | 1 |
| `scroll_top` | 5 / 0 | 18 / 0 | 18 / 0 | 13 | 0 | 0 |
| `scroll_middle` | 8 / 0 | 8 / 0 | 8 / 0 | 0 | 0 | 0 |
| `scroll_bottom` | 9 / 0 | 23 / 0 | 23 / 0 | 14 | 0 | 0 |
| `repeat` | 17 / 0 | 36 / 0 | 35 / 0 | 18 | 1 | 0 |
| `scroll_more` | 13 / 0 | 25 / 0 | 25 / 0 | 12 | 0 | 0 |
| `open_app` | 1 / 0 | 1 / 0 | 1 / 0 | 0 | 0 | 0 |
| `close_app` | 10 / 0 | 15 / 0 | 15 / 0 | 5 | 0 | 0 |
| `back` | 3 / 0 | 22 / 5 | 22 / 0 | 19 | 0 | 5 |
| `forward` | 16 / 0 | 20 / 1 | 20 / 0 | 4 | 0 | 1 |

### Test per language (excluding relabeled)

| Language | n | Eligible | Shared + name guard | Action + name guard | Guarded | Gained vs shared | Lost vs action | Errors removed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `en` | 172 | 121 | 32 / 0 | 59 / 1 | 59 / 0 | 27 | 0 | 1 |
| `fi` | 155 | 96 | 6 / 0 | 19 / 3 | 19 / 0 | 13 | 0 | 3 |
| `sv` | 147 | 93 | 14 / 0 | 33 / 1 | 33 / 0 | 19 | 0 | 1 |
| `fi-en` | 131 | 87 | 21 / 0 | 43 / 2 | 42 / 0 | 21 | 1 | 2 |
| `sv-en` | 123 | 91 | 18 / 0 | 45 / 0 | 45 / 0 | 27 | 0 | 0 |

### Veto reasons, lost cases, and caught errors

Across the 728 test misses (excluding relabeled), the deterministic vetoes fired 8 times on
predictions that had passed the `action` per-Action cutoffs and literal app-name guard:

- **Caught errors (7/7 removed, 0 remaining):**
  - `nav_named_destination` (5): `"Mene takaisin etusivulle."`, `"Palaa kotisivulle."`,
    `"Vie minut takaisin pääsivulle."`, `"Go takaisin etusivulle."`, `"Back to kotisivu, kiitos."`
    (all predicted `back`, expected `defer`).
  - `nav_tab_or_window` (1): `"Go one tab forward."` (predicted `forward`, expected `defer`).
  - `scroll_volume_audio` (1): `"Dra ner volymen en aning"` (predicted `scroll_down`, expected
    `defer`).
- **Lost correct recoveries (1):**
  - `scroll_media_control` (1): `"Se oli hyvä, play that move again."` (`fi-en`, expected `repeat`,
    predicted `repeat` at 0.696; conservatively vetoed by media-control `play` check).

Full machine-readable details are written to `runs/minilm/guarded/report.json` and per-Request
predictions to `runs/minilm/guarded/test-predictions.jsonl`.

## Caveats

- **Reused test set:** This benchmark evaluates on the same synthetic test split inspected during
  earlier `nav_intents.py` and `thresholds.py` analyses. Treat gains and error reductions on this
  split as exploratory.
- **Synthetic data only:** All Requests are synthetic and assume a simulated scrollable browser
  `Current window` with twelve catalog apps. Real `Speech model` transcriptions, non-browser
  `Current window` states, explicit scroll distances, negations, corrections, and multi-Action
  Requests are not fully covered.
- **Offline intent only:** No `Instant Action` execution, target verification, `Approval mode`
  handling, or desktop adapter is exercised.
- **Pending fresh holdout:** Do not promote per-Action cutoffs with veto rules into live execution
  based on these reused-split results; validate the frozen `entry.py` arm on a fresh, independent
  holdout set first.

## Reproduce

Run from the repository root after `runs/minilm/linear-nav.joblib`, `runs/minilm/nav-test.jsonl`,
and `runs/minilm/thresholds.json` exist (see [`docs/research/minilm.md`](minilm.md)):

```sh
PYTHONPATH=src:evals/instant/minilm:. runs/minilm/venv/bin/python \
  evals/instant/minilm/guarded/benchmark.py
```

The script verifies exact parity with `runs/minilm/nav-test.jsonl`, `runs/minilm/thresholds.json`,
and end-to-end `entry.predict(...)` across all 729 test rule misses (including the relabeled
Request), writes `runs/minilm/guarded/report.json` and `runs/minilm/guarded/test-predictions.jsonl`,
and prints a concise JSON summary to stdout.

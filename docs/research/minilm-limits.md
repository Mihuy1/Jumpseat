# Is frozen MiniLM the limit?

An offline experiment. The app loads none of it, and nothing here can perform an Action.

**Result: the limit is keeping MiniLM frozen, not MiniLM itself.** Training its layers on the data we
already have, with the same safeguards, roughly doubles the Requests recovered at the same error
allowance. After INT8 compression it is still 118 MB and takes 1.6 ms per Request.

## What was compared

Every arm uses the original split, selective cleanup, and the app-name check and vetoes from
[the guarded experiment](minilm-guarded.md). Only rule misses count. “Expanded” adds the 3,372 rows from
[the expanded experiment](minilm-expanded.md) to training.

- **Classifier on top:** a linear head with regularization chosen on grouped training folds, a 256-unit
  MLP, and MiniLM at full precision instead of INT8.
- **Other frozen encoders:** multilingual E5 small, multilingual MPNet base and BGE-M3.
- **Trained encoders:** MiniLM and E5 small, trained end to end except for the word embeddings. Eight epochs
  with settings fixed beforehand, three seeds on the expanded data and one on the original.

The [fresh set](../../evals/instant/minilm/limits/fresh.tsv) has 220 synthetic Requests, 44 in each language
group. They were written before any arm ran, by an agent that had seen the 120 earlier fresh Requests.
Rules or earlier rows already cover 13, which leaves 207 rule misses, 113 of them actionable.

## Results

Correct / wrong accepts. Each arm gets one shared cutoff, the lowest that keeps wrong accepts at or under
2% on validation after the safeguards. Test has 489 actionable Requests, including the relabeled one.

| Arm | Raw accuracy, validation and test | Raw accuracy, fresh | Test | Fresh (113) |
| --- | ---: | ---: | ---: | ---: |
| Current classifier | 76.8% | 80.2% | 172 / 0 | 41 / 0 |
| Frozen MiniLM, tuned linear head, expanded | 79.0% | 84.1% | 189 / 1 | 50 / 0 |
| Frozen MiniLM, MLP, expanded | 82.5% | 87.9% | 181 / 0 | 50 / 1 |
| Frozen E5 small, expanded | 79.0% | 85.5% | 138 / 2 | 38 / 0 |
| Frozen MPNet, expanded | 84.7% | 89.4% | 292 / 8 | 72 / 0 |
| Frozen BGE-M3, expanded | 85.7% | 86.5% | 272 / 2 | 74 / 1 |
| Trained MiniLM, original data | 90.0% | 85.5% | 365 / 5 | 67 / 3 |
| **Trained MiniLM, expanded, three seeds** | 92.1–93.5% | 91.8–92.3% | 325–380 / 0–6 | 70–88 / 1 |
| **Same, seed 1, INT8** | 92.9% | 90.8% | 356 / 2 | 75 / 0 |
| Trained E5 small, expanded, three seeds | 90.0–91.1% | 93.7–94.2% | 283–330 / 4–9 | 58–75 / 0–1 |

The committed guarded version, with per-Action cutoffs chosen before the safeguards, gets 199 / 0 on test
and 48 / 4 on the fresh set.

| Language | Current, test | Trained INT8, test | Current, fresh | Trained INT8, fresh |
| --- | ---: | ---: | ---: | ---: |
| English | 53 / 0 of 121 | 88 / 1 | 9 / 0 of 22 | 16 / 0 |
| Finnish | 14 / 0 of 96 | 61 / 0 | 5 / 0 of 24 | 15 / 0 |
| Swedish | 29 / 0 of 93 | 66 / 0 | 10 / 0 of 22 | 16 / 0 |
| Finnish-English | 36 / 0 of 88 | 67 / 1 | 9 / 0 of 22 | 11 / 0 |
| Swedish-English | 40 / 0 of 91 | 74 / 0 | 8 / 0 of 23 | 17 / 0 |

## What this means

- **Frozen MiniLM is close to its ceiling.** Better heads and more data add little at a safe cutoff.
- **Larger frozen encoders help, but less than training MiniLM,** and they are several times larger.
- **More data appears to help once the encoder can learn from it.** Raw accuracy on the fresh set went from 85.5% to
  about 92%. The original-data arm has only one seed.
- **The cutoff rule has to change with a trained encoder.** It is very sure of nearly everything, so
  staying above the single worst validation mistake lets one odd row decide. Under that rule the three seeds recover only
  34 to 103 test Requests. `“Vielä yks ker ta sa man lailla.”` alone scores 0.9997.
- **Validation can score the safeguards too.** Choosing the existing per-Action cutoffs after them
  gives 231 / 1 on test and 54 / 5 on the fresh set, so that change alone is not safe enough.

- **The safeguards matter less.** At the INT8 cutoff the vetoes removed 10 correct Requests and no wrong ones
  across test and fresh, for example `“I'd like you to quit Discord, if that's alright.”` The app-name check removed
  21 correct and one wrong. Keep both until real Requests are tested, then see which vetoes still earn their place.

## Limits

- All Requests in these tables are synthetic. See the next section for real ones.
- The 2% cutoff rule was chosen after seeing the first results, so the exact counts are optimistic.
  The gap in raw accuracy does not depend on it.
- The test part has been used many times. Translations and paraphrases of its Requests may be in training,
  which favors trained encoders. The fresh set also shows the gain, but has only 207 scored Requests.
- The confidence of a trained encoder is squeezed near 1.0 (the INT8 cutoff is 0.995), and the seeds vary.
  Cutoffs must be chosen again for every trained and compressed model.
- Speed is the median on an M3 Pro with two CPU threads, 2.4 ms at the 95th percentile. It includes
  tokenization but not the rules.

## Real Requests

On 28 December 2026 the frozen models and cutoffs were run on the user's own logged Requests, entirely on the
Mac. The logs hold 1,245 Requests, many from repeated tests, and 623 different ones. The Requests, labels and
script stay in the ignored `runs/minilm/real`. The labels were set by hand, by an agent, before any prediction.

The rules handled 41 of the 623, in the simulated browser and app list. Of the 582 they missed, 29 ask for exactly
one of the eleven Actions, 534 should go to the planning model, and 19 could reasonably do either.

| Model | Recovered of 29 | Wrong of 534 |
| --- | ---: | ---: |
| Current classifier with safeguards | 8 | 1 |
| Trained MiniLM, INT8, with safeguards | 14 | 1 |

- **The trained model stays quiet on real Requests.** Its one mistake was `“right below this one”` as scrolling down.
  Lowering the cutoff from 0.995 to 0.95 recovers 17 with 4 wrong.
- **The vetoes changed nothing here,** for either model.
- **The gain is small in practice:** 14 of 623 different Requests, or 6 more than the current classifier.
- **Other simple Requests are more common misses.** 25 only open or go to a website, 8 open or close a tab and 4 pause
  or mute a video. No Instant Action covers those, so no classifier over these eleven Actions can help.
- Nearly all logged Requests are in English, so this says little about Finnish or Swedish.

**Recommendation:** add Instant Actions for opening websites and for opening and closing tabs first. Keep the trained model
as a later addition, and retrain it once the list of Actions is settled.

## Rules against MiniLM, with websites and tabs added

Later the same day, [rules for opening a website, a new tab and closing the tab in front](../instant-actions.md) were added,
and MiniLM was trained again with the same three Actions, 15 classes in all
([code and data](../../evals/instant/minilm/fifteen)). Two agents did this without seeing each other's work or the tests below.

Counts are correct / wrong. A website has to be the right one. Everything ran in one simulated browser window.
“Hidden” is [140 synthetic Requests](../../evals/instant/minilm/fifteen/holdout.tsv) about the new Actions, written first and with
deliberately loose wording. “Fresh” is the earlier set, about the older Actions.

| | Real Requests (102 instant, 521 not) | Hidden (80 instant, 60 not) | Fresh (120 instant, 100 not) |
| --- | ---: | ---: | ---: |
| Rules before | 43 / 0 | 0 / 0 | 3 / 0 |
| **Rules now** | **72 / 0** | 53 / 0 | 3 / 0 |
| MiniLM alone, INT8 | 81 / 8 | 78 / 0 | 87 / 1 |
| Rules, then MiniLM | 85 / 8 | 78 / 0 | 87 / 1 |

Of the 30 real Requests for the new Actions, the rules get 27 (22 of 25 websites, 2 of 2 new tabs, 3 of 3 closed tabs) and MiniLM 26.

- **On real Requests the rules do as well on the new Actions and make no mistakes.** MiniLM took `“Open the topmost post”` for scrolling to
  the top and `“do it”` for repeat, and opened google.com for Google AI Studio.
- **MiniLM copes far better with loose wording,** but the real Requests are mostly plain.
- **A stricter cutoff does not solve it.** As a backup after the rules, 0.995 gives 84 / 5 and 0.998 gives 82 / 3 on real Requests.
- **Decision, 28 December 2026:** the rules went in without MiniLM. Most of the 13 real Requests it adds are plain wordings that rules can cover.

The real Requests were counted again here with the Requests the rules already handled, so 102 is not comparable with the 29
above. The labels are one agent's. 14 of the 80 hidden instant Requests and 16 of the 102 real ones also occur in the
synthetic data. Without those 14, the hidden set gives 42 of 66 for the rules and 64 of 66 for MiniLM.

## Run it again

The MiniLM results used the rules and fillers in `src` as of commit `c532c60`. Later rules change which Requests count as misses,
so use that version of `src` to get the same numbers.

After the experiments in [minilm.md](minilm.md), from the repository root. Training each seed takes about
80 seconds. The encoders are a download of about 6 GB.

```sh
uv venv --python 3.12 runs/minilm/venv-limits
uv pip install --python runs/minilm/venv-limits/bin/python onnxruntime==1.32.0 tokenizers==0.23.3 \
  scikit-learn==1.10.0 numpy==2.5.5 scipy==1.18.1 Pillow==13.0.0 torch==2.16.0 transformers==5.27.1 \
  sentencepiece onnx onnxscript
export PYTHONPATH=src:evals/instant/minilm HF_HOME=$PWD/runs/minilm/hf
python=runs/minilm/venv-limits/bin/python
$python evals/instant/minilm/limits/fit.py frozen tune-minilm tune-e5-small
$python evals/instant/minilm/limits/export.py
$python evals/instant/minilm/limits/score.py
```

Everything generated goes to the ignored `runs/minilm`.

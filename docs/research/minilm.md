# Frozen MiniLM for scrolling Requests

This is a local classification experiment. It cannot perform an Action. The app does not load the
encoder or the classifiers. The experiment uses no recordings, private logs, or online inference.

## Reproduce on Apple silicon

Run from the repository root. Keep the environment, model, cached embeddings, fitted classifiers
and per-Request results under the ignored `runs/minilm` directory. Only the first setup needs a network.

```sh
mkdir -p runs/minilm/encoder
uv venv --python 3.12 runs/minilm/venv
uv pip install --python runs/minilm/venv/bin/python onnxruntime==1.32.0 tokenizers==0.22.2 \
  scikit-learn==1.10.0 numpy==2.5.5 scipy==1.18.1 Pillow==13.0.0
base=https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/resolve/e8f8c211226b894fcb81acc59f3b34ba3efd5f42
for file in tokenizer.json onnx/model_qint8_arm64.onnx; do
  curl -fsSL --retry 2 "$base/$file" -o "runs/minilm/encoder/${file##*/}" || break
done
PYTHONPATH=src runs/minilm/venv/bin/python evals/instant/minilm/train.py
```

## What is learned

The [runner](../../evals/instant/minilm/train.py) encodes one unpadded Request at a time with the
frozen ARM64 INT8 version of [multilingual MiniLM](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2).
It averages token vectors and normalizes the 384 values to unit length. The cache key covers the model,
tokenizer and ordered text. Changing labels alone reuses the embeddings.

- Cosine similarity takes the label of the nearest training example.
- Multinomial logistic regression learns 384 weights and one bias per class, 3,080 parameters in total.
- The multilayer perceptron (MLP) learns a 128-unit ReLU hidden layer and an eight-class output, 50,312 parameters.

The inputs contain only the Request. The eight labels are up, down, top, middle, bottom, a little more,
repeat and defer. A little more continues by 0.25 screens. Repeat means the same Action again.
The synthetic cases assume an eligible recent scroll in the same Current window. Distances are annotated
separately. An intent match alone cannot establish that the distance or the target is correct.

## Evaluation

Each author groups related wordings by family. Assign entire families to approximately 70% training,
15% validation and 15% test, balancing language and class counts using metadata alone. Independently
written translations and related wordings across families can still overlap semantically.
The validation learning curve uses nested subsets of training families. The 189 existing benchmark
Requests stay separate. Matching ignores case, spacing and punctuation when detecting duplicate text.

Report raw classification accuracy including defer. Separately, consider only misses of the scrolling and
repeat rules in a simulated scrollable window. For each classifier, find the highest score of a wrong
non-defer prediction on validation misses. Accept predictions strictly above that score on test misses.
This is a conservative experiment. Zero validation errors by construction gives no guarantee on new speech.
Wrong includes both a mistaken intent and a Request that should defer. False accepts count the latter subset.

For the earlier benchmark, other Action types count as defer for this scrolling-only classifier. Repeats
require the supplied same-page history. The comparison measures intent only, so it cannot be compared
directly with the translation benchmark's full Action counts. No Speech model, target verification,
Approval mode or desktop execution is measured here.

## First local run

The [dataset](../../evals/instant/minilm/data) has 3,000 synthetic Requests in 684 author-assigned
families. Each positive class has 269 examples and 1,117 examples should defer. The split kept families
intact with 2,103 training, 450 validation and 447 test examples. The earlier 189 examples were excluded
by normalized text. This collection deliberately emphasizes new wordings. Only 5 of the 316 positive test
examples matched the scrolling and repeat rules, so it cannot estimate everyday use.

| Method | Raw eight-class accuracy | Wrong positive predictions on rule misses before cutoff | Cutoff (rounded) | Correct after cutoff out of 311 eligible misses | Wrong after cutoff across 442 misses |
| --- | ---: | ---: | ---: | ---: | ---: |
| Nearest example | 63.5% | 120 | 0.94510 | 5 | 0 |
| Linear | 79.9% | 44 | 0.90054 | 73 | 0 |
| MLP | 77.4% | 60 | 0.99996 | 38 | 0 |

Use the exact cutoffs in the generated report. The MLP reached its stopping criterion at iteration 414
after the initial cap of 400 was raised. A rerun with cached embeddings reproduced the counts.
Linear validation accuracy rose from 62.7% to 74.2% to 77.8% with 529, 1,057 and 2,103 training examples.

The linear classifier accepted 21/84 eligible English misses, 7/54 Finnish, 8/49 Swedish,
21/60 Finnish-English and 16/64 Swedish-English. Of those 73 successes, 38 were repeats or small
continuations, 26 were absolute positions and only 9 were relative up or down. On the separate
189-Request benchmark, the linear classifier recovered 11 of 31 eligible missed intents with no
wrong positives among 125 misses. Exact amounts remain untested.

The two-thread CPU encoder on the M3 Pro took 1.90 ms median and 2.53 ms p95 per warm Request.
The model and tokenizer took 127.5 MB on disk. Keep the experiment offline pending separate tests of
real Speech model errors, explicit amounts, negation, corrections and changing context. No wrong
acceptances in a small synthetic sample is insufficient evidence to enable execution.

## Deterministic filler removal

After training, run `PYTHONPATH=src runs/minilm/venv/bin/python evals/instant/minilm/cleanup.py`.
This replays the synthetic validation and test sets with the saved linear classifier. The optional
`compare(extra)` sample stays in memory and is excluded from threshold selection. No private Requests
are bundled.

With the original threshold held fixed, the classifier recovered 73 of 311 eligible rule misses with
raw input, 65 with case and punctuation normalization alone, 68 with normalization plus filler removal
everywhere, and 75 with selective cleanup. None accepted a wrong intent on these 442 misses.
Selective cleanup uses the last matching variant only when filler removal changes the normalized
text. Otherwise the classifier sees the original Request. The rules always see the original Request.

Only 11 test Requests contained recognized fillers or leading phrases. Selective cleanup raised confident
correct predictions from 5 to 7 there. With an artificial “Öö, uhm,” prefix on every test Request,
the raw fallback recovered 23 versus 68 after cleanup at the same cutoff. This stress test holds the
original rule misses fixed. Selective cleanup was proposed after inspecting the first results, so
validate it on new examples before using it in the app.

## Retraining after selective cleanup

Run `PYTHONPATH=src runs/minilm/venv/bin/python evals/instant/minilm/retrain.py` after the original
experiment. The runner reuses cached vectors except for changed text and fits a separate
`linear-selective.joblib` with the original hyperparameters. Cleanup changed 30 of 2,103 training
examples, 11 validation examples and 11 test examples. No normalized training text matched the
cleaned validation, test or external examples.

| Training / inference | Original cutoff | Validation-derived cutoff | Recovered with validation cutoff |
| --- | ---: | ---: | ---: |
| Raw / raw | 73 | 0.90054 | 73 |
| Raw / selective | 75 | 0.90054 | 75 |
| Selective / selective | 78 | 0.90286 | 76 |

Counts are correct additional intents among 311 eligible rule misses. All three approaches had
79.9% standalone accuracy on 447 test Requests and zero wrong accepted intents across 442 misses at
both cutoffs. The two selective approaches each recovered 7 of the 11 filler examples and 11 of 31
eligible misses on the separate benchmark. The one extra recovery after recalibration came from
outside the filler subset. This exploratory result on a reused test set is too small to establish
an advantage from retraining.

## Extending the classifier to opening and closing apps

Run `PYTHONPATH=src runs/minilm/venv/bin/python evals/instant/minilm/app_intents.py` after selective
retraining. The [experiment](../../evals/instant/minilm/app_intents.py) fits a fresh ten-class linear
classifier with the same settings. Only the encoder and its cached vectors are reused. The two
additional labels are opening or switching to a named app and closing a named app. Closing a tab,
closing a window, force quitting and ambiguous Requests should defer.

Split the app families separately to preserve the original scrolling split. The eight-class baseline
uses its original validation misses. The ten-class classifier gets a single cutoff from validation
misses across both datasets. Score the same scrolling test cases before and after the change. Evaluate
the existing Open rules with a simulated catalog of twelve apps. Report the classifier's intent alone
and also check whether exactly one literal app name occurs in the Request. This deliberately simple
lookup can miss inflected names and cannot verify that an app is running or safe to close.

The [app dataset](../../evals/instant/minilm/apps) has 1,020 synthetic Requests in 220 families, with 321
to open, 321 to close and 378 to defer. The split has 716 training, 156 validation and 148 test examples.
Finnish and Finnish-English share families, as do Swedish and Swedish-English. English families stand
alone, so a translation of a test Request can still be in training. Other Requests that defer include
websites, files, negations, corrections, several Actions at once and scheduled or conditional Requests.

Most Finnish and Swedish families are built around one app, so “Avsluta Spotify” can be in the test set
while “Avsluta Discord” is in training. With app names masked, 19 of the 94 positive test Requests repeat
the wording of a training example. The fields ending in `new_wording` leave those out and are the
better sign of whether the classifier handles unfamiliar phrasing. No cleaned text may occur in more
than one split, and the runner stops if it does.

Every named app in the dataset is one of the twelve in the catalog. Apps outside it are untested.
The earlier 189-Request benchmark labels opening an app as defer, so it cannot score this classifier
without new labels.

The model and per-example results are saved separately under `runs/minilm`. There is no live desktop
access or app closing implementation in this experiment.

### Ten-class results

On the 129 app cases with unfamiliar wording, raw accuracy was 67.4% (87/129, including correct
deferrals). Rules covered five Open Requests. Among the remaining 70 actionable Requests, the
classifier recovered 13 intents (2 Open and 11 Close). Four of the 54 cases that should defer
also passed the confidence cutoff as Close. Requiring exactly one literal catalog name left 10
correct matches (2 Open, 8 Close) and excluded all four false accepts.

Across all 148 app cases, raw accuracy was 70.9%. Rules identified 11 of 45 Open Requests.
The classifier recovered 20 of the 83 remaining actionable intents, of which 13 also matched the
right literal name (2 Open, 11 Close). All four false accepts referred to an unspecified app or
all apps. For example, “Stäng alla appar” scored 0.977 for Close. A unique literal name is a
useful check but does not establish intent, especially in negations and compound Requests.

On the same 447 scrolling cases, raw accuracy changed from 79.9% to 80.1%. Of 311 actionable
rule misses, the original classifier recovered 76 and the new one recovered 69 with zero wrong
accepted intents for both. The new shared validation cutoff was 0.91026. At the old cutoff
of 0.90286 the new classifier recovered 74 with zero wrong scrolling predictions after filtering.
The counts reproduced on a second local run. These are exploratory intent results only.
Keep closing apps out of live execution.

## Extending the classifier to browser Back and Forward

Run `PYTHONPATH=src:evals/instant/minilm runs/minilm/venv/bin/python evals/instant/minilm/nav_intents.py`
after the ten-class experiment. The [experiment](../../evals/instant/minilm/nav_intents.py) fits a fresh
twelve-class linear classifier (`linear-nav.joblib`) with the same hyperparameters and selective cleanup,
reusing the cached encoder vectors for scrolling and apps and caching the new navigation vectors under
`runs/minilm`. The two additional labels are browser history `back` and `forward`. Named destinations
(such as home, inbox, or checkout), tab switching, refresh, multi-step Requests, negations, corrections,
and ambiguous Requests should defer.

Split the navigation families separately with `train.split` so the original scrolling and app splits stay
unchanged. After splitting the original scrolling dataset, three reviewed Requests are relabeled in memory
from `defer` to `back` for the twelve-class run only (`“Take me back.”` and `“Go one page back for me.”`
in training; `“Go back edelliselle sivulle selaimessa.”` in test), and two ambiguous training Requests
(`“Let's go back to the one before.”` and `“Can you go back to the previous website?”`) are excluded from
twelve-class fitting. `“Can you go forward a bit from here?”` and `“Move on to the next page.”` remain
`defer`. Scrolling regression is measured on the 446 unchanged scrolling test Requests so ten-class and
twelve-class labels match. The runner checks that no normalized or cleaned text appears in more than one
split or overlaps the earlier 189-Request benchmark, which is skipped for scoring because its labels are
incompatible with app and navigation intents.

The [navigation dataset](../../evals/instant/minilm/navigation) has 1,020 synthetic Requests in 212
families: 321 `back`, 321 `forward`, and 378 `defer`. The split has 707 training, 158 validation, and 155
test examples (50 `back`, 49 `forward`, 56 `defer`). Finnish and Finnish-English share most families, as
do Swedish and Swedish-English, while English families stand alone. The rules baseline runs the real
`navigation.py` rules against a simulated browser toolbar with both Back and Forward enabled (alongside
scrolling, repeat, and app Open rules); tab and refresh rule matches count as `defer` for this benchmark.
To separate unfamiliar phrasing from filler or politeness wrappers, the runner also reports a
`new_wording` subset excluding test Requests whose normalized text matches any training example after
removing `fillers.json` fillers and `navigation.json` polite prefixes and suffixes.

### Twelve-class results

A single validation-derived cutoff across all three datasets’ rule misses rose from `0.91026` (ten-class)
to `0.92012` (twelve-class), set by a scrolling validation miss (`“Tuu puoli ruutuu ylemmäs.”`,
`scroll_up` predicted as `scroll_middle`).

On all 155 navigation test Requests, raw twelve-class accuracy was 73.5% (114/155, including correct
deferrals; 32/50 Back and 38/49 Forward correct, with 20 wrong positive predictions including 12 false
accepts). Rules alone matched 5 of 99 actionable Requests (0/50 Back, 5/49 Forward) with zero errors.
Across the remaining 150 rule misses (94 actionable: 50 Back, 44 Forward), the classifier recovered 19
intents after the validation cutoff (3/50 Back and 16/44 Forward) with zero wrong accepted predictions
(EN 6/16, FI 2/24, FI-EN 4/16, SV 3/23, SV-EN 4/15).

Excluding 5 test Requests that matched training after filler and politeness removal left 150 unfamiliar
wordings (94 actionable: 50 Back, 44 Forward). Raw accuracy on this subset was 73.3% (110/150; 32/50 Back,
34/44 Forward). Rules alone matched 2/94 actionable Requests (0/50 Back, 2/44 Forward). On the 148 rule
misses (92 actionable: 50 Back, 42 Forward), all 19 confident recoveries came from unfamiliar wordings
(3/50 Back, 16/42 Forward) with zero wrong accepted predictions.

Although the validation cutoff filtered out all wrong navigation predictions on this test split, raw
errors show where the head is fragile: named destinations scored close to the cutoff (for example,
`“Back to kotisivu, kiitos.”` scored 0.904 and `“Go takaisin etusivulle.”` scored 0.864 for `back`,
`“Gå framåt till kassan”` scored 0.603 for `forward`), tab Requests leaked into `forward`
(`“Go one tab forward.”` at 0.776), compound Requests leaked into `forward`
(`“Mene eteenpäin ja lataa sivu uudelleen.”` at 0.574), and Speech model errors flipped direction or
deferred (`“Go beck one page.”` predicted `forward` at 0.548; `“Go pack a page.”` deferred at 0.853).

| Slice (same eligible cases) | Ten-class raw | Twelve-class raw | Ten-class confident recoveries | Twelve-class confident recoveries |
| --- | ---: | ---: | ---: | ---: |
| Scrolling unchanged (446; 311 misses) | 80.0% (357/446) | 78.9% (352/446) | 69/311 (0 wrong) | 61/311 (0 wrong) |
| Apps all (148; 83 misses) | 70.9% (105/148) | 71.6% (106/148) | 20/83 (4 wrong) | 18/83 (4 wrong) |
| Apps unfamiliar wording (129; 70 misses) | 67.4% (87/129) | 67.4% (87/129) | 13/70 (4 wrong) | 12/70 (4 wrong) |
| Navigation all (155; 94 misses) | — | 73.5% (114/155) | — | 19/94 (0 wrong) |
| Navigation unfamiliar wording (150; 92 misses) | — | 73.3% (110/150) | — | 19/92 (0 wrong) |

Most of the scrolling recovery drop (69 to 61) came from the tighter shared cutoff: at the old `0.91026`
cutoff, the twelve-class head recovered 68/311 scrolling misses with zero errors. On the one relabeled
scrolling test Request (`“Go back edelliselle sivulle selaimessa.”`), the twelve-class head predicted
`back` at 0.898 and deferred below cutoff. On apps, the same four unspecified-app or all-app Close false
accepts still passed the cutoff (`“Stäng alla appar”`, `“Avsluta den, tack”`, `“Stäng det”`,
`“Close alla appar”`); requiring one literal catalog name reduced confident app recoveries from 13 to 11
(1 Open, 10 Close) with zero wrong accepts.

The counts reproduced identically on a second local run. Back recovery after the cutoff is still low
(3/50), named destinations sit just below the cutoff (0.904 vs 0.920), and zero test errors on 150
synthetic misses does not guarantee safety on live Speech model output or non-browser Current windows.
Keep the classifier offline.

## Separate cutoffs per Action

Run `PYTHONPATH=src:evals/instant/minilm runs/minilm/venv/bin/python evals/instant/minilm/thresholds.py`
after the twelve-class experiment. The [comparison](../../evals/instant/minilm/thresholds.py) loads the
saved `linear-nav.joblib` without fitting anything. It stops unless labels, predictions and scores match
the earlier test output. Cutoffs, full validation sweeps and wrong accepts go to
`runs/minilm/thresholds.json`.

**Recommendation: keep the shared cutoff `0.920120894908905` and the literal app-name guard.** No
alternative is good enough to use.

Each policy accepts scores strictly above the highest wrong score among the 745 validation rule misses,
taken over all Actions, a group or one predicted Action. The groups are up/down, top/middle/bottom,
repeat/more, Open/Close and Back/Forward. Two conservative options were also tried:

- **Margin** adds the gap between the highest wrong scores of the two worst families. A cutoff of 1
  never accepts.
- **Fallback** uses at least the shared cutoff for Close and wherever fewer than 10 wrong predictions
  set the limit. Only up and forward have 10 or more (11 each); the other Actions have 2 to 9.

Every policy has zero wrong accepts on the validation examples that set it. To compare them, each
validation family was therefore also judged with cutoffs chosen without it. The selection rule was fewest
wrong accepts there, then most correct recoveries. Test columns cover the same 728 rule misses as before
(488 actionable), without the one relabeled Request. The guard requires exactly one literal catalog app
name for Open and Close.

| Policy | Validation, family held out: correct / wrong | Scrolling (311) | Apps (83) | Apps with name guard | Navigation (94) | Test total with guard |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Shared (current) | 67 / 1 | 61 / 0 | 18 / 4 | 11 / 0 | 19 / 0 | 91 / 0 |
| Shared, margin | 45 / 0 | 47 / 0 | 13 / 3 | 7 / 0 | 15 / 0 | 69 / 0 |
| Grouped | 124 / 5 | 98 / 0 | 19 / 4 | 12 / 0 | 37 / 4 | 147 / 4 |
| Per Action | 172 / 11 | 141 / 1 | 25 / 10 | 16 / 0 | 42 / 6 | 199 / 7 |
| Per Action, fallback | 89 / 3 | 66 / 0 | 18 / 4 | 11 / 0 | 23 / 1 | 100 / 1 |
| Per Action, margin and fallback (selected) | 50 / 0 | 44 / 0 | 0 / 0 | 0 / 0 | 22 / 0 | 66 / 0 |

Test cells are correct / wrong. The three remaining combinations are in the JSON file and also had at
least one wrong accept on held-out validation families.

| Predicted Action | Grouped | Per Action | Selected |
| --- | ---: | ---: | ---: |
| `scroll_up` | 0.827478 | 0.827478 | 0.867395 |
| `scroll_down` | 0.827478 | 0.733670 | 0.940514 |
| `scroll_top` | 0.920121 | 0.755787 | 0.940514 |
| `scroll_middle` | 0.920121 | 0.920121 | 1 |
| `scroll_bottom` | 0.920121 | 0.747953 | 0.940514 |
| `repeat` | 0.801449 | 0.629387 | 0.940514 |
| `scroll_more` | 0.801449 | 0.801449 | 0.940514 |
| `open_app` | 0.899728 | 0.899728 | 1 |
| `close_app` | 0.899728 | 0.807158 | 1 |
| `back` | 0.765093 | 0.661433 | 0.940514 |
| `forward` | 0.765093 | 0.765093 | 0.807453 |

These are rounded; use the exact values in the JSON file. The selected policy removes the four wrong
Close accepts by never accepting Close, and gives up all app recoveries. The name guard removes the same
four and keeps 11 app recoveries, so the shared cutoff with the guard recovers 91 instead of 66.

Lower cutoffs mostly fail on named destinations and tabs. `“Back to kotisivu, kiitos.”` (0.904),
`“Go takaisin etusivulle.”` (0.864) and `“Go one tab forward.”` (0.776) all pass the grouped cutoffs.
Per Action also accepts `“Dra ner volymen en aning”` as scrolling down (0.746) and Close for
`“Sulje välilehti Chromessa.”`, a tab, and `“Quit Chrome, sorry, I meant Zoom.”`. The last two scored
0.865 and 0.827. The guard blocks both only because `“Chromessa”` is inflected and the other names two apps.
It would not catch a single literal name with the wrong intent, such as the validation Request
`“Force quit Chrome.”` (0.807).

Grouped cutoffs raised scrolling from 61 to 98 with no wrong test accepts. That is a lead to check on
new Requests, not a reason to switch: held-out validation families had wrong accepts in that policy, and
picking the scrolling part now would be choosing on the test set.

This test set had already been used, and its earlier failures were known before this comparison. The
margin and fallback were designed after looking at validation errors, so even the held-out validation
counts are somewhat optimistic. One versus zero wrong accepts is too small a difference to rank policies
firmly. Better separation of named destinations, tabs and unspecified apps needs more training examples
that should defer, followed by a fresh test set.

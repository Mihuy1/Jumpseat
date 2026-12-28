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

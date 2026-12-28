# More training examples for the twelve-class MiniLM classifier

An offline comparison that changes one thing from the [twelve-class experiment](minilm.md): the training
data. The encoder, selective cleanup, linear settings, the original split and the way cutoffs are
chosen all stay the same. Nothing here is loaded by the app or can perform an Action.

**Result: nearly doubling the training data did not clearly help.** With recalibrated per-Action cutoffs
the classifier recovered 205 of 488 actionable rule misses with 11 wrong accepts, against 199 and 7
before. Named destinations and tabs still pass as Back and Forward.

## Data

Five Claude Sonnet 5.6 authors at high effort each wrote one language in
[`expanded/data`](../../evals/instant/minilm/expanded/data), following a
[brief](../../evals/instant/minilm/expanded/BRIEF.md) that told them not to open the existing datasets,
results or research notes. They were told to write each sentence themselves, not with templates or
scripts. The lead read all rows and removed six with disputable labels, leaving 3,532. All of it is synthetic. The Speech model errors
are guesses, and no native speaker has reviewed the Finnish or Swedish.

The [runner](../../evals/instant/minilm/expanded/run.py) uses the rows for training only. It drops a row if:

- it has the same wording as an original validation or test Request or one of the 189 earlier benchmark
  Requests, after normalization, filler and politeness removal, or masking app names (78 rows);
- its text is at least 90% similar to one of those, by `difflib` character matching (44 rows);
- it repeats an original training Request or an earlier added one (38 rows).

That leaves 3,372 added rows, 122 to 148 for each Action and 1,837 that defer, on top of the original
3,524. Paraphrases and translations of held-out Requests can still be present. The filter also removes
the plainest commands, such as "Go back.", from the added data.

## Results

Cutoffs come from the `action` policy in `thresholds.py`, applied to the same 745 validation rule misses.
All counts are correct / wrong accepts on test rule misses with the literal app-name guard, without the
one relabeled Request. "Old cutoffs" puts the previous per-Action cutoffs on the new classifier.

| Slice | Actionable | Original data | Expanded, recalibrated | Expanded, old cutoffs |
| --- | ---: | ---: | ---: | ---: |
| Scrolling | 311 | 141 / 1 | 131 / 2 | 148 / 2 |
| Apps | 83 | 16 / 0 | 23 / 1 | 12 / 0 |
| Navigation | 94 | 42 / 6 | 51 / 8 | 45 / 4 |
| **Total** | **488** | **199 / 7** | **205 / 11** | **205 / 6** |
| Apps, unfamiliar wording | 70 | 13 / 0 | 19 / 1 | 10 / 0 |
| Navigation, unfamiliar wording | 92 | 42 / 6 | 51 / 8 | 45 / 4 |
| English | 121 | 59 / 1 | 60 / 2 | 64 / 1 |
| Finnish | 96 | 19 / 3 | 23 / 1 | 21 / 0 |
| Swedish | 93 | 33 / 1 | 36 / 5 | 32 / 2 |
| Finnish-English | 87 | 43 / 2 | 39 / 3 | 42 / 3 |
| Swedish-English | 91 | 45 / 0 | 47 / 0 | 46 / 0 |

| Predicted Action | Old cutoff | New cutoff | Original data | Expanded, recalibrated |
| --- | ---: | ---: | ---: | ---: |
| `scroll_up` | 0.827 | 0.894 | 11 / 0 | 9 / 0 |
| `scroll_down` | 0.734 | 0.715 | 20 / 1 | 18 / 2 |
| `scroll_top` | 0.756 | 0.813 | 18 / 0 | 18 / 0 |
| `scroll_middle` | 0.920 | 0.944 | 8 / 0 | 7 / 0 |
| `scroll_bottom` | 0.748 | 0.724 | 23 / 0 | 28 / 0 |
| `repeat` | 0.629 | 0.731 | 36 / 0 | 33 / 0 |
| `scroll_more` | 0.801 | 0.876 | 25 / 0 | 18 / 0 |
| `open_app` | 0.900 | 0.703 | 1 / 0 | 6 / 0 |
| `close_app` | 0.807 | 0.670 | 15 / 0 | 17 / 1 |
| `back` | 0.661 | 0.469 | 22 / 5 | 30 / 7 |
| `forward` | 0.765 | 0.798 | 20 / 1 | 21 / 1 |

Cutoffs are rounded. Raw twelve-class accuracy on the test part was 76.4% before and 76.1% after,
so the test part shows no better separation of the classes. Validation looked better: raw accuracy
rose from 77.7% to 79.2%, and wrong predictions on rule misses fell from 68 to 49. With each validation
family judged by cutoffs chosen without it, the counts went from 162 / 11 to 184 / 10 with the guard.
That advantage did not carry over to the test part.

Of the seven earlier wrong accepts, five remain: the volume Request, `“Go one tab forward.”` and three
of the five home page Requests. The six new ones are a correction, a quoted command, an attachment in
Mail, the inbox, opening the history, and one Forward Request taken for Back. Four of those six were
accepted as Back, three of them below the old Back cutoff. The new cutoff of 0.469 is set by a handful
of validation errors, so it is the least trustworthy part of this result.

Reusing the old cutoffs gave 205 / 6 on the test part. This was a planned secondary comparison, not a
reason to choose them now: they were set for another classifier, and the difference from 199 / 7 is
too small to matter.

## Limits

- The test part had been used before, and its earlier failures were known. The brief lists named
  destinations, tabs and volume among the Requests that defer, so those test cases do not count as fresh evidence.
- One training run and a few changed Requests: 31 gained and 25 lost against the baseline.
- Counts cover intent only. They do not check distances, the Current window or real speech.

## Run it again

After the experiments in [minilm.md](minilm.md), from the repository root:

```sh
export PYTHONPATH=src:evals/instant/minilm
runs/minilm/venv/bin/python evals/instant/minilm/expanded/run.py         # fit, cutoffs, validation
runs/minilm/venv/bin/python evals/instant/minilm/expanded/run.py --test  # score the frozen files
```

The first command stops if refitting on the original rows does not reproduce `linear-nav.joblib`, and
the second if the baseline is not 199 / 7. Repeating both gave an identical classifier and results.
Everything generated goes to the ignored `runs/minilm/expanded`. Files from earlier experiments are not changed.

To classify other Requests, with the same `PYTHONPATH`:

```python
from expanded.entry import predict

predict(["Scroll down a bit please"])  # ["scroll_down"]
```

`predict` treats every Request as a rule miss. It returns the intent after the cutoff and the name guard, or
`defer`. It only loads the saved files and never trains.

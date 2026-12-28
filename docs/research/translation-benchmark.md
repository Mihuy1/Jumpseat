# Local translation for Instant Actions

OPUS-MT recovered **9 additional correct Actions** on 108 fresh Requests. Both decoding settings added zero wrong
Actions in this set. Greedy decoding took **48.2 ms warm p95** and used **83.2 MB** of model and tokenizer
files. Some translations lost negation, changed direction, or dropped part of a compound Request. The rules deferred
those examples. These results favor keeping native rules as the only Instant Action recognizer for now.

## Method

The [Helsinki-NLP OPUS-MT model card](https://huggingface.co/Helsinki-NLP/opus-mt-mul-en) lists both Finnish (`fin`)
and Swedish (`swe`) as sources for English. One multilingual model covered both languages. The public checkpoint was
converted locally to INT8 with CTranslate2. The benchmark ran on an Apple M3 Pro with macOS 27.3.1, CPython 3.12.13,
and two CPU threads. The native rules were at `d420051`.

The baseline calls the existing `instant.find`. On a non-English miss, the second route translates the original text
and runs that same recognizer on the raw English output. Fixture language tags let English misses bypass translation.
Mixed Requests go in whole, without a language split or special handling for names, fillers, and negation. Both routes
use the same simulated browser, app catalog, repeat context, and Blocked checks. A Blocked decision counts separately
from an Action or deferral. The benchmark ends at recognition and the Blocked check, before any input.

The seeded set combines 78 existing scroll examples and three known repeat phrases. The 108 fresh Requests were
written as a challenge set before inspecting translations. They include colloquial paraphrases, names, exact amounts,
and repeats with same-page, missing, or stale history. They also include Requests that should defer, such as negations,
corrections, compound Requests, quoted mentions, and questions. This fixture mix is synthetic, enriched for native
misses, and uses fixture language labels. It does not estimate live coverage, language detection, or Speech model
errors. [Scroll seed data](../../evals/instant/scroll.json) · [Benchmark cases](../../evals/instant/translation_cases.json)

## Results

| Set | Requests | Translated misses | Correct Actions, rules → greedy → six beams | Deferrals, rules → greedy → six beams |
| --- | ---: | ---: | ---: | ---: |
| Seeded | 81 | 17 | 57 → 57 → 57 | 24 → 24 → 24 |
| Fresh English | 20 | 0 | 4 → 4 → 4 | 14 → 14 → 14 |
| Fresh Finnish | 32 | 31 | 1 → 3 → 3 | 31 → 29 → 28 |
| Fresh Swedish | 32 | 30 | 2 → 5 → 5 | 30 → 27 → 27 |
| Fresh Finnish–English | 12 | 12 | 0 → 0 → 0 | 12 → 12 → 12 |
| Fresh Swedish–English | 12 | 12 | 0 → 4 → 4 | 12 → 8 → 8 |
| **Fresh total** | **108** | **85** | **7 → 16 → 16** | **99 → 90 → 89** |

- Both settings recovered 9 of 53 translated fresh misses that had an expected Instant Action. They recovered the same
  nine, with no repeat recovered. The Swedish–English group accounted for four of the nine.
- Rules, greedy, and six beams each produced zero wrong Actions and zero false positives, including on negations,
  corrections, compound Requests, and other cases that should defer or be Blocked. All 61 expected deferrals stayed
  deferred. Rules and greedy reached the Blocked check on two of four Requests expected to be Blocked. Six beams
  reached it on three. The remaining Requests deferred. The JSON reports unsafe false positives as a subset that
  covers fresh negations, corrections, compound Requests, conditionals, quoted mentions, and Blocked cases.
- Warm figures are single-Request calls over three serial rounds, after two warm-ups. Each translated route had 306
  timing samples and includes the initial rule miss, tokenization, decoding, and the second rule lookup. The full route
  excludes observation capture, Approval mode interaction, revalidation, and execution.

| Route | Warm p50 | Warm p95 | Local model load | First translation after load | Peak process RSS |
| --- | ---: | ---: | ---: | ---: | ---: |
| Native rules | 0.04 ms | 0.11 ms | | | |
| INT8 greedy | 30.2 ms | 48.2 ms | 597 ms | 32 ms | 478 MB |
| INT8 six beams | 53.3 ms | 81.7 ms | 563 ms | 45 ms | 485 MB |

The original checkpoint and tokenizer download was 313.3 MB. The converted model and tokenizer files totaled 83.2 MB,
excluding Python and its dependencies. Load time excludes imports and weight conversion. RSS includes the benchmark
process and its libraries. Greedy was within the [50 ms warm recognition target](instant-actions.md#agreed-so-far).

### Raw greedy outputs

| Original Request | Translation | Result |
| --- | --- | --- |
| `Skrollaapa alaspäin` | `Scroll Down` | Correct, down 0.7 screens |
| `Avaatko Project Notesin?` | `Open Project Notes?` | Correct, Open the existing Project Notes tab |
| `Kan du dra igång Spotify?` | `Can you start Spotify?` | Correct, Open Spotify |
| `Äh, scroll down en liten bit tack` | `Uh, scroll down a little bit thanks` | Correct, down 0.25 screens |
| `Voisitko käynnistää Spotifyn?` | `Can you start Spofify?` | Deferred, changed the app name |
| `Skrollaatko 1,5 ruutua alas?` | `Do you want to go down under 1.5?` | Deferred, lost the scroll unit |
| `Scrolla ytterligare en liten bit` | `Scroll Up in Small bit` | Deferred, guessed up despite the prior downwards Action |
| `Scrolla absolut inte neråt` | `Scroll Down Absolutely` | Deferred, lost the negation |
| `Scroll down ja sendaa se maili` | `Scroll down this message` | Deferred, lost the request to send mail |
| `Tee sama vielä kerran` | `Do the same again` | Deferred despite a same-page repeat being available |

## Reproduce

Run from the repository root. The environment and weights live in a temporary directory. The network is used for the
package and model downloads. The tokenizer and CTranslate2 read local files during the benchmark.

```sh
bench=$(mktemp -d "${TMPDIR:-/tmp}/jumpseat-translation.XXXXXX")
uv venv --python 3.12 "$bench/venv"
uv pip install --python "$bench/venv/bin/python" \
  ctranslate2==4.9.5 transformers==4.57.6 torch==2.9.1 \
  sentencepiece==0.2.1 sacremoses==0.1.1 Pillow==12.2.0

mkdir -p "$bench/model"
revision=848eae0c1676cfce9bb791c200e8228e5a6396ff
for file in config.json generation_config.json tokenizer_config.json source.spm target.spm vocab.json pytorch_model.bin; do
  curl -fsSL --retry 2 -o "$bench/model/$file" \
    "https://huggingface.co/Helsinki-NLP/opus-mt-mul-en/resolve/$revision/$file" || break
done
HF_HUB_OFFLINE=1 "$bench/venv/bin/ct2-transformers-converter" \
  --model "$bench/model" --output_dir "$bench/int8" --quantization int8

for beam in 1 6; do
  HF_HUB_OFFLINE=1 PYTHONPATH=src "$bench/venv/bin/python" evals/instant/translation_benchmark.py \
    "$bench/model" "$bench/int8" --beam-size "$beam" > "$bench/beam-$beam.json"
done
```

Each JSON report includes per-language counts, timings, every original Request, and every raw translation and outcome.
[Benchmark runner](../../evals/instant/translation_benchmark.py)

## Dedicated language packs

With the same greedy settings and fixture languages, separate Finnish and Swedish models recovered **11 of the
53** fresh actionable misses. The multilingual model recovered 9. Neither setup triggered a wrong Action in
this sample. Each pack ran separately, so these timings exclude language detection and switching. English
bypasses translation as before. No seeded examples gained an Action.

| Pack | Fresh recoveries (monolingual + mixed) | INT8 with tokenizer | Warm route p50 / p95 |
| --- | ---: | ---: | ---: |
| Finnish to English | 2 + 2 | 80.9 MB | 26.8 / 46.7 ms |
| Swedish to English | 3 + 4 | 79.0 MB | 26.2 / 35.9 ms |

The Finnish pack translated “Tee sama vielä kerran” as “Do it again.” and recovered the repeat.
The Swedish pack preserved the negation in “Scrolla absolut inte neråt” as “Scroll Absolutely Not Down”.
The sets of successes differ. A net gain of two does not establish that the packs generalize better.

To reproduce, use the conversion steps above with separate model and output directories for each pack.
Replace the repository and revision with [opus-mt-fi-en](https://huggingface.co/Helsinki-NLP/opus-mt-fi-en)
at `c4d8fff0f8f00b637f0578666f35cdacef354778` or [opus-mt-sv-en](https://huggingface.co/Helsinki-NLP/opus-mt-sv-en)
at `202cf6240046bd8b6d08c207ee751ffd630d7ba8`. Run with `--beam-size 1` and either `--language fi` or
`--language sv`. Each includes the corresponding English mixes.

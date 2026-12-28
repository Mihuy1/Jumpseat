# Instant Actions design session, 2026-12-27

Planned behaviour for [issue #40](https://github.com/Mihuy1/Jumpseat/issues/40). See the [decision on recognition](../adr/0001-instant-actions.md).

## Agreed so far

- First batch covers scrolling by amount or to a destination, back, forward, refresh, next and previous tab,
  and opening or switching to an installed app. Windows, media, system controls and editing can follow.
  Leave destructive Actions, communication and tasks that require understanding content to the planning model.
- Start with English, Finnish and Swedish. Combine exact phrases and reusable language-specific patterns that
  match the whole Request. Keep built-in vocabulary and patterns easy to extend and under version control.
  Leave fuzzy matching, transcription error variants and user overrides for later.
- Check typed and transcribed Requests automatically in every language the recognizer supports, regardless of Speech
  model preferences. Accept conversational phrasing when the meaning is clear. A small additional model is acceptable.
- Use one configurable two-minute window from the end of the last Request for both planning context and harmless
  repeats such as “a little more” and “again”. Only repeat in the same Current window and on the same page.
  Keep the existing service and Blocked checks. Personal phrases can wait.
- Begin promptly, keep the Assistant pointer where relevant, skip the thinking animation and briefly show a vivid
  lightning bolt. Identify Instant Actions in recent Requests. Review Assistant pointer speed separately later.
- Initial targets to measure with the recognizer warm are under 50 ms for recognition, under 100 ms from recognition
  to starting the Action and under 150 ms from typed submission to visible response.

## Filler words and punctuation

Use the [shared vocabulary](../../src/jumpseat/agent/instant/fillers.json) for English, Finnish and Swedish. Match on a copy
of typed or transcribed text. Allow hesitation sounds at word boundaries and conversational prefixes only before
a complete matching Request. Keep words inside names and targets. “Öö, tota, avaa Chrome.” can match “Avaa Chrome”.
“Klikkaa tota kuvaa” must retain “tota”. “Avaa Dota” keeps the app name.

Treat sentence punctuation as separators where the pattern allows pauses. Keep decimals, domains, names,
negations, corrections and quotes intact. Never join separate fragments to make a match. If unsure, defer the
original Request. Use text fixtures without recording audio. The dictionary has only been checked against its own examples.

## Five ways to recognize the same Request

These are candidates for an experiment. No model has been selected or trained.

| Approach | How it would work | What to check |
|---|---|---|
| 1. Multilingual rules | Match the entire Request against a small grammar for each language. No extra model download. | How many natural variations do we miss? Use this as the baseline. |
| 2. MiniLM and a classifier | Encode the original text with [multilingual MiniLM](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2). Train a classifier to choose an Action or defer. | Can it distinguish opposite directions, quantities and negation across languages? The [ARM64 INT8 graph](https://huggingface.co/sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2/tree/main/onnx) is about 118 MB before tokenizer and runtime. |
| 3. Translation and English rules | Try [OPUS-MT](https://huggingface.co/Helsinki-NLP/opus-mt-mul-en), [Mozilla](https://github.com/mozilla/translations) or [Apple Translation](https://developer.apple.com/documentation/translation/languageavailability) locally, then match the English text. | Does translation preserve corrections, names, negation and amounts? Count language downloads and translation time. |
| 4. Rules and a classifier | Match exact phrases first. Try the classifier on the remaining Requests, with explicit checks for conflicting instructions. | How much coverage does the classifier add? Test mistakes from either path. |
| 5. Function calling | Fine-tune [FunctionGemma 270M](https://huggingface.co/google/functiongemma-270m-it) to generate a function call or defer. Validate the function and arguments in Python. | Can it handle mixed languages and arbitrary values within the latency budget? A valid call can still express the wrong Action. |

## First MiniLM experiment

Update, 28 December 2026: frozen MiniLM turned out to be the limit, and training it roughly doubled the Requests
recovered. See [the comparison](minilm-limits.md). The original plan follows.

Keep MiniLM frozen. For scrolling, start with one classifier over complete outcomes. This makes it easy to test
“move down half a screen” separately from “go halfway down the page”. Separate classifiers for direction and amount
are an option if the number of combinations grows.

1. Label whole Requests. Include ordinary questions, corrections, negations, unsupported quantities, multiple Actions
   and Requests about a particular Item in the examples that should defer.
2. Keep related paraphrases and translations together when splitting training, validation and test data.
   Encode each training example once as a 384-number vector. Fit a small [logistic regression classifier](https://scikit-learn.org/stable/modules/generated/sklearn.linear_model.LogisticRegression.html)
   on those vectors and labels. This is the classification layer. It can train on CPU. Colab could help later with
   encoder fine-tuning or FunctionGemma.
3. Choose a rejection threshold on validation data. Check both the score and the intended target in the Current
   window. When uncertain, defer the original Request before performing any Action.
4. Map an accepted label to an existing [Action](../../src/jumpseat/types.py) in Python. For example, using the
   [existing scroll amounts](../../src/jumpseat/agent/prompt.py), “skrollaa vähän alas” could become
   `Action(Kind.SCROLL, direction="down", screens=0.25)`. “Go halfway down” could become
   `Action(Kind.SCROLL, percent=50)`. No JSON generation is needed. Use the usual checks and verify the result.

Compare candidates on held-out typed Requests and actual Speech model transcripts. Include Finnish, Swedish, English
and mixed speech. Test “skrollaa vähän alas” alongside “älä skrollaa alas” and “skrollaa alas ja avaa eka linkki”.
Report wrong Instant Actions, correctly handled Requests, deferrals and latency by language. Measure cold start,
warm 95th percentile latency, download size and memory on Apple silicon. Check the shipped quantized model again.

## Experiment agreed

Implement the multilingual phrase dictionary first and keep it as the first check. Evaluate MiniLM on the
Requests the dictionary misses before deciding whether to add a classifier. An extra download of about
120 MB is acceptable if results justify it. Evaluate colloquial and mixed-language Requests explicitly.
Start with the [scroll examples](../../evals/instant/scroll.json). See [evaluation notes](../evals.md#instant-actions)
for assumptions and labels.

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

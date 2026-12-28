"""The fifteen-class classifier with its safeguards: text in, label and site out.

Offline only: nothing here performs an Action. Needs evals/instant/minilm on PYTHONPATH and the
files train.py writes to runs/minilm/fifteen.
"""

import json
from functools import lru_cache
from pathlib import Path

import numpy as np
import onnxruntime as ort
from app_intents import target
from cleanup import selective
from fifteen.sites import site_target
from guarded.rules import veto_reason
from thresholds import ACTIONS
from tokenizers import Tokenizer

RUN = Path(__file__).resolve().parents[4] / "runs/minilm/fifteen"


def passes(text, label):
    """The safeguards, on the original text. The vetoes apply to the eleven earlier Actions only."""
    if label == "defer":
        return False
    if label in ("open_app", "close_app") and not target(text):
        return False
    if label == "open_site" and not site_target(text):
        return False
    return label not in ACTIONS or veto_reason(text, label) is None


@lru_cache(maxsize=1)
def classifier():
    """A function from one Request to the probabilities of classes(), and those classes."""
    tokenizer = Tokenizer.from_file(str(RUN / "tokenizer.json"))
    tokenizer.no_padding()
    tokenizer.enable_truncation(max_length=512)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    session = ort.InferenceSession(
        str(RUN / "tuned-int8.onnx"), options, providers=["CPUExecutionProvider"]
    )

    def probabilities(text):
        ids = np.array([tokenizer.encode(selective(text)).ids], dtype=np.int64)
        return session.run(None, {"input_ids": ids, "attention_mask": np.ones_like(ids)})[0][0]

    return probabilities, json.loads((RUN / "classes.json").read_text())


def predict(texts):
    probabilities, classes = classifier()
    cutoff = json.loads((RUN / "cutoff.json").read_text())["cutoff"]
    results = []
    for text in texts:
        prob = probabilities(text)
        raw, score = classes[int(prob.argmax())], float(prob.max())
        accepted = raw if score > cutoff and passes(text, raw) else "defer"
        results.append(
            {
                "raw": raw,
                "score": score,
                "label": accepted,
                "site": site_target(text) if accepted == "open_site" else None,
            }
        )
    return results

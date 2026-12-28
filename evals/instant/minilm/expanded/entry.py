"""Classify Requests with the frozen expanded classifier. Loads only, never trains or executes."""

import json
from functools import lru_cache

import joblib
import numpy as np
from app_intents import target
from cleanup import cleaned, selective
from threadpoolctl import threadpool_limits
from train import OUT, encoder

RUN = OUT / "expanded"
MODEL = RUN / "linear-expanded.joblib"
CUTOFFS = RUN / "cutoffs.json"


@lru_cache(maxsize=1)
def _frozen():
    if not (MODEL.exists() and CUTOFFS.exists()):
        raise FileNotFoundError("Train first: evals/instant/minilm/expanded/run.py")
    return encoder(), joblib.load(MODEL), json.loads(CUTOFFS.read_text())["action"]


def scores(texts):
    """The top label and its score before cutoffs and the name guard."""
    encode, model, _ = _frozen()
    if not texts:
        return np.array([], dtype=model.classes_.dtype), np.array([])
    x = np.stack([encode(selective(s)) for s in texts])
    with threadpool_limits(limits=1, user_api="blas"):
        prob = model.predict_proba(x)
    return model.classes_[prob.argmax(axis=1)], prob.max(axis=1)


def predict(texts: list[str]) -> list[str]:
    """Final label per Request, as if every one had missed the rules. "defer" when not accepted."""
    limits = _frozen()[2]
    result = []
    for text, label, score in zip(texts, *scores(texts)):
        accepted = (
            bool(cleaned(text))
            and score > limits.get(label, np.inf)
            and (label not in ("open_app", "close_app") or target(text) is not None)
        )
        result.append(str(label) if accepted else "defer")
    return result

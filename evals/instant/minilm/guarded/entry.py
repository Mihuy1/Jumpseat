"""Callable inference entrypoint for the frozen 12-class MiniLM guarded arm.

Offline research code only: never executes Actions, calls a planning model, or fits weights.
Run from the repository root with PYTHONPATH=src:evals/instant/minilm:.
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

import joblib
import numpy as np
from app_intents import target
from cleanup import selective
from threadpoolctl import threadpool_limits
from train import OUT, encoder

try:
    from evals.instant.minilm.guarded.rules import veto_reason
except ImportError:
    from guarded.rules import veto_reason

APP_ACTIONS = frozenset(("open_app", "close_app"))


@lru_cache(maxsize=1)
def _load_encoder():
    return encoder()


@lru_cache(maxsize=1)
def _load_model() -> Any:
    return joblib.load(OUT / "linear-nav.joblib")


@lru_cache(maxsize=1)
def _load_cutoffs() -> dict[str, float]:
    path = OUT / "thresholds.json"
    if path.exists():
        report = json.loads(path.read_text())
        return {str(k): float(v) for k, v in report["validation"]["action"]["cutoffs"].items()}

    import thresholds

    data = thresholds.dataset()
    data["family"] = np.array(
        [f"{source}/{row['family']}" for source, row in zip(data["source"], data["rows"])]
    )
    valid = data["miss"] & (data["part"] == "validation")
    cuts = thresholds.cutoffs(data, valid, *thresholds.POLICIES["action"])
    return {str(k): float(v) for k, v in cuts.items()}


def predict(texts: list[str]) -> list[str]:
    """Return gated 12-class intent labels or 'defer' for simulated rule-miss Requests."""
    if not texts:
        return []

    cleaned = [selective(s) for s in texts]
    active_idx = [i for i, c in enumerate(cleaned) if c.strip()]
    results = ["defer"] * len(texts)
    if not active_idx:
        return results

    encode = _load_encoder()
    model = _load_model()
    cuts = _load_cutoffs()

    with threadpool_limits(limits=1, user_api="blas"):
        vectors = np.stack([encode(cleaned[i]) for i in active_idx])
        probs = model.predict_proba(vectors)

    classes = model.classes_
    pred_indices = probs.argmax(axis=1)
    scores = probs.max(axis=1)

    for pos, idx in enumerate(active_idx):
        pred = str(classes[pred_indices[pos]])
        if pred == "defer":
            continue
        score = float(scores[pos])
        if not (score > cuts.get(pred, float("inf"))):
            continue
        original = texts[idx]
        if pred in APP_ACTIONS and target(original) is None:
            continue
        if veto_reason(original, pred) is not None:
            continue
        results[idx] = pred

    return results

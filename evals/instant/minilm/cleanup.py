"""Replay held-out Requests through the saved linear classifier with different preprocessing."""

import json
from functools import lru_cache

import joblib
import numpy as np
from train import OUT, encoder, metrics, rule, threshold

from jumpseat.agent.instant import text


def cleaned(request):
    variants = text.variants(request)
    return variants[-1] if variants else ""


def selective(request):
    result = cleaned(request)
    return result if result != text.clean(request) else request


def compare(extra=()):
    """Optional (Request, label) pairs stay in memory and never influence the cutoff."""
    rows = [
        r
        for r in map(json.loads, (OUT / "predictions.jsonl").read_text().splitlines())
        if r["split"] != "train"
    ]
    rows.extend({"text": s, "label": label, "split": "sample"} for s, label in extra)
    phrases = [r["text"] for r in rows]
    labels = np.array([r["label"] for r in rows])
    split = np.array([r["split"] for r in rows])
    rules = np.array([rule(s) for s in phrases])
    miss = rules == "defer"
    model = joblib.load(OUT / "linear.joblib")
    cutoff = json.loads((OUT / "results.json").read_text())["linear"]["cutoff"]
    encode = lru_cache(maxsize=None)(encoder())
    masks = {
        "test": split == "test",
        "fillers": (split == "test") & np.array([cleaned(s) != text.clean(s) for s in phrases]),
    }
    if extra:
        masks["sample"] = split == "sample"
    report = {name: {"rules": metrics(labels, rules, mask)} for name, mask in masks.items()}
    for name, transform in [
        ("raw", str),
        ("normalized", text.clean),
        ("cleaned", cleaned),
        ("selective", selective),
        ("prefixed_raw", lambda s: "Öö, uhm, " + s),
        ("prefixed_cleaned", lambda s: cleaned("Öö, uhm, " + s)),
    ]:
        inputs = [transform(s) for s in phrases]
        probs = model.predict_proba(np.stack([encode(s) for s in inputs]))
        pred = model.classes_[probs.argmax(axis=1)]
        pred[np.array(inputs) == ""] = "defer"
        scores = probs.max(axis=1)
        tuned = threshold(labels, pred, scores, (split == "validation") & miss)
        for group, mask in masks.items():
            report[group][name] = {
                "standalone": metrics(labels, pred, mask),
                "fixed": metrics(labels, np.where(scores > cutoff, pred, "defer"), mask & miss),
                "validation_cutoff": tuned,
                "retuned": metrics(labels, np.where(scores > tuned, pred, "defer"), mask & miss),
            }
    return report


if __name__ == "__main__":
    print(json.dumps(compare(), indent=2))

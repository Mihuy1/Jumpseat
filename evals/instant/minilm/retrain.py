"""Refit the linear head with selective cleanup, keeping the original split and model intact."""

import json
from collections import Counter

import joblib
import numpy as np
from cleanup import selective
from sklearn.linear_model import LogisticRegression
from threadpoolctl import threadpool_limits
from train import OUT, embeddings, encoder, external, key, metrics, rule, threshold


def compare(extra=()):
    rows = list(map(json.loads, (OUT / "predictions.jsonl").read_text().splitlines()))
    phrases = [r["text"] for r in rows]
    original, _ = embeddings(phrases)
    reserved, expected, history = zip(*external())
    vectors, _ = embeddings(reserved)
    x = np.vstack([original, vectors])
    phrases.extend(reserved)
    labels = [r["label"] for r in rows] + list(expected)
    parts = [r["split"] for r in rows] + ["external"] * len(reserved)
    encode = encoder()
    if extra:
        # Private samples are never passed to the disk cache.
        x = np.vstack([x, [encode(s) for s, _ in extra]])
        for s, label in extra:
            phrases.append(s)
            labels.append(label)
            parts.append("sample")
    part = np.array(parts)
    train = part == "train"
    y = np.array(labels)
    miss = np.array([rule(s) == "defer" for s in phrases])
    has_history = np.ones(len(y), dtype=bool)
    has_history[part == "external"] = history
    inputs = np.array([selective(s) for s in phrases])
    changed = inputs != phrases
    cleaned = x.copy()
    for i in np.flatnonzero(changed):
        cleaned[i] = encode(inputs[i])
    train_keys = {key(s) for s in inputs[train]}
    overlap = sum(key(s) in train_keys for s in inputs[~train])
    baseline = joblib.load(OUT / "linear.joblib")
    model = LogisticRegression(**baseline.get_params()).fit(cleaned[train], y[train])
    joblib.dump(model, OUT / "linear-selective.joblib")
    fixed = json.loads((OUT / "results.json").read_text())["linear"]["cutoff"]
    report = {"changed": dict(Counter(part[changed].tolist())), "overlap": overlap, "fixed": fixed}
    masks = {
        "test": part == "test",
        "fillers": (part == "test") & changed,
        "external": part == "external",
    }
    if extra:
        masks["sample"] = part == "sample"
    for name, head, features in [
        ("raw", baseline, x),
        ("inference_only", baseline, cleaned),
        ("retrained", model, cleaned),
    ]:
        probabilities = head.predict_proba(features)
        pred = head.classes_[probabilities.argmax(axis=1)]
        pred[~has_history & np.isin(pred, ["repeat", "scroll_more"])] = "defer"
        if features is cleaned:
            pred[inputs == ""] = "defer"
        scores = probabilities.max(axis=1)
        tuned = threshold(y, pred, scores, (part == "validation") & miss)
        report[name] = {"cutoff": tuned}
        for group, mask in masks.items():
            report[name][group] = {
                "standalone": metrics(y, pred, mask),
                "fixed": metrics(y, np.where(scores > fixed, pred, "defer"), mask & miss),
                "retuned": metrics(y, np.where(scores > tuned, pred, "defer"), mask & miss),
            }
    return report


if __name__ == "__main__":
    with threadpool_limits(limits=1, user_api="blas"):
        print(json.dumps(compare(), indent=2))

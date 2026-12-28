"""Offline-only app intent experiment. No desktop adapter or execution path."""

import json
import re
from collections import Counter

import joblib
import numpy as np
from cleanup import selective
from sklearn.base import clone
from threadpoolctl import threadpool_limits
from train import (
    HERE,
    OUT,
    WINDOW,
    embeddings,
    encoder,
    external,
    key,
    load,
    metrics,
    rule,
    split,
    threshold,
)

from jumpseat.agent.instant import apps, text
from jumpseat.types import AppRef, DesktopError

NAMES = (
    "Chrome",
    "Safari",
    "Slack",
    "Spotify",
    "Discord",
    "Terminal",
    "Notes",
    "Zoom",
    "Visual Studio Code",
    "Calculator",
    "Firefox",
    "Mail",
)
APP_LABELS = ("open_app", "close_app")


def resolve(name):
    for app in NAMES:
        if app.casefold() == name.casefold():
            return AppRef(app, "test." + app)
    raise DesktopError("Unknown app")


def target(request):
    found = [
        name
        for name in NAMES
        if re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", request, re.IGNORECASE)
    ]
    return found[0] if len(found) == 1 else None


def native(request):
    for phrase in text.variants(request):
        action = apps.recognize(phrase, WINDOW, resolve_app=resolve)
        if isinstance(action, apps.OpenApp):
            return "open_app", action.app.name
    return rule(request), None


def app_data(previous):
    seen = {key(r["text"]) for r in previous} | {key(s) for s, _, _ in external()}
    rows = []
    for lang in ("en", "fi", "sv", "fi-en", "sv-en"):
        for line in (HERE / "apps" / f"{lang}.jsonl").read_text().splitlines():
            row = json.loads(line)
            k = key(row["text"])
            if not k or k in seen:
                raise ValueError(f"Duplicate or reserved: {row['text']}")
            seen.add(k)
            assert row["language"] == lang and row["family"] and row["category"]
            assert row["screens"] is None and row["source"] == "synthetic"
            assert row["label"] in (*APP_LABELS, "defer")
            if row["label"] == "defer":
                assert row["target"] is None
            else:
                assert row["target"] in NAMES
            rows.append(row)
    return rows


def breakdown(y, predictions, mask):
    result = metrics(y, predictions, mask)
    for label in APP_LABELS:
        result[label] = {
            "expected": int((mask & (y == label)).sum()),
            "correct": int((mask & (y == label) & (predictions == label)).sum()),
            "incorrect": int((mask & (y != label) & (predictions == label)).sum()),
        }
    return result


def main():
    old = load()
    new = app_data(old)
    rows = old + new
    part = np.concatenate([split(old), split(new)])
    train, valid, test = (part == p for p in ("train", "validation", "test"))
    app = np.arange(len(rows)) >= len(old)
    phrases = [r["text"] for r in rows]
    inputs = [selective(s) for s in phrases]
    train_keys = {key(s) for s, use in zip(inputs, train) if use}
    overlap = [s for s, use in zip(inputs, train) if not use and key(s) in train_keys]
    if overlap:
        raise ValueError(f"Cleaned training overlap: {overlap}")
    x, _ = embeddings(phrases[: len(old)])
    encode = encoder()
    for i, phrase in enumerate(inputs[: len(old)]):
        if phrase != phrases[i]:
            x[i] = encode(phrase)
    vectors, _ = embeddings(inputs[len(old) :])
    x = np.vstack((x, vectors))
    y = np.array([r["label"] for r in rows])
    rules, names = map(np.array, zip(*(native(s) for s in phrases)))
    expected = np.array([r.get("target") for r in rows])
    miss = rules == "defer"
    named = np.array([target(s) for s in phrases])
    has_name = np.array([n is not None for n in named])
    baseline = joblib.load(OUT / "linear-selective.joblib")
    model = clone(baseline).fit(x[train], y[train])
    joblib.dump(model, OUT / "linear-apps.joblib")
    report = {
        "apps": dict(Counter(part[app].tolist())),
        "labels": dict(Counter(y[app].tolist())),
        "app_rules": breakdown(y, rules, app & test),
        "wrong_rule_targets": int((app & test & ~miss & (names != expected)).sum()),
    }
    details = []
    for name, head in [("eight", baseline), ("ten", model)]:
        prob = head.predict_proba(x)
        pred = head.classes_[prob.argmax(axis=1)]
        confidence = prob.max(axis=1)
        calibration = valid & miss
        if name == "eight":
            calibration &= ~app
        cutoff = threshold(y, pred, confidence, calibration)
        gated = np.where(confidence > cutoff, pred, "defer")
        report[name] = {
            "cutoff": cutoff,
            "scroll_raw": breakdown(y, pred, test & ~app),
            "scroll_extra": breakdown(y, gated, test & ~app & miss),
            "apps_raw": breakdown(y, pred, test & app),
            "apps_extra": breakdown(y, gated, test & app & miss),
        }
        if name == "ten":
            for label in APP_LABELS:
                accepted = test & miss & (gated == label)
                report[name][label] = {
                    "correct_with_name": int((accepted & (y == label) & (named == expected)).sum()),
                    "wrong_with_name": int(
                        (accepted & has_name & ((y != label) | (named != expected))).sum()
                    ),
                    "unresolved": int((accepted & ~has_name).sum()),
                }
            for i in np.flatnonzero(test):
                details.append(
                    {
                        **rows[i],
                        "rule": rules[i],
                        "raw": pred[i],
                        "score": float(confidence[i]),
                        "filtered": gated[i],
                        "literal_name": named[i],
                    }
                )
    (OUT / "apps-test.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in details)
    )
    result = json.dumps(report, indent=2)
    (OUT / "apps-results.json").write_text(result + "\n")
    print(result)


if __name__ == "__main__":
    with threadpool_limits(limits=1, user_api="blas"):
        main()

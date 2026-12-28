"""Fit the twelve-class head on original plus expanded training data. Offline, never executes.

Without arguments: fit, choose cutoffs on the unchanged validation part, save both, and show
validation only. With --test: score the frozen artifacts on the original test part.
"""

import argparse
import json
import sys
from collections import Counter
from difflib import SequenceMatcher

import joblib
import numpy as np
from app_intents import app_data, wording
from check import DATA, LANGUAGES, SIMILAR, check
from cleanup import cleaned, selective
from entry import CUTOFFS, MODEL, RUN, predict
from nav_intents import EXCLUDE_AMBIGUOUS, nav_data, nav_wording
from sklearn.base import clone
from threadpoolctl import threadpool_limits
from thresholds import ACTIONS, POLICIES, accept, counts, cutoffs, dataset, guard, held_out
from train import OUT, embeddings, encoder, external, key, load

POLICY = POLICIES["action"]


def forms(phrase):
    """Every normalization under which two Requests count as the same wording."""
    return {key(phrase), key(cleaned(phrase)), wording(phrase), nav_wording(phrase)} - {""}


def original():
    """thresholds.dataset() with its vectors, families and languages."""
    data = dataset()
    data["family"] = np.array([f"{s}/{r['family']}" for s, r in zip(data["source"], data["rows"])])
    data["lang"] = np.array([r["language"] for r in data["rows"]])
    groups = [load()]
    groups.append(app_data(groups[0]))
    groups.append(nav_data(groups[0] + groups[1]))
    phrases = [r["text"] for r in groups[0]]
    old = embeddings(phrases)[0]
    encode = encoder()
    for i, phrase in enumerate(phrases):
        if selective(phrase) != phrase:
            old[i] = encode(selective(phrase))
    data["x"] = np.vstack(
        [old] + [embeddings([selective(r["text"]) for r in g])[0] for g in groups[1:]]
    )
    data["excluded"] = (data["source"] == "scroll") & np.array(
        [r["text"] in EXCLUDE_AMBIGUOUS for r in data["rows"]]
    )
    return data


def expanded(data):
    """Authored rows minus any that repeat an original Request or resemble a held-out one."""
    checked = [check(lang) for lang in LANGUAGES]
    if not all(checked):
        sys.exit("Fix the authored files first.")
    train = data["part"] == "train"
    phrases = np.array([r["text"] for r in data["rows"]], dtype=object)
    reserved = [*phrases[~train], *(s for s, _, _ in external())]
    reserved_forms = set().union(*map(forms, reserved))
    seen = {key(f(s)) for s in phrases[train] for f in (str, selective)}
    matchers = []
    for k in sorted({key(s) for s in reserved}):
        matcher = SequenceMatcher(None, autojunk=False)
        matcher.set_seq2(k)
        matchers.append(matcher)

    def resembles(k):
        for m in matchers:
            m.set_seq1(k)
            # The quick ratios are upper bounds, cheapest first.
            if all(f() >= SIMILAR for f in (m.real_quick_ratio, m.quick_ratio, m.ratio)):
                return True
        return False

    kept, dropped = [], []
    for lang in LANGUAGES:
        for line in (DATA / f"{lang}.jsonl").read_text().splitlines():
            row = json.loads(line)
            keys = {key(row["text"]), key(selective(row["text"]))}
            if forms(row["text"]) & reserved_forms:
                reason = "same wording as held-out"
            elif resembles(key(row["text"])):
                reason = "resembles held-out"
            elif keys & seen:
                reason = "repeats training"
            else:
                kept.append(row)
                seen |= keys
                continue
            dropped.append({**row, "reason": reason})
    # Independent final assertion on the property that matters.
    assert not set().union(*(forms(r["text"]) for r in kept)) & reserved_forms
    return kept, dropped


def rescored(data, model):
    prob = model.predict_proba(data["x"])
    return {**data, "pred": model.classes_[prob.argmax(axis=1)], "score": prob.max(axis=1)}


def fit(data):
    kept, dropped = expanded(data)
    encode = encoder()
    x_new = np.stack([encode(selective(r["text"])) for r in kept])
    train = (data["part"] == "train") & ~data["excluded"]
    x = np.vstack([data["x"][train], x_new])
    y = np.concatenate([data["y"][train], [r["label"] for r in kept]])
    baseline = joblib.load(OUT / "linear-nav.joblib")
    refit = clone(baseline).fit(data["x"][train], data["y"][train])
    assert np.allclose(refit.coef_, baseline.coef_, atol=1e-6), "Original recipe changed"
    model = clone(baseline).fit(x, y)
    valid = data["miss"] & (data["part"] == "validation")
    new = rescored(data, model)
    RUN.mkdir(exist_ok=True)
    joblib.dump(model, MODEL)
    cuts = {"action": cutoffs(new, valid, *POLICY), "previous": cutoffs(data, valid, *POLICY)}
    CUTOFFS.write_text(json.dumps(cuts, indent=2) + "\n")
    (RUN / "dropped.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in dropped)
    )
    report = {
        "training": {"original": int(train.sum()), "added": len(kept), "total": len(y)},
        "added_labels": dict(Counter(r["label"] for r in kept)),
        "added_languages": dict(Counter(r["language"] for r in kept)),
        "dropped": dict(Counter(r["reason"] for r in dropped)),
        "iterations": np.ravel(model.n_iter_).tolist(),
        "cutoffs": cuts,
    }
    all_valid = data["part"] == "validation"
    for name, d in (("baseline", data), ("expanded", new)):
        report[name] = {
            "raw_accuracy": float((d["pred"] == d["y"])[all_valid].mean()),
            "raw_wrong_on_misses": int(
                (valid & (d["pred"] != "defer") & (d["pred"] != d["y"])).sum()
            ),
            "fitted_with_guard": counts(
                d, valid & accept(d, cutoffs(d, valid, *POLICY)) & guard(d)
            ),
            "held_out": counts(d, held_out(d, valid, POLICY)),
            "held_out_with_guard": counts(d, held_out(d, valid, POLICY) & guard(d)),
        }
    (RUN / "validation.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


def test(data):
    saved = [json.loads(s) for s in (OUT / "nav-test.jsonl").read_text().splitlines()]
    index = np.flatnonzero(data["part"] == "test")
    assert [r["text"] for r in saved] == [data["rows"][i]["text"] for i in index]

    def flag(field):
        result = np.zeros(len(data["y"]), dtype=bool)
        result[index] = [r[field] for r in saved]
        return result

    everything = (data["part"] == "test") & ~flag("relabeled")
    misses = data["miss"] & everything
    slices = {s: data["source"] == s for s in ("scroll", "apps", "navigation")}
    slices["apps_new_wording"] = flag("app_new_wording")
    slices["navigation_new_wording"] = flag("nav_new_wording")
    slices |= {lang: data["lang"] == lang for lang in LANGUAGES}
    slices["total"] = np.ones(len(data["y"]), dtype=bool)
    cuts = json.loads(CUTOFFS.read_text())
    new = rescored(data, joblib.load(MODEL))
    runs = {
        "baseline": (data, cuts["previous"]),
        "expanded": (new, cuts["action"]),
        "expanded_previous_cutoffs": (new, cuts["previous"]),
    }
    right = {n: d["pred"] == d["y"] for n, (d, _) in runs.items()}
    taken = {n: misses & accept(d, c) & guard(d) for n, (d, c) in runs.items()}
    expected = np.array([r.get("target") for r in data["rows"]])
    report = {}
    for name, (d, _) in runs.items():
        apps = np.isin(d["pred"], ("open_app", "close_app"))
        assert not (taken[name] & right[name] & apps & (d["named"] != expected)).any()
        report[name] = {
            "raw_accuracy": {
                s: float(right[name][everything & m].mean()) for s, m in slices.items()
            },
            "slices": {
                s: {
                    "n": int((misses & m).sum()),
                    "eligible": int((misses & m & (d["y"] != "defer")).sum()),
                    **counts(d, taken[name] & m),
                    "without_name_guard": counts(d, misses & m & accept(d, runs[name][1])),
                }
                for s, m in slices.items()
            },
            "actions": {a: counts(d, taken[name] & (d["pred"] == a)) for a in ACTIONS},
            "gained": int((taken[name] & right[name] & ~taken["baseline"]).sum()),
            "lost": int((taken["baseline"] & right["baseline"] & ~taken[name]).sum()),
            "wrong": [
                {
                    "text": d["rows"][i]["text"],
                    "expected": str(d["y"][i]),
                    "predicted": str(d["pred"][i]),
                    "score": float(d["score"][i]),
                }
                for i in np.flatnonzero(taken[name] & ~right[name])
            ],
        }
    total = report["baseline"]["slices"]["total"]
    assert (total["eligible"], total["correct"], total["wrong"]) == (488, 199, 7)
    # The module other code calls must agree with the vectorized scoring above.
    where = np.flatnonzero(misses)
    labels = np.where(taken["expanded"], new["pred"], "defer")[where].tolist()
    assert predict([data["rows"][i]["text"] for i in where]) == labels
    (RUN / "results.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--test", action="store_true", help="score the frozen artifacts")
    args = parser.parse_args()
    with threadpool_limits(limits=1, user_api="blas"):
        (test if args.test else fit)(original())

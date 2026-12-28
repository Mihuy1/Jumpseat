"""Offline eight-way intent experiment. Never sends input or calls a planning model."""

import hashlib
import json
import re
import time
import unicodedata
from collections import Counter
from pathlib import Path

import joblib
import numpy as np
import onnxruntime as ort
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import GroupShuffleSplit
from sklearn.neural_network import MLPClassifier
from threadpoolctl import threadpool_limits
from tokenizers import Tokenizer

from jumpseat.agent.instant import repeat, scroll, text
from jumpseat.types import Element, Observation, Rect

HERE = Path(__file__).resolve().parent
OUT = Path("runs/minilm")
MODEL = OUT / "encoder"
LABELS = (
    "defer",
    "repeat",
    "scroll_more",
    "scroll_up",
    "scroll_down",
    "scroll_top",
    "scroll_middle",
    "scroll_bottom",
)
SEED = 421
WINDOW = Observation("Safari", "test", "Page", [Element(1, "text", "Page", Rect(1, 1, 300, 400))])


def key(s):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFC", s).casefold()))


def external():
    """Map the earlier benchmark to intent labels. No previous scroll unless stated."""
    positions = {0: "scroll_top", 50: "scroll_middle", 100: "scroll_bottom"}
    for group in json.loads((HERE.parent / "scroll.json").read_text()):
        action = group["action"]
        label = "defer"
        if action:
            label = (
                positions[action["percent"]]
                if "percent" in action
                else "scroll_" + action["direction"]
            )
        for phrases in group["requests"].values():
            for phrase in phrases:
                yield phrase, label, False
    for split in json.loads((HERE.parent / "translation_cases.json").read_text()).values():
        for rows in split.values():
            for phrase, expected, tag, *context in rows:
                label = "defer"
                if expected and expected.startswith("scroll "):
                    if tag == "repeat":
                        label = "scroll_more" if expected.endswith(" 0.25") else "repeat"
                    elif expected.endswith("%"):
                        label = positions[int(expected.split()[-1][:-1])]
                    else:
                        label = "scroll_" + expected.split()[1]
                yield phrase, label, context == ["last_down"]


def load():
    seen = {key(s) for s, _, _ in external()}
    rows = []
    for lang in ("en", "fi", "sv", "fi-en", "sv-en"):
        lines = (HERE / "data" / f"{lang}.jsonl").read_text().splitlines()
        for line in lines:
            r = json.loads(line)
            k = key(r["text"])
            if not k or k in seen:
                raise ValueError(f"Duplicate or reserved: {r['text']}")
            seen.add(k)
            assert r["language"] == lang and r["label"] in LABELS and r["family"]
            assert r["source"] == "synthetic" and r["category"]
            if r["label"] in ("scroll_up", "scroll_down"):
                assert 0 < r["screens"] <= 100
            else:
                assert r["screens"] is None
            rows.append(r)
    return rows


def split(rows):
    # Pick a balanced family partition using metadata alone, before seeing predictions.
    groups = [r["family"] for r in rows]
    strata = np.unique([(r["language"] + "/" + r["label"]) for r in rows], return_inverse=True)[1]
    result = np.full(len(rows), "train", dtype="<U10")
    pool = np.arange(len(rows))
    for part in ("test", "validation"):
        target = np.bincount(strata) * 0.15
        candidates = GroupShuffleSplit(400, test_size=target.sum() / len(pool), random_state=SEED)

        def loss(pair, pool=pool, target=target):
            counts = np.bincount(strata[pool[pair[1]]], minlength=len(target))
            return np.sum((counts - target) ** 2 / target) + 100 * np.sum(counts == 0)

        keep, take = min(candidates.split(pool, groups=np.array(groups)[pool]), key=loss)
        result[pool[take]] = part
        pool = pool[keep]
    return result


def encoder():
    tokenizer = Tokenizer.from_file(str(MODEL / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=128)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    session = ort.InferenceSession(
        str(MODEL / "model_qint8_arm64.onnx"), options, providers=["CPUExecutionProvider"]
    )

    def encode(s):
        ids = np.array([tokenizer.encode(s).ids], dtype=np.int64)
        inputs = {
            "input_ids": ids,
            "attention_mask": np.ones_like(ids),
            "token_type_ids": np.zeros_like(ids),
        }
        # One unpadded Request at a time, matching single-Request quantization at inference.
        vector = session.run(None, inputs)[0][0].mean(axis=0)
        return vector / np.linalg.norm(vector)

    return encode


def embeddings(phrases):
    digest = hashlib.sha256()
    for path in (MODEL / "tokenizer.json", MODEL / "model_qint8_arm64.onnx"):
        digest.update(path.read_bytes())
    digest.update(json.dumps(phrases).encode())
    cache = OUT / (digest.hexdigest() + ".npz")
    if not cache.exists():
        start = time.perf_counter()
        encode = encoder()
        load_ms = 1000 * (time.perf_counter() - start)
        encode("Warm up")
        vectors, times = [], []
        for phrase in phrases:
            start = time.perf_counter()
            vectors.append(encode(phrase))
            times.append(1000 * (time.perf_counter() - start))
        np.savez(cache, vectors=vectors, times=times, load_ms=load_ms)
    with np.load(cache) as data:
        return data["vectors"], {
            "load_ms": float(data["load_ms"]),
            "p50_p95_ms": np.percentile(data["times"], [50, 95]).tolist(),
        }


def rule(s):
    for body in text.variants(s):
        again = repeat.recognize(body)
        if again:
            return "scroll_more" if again.endswith("more") else "repeat"
        action = scroll.recognize(body, WINDOW)
        if action:
            if action.percent is not None:
                return {0: "scroll_top", 50: "scroll_middle", 100: "scroll_bottom"}[action.percent]
            return "scroll_" + action.direction
    return "defer"


def predict(name, x, y, train, save=True):
    if name == "cosine":
        sims = x @ x[train].T
        return y[train][sims.argmax(axis=1)], sims.max(axis=1)
    model = (
        LogisticRegression(alpha=0.1, max_iter=500)
        if name == "linear"
        else MLPClassifier(hidden_layer_sizes=(128,), random_state=SEED, max_iter=1500)
    )
    model.fit(x[train], y[train])
    if save:
        joblib.dump(model, OUT / f"{name}.joblib")
    probs = model.predict_proba(x)
    return model.classes_[probs.argmax(axis=1)], probs.max(axis=1)


def metrics(y, pred, mask):
    accepted = mask & (pred != "defer")
    wrong = accepted & (y != pred)
    return {
        "n": int(mask.sum()),
        "eligible": int((mask & (y != "defer")).sum()),
        "correct": int((accepted & (y == pred)).sum()),
        "wrong": int(wrong.sum()),
        "false_accept": int((wrong & (y == "defer")).sum()),
        "accuracy": float((pred[mask] == y[mask]).mean()) if mask.any() else None,
    }


def threshold(y, pred, score, valid):
    # Strictly exceed the highest wrong non-defer score on validation misses.
    wrong = valid & (pred != "defer") & (y != pred)
    return float(score[wrong].max()) if wrong.any() else -1.0


def main():
    rows = load()
    phrases = [r["text"] for r in rows]
    y = np.array([r["label"] for r in rows])
    lang = np.array([r["language"] for r in rows])
    part = split(rows)
    train, valid, test = (part == p for p in ("train", "validation", "test"))
    x, timing = embeddings(phrases)
    assert x.shape == (len(y), 384) and np.isfinite(x).all()
    rules = np.array([rule(s) for s in phrases])
    miss = rules == "defer"
    report = {
        "splits": dict(Counter(part.tolist())),
        "classes": dict(Counter(y.tolist())),
        "encoder": timing,
        "rules": metrics(y, rules, test),
    }
    details = [dict(**r, split=p, rule=a) for r, p, a in zip(rows, part, rules)]
    reserved, expected, history = zip(*external())
    vectors, _ = embeddings(reserved)
    x_all = np.vstack([x, vectors])
    y_all = np.concatenate([y, expected])
    training = np.concatenate([train, np.zeros(len(reserved), dtype=bool)])
    families = np.array([r["family"] for r in rows])
    order = np.random.default_rng(SEED).permutation(np.unique(families[train]))
    for name in ("cosine", "linear", "mlp"):
        curve = {}
        for fraction in (0.25, 0.5):
            subset = train & np.isin(families, order[: int(len(order) * fraction)])
            labels, _ = predict(name, x, y, subset, save=False)
            curve[int(subset.sum())] = metrics(y, labels, valid)["accuracy"]
        all_pred, all_score = predict(name, x_all, y_all, training)
        pred, score = all_pred[: len(y)], all_score[: len(y)]
        curve[int(train.sum())] = metrics(y, pred, valid)["accuracy"]
        cutoff = threshold(y, pred, score, valid & miss)
        gated = np.where(score > cutoff, pred, "defer")
        extra = all_pred[len(y) :].copy()
        extra[all_score[len(y) :] <= cutoff] = "defer"
        extra[np.isin(extra, ["repeat", "scroll_more"]) & ~np.array(history)] = "defer"
        report[name] = {
            "validation_curve": curve,
            "external_misses": metrics(
                np.array(expected), extra, np.array([rule(s) == "defer" for s in reserved])
            ),
            "cutoff": cutoff,
            "raw": metrics(y, pred, test),
            "raw_misses": metrics(y, pred, test & miss),
            "validation": metrics(y, gated, valid & miss),
            "accepted_misses": metrics(y, gated, test & miss),
            "by_language": {
                l: metrics(y, gated, test & miss & (lang == l)) for l in sorted(set(lang))
            },
        }
        for detail, label, value in zip(details, pred, score):
            detail[name] = [label, float(value)]
    (OUT / "predictions.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in details)
    )
    result = json.dumps(report, indent=2)
    (OUT / "results.json").write_text(result + "\n")
    print(result)


if __name__ == "__main__":
    with threadpool_limits(limits=1, user_api="blas"):
        main()

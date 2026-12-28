"""Offline cutoff comparison for the saved twelve-class classifier. Never fits or executes."""

import json

import joblib
import numpy as np
from app_intents import app_data, target
from cleanup import selective
from nav_intents import EXCLUDE_AMBIGUOUS, RELABEL_TO_BACK, native_with_nav, nav_data
from threadpoolctl import threadpool_limits
from train import OUT, embeddings, encoder, load, split

GROUPS = (
    ("scroll_up", "scroll_down"),
    ("scroll_top", "scroll_middle", "scroll_bottom"),
    ("repeat", "scroll_more"),
    ("open_app", "close_app"),
    ("back", "forward"),
)
ACTIONS = tuple(a for group in GROUPS for a in group)
# With n wrong predictions, the next one exceeds the highest with probability about 1 / (n + 1).
ENOUGH_WRONG = 10
# (which predictions share a cutoff, extra margin, fall back to shared for sparse Actions and Close)
POLICIES = {
    "shared": ("shared", False, False),
    "shared_margin": ("shared", True, False),
    "grouped": ("grouped", False, False),
    "grouped_margin": ("grouped", True, False),
    "grouped_fallback": ("grouped", False, True),
    "grouped_margin_fallback": ("grouped", True, True),
    "action": ("action", False, False),
    "action_margin": ("action", True, False),
    "action_fallback": ("action", False, True),
    "action_margin_fallback": ("action", True, True),
}


def dataset():
    """The rows, splits, vectors and rule checks of nav_intents.py, scored by its saved classifier."""
    groups = [load()]
    groups.append(app_data(groups[0]))
    groups.append(nav_data(groups[0] + groups[1]))
    rows = [r for g in groups for r in g]
    phrases = [r["text"] for r in rows]
    n = len(groups[0])
    x_old, _ = embeddings(phrases[:n])
    encode = encoder()
    for i, phrase in enumerate(phrases[:n]):
        if selective(phrase) != phrase:
            x_old[i] = encode(selective(phrase))
    vectors = [x_old] + [embeddings([selective(r["text"]) for r in g])[0] for g in groups[1:]]
    model = joblib.load(OUT / "linear-nav.joblib")
    prob = model.predict_proba(np.vstack(vectors))
    y = np.array([r["label"] for r in rows])
    scroll = np.arange(len(rows)) < n
    y[scroll & np.isin(phrases, list(RELABEL_TO_BACK))] = "back"
    return {
        "rows": rows,
        "y": y,
        "pred": model.classes_[prob.argmax(axis=1)],
        "score": prob.max(axis=1),
        "part": np.concatenate([split(g) for g in groups]),
        "source": np.repeat(["scroll", "apps", "navigation"], [len(g) for g in groups]),
        "miss": np.array([native_with_nav(s)[0] == "defer" for s in phrases])
        & ~(scroll & np.isin(phrases, list(EXCLUDE_AMBIGUOUS))),
        "named": np.array([target(s) for s in phrases]),
    }


def limit(families, scores, margin):
    """Highest wrong score, plus its lead over the next wrong family if a margin is wanted."""
    best = {}
    for family, score in zip(families, scores):
        best[family] = max(float(score), best.get(family, 0.0))
    top = sorted(best.values(), reverse=True)
    if not top or (margin and len(top) == 1):
        return 1.0
    return min(1.0, 2 * top[0] - top[1]) if margin else top[0]


def cutoffs(data, mask, scope, margin, fallback):
    """Accept strictly above these. 1.0 never accepts."""
    pred = data["pred"]
    wrong = mask & (pred != "defer") & (pred != data["y"])

    def fit(actions):
        use = wrong & np.isin(pred, actions)
        return limit(data["family"][use], data["score"][use], margin)

    shared = fit(ACTIONS)
    result = {}
    for group in GROUPS:
        for action in group:
            own = {"shared": ACTIONS, "grouped": group, "action": (action,)}[scope]
            sparse = (wrong & np.isin(pred, own)).sum() < ENOUGH_WRONG
            result[action] = fit(own)
            if fallback and (sparse or action == "close_app"):
                result[action] = max(result[action], shared)
    return result


def accept(data, cuts):
    limits = np.array([cuts.get(p, np.inf) for p in data["pred"]])
    return data["score"] > limits


def counts(data, accepted):
    right = data["pred"] == data["y"]
    return {"correct": int((accepted & right).sum()), "wrong": int((accepted & ~right).sum())}


def held_out(data, valid, policy):
    """Judge each validation family with cutoffs chosen without it."""
    accepted = np.zeros(len(valid), dtype=bool)
    for family in np.unique(data["family"][valid]):
        fold = valid & (data["family"] == family)
        accepted |= fold & accept(data, cutoffs(data, valid & ~fold, *policy))
    return accepted


def sweep(data, valid, actions):
    """Correct and wrong accepts at every score where the outcome changes."""
    use = valid & np.isin(data["pred"], actions)
    return [
        {"cutoff": float(c), **counts(data, use & (data["score"] > c))}
        for c in np.unique(data["score"][use])
    ]


def guard(data):
    """Opening and closing need exactly one literal app name in the Request."""
    return ~np.isin(data["pred"], ("open_app", "close_app")) | (data["named"] != None)


def main():
    data = dataset()
    data["family"] = np.array([f"{s}/{r['family']}" for s, r in zip(data["source"], data["rows"])])
    valid = data["miss"] & (data["part"] == "validation")
    report = {"validation": {}, "test": {}}
    for name, policy in POLICIES.items():
        cuts = cutoffs(data, valid, *policy)
        report["validation"][name] = {
            "cutoffs": cuts,
            "fitted": counts(data, valid & accept(data, cuts)),
            "fitted_with_name_guard": counts(data, valid & accept(data, cuts) & guard(data)),
            "held_out": counts(data, held_out(data, valid, policy)),
        }

    def rank(name):
        result = report["validation"][name]["held_out"]
        return result["wrong"], -result["correct"]

    report["selected"] = min(POLICIES, key=rank)
    report["sweeps"] = {"shared": sweep(data, valid, ACTIONS)}
    report["sweeps"] |= {"+".join(g): sweep(data, valid, g) for g in GROUPS}
    report["sweeps"] |= {a: sweep(data, valid, (a,)) for a in ACTIONS}

    # Every choice above is frozen. Only now read the test part, checked against the earlier run.
    test = np.flatnonzero(data["part"] == "test")
    saved = [json.loads(s) for s in (OUT / "nav-test.jsonl").read_text().splitlines()]
    assert [r["text"] for r in saved] == [data["rows"][i]["text"] for i in test]
    assert [r["raw"] for r in saved] == data["pred"][test].tolist()
    assert [r["label_twelve"] for r in saved] == data["y"][test].tolist()
    assert np.allclose([r["score"] for r in saved], data["score"][test], atol=1e-9)
    earlier = json.loads((OUT / "nav-results.json").read_text())["twelve"]
    assert np.isclose(report["validation"]["shared"]["cutoffs"]["back"], earlier["cutoff"])

    def flag(field):
        result = np.zeros(len(data["y"]), dtype=bool)
        result[test] = [r[field] for r in saved]
        return result

    in_test = data["miss"] & (data["part"] == "test")
    slices = {s: in_test & (data["source"] == s) for s in ("scroll", "apps", "navigation")}
    slices["scroll"] &= ~flag("relabeled")
    slices["relabeled"] = in_test & flag("relabeled")
    slices["apps_new_wording"] = in_test & flag("app_new_wording")
    slices["navigation_new_wording"] = in_test & flag("nav_new_wording")
    has_name = guard(data)
    base = accept(data, report["validation"]["shared"]["cutoffs"])
    right = data["pred"] == data["y"]
    expected = np.array([r.get("target") for r in data["rows"]])
    apps = np.isin(data["pred"], ("open_app", "close_app"))
    for name in POLICIES:
        accepted = accept(data, report["validation"][name]["cutoffs"])
        guarded = accepted & has_name
        assert not (in_test & guarded & apps & right & (data["named"] != expected)).any()
        report["test"][name] = {
            "slices": {
                s: {
                    "n": int(m.sum()),
                    "eligible": int((m & (data["y"] != "defer")).sum()),
                    **counts(data, m & accepted),
                    "with_name_guard": counts(data, m & guarded),
                }
                for s, m in slices.items()
            },
            "actions": {
                a: {
                    **counts(data, in_test & accepted & (data["pred"] == a)),
                    "with_name_guard": counts(data, in_test & guarded & (data["pred"] == a)),
                }
                for a in ACTIONS
            },
            "gained": int((in_test & accepted & ~base & right).sum()),
            "lost": int((in_test & base & ~accepted & right).sum()),
            "wrong": [
                {
                    "text": data["rows"][i]["text"],
                    "expected": str(data["y"][i]),
                    "predicted": str(data["pred"][i]),
                    "score": float(data["score"][i]),
                    "name": data["named"][i],
                }
                for i in np.flatnonzero(in_test & accepted & ~right)
            ],
        }
    (OUT / "thresholds.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k != "sweeps"}, ensure_ascii=False))


if __name__ == "__main__":
    with threadpool_limits(limits=1, user_api="blas"):
        main()

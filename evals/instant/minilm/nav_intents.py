"""Offline-only navigation intent experiment. No desktop adapter or execution path."""

import json
from collections import Counter

import joblib
import numpy as np
from app_intents import APP_LABELS, app_data, resolve, target
from app_intents import wording as app_wording
from cleanup import cleaned, selective
from sklearn.base import clone
from threadpoolctl import threadpool_limits
from train import (
    HERE,
    OUT,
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

from jumpseat.agent.instant import apps, navigation, text
from jumpseat.types import Address, Area, Element, Observation, Rect

NAV_LABELS = ("back", "forward")
BACK_ID = 2
FORWARD_ID = 3
BROWSER = Observation(
    "Safari",
    "test",
    "Page",
    [
        Element(1, "text", "Page", Rect(1, 1, 300, 400)),
        Element(BACK_ID, "button", "Back", Rect(10, 10, 24, 24)),
        Element(FORWARD_ID, "button", "Forward", Rect(40, 10, 24, 24)),
        Element(4, "button", "Reload", Rect(70, 10, 24, 24)),
    ],
    url="https://example.com",
    address=Address.WEBSITE,
    areas=(Area("toolbar", (BACK_ID, FORWARD_ID, 4)),),
)
RELABEL_TO_BACK = frozenset(
    {
        "Take me back.",
        "Go one page back for me.",
        "Go back edelliselle sivulle selaimessa.",
    }
)
EXCLUDE_AMBIGUOUS = frozenset(
    {
        "Let's go back to the one before.",
        "Can you go back to the previous website?",
    }
)


def native_with_nav(request):
    for phrase in text.variants(request):
        action = apps.recognize(phrase, BROWSER, resolve_app=resolve)
        if isinstance(action, apps.OpenApp):
            return "open_app", action.app.name
        nav_action = navigation.recognize(phrase, BROWSER)
        if nav_action is not None:
            if nav_action.id == BACK_ID:
                return "back", None
            if nav_action.id == FORWARD_ID:
                return "forward", None
            # Tab/refresh matches count as defer for this 12-class benchmark.
            return "defer", None
    return rule(request), None


def nav_data(previous):
    seen = {key(r["text"]) for r in previous} | {key(s) for s, _, _ in external()}
    rows = []
    for lang in ("en", "fi", "sv", "fi-en", "sv-en"):
        for line in (HERE / "navigation" / f"{lang}.jsonl").read_text().splitlines():
            row = json.loads(line)
            k = key(row["text"])
            if not k or k in seen:
                raise ValueError(f"Duplicate or reserved: {row['text']}")
            seen.add(k)
            assert row["language"] == lang and row["family"] and row["category"]
            assert row["screens"] is None and row.get("target") is None
            assert row["source"] == "synthetic"
            assert row["label"] in (*NAV_LABELS, "defer")
            rows.append(row)
    return rows


def nav_wording(request):
    """Normalized Request after filler and politeness removal."""
    vocab = navigation._vocab()
    prefixes = vocab["prefixes"]
    suffixes = vocab["suffixes"]
    body = cleaned(request)
    while True:
        prev = body
        body = navigation._strip_polite_suffix(body, suffixes)
        body = navigation._strip_polite_prefix(body, prefixes)
        if body == prev:
            break
    return key(body)


def breakdown(y, predictions, mask, labels):
    result = metrics(y, predictions, mask)
    for label in labels:
        result[label] = {
            "expected": int((mask & (y == label)).sum()),
            "correct": int((mask & (y == label) & (predictions == label)).sum()),
            "incorrect": int((mask & (y != label) & (predictions == label)).sum()),
        }
    return result


def main():
    old = load()
    app_rows = app_data(old)
    nav_rows = nav_data(old + app_rows)
    rows = old + app_rows + nav_rows
    part = np.concatenate([split(old), split(app_rows), split(nav_rows)])
    train, valid, test = (part == p for p in ("train", "validation", "test"))

    n_old = len(old)
    n_apps = len(app_rows)
    idx = np.arange(len(rows))
    is_scroll = idx < n_old
    is_app = (idx >= n_old) & (idx < n_old + n_apps)
    is_nav = idx >= n_old + n_apps

    phrases = [r["text"] for r in rows]
    inputs = [selective(s) for s in phrases]

    # Check normalized and cleaned overlap across splits and with external 189.
    first_norm = {}
    norm_overlap = [s for s, p in zip(phrases, part) if first_norm.setdefault(key(s), p) != p]
    if norm_overlap:
        raise ValueError(f"Normalized text in more than one split: {norm_overlap}")
    first_clean = {}
    clean_overlap = [s for s, p in zip(inputs, part) if first_clean.setdefault(key(s), p) != p]
    if clean_overlap:
        raise ValueError(f"Cleaned text in more than one split: {clean_overlap}")
    ext_clean = {key(selective(s)) for s, _, _ in external()}
    ext_overlap = [s for s in inputs if key(s) in ext_clean]
    if ext_overlap:
        raise ValueError(f"Cleaned text overlaps external benchmark: {ext_overlap}")

    # In-memory relabeling and exclusion of reviewed old scrolling rows for 12-class.
    relabeled = is_scroll & np.array([s in RELABEL_TO_BACK for s in phrases])
    excluded = is_scroll & np.array([s in EXCLUDE_AMBIGUOUS for s in phrases])
    assert int(relabeled.sum()) == len(RELABEL_TO_BACK)
    assert int(excluded.sum()) == len(EXCLUDE_AMBIGUOUS)

    y_ten = np.array([r["label"] for r in rows])
    y_twelve = y_ten.copy()
    y_twelve[relabeled] = "back"
    train_twelve = train & ~excluded
    scroll_comparable = test & is_scroll & ~relabeled & ~excluded

    app_wordings = np.array([app_wording(s) for s in phrases])
    app_new_wording = test & is_app & ~np.isin(app_wordings, app_wordings[train & ~is_nav])
    nav_wordings = np.array([nav_wording(s) for s in phrases])
    nav_new_wording = test & is_nav & ~np.isin(nav_wordings, nav_wordings[train_twelve])

    # Reuse existing cached vectors for old and apps, encode only changed old rows and new nav rows.
    x_old, _ = embeddings(phrases[:n_old])
    encode = encoder()
    for i, phrase in enumerate(inputs[:n_old]):
        if phrase != phrases[i]:
            x_old[i] = encode(phrase)
    x_apps, _ = embeddings(inputs[n_old : n_old + n_apps])
    x_nav, _ = embeddings(inputs[n_old + n_apps :])
    x = np.vstack((x_old, x_apps, x_nav))
    assert x.shape == (len(rows), 384) and np.isfinite(x).all()

    rules, names = map(np.array, zip(*(native_with_nav(s) for s in phrases)))
    expected = np.array([r.get("target") for r in rows])
    miss = rules == "defer"
    named = np.array([target(s) for s in phrases])
    has_name = np.array([n is not None for n in named])
    lang = np.array([r["language"] for r in rows])

    baseline = joblib.load(OUT / "linear-apps.joblib")
    model = clone(baseline).fit(x[train_twelve], y_twelve[train_twelve])
    joblib.dump(model, OUT / "linear-nav.joblib")

    report = {
        "navigation": dict(Counter(part[is_nav].tolist())),
        "labels": dict(Counter(y_twelve[is_nav].tolist())),
        "families": len({r["family"] for r in nav_rows}),
        "relabeled_old_splits": dict(Counter(part[relabeled].tolist())),
        "excluded_old_splits": dict(Counter(part[excluded].tolist())),
        "nav_new_wording_count": int(nav_new_wording.sum()),
        "nav_seen_wording_count": int((test & is_nav & ~nav_new_wording).sum()),
        "nav_rules": breakdown(y_twelve, rules, test & is_nav, NAV_LABELS),
        "nav_rules_new_wording": breakdown(y_twelve, rules, nav_new_wording, NAV_LABELS),
        "app_rules": breakdown(y_twelve, rules, test & is_app, APP_LABELS),
        "wrong_rule_targets": int((is_app & test & ~miss & (names != expected)).sum()),
        "scroll_rules_comparable": metrics(y_ten, rules, scroll_comparable),
    }

    details = []
    for name, head, y_eval in [("ten", baseline, y_ten), ("twelve", model, y_twelve)]:
        prob = head.predict_proba(x)
        pred = head.classes_[prob.argmax(axis=1)]
        confidence = prob.max(axis=1)
        calibration = valid & miss & ~excluded
        if name == "ten":
            calibration &= ~is_nav
        cutoff = threshold(y_eval, pred, confidence, calibration)
        gated = np.where(confidence > cutoff, pred, "defer")
        section = {
            "cutoff": cutoff,
            "scroll_raw_comparable": metrics(y_ten, pred, scroll_comparable),
            "scroll_extra_comparable": metrics(y_ten, gated, scroll_comparable & miss),
            "apps_raw": breakdown(y_eval, pred, test & is_app, APP_LABELS),
            "apps_extra": breakdown(y_eval, gated, test & is_app & miss, APP_LABELS),
            "apps_raw_new_wording": breakdown(y_eval, pred, app_new_wording, APP_LABELS),
            "apps_extra_new_wording": breakdown(y_eval, gated, app_new_wording & miss, APP_LABELS),
            "nav_raw": breakdown(y_twelve, pred, test & is_nav, NAV_LABELS),
            "nav_extra": breakdown(y_twelve, gated, test & is_nav & miss, NAV_LABELS),
            "nav_raw_new_wording": breakdown(y_twelve, pred, nav_new_wording, NAV_LABELS),
            "nav_extra_new_wording": breakdown(
                y_twelve, gated, nav_new_wording & miss, NAV_LABELS
            ),
            "nav_by_language": {
                code: breakdown(y_twelve, gated, test & is_nav & miss & (lang == code), NAV_LABELS)
                for code in sorted(set(lang[is_nav]))
            },
        }
        for label in APP_LABELS:
            accepted = test & is_app & miss & (gated == label)
            section[label] = {
                "correct_with_name": int((accepted & (y_eval == label) & (named == expected)).sum()),
                "wrong_with_name": int(
                    (accepted & has_name & ((y_eval != label) | (named != expected))).sum()
                ),
                "unresolved": int((accepted & ~has_name).sum()),
            }
        report[name] = section

        if name == "twelve":
            for i in np.flatnonzero(test):
                dataset = "scroll" if is_scroll[i] else "apps" if is_app[i] else "navigation"
                details.append(
                    {
                        **rows[i],
                        "dataset": dataset,
                        "label_twelve": str(y_twelve[i]),
                        "relabeled": bool(relabeled[i]),
                        "nav_new_wording": bool(nav_new_wording[i]),
                        "app_new_wording": bool(app_new_wording[i]),
                        "rule": str(rules[i]),
                        "raw": str(pred[i]),
                        "score": float(confidence[i]),
                        "filtered": str(gated[i]),
                        "literal_name": named[i],
                    }
                )

    (OUT / "nav-test.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in details)
    )
    result = json.dumps(report, indent=2)
    (OUT / "nav-results.json").write_text(result + "\n")
    print(result)


if __name__ == "__main__":
    with threadpool_limits(limits=1, user_api="blas"):
        main()

"""Benchmark the fifteen-class classifier on the held-out test part. Never fits or executes.

Every test row counts, including the ones the app's rules already handle: nothing here is filtered
to "rule misses", so the counts are not comparable with the tables in docs/research. Each arm has
its own cutoff, chosen on validation rows of all sources by the same 2% rule.
"""

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "limits"))

import numpy as np
from fifteen.common import CLASSES, LANGUAGES, LIMITS, NEW, RUN
from fifteen.entry import passes, predict
from fifteen.fit15 import cutoff_for
from fifteen.sites import site_target
from guarded.rules import veto_reason
from thresholds import ACTIONS

SEEDS = (1, 2, 3)
ARMS = {
    "fifteen": {**{f"seed{s}": f"tuned-{s}" for s in SEEDS}, "int8": "int8"},
    "limits": {
        **{f"seed{s}": f"minilm-tuned-expanded-{s}" for s in SEEDS},
        "int8": "onnx-tuned-int8",
    },
}


def arm(rows, path):
    saved = np.load(path)
    prob, classes = saved["prob"], saved["classes"]
    pred, score = classes[prob.argmax(1)], prob.max(1)
    cutoff = cutoff_for(rows, classes, prob)
    taken = np.array(
        [s > cutoff and passes(r["text"], str(p)) for r, p, s in zip(rows, pred, score)]
    )
    return {"pred": pred, "score": score, "cutoff": cutoff, "taken": taken}


def count(a, y, mask):
    right = a["pred"] == y
    return {
        "n": int(mask.sum()),
        "correct": int((mask & a["taken"] & right).sum()),
        "wrong": int((mask & a["taken"] & ~right).sum()),
        "raw": round(float(right[mask].mean()), 3) if mask.any() else None,
    }


def table(title, arms, y, groups):
    print(f"\n{title}: correct / wrong accepts, raw accuracy")
    print("".ljust(16), "n".rjust(4), *(n.rjust(18) for n in arms))
    result = {}
    for name, mask in groups.items():
        cells = {n: count(a, y, mask) for n, a in arms.items()}
        result[name] = cells
        print(
            name.ljust(16),
            str(int(mask.sum())).rjust(4),
            *(f"{c['correct']}/{c['wrong']} {c['raw']:.1%}".rjust(18) for c in cells.values()),
        )
    return result


def wrong_accepts(rows, a, y, mask):
    return [
        {
            "text": rows[i]["text"],
            "expected": str(y[i]),
            "accepted": str(a["pred"][i]),
            "score": round(float(a["score"][i]), 4),
            "site": site_target(rows[i]["text"]) if a["pred"][i] == "open_site" else None,
        }
        for i in np.flatnonzero(mask & a["taken"] & (a["pred"] != y))
    ]


def main():
    rows = json.loads((RUN / "rows.json").read_text())
    before = json.loads((LIMITS / "rows.json").read_text())
    assert [r["text"] for r in before] == [r["text"] for r in rows[: len(before)]]
    y = np.array([r["label"] for r in rows])
    part = np.array([r["part"] for r in rows])
    lang = np.array([r["language"] for r in rows])
    source = np.array([r["source"] for r in rows])
    excluded = np.array([r["excluded"] for r in rows])
    test = (part == "test") & ~excluded
    old = test & (source != "fifteen")
    fresh = part == "fresh"

    new = {n: arm(rows, RUN / f"{f}.npz") for n, f in ARMS["fifteen"].items()}
    saved_cutoff = json.loads((RUN / "cutoff.json").read_text())["cutoff"]
    assert new["int8"]["cutoff"] == saved_cutoff
    then = {n: arm(before, LIMITS / f"{f}.npz") for n, f in ARMS["limits"].items()}
    # Pad the earlier arms to this row list; only earlier rows are ever scored with them.
    for a in then.values():
        for field, empty in (("pred", "defer"), ("score", 0.0), ("taken", False)):
            tail = np.full(len(rows) - len(before), empty, dtype=a[field].dtype)
            a[field] = np.concatenate([a[field], tail])

    report = {
        "cutoffs": {n: a["cutoff"] for n, a in new.items()},
        "limits_cutoffs": {n: a["cutoff"] for n, a in then.items()},
        "speed": json.loads((RUN / "speed.json").read_text()),
    }
    print(json.dumps(report))
    print("test rows", int(test.sum()), "earlier", int(old.sum()), "new", int((test & ~old).sum()))
    print("All test rows count, including those the app's rules would handle.")

    report["class"] = table(
        "All test rows by class",
        new,
        y,
        {c: test & (y == c) for c in CLASSES} | {"total": test},
    )
    report["language"] = table(
        "All test rows by language",
        new,
        y,
        {code: test & (lang == code) for code in LANGUAGES},
    )
    is_new = np.isin(y, NEW)
    report["new_classes"] = table(
        "New classes only, by language",
        new,
        y,
        {code: test & is_new & (lang == code) for code in LANGUAGES} | {"all new": test & is_new},
    )
    report["new_rows"] = table(
        "Only the newly written test rows",
        new,
        y,
        {
            "new-class": test & ~old & is_new,
            "hard defer": test & ~old & ~is_new,
        },
    )
    print("\nAccepted as a new class, correct / wrong, from any test row")
    for c in NEW:
        cells = {
            n: (
                int((test & a["taken"] & (a["pred"] == c) & (y == c)).sum()),
                int((test & a["taken"] & (a["pred"] == c) & (y != c)).sum()),
            )
            for n, a in new.items()
        }
        print(c.ljust(16), *(f"{n} {r}/{w}" for n, (r, w) in cells.items()))

    print("\n=== Eleven earlier Actions, same earlier test rows: limits/ (12 classes) against this")
    for n in ARMS["fifteen"]:
        a, b = then[n], new[n]
        report.setdefault("earlier", {})[n] = {
            "limits": count(a, y, old),
            "fifteen": count(b, y, old),
            "lost": int(
                (old & a["taken"] & (a["pred"] == y) & ~(b["taken"] & (b["pred"] == y))).sum()
            ),
            "gained": int(
                (old & b["taken"] & (b["pred"] == y) & ~(a["taken"] & (a["pred"] == y))).sum()
            ),
        }
        print(n, report["earlier"][n])
    report["earlier_class"] = table(
        "Earlier test rows by class, INT8",
        {"limits int8": then["int8"], "fifteen int8": new["int8"]},
        y,
        {c: old & (y == c) for c in ("defer", *ACTIONS)} | {"total": old},
    )
    report["earlier_language"] = table(
        "Earlier test rows by language, INT8",
        {"limits int8": then["int8"], "fifteen int8": new["int8"]},
        y,
        {code: old & (lang == code) for code in LANGUAGES},
    )
    report["fresh"] = table(
        "limits/fresh.tsv (220 earlier-written rows, no new-class rows)",
        {
            **{f"limits {n}": then[n] for n in ("seed1", "int8")},
            **{f"fifteen {n}": new[n] for n in new},
        },
        y,
        {"total": fresh},
    )

    print("\n=== Wrong accepts")
    for name, mask in (("test", test), ("fresh", fresh)):
        report[f"wrong_{name}"] = {n: wrong_accepts(rows, a, y, mask) for n, a in new.items()}
        report[f"wrong_{name}_limits_int8"] = wrong_accepts(rows, then["int8"], y, mask)
        for n, wrong in report[f"wrong_{name}"].items():
            print(f"\n{n}, {name}: {len(wrong)}")
            for w in wrong:
                print("  ", json.dumps(w, ensure_ascii=False))

    a = new["int8"]
    print("\n=== New-class test rows, INT8: where correct ones are lost")
    for c in NEW:
        m = test & (y == c)
        right = a["pred"] == y
        sure = a["score"] > a["cutoff"]
        print(
            c,
            "n",
            int(m.sum()),
            "raw right",
            int((m & right).sum()),
            "below cutoff",
            int((m & right & ~sure).sum()),
            "stopped by target check",
            int((m & right & sure & ~a["taken"]).sum()),
        )
    vetoed = [
        (rows[i]["text"], str(a["pred"][i]), bool(a["pred"][i] == y[i]))
        for i in np.flatnonzero(test & a["taken"] & np.isin(a["pred"], NEW))
        if veto_reason(rows[i]["text"], str(a["pred"][i]))
    ]
    print("general vetoes, not applied to the new classes, would have stopped:", vetoed)

    trained = {
        site_target(r["text"])
        for r in rows
        if r["label"] == "open_site" and r["part"] in ("train", "added")
    }
    sites = np.flatnonzero(test & (y == "open_site"))
    print("\n=== open_site test rows: resolved site (* not in any training Request)")
    unseen = Counter()
    for i in sites:
        domain = site_target(rows[i]["text"])
        ok = bool(a["taken"][i] and a["pred"][i] == "open_site")
        if domain and domain not in trained:
            unseen[ok] += 1
        print(
            "  ",
            "accepted" if ok else "defer   ",
            f"{a['pred'][i]} {a['score'][i]:.4f}",
            rows[i]["text"],
            "->",
            domain,
            "" if domain in trained else "*",
        )
    print("unseen sites: accepted", unseen[True], "not", unseen[False])

    # The module other code calls must agree with the scoring above.
    where = np.flatnonzero(test)
    got = predict([rows[i]["text"] for i in where])
    want = np.where(a["taken"], a["pred"], "defer")[where].tolist()
    assert [g["label"] for g in got] == want
    (RUN / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()

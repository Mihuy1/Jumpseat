"""Score the saved arms with the unchanged safeguards. Never fits or executes an Action."""

import json
import re
import sys

import numpy as np
from app_intents import target
from guarded.rules import veto_reason
from nav_intents import native_with_nav
from thresholds import POLICIES, cutoffs
from train import OUT

RUN = OUT / "limits"


def load_rows():
    rows = json.loads((RUN / "rows.json").read_text())
    return rows, {
        "y": np.array([r["label"] for r in rows]),
        "family": np.array([r["family"] for r in rows]),
        "lang": np.array([r["language"] for r in rows]),
        "part": np.array([r["part"] for r in rows]),
        "miss": np.array(
            [
                r["part"] in ("validation", "test", "fresh")
                and native_with_nav(r["text"])[0] == "defer"
                and not r["excluded"]
                and not r["repeat"]
                for r in rows
            ]
        ),
    }


def allowed(rows, pred, miss):
    """The app-name check and the deterministic vetoes."""
    return np.array(
        [
            bool(
                m
                and p != "defer"
                and (p not in ("open_app", "close_app") or target(r["text"]))
                and veto_reason(r["text"], p) is None
            )
            for r, p, m in zip(rows, pred, miss)
        ]
    )


def tally(right, taken):
    return int((right & taken).sum()), int((~right & taken).sum())


def best(right, score, use, rate):
    """Most correct accepts one shared cutoff can give with at most this share wrong.

    Chosen on the same rows, so it compares encoders and is not an estimate of live results.
    """
    order = np.argsort(-score[use])
    ok = right[use][order]
    wrong = np.cumsum(~ok)
    correct = np.cumsum(ok)
    fine = wrong <= rate * (wrong + correct)
    return int(correct[fine].max(initial=0))


def tolerant(right, score, use, rate=0.02):
    """The lowest shared cutoff that keeps wrong accepts at or under this share of `use`.

    The earlier policies stay above the worst validation mistake, so one overconfident row,
    possibly mislabeled, decides everything.
    """
    order = np.argsort(-score[use])
    ok, s = right[use][order], score[use][order]
    wrong, correct = np.cumsum(~ok), np.cumsum(ok)
    fine = np.flatnonzero(wrong <= rate * (wrong + correct))
    if not len(fine):
        return 1.0
    last = fine[-1]
    return float(s[last] + (s[last + 1] if last + 1 < len(s) else 0)) / 2


def main(verbose):
    rows, d = load_rows()
    valid, test, fresh = (d["miss"] & (d["part"] == p) for p in ("validation", "test", "fresh"))
    held = valid | test
    print(
        "actionable",
        {
            n: int((m & (d["y"] != "defer")).sum())
            for n, m in (("val", valid), ("test", test), ("fresh", fresh))
        },
        "all",
        int(valid.sum()),
        int(test.sum()),
        int(fresh.sum()),
    )
    report = {}
    for path in sorted(RUN.glob("*.npz"), key=lambda p: p.stat().st_mtime):
        saved = np.load(path)
        prob, classes = saved["prob"], saved["classes"]
        pred, score = classes[prob.argmax(1)], prob.max(1)
        right = pred == d["y"]
        ok = allowed(rows, pred, d["miss"])
        data = {**d, "pred": np.where(ok, pred, "defer"), "score": score}
        out = {
            "raw_val_test": round(float(right[held].mean()), 3),
            "raw_fresh": round(float(right[fresh].mean()), 3),
        }
        for r in (0.01, 0.02, 0.05):
            out[f"held@{r:.0%}"] = best(right, score, ok & held, r)
        out["fresh@2%"] = best(right, score, ok & fresh, 0.02)
        for policy in ("shared", "action"):
            cuts = cutoffs(data, valid, *POLICIES[policy])
            taken = ok & (score > np.array([cuts.get(p, 1) for p in pred]))
            out[f"{policy}:test"] = tally(right, taken & test)
            out[f"{policy}:fresh"] = tally(right, taken & fresh)
            if verbose and policy == "shared":
                for i in np.flatnonzero(taken & fresh & ~right):
                    print(
                        "   ",
                        path.stem,
                        rows[i]["text"],
                        "|",
                        d["y"][i],
                        pred[i],
                        round(float(score[i]), 2),
                    )
        taken = ok & (score > tolerant(right, score, ok & valid))
        out["2%:test"] = tally(right, taken & test)
        out["2%:fresh"] = tally(right, taken & fresh)
        if path.stem == "current":
            # The committed safeguards result: cutoffs chosen before the safeguards ran.
            before = {**d, "pred": pred, "score": score}
            cuts = cutoffs(before, valid, *POLICIES["action"])
            taken = ok & (score > np.array([cuts.get(p, 1) for p in pred]))
            print(
                "current, cutoffs before safeguards",
                tally(right, taken & test),
                tally(right, taken & fresh),
            )
        report[path.stem] = out
    names = list(next(iter(report.values())))
    print("arm".ljust(28), *(n.rjust(12) for n in names))
    for arm, out in report.items():
        print(
            arm.ljust(28),
            *(re.sub(r"[() ]", "", str(v)).replace(",", "/").rjust(12) for v in out.values()),
        )
    (RUN / "report.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main("-v" in sys.argv)

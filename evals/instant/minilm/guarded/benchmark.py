"""Offline benchmark for the frozen 12-class MiniLM guarded arm.

Reuses thresholds.py artifacts without retraining or desktop execution.
Run from the repository root:
  PYTHONPATH=src:evals/instant/minilm:. runs/minilm/venv/bin/python evals/instant/minilm/guarded/benchmark.py
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

import numpy as np
import thresholds
from threadpoolctl import threadpool_limits
from train import OUT

try:
    from evals.instant.minilm.guarded.entry import predict
    from evals.instant.minilm.guarded.rules import veto_reason
except ImportError:
    from guarded.entry import predict
    from guarded.rules import veto_reason

GUARDED_OUT = OUT / "guarded"
LANGUAGES = ("en", "fi", "sv", "fi-en", "sv-en")


def _counts(data: dict[str, Any], accepted: np.ndarray) -> dict[str, int]:
    return thresholds.counts(data, accepted)


def _slice_summary(
    data: dict[str, Any],
    mask: np.ndarray,
    shared_guard: np.ndarray,
    action_raw: np.ndarray,
    action_guard: np.ndarray,
    guarded: np.ndarray,
) -> dict[str, Any]:
    right = data["pred"] == data["y"]
    return {
        "n": int(mask.sum()),
        "eligible": int((mask & (data["y"] != "defer")).sum()),
        "shared_with_name_guard": _counts(data, mask & shared_guard),
        "action_unguarded": _counts(data, mask & action_raw),
        "action_with_name_guard": _counts(data, mask & action_guard),
        "guarded": _counts(data, mask & guarded),
        "gained_vs_shared_guard": int((mask & guarded & ~shared_guard & right).sum()),
        "lost_vs_shared_guard": int((mask & shared_guard & ~guarded & right).sum()),
        "lost_vs_action_guard": int((mask & action_guard & ~guarded & right).sum()),
        "errors_removed_vs_action_guard": int((mask & action_guard & ~guarded & ~right).sum()),
        "remaining_errors": int((mask & guarded & ~right).sum()),
    }


def _detail_rows(
    data: dict[str, Any],
    indices: np.ndarray,
    reasons: list[str | None],
    relabeled_mask: np.ndarray,
) -> list[dict[str, Any]]:
    rows = []
    for i in indices:
        slice_name = "relabeled" if relabeled_mask[i] else str(data["source"][i])
        rows.append(
            {
                "text": data["rows"][i]["text"],
                "expected": str(data["y"][i]),
                "predicted": str(data["pred"][i]),
                "score": float(data["score"][i]),
                "name": None if data["named"][i] is None else str(data["named"][i]),
                "slice": slice_name,
                "language": str(data["rows"][i]["language"]),
                "family": str(data["family"][i]),
                "veto_reason": reasons[i],
            }
        )
    return rows


def _reason_breakdown(
    indices_lost: np.ndarray,
    indices_removed: np.ndarray,
    reasons: list[str | None],
) -> dict[str, dict[str, int]]:
    lost_counts = Counter(reasons[i] for i in indices_lost if reasons[i] is not None)
    removed_counts = Counter(reasons[i] for i in indices_removed if reasons[i] is not None)
    all_reasons = sorted(set(lost_counts) | set(removed_counts))
    return {
        reason: {
            "lost_correct": int(lost_counts.get(reason, 0)),
            "removed_wrong": int(removed_counts.get(reason, 0)),
            "total": int(lost_counts.get(reason, 0) + removed_counts.get(reason, 0)),
        }
        for reason in all_reasons
    }


def _verify_parity(
    data: dict[str, Any],
    saved_test: list[dict[str, Any]],
    saved_thresholds: dict[str, Any],
    test_idx: np.ndarray,
    shared_cuts: dict[str, float],
    action_cuts: dict[str, float],
    slices: dict[str, np.ndarray],
    overall: np.ndarray,
    shared_guard: np.ndarray,
    action_raw: np.ndarray,
    action_guard: np.ndarray,
) -> None:
    assert [r["text"] for r in saved_test] == [data["rows"][i]["text"] for i in test_idx]
    assert [r["raw"] for r in saved_test] == data["pred"][test_idx].tolist()
    assert [r["label_twelve"] for r in saved_test] == data["y"][test_idx].tolist()
    assert np.allclose([r["score"] for r in saved_test], data["score"][test_idx], atol=1e-9)

    for action in thresholds.ACTIONS:
        assert np.isclose(
            shared_cuts[action], saved_thresholds["validation"]["shared"]["cutoffs"][action]
        )
        assert np.isclose(
            action_cuts[action], saved_thresholds["validation"]["action"]["cutoffs"][action]
        )

    assert int(overall.sum()) == 728
    assert int((overall & (data["y"] != "defer")).sum()) == 488

    for policy_name, raw_acc, guard_acc in (
        ("shared", thresholds.accept(data, shared_cuts), shared_guard),
        ("action", action_raw, action_guard),
    ):
        expected_slices = saved_thresholds["test"][policy_name]["slices"]
        for name, mask in slices.items():
            got = {
                "n": int(mask.sum()),
                "eligible": int((mask & (data["y"] != "defer")).sum()),
                **_counts(data, mask & raw_acc),
                "with_name_guard": _counts(data, mask & guard_acc),
            }
            assert got == expected_slices[name], f"{policy_name} slice {name}: {got} != {expected_slices[name]}"

        expected_actions = saved_thresholds["test"][policy_name]["actions"]
        in_test_all = data["miss"] & (data["part"] == "test")
        for action in thresholds.ACTIONS:
            got_action = {
                **_counts(data, in_test_all & raw_acc & (data["pred"] == action)),
                "with_name_guard": _counts(data, in_test_all & guard_acc & (data["pred"] == action)),
            }
            assert got_action == expected_actions[action], (
                f"{policy_name} action {action}: {got_action} != {expected_actions[action]}"
            )

    assert _counts(data, overall & shared_guard) == {"correct": 91, "wrong": 0}
    assert _counts(data, overall & action_guard) == {"correct": 199, "wrong": 7}


def _evaluate_validation(
    data: dict[str, Any],
    valid: np.ndarray,
    has_name: np.ndarray,
    reasons: list[str | None],
    not_vetoed: np.ndarray,
    action_cuts: dict[str, float],
    relabeled_mask: np.ndarray,
) -> dict[str, Any]:
    right = data["pred"] == data["y"]
    fitted_raw = valid & thresholds.accept(data, action_cuts)
    fitted_guard = fitted_raw & has_name
    fitted_guarded = fitted_guard & not_vetoed

    held_raw = thresholds.held_out(data, valid, thresholds.POLICIES["action"])
    held_guard = held_raw & has_name
    held_guarded = held_guard & not_vetoed

    fitted_lost = np.flatnonzero(fitted_guard & ~not_vetoed & right)
    fitted_removed = np.flatnonzero(fitted_guard & ~not_vetoed & ~right)
    held_lost = np.flatnonzero(held_guard & ~not_vetoed & right)
    held_removed = np.flatnonzero(held_guard & ~not_vetoed & ~right)
    held_remaining_wrong = np.flatnonzero(held_guarded & ~right)

    return {
        "n": int(valid.sum()),
        "eligible": int((valid & (data["y"] != "defer")).sum()),
        "action_unguarded": {
            "fitted": _counts(data, fitted_raw),
            "fitted_with_name_guard": _counts(data, fitted_guard),
            "held_out": _counts(data, held_raw),
            "held_out_with_name_guard": _counts(data, held_guard),
        },
        "action_guarded": {
            "fitted": _counts(data, fitted_raw & not_vetoed),
            "fitted_with_name_guard": _counts(data, fitted_guarded),
            "held_out": _counts(data, held_raw & not_vetoed),
            "held_out_with_name_guard": _counts(data, held_guarded),
        },
        "vetoed_on_fitted_with_name_guard": {
            "lost_correct": int(len(fitted_lost)),
            "removed_wrong": int(len(fitted_removed)),
            "by_reason": _reason_breakdown(fitted_lost, fitted_removed, reasons),
        },
        "vetoed_on_held_out_with_name_guard": {
            "lost_correct": int(len(held_lost)),
            "removed_wrong": int(len(held_removed)),
            "by_reason": _reason_breakdown(held_lost, held_removed, reasons),
        },
        "held_out_remaining_wrong": _detail_rows(data, held_remaining_wrong, reasons, relabeled_mask),
    }


def main() -> None:
    GUARDED_OUT.mkdir(parents=True, exist_ok=True)
    data = thresholds.dataset()
    data["family"] = np.array(
        [f"{source}/{row['family']}" for source, row in zip(data["source"], data["rows"])]
    )

    saved_test = [json.loads(line) for line in (OUT / "nav-test.jsonl").read_text().splitlines()]
    saved_thresholds = json.loads((OUT / "thresholds.json").read_text())

    valid = data["miss"] & (data["part"] == "validation")
    test_idx = np.flatnonzero(data["part"] == "test")

    def _flag(field: str) -> np.ndarray:
        result = np.zeros(len(data["y"]), dtype=bool)
        result[test_idx] = [bool(row[field]) for row in saved_test]
        return result

    relabeled = _flag("relabeled")
    app_new_wording = _flag("app_new_wording")
    nav_new_wording = _flag("nav_new_wording")

    in_test_all = data["miss"] & (data["part"] == "test")
    slices = {
        "scroll": in_test_all & (data["source"] == "scroll") & ~relabeled,
        "apps": in_test_all & (data["source"] == "apps"),
        "navigation": in_test_all & (data["source"] == "navigation"),
        "relabeled": in_test_all & relabeled,
        "apps_new_wording": in_test_all & app_new_wording,
        "navigation_new_wording": in_test_all & nav_new_wording,
    }
    overall = slices["scroll"] | slices["apps"] | slices["navigation"]

    shared_cuts = thresholds.cutoffs(data, valid, *thresholds.POLICIES["shared"])
    action_cuts = thresholds.cutoffs(data, valid, *thresholds.POLICIES["action"])

    has_name = thresholds.guard(data)
    non_defer = data["pred"] != "defer"
    shared_raw = non_defer & thresholds.accept(data, shared_cuts)
    shared_guard = shared_raw & has_name
    action_raw = non_defer & thresholds.accept(data, action_cuts)
    action_guard = action_raw & has_name

    _verify_parity(
        data,
        saved_test,
        saved_thresholds,
        test_idx,
        shared_cuts,
        action_cuts,
        slices,
        overall,
        shared_guard,
        action_raw,
        action_guard,
    )

    reasons: list[str | None] = [
        veto_reason(row["text"], str(pred)) if pred != "defer" else None
        for row, pred in zip(data["rows"], data["pred"])
    ]
    not_vetoed = np.array([reason is None for reason in reasons], dtype=bool)
    guarded = action_guard & not_vetoed
    right = data["pred"] == data["y"]

    validation_report = _evaluate_validation(
        data, valid, has_name, reasons, not_vetoed, action_cuts, relabeled
    )

    # End-to-end entry.predict parity across all test rule misses (including relabeled).
    assert predict([]) == []
    check_indices = np.flatnonzero(in_test_all)
    check_texts = [data["rows"][i]["text"] for i in check_indices]
    entry_preds = predict(check_texts)
    expected_preds = [str(data["pred"][i]) if guarded[i] else "defer" for i in check_indices]
    mismatches = [
        {
            "text": check_texts[k],
            "expected": expected_preds[k],
            "entry": entry_preds[k],
        }
        for k in range(len(check_indices))
        if entry_preds[k] != expected_preds[k]
    ]
    assert not mismatches, f"entry.predict mismatch ({len(mismatches)}): {mismatches[:5]}"
    entry_pred_by_idx = {int(idx): pred for idx, pred in zip(check_indices, entry_preds)}

    langs = np.array([str(row["language"]) for row in data["rows"]])
    lost_idx = np.flatnonzero(overall & action_guard & ~guarded & right)
    removed_idx = np.flatnonzero(overall & action_guard & ~guarded & ~right)
    remaining_wrong_idx = np.flatnonzero(overall & guarded & ~right)
    relabeled_idx = np.flatnonzero(slices["relabeled"])

    slice_order = (
        "scroll",
        "apps",
        "apps_new_wording",
        "navigation",
        "navigation_new_wording",
        "relabeled",
    )

    report = {
        "baseline": {
            "shared_cutoff": float(shared_cuts["back"]),
            "action_cutoffs": {k: float(v) for k, v in action_cuts.items()},
            "shared_with_name_guard_test_total": {
                "n": int(overall.sum()),
                "eligible": int((overall & (data["y"] != "defer")).sum()),
                **_counts(data, overall & shared_guard),
            },
            "action_with_name_guard_test_total": {
                "n": int(overall.sum()),
                "eligible": int((overall & (data["y"] != "defer")).sum()),
                **_counts(data, overall & action_guard),
            },
            "parity_verified": True,
        },
        "validation": validation_report,
        "test": {
            "overall": _slice_summary(data, overall, shared_guard, action_raw, action_guard, guarded),
            "slices": {
                name: _slice_summary(
                    data, slices[name], shared_guard, action_raw, action_guard, guarded
                )
                for name in slice_order
            },
            "actions": {
                action: {
                    "shared_with_name_guard": _counts(
                        data, overall & shared_guard & (data["pred"] == action)
                    ),
                    "action_with_name_guard": _counts(
                        data, overall & action_guard & (data["pred"] == action)
                    ),
                    "guarded": _counts(data, overall & guarded & (data["pred"] == action)),
                    "gained_vs_shared_guard": int(
                        (overall & guarded & ~shared_guard & right & (data["pred"] == action)).sum()
                    ),
                    "lost_vs_action_guard": int(
                        (overall & action_guard & ~guarded & right & (data["pred"] == action)).sum()
                    ),
                    "errors_removed_vs_action_guard": int(
                        (overall & action_guard & ~guarded & ~right & (data["pred"] == action)).sum()
                    ),
                }
                for action in thresholds.ACTIONS
            },
            "languages": {
                lang: _slice_summary(
                    data,
                    overall & (langs == lang),
                    shared_guard,
                    action_raw,
                    action_guard,
                    guarded,
                )
                for lang in LANGUAGES
            },
            "veto_reasons": _reason_breakdown(lost_idx, removed_idx, reasons),
            "vetoed_correct": _detail_rows(data, lost_idx, reasons, relabeled),
            "vetoed_wrong": _detail_rows(data, removed_idx, reasons, relabeled),
            "remaining_wrong": _detail_rows(data, remaining_wrong_idx, reasons, relabeled),
            "relabeled_detail": _detail_rows(data, relabeled_idx, reasons, relabeled),
        },
        "entry_parity": {
            "checked": int(len(check_indices)),
            "matched": int(len(check_indices) - len(mismatches)),
            "exact_match": len(mismatches) == 0,
        },
    }

    (GUARDED_OUT / "report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    )

    pred_lines = []
    for i in check_indices:
        pred_lines.append(
            json.dumps(
                {
                    "text": data["rows"][i]["text"],
                    "language": str(data["rows"][i]["language"]),
                    "family": str(data["family"][i]),
                    "category": str(data["rows"][i]["category"]),
                    "source": str(data["source"][i]),
                    "relabeled": bool(relabeled[i]),
                    "app_new_wording": bool(app_new_wording[i]),
                    "nav_new_wording": bool(nav_new_wording[i]),
                    "expected": str(data["y"][i]),
                    "raw": str(data["pred"][i]),
                    "score": float(data["score"][i]),
                    "name": None if data["named"][i] is None else str(data["named"][i]),
                    "shared_guard_pred": str(data["pred"][i]) if shared_guard[i] else "defer",
                    "action_guard_pred": str(data["pred"][i]) if action_guard[i] else "defer",
                    "guarded_pred": str(data["pred"][i]) if guarded[i] else "defer",
                    "entry_pred": entry_pred_by_idx[int(i)],
                    "veto_reason": reasons[i],
                },
                ensure_ascii=False,
            )
        )
    (GUARDED_OUT / "test-predictions.jsonl").write_text("\n".join(pred_lines) + "\n")

    summary = {
        "validation_fitted_with_name_guard": {
            "unguarded": validation_report["action_unguarded"]["fitted_with_name_guard"],
            "guarded": validation_report["action_guarded"]["fitted_with_name_guard"],
        },
        "validation_held_out_with_name_guard": {
            "unguarded": validation_report["action_unguarded"]["held_out_with_name_guard"],
            "guarded": validation_report["action_guarded"]["held_out_with_name_guard"],
        },
        "test_overall": report["test"]["overall"],
        "entry_parity": report["entry_parity"],
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    with threadpool_limits(limits=1, user_api="blas"):
        main()

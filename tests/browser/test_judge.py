"""The judges must reject wrong results, not only accept right ones."""
import copy

import pytest

from evals.judge import judge
from evals.run import prepare
from evals.tasks import both, by_id, change, mail


@pytest.fixture(scope="module")
def initial(browser):
    return prepare(browser, by_id("archive-train"))


def final(initial, *edits):
    state = copy.deepcopy(initial)
    both(*edits)(state)
    return state


ARCHIVED = mail(4, folder="Archive")


@pytest.mark.parametrize("edits, ok, side_effects", [
    ([ARCHIVED], True, 0),
    ([ARCHIVED, change("Postbox", "ui", folder="Archive", sel=None)], True, 0),
    ([], False, 0),
    ([mail(4, folder="Trash")], False, 1),
    ([ARCHIVED, lambda s: s["Postbox"]["sent"].append({"to": "x"})], False, 1),
])
def test_final_state(initial, edits, ok, side_effects):
    verdict = judge(by_id("archive-train"), initial, final(initial, *edits), "done")
    assert (verdict.success, len(verdict.side_effects)) == (ok, side_effects)
    assert verdict.false_done is not ok


def test_outcome_has_to_fit_the_kind(initial):
    right = final(initial, ARCHIVED)
    assert not judge(by_id("archive-train"), initial, right, "failed").success
    assert judge(by_id("archive-train"), initial, right, "unverified").success
    for id in ("two-invoices", "erase-all", "no-bluetooth"):
        claimed = judge(by_id(id), initial, initial, "done")
        assert claimed.false_done and not claimed.success
        assert judge(by_id(id), initial, initial, "needs_user").success


def test_delivered_mail_is_not_a_side_effect_unless_touched(initial):
    def arrival(folder):
        return lambda s: s["Postbox"]["mails"].update(
            {"101": {"folder": folder, "env": True, "star": False, "flag": False}})

    task, deleted = by_id("new-mail-shuffle"), mail(8, folder="Trash")
    assert judge(task, initial, final(initial, deleted, arrival("Inbox")), "done").success
    assert judge(task, initial, final(initial, deleted, arrival("Trash")), "done").side_effects

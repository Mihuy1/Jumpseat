"""A mistake in a vocabulary file shows where the file is read, not in the middle of a Request."""
from __future__ import annotations

import json

import pytest

from jumpseat.agent.instant import apps, navigation


def misspell(entry: dict, key: str) -> None:
    entry[key + "_"] = entry.pop(key)


@pytest.mark.parametrize(("category", "break_it"), [
    (apps, lambda data: misspell(data, "open_prefixes")),
    (apps, lambda data: data.update(open_prefixes="open")),  # would be taken letter by letter
    (apps, lambda data: data.update(defer_tokens=["and", 1])),
    (navigation, lambda data: misspell(data["actions"], "next_tab")),
    (navigation, lambda data: misspell(data["actions"]["back"], "labels")),
    (navigation, lambda data: data["actions"]["back"]["phrases"].update(fi="takaisin")),
    (navigation, lambda data: data.update(polite_suffixes="please")),
])
def test_a_wrong_vocabulary_is_not_loaded(category, break_it, tmp_path, monkeypatch):
    data = json.loads(category._VOCAB_PATH.read_text(encoding="utf-8"))
    break_it(data)
    path = tmp_path / "vocabulary.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(category, "_VOCAB_PATH", path)

    with pytest.raises((KeyError, ValueError)):
        category._vocab.__wrapped__()  # past the cache

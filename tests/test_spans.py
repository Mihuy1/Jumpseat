import pytest

from openskydive.spans import best, find


def said(texts, words):
    return [["".join(texts[i][a:b]) for i, a, b in hit.parts] for hit in best(find(texts, words))]


@pytest.mark.parametrize("texts, words, found", [
    (["Fluency in ", "Finnish", " and English."], "in Finnish and", [["in ", "Finnish", " and"]]),
    (["The pay", "", "Week 3: Call — ask."], "the pay week 3: call", [["The pay", "Week 3: Call"]]),
    (["We maintain an AI team"], "AI", [["AI"]]),  # not the "ai" in "maintain"
    (["139 €", "39 €"], "39 €", [["39 €"]]),
    (["We bake daily"], "AI", [["ai"]]),  # a part of a word, when there is nothing else
    (["It’s your motivation – and strengths"], "It's your motivation - and strengths", [["It’s your motivation – and strengths"]]),
    (["139 €"], "39 $", []),  # too little is left without the punctuation
    (["Straße 5"], "STRASSE", [["Straße"]]),
    (["One loaf.", "Two loaves.", "Three."], "One loaf. … Three", [["One loaf.", "Two loaves.", "Three"]]),
    (["a"], "…", []),
])
def test_words_are_found_over_several_texts(texts, words, found):
    assert said(texts, words) == found

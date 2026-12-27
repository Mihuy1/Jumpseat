import sys
import threading
from types import SimpleNamespace

import pytest

from jumpseat.voice import languages
from jumpseat.voice.catalog import (
    DEFAULT_SPEECH_MODEL,
    LOCAL_SPEECH_MODELS,
    HardwareFit,
    local_speech_model,
    rank_local_speech_models,
    speech_model_fit,
)
from jumpseat.voice.languages import language_code, normalize_languages


def test_catalog_entries_are_complete_and_pin_one_quantization_each():
    heavy = {"cohere-transcribe-2.0", "qwen3-asr-1.7b"}
    assert {model.id: len(model.languages) for model in LOCAL_SPEECH_MODELS} == {
        "parakeet-unified-en-0.6b": 1,
        "parakeet-ultra": 25,
        "cohere-transcribe-2.0-nano": 14,
        "cohere-transcribe-2.0": 14,
        "qwen3-asr-0.6b": 30,
        "qwen3-asr-1.7b": 30,
        "whisper-large-v3-turbo": 100,
        "moonshine-streaming-small": 1,
    }
    for model in LOCAL_SPEECH_MODELS:
        assert model.repo.startswith("handy-computer/")
        assert model.filename.endswith("-Q5_K_M.gguf" if model.id in heavy else "-Q8_0.gguf")
        assert all(language_code(code) == code for code in model.languages)
        assert model.ram_gb > model.download_bytes / 1e9
        assert 1 <= model.speed <= 5 and 1 <= model.accuracy <= 5
    assert local_speech_model(DEFAULT_SPEECH_MODEL).languages == {"en"}


@pytest.mark.parametrize(
    "languages, expected",
    [
        (("en",), "parakeet-unified-en-0.6b"),
        (("en", "fi", "cs"), "parakeet-ultra"),
        (("en", "fi", "cs", "zul"), "parakeet-ultra"),
    ],
)
def test_ranking_prefers_value_among_models_with_best_coverage(languages, expected):
    ranked = rank_local_speech_models(languages)
    assert ranked[0].id == expected
    assert set(ranked) == set(LOCAL_SPEECH_MODELS)
    overlap = [len(set(languages) & model.languages) for model in ranked]
    assert overlap == sorted(overlap, reverse=True)


@pytest.mark.parametrize("hardware", [{"available_memory_gb": 0.9}, {"available_disk_gb": 0.5}])
def test_ranking_demotes_tight_models_without_excluding_them(hardware):
    ranked = rank_local_speech_models(("en",), **hardware)
    assert ranked[0].id == "moonshine-streaming-small"
    assert len(ranked) == 8


def test_a_cached_model_needs_no_download_space():
    ranked = rank_local_speech_models(
        ("en",), available_disk_gb=0.1, cached_ids={DEFAULT_SPEECH_MODEL}
    )
    assert ranked[0].id == DEFAULT_SPEECH_MODEL


def test_language_tags_normalize_to_distinct_iso_base_codes_in_preference_order():
    assert normalize_languages(("en-GB", "eng", "fi_FI", "yue-Hant-HK", "invalid")) == (
        "en", "fi", "yue",
    )


def test_tight_fit_loses_to_a_model_with_more_headroom_but_less_value():
    default = local_speech_model(DEFAULT_SPEECH_MODEL)
    assert speech_model_fit(default, 1.1, 0.1, cached=True) == (HardwareFit.TIGHT, HardwareFit.FITS)
    assert rank_local_speech_models(("en",), available_memory_gb=1.05)[0].id == (
        "moonshine-streaming-small"
    )
    assert rank_local_speech_models(("fi",), available_memory_gb=0.5)[0].id == "parakeet-ultra"


def test_ranking_counts_download_size_against_slightly_higher_ratings():
    ids = [model.id for model in rank_local_speech_models(("en",))]
    assert ids.index("moonshine-streaming-small") < ids.index("cohere-transcribe-2.0")


def test_whisper_gets_the_former_javanese_code_its_tokenizer_still_uses():
    assert local_speech_model("whisper-large-v3-turbo").language_hint(("jv",)) == "jw"


@pytest.mark.parametrize("on_main_thread", [True, False])
def test_mac_languages_include_keyboards_only_where_macos_allows_reading_them(
    on_main_thread, monkeypatch,
):
    # Text Input Services crashes the process when asked from another thread.
    read = []

    def keyboards():
        assert threading.current_thread() is threading.main_thread()
        read.append(True)
        return ("fi", "en")

    locale = SimpleNamespace(preferredLanguages=lambda: ["en-GB", "sv-SE"])
    monkeypatch.setitem(sys.modules, "Foundation", SimpleNamespace(NSLocale=locale))
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(languages, "_keyboard_languages", keyboards)
    found = []
    if on_main_thread:
        found.append(languages.infer_languages())
    else:
        thread = threading.Thread(target=lambda: found.append(languages.infer_languages()))
        thread.start()
        thread.join()
    assert found == [("en", "sv", "fi") if on_main_thread else ("en", "sv")]
    assert bool(read) == on_main_thread

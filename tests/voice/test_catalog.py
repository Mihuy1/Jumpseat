import pytest

from jumpseat.voice.catalog import (
    DEFAULT_SPEECH_MODEL,
    LOCAL_SPEECH_MODELS,
    local_speech_model,
    rank_local_speech_models,
)
from jumpseat.voice.languages import language_code, normalize_languages


def test_catalog_pins_all_eight_verified_files():
    expected = {
        "parakeet-unified-en-0.6b": ("Q8_0", 1, 731_357_568),
        "parakeet-ultra": ("Q8_0", 25, 740_363_168),
        "cohere-transcribe-2.0-nano": ("Q8_0", 14, 527_797_280),
        "cohere-transcribe-2.0": ("Q5_K_M", 14, 1_660_023_168),
        "qwen3-asr-0.6b": ("Q8_0", 30, 850_423_456),
        "qwen3-asr-1.7b": ("Q5_K_M", 30, 1_517_290_464),
        "whisper-large-v3-turbo": ("Q8_0", 100, 886_381_728),
        "moonshine-streaming-small": ("Q8_0", 1, 198_506_848),
    }
    assert len(LOCAL_SPEECH_MODELS) == len(expected)
    assert {model.id for model in LOCAL_SPEECH_MODELS} == expected.keys()
    for model in LOCAL_SPEECH_MODELS:
        quant, count, size = expected[model.id]
        assert local_speech_model(model.id) is model
        assert model.repo.startswith("handy-computer/")
        assert model.filename.endswith(f"-{quant}.gguf")
        assert len(model.languages) == count
        assert all(language_code(code) == code for code in model.languages)
        assert model.download_bytes == size
        assert model.ram_gb > model.download_bytes / 1e9
        assert 1 <= model.speed <= 5 and 1 <= model.accuracy <= 5
        assert model.name and model.language_summary
    assert local_speech_model(DEFAULT_SPEECH_MODEL).languages == {"en"}
    assert {"yue", "jv"} <= local_speech_model("whisper-large-v3-turbo").languages
    assert {"yue", "fil"} <= local_speech_model("qwen3-asr-1.7b").languages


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
    from jumpseat.voice.catalog import HardwareFit, speech_model_fit

    default = local_speech_model(DEFAULT_SPEECH_MODEL)
    assert speech_model_fit(default, 1.1, 0.1, cached=True) == (
        HardwareFit.TIGHT, HardwareFit.FITS
    )
    assert rank_local_speech_models(("en",), available_memory_gb=1.05)[0].id == (
        "moonshine-streaming-small"
    )
    assert rank_local_speech_models(("fi",), available_memory_gb=0.5)[0].id == (
        "parakeet-ultra"
    )

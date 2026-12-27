from dataclasses import replace

import pytest

from jumpseat import settings


def test_existing_config_defaults_to_local_speech_independent_of_agent_model():
    loaded = settings.parse('use = "cloud"\n[cloud]\nmodel = "some-model"\n')
    assert (loaded.speech.use, loaded.speech.model, loaded.speech.languages) == (
        "local", "parakeet-unified-en-0.6b", None
    )
    assert settings.parse(settings.TEMPLATE).speech == loaded.speech
    assert "\nlanguages =" not in settings.format_toml(loaded)


@pytest.mark.parametrize(
    "use, model, languages",
    [
        ("local", "parakeet-ultra", ("en", "fi")),
        ("local", "whisper-large-v3-turbo", ("yue",)),
        ("local", "parakeet-ultra", ()),
        ("cloud", "gemini-3.5-flash-lite", None),
    ],
)
def test_speech_config_round_trips_through_the_atomic_writer(config, use, model, languages):
    loaded = replace(settings.Settings(), speech=settings.Speech(use, model, languages))
    assert settings.save(loaded) == config
    assert settings.read_existing().speech == loaded.speech
    assert "[speech]" in config.read_text()
    assert not list(config.parent.glob(".config-*.tmp"))


@pytest.mark.parametrize(
    "entry, message",
    [
        ('use = "other"', "must be"),
        ('model = "unknown"', "local Speech model"),
        ('use = "cloud"\nmodel = "with spaces"', "without spaces"),
        ('use = "cloud"', "model"),
        ('languages = "en"', "language"),
        ('languages = ["en", 3]', "language"),
        ('languages = ["en-US"]', "language"),
        ('languages = ["zz"]', "language"),
    ],
)
def test_invalid_speech_settings_have_file_and_line(entry, message):
    with pytest.raises(settings.SettingsError, match=rf"Line [123] of .*{message}"):
        settings.parse(f"[speech]\n{entry}")


def test_invalid_speech_save_preserves_previous_file(config):
    settings.save(settings.Settings())
    original = config.read_bytes()
    with pytest.raises(settings.SettingsError):
        settings.save(replace(settings.Settings(), speech=settings.Speech(model="unknown")))
    assert config.read_bytes() == original

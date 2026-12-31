from pathlib import Path

import pytest

from jumpseat.ui import doctor
from jumpseat.voice import native

COHERE = (
    "handy-computer/cohere-transcribe-2.0-gguf",
    "cohere-transcribe-2.0-Q5_K_M.gguf",
)


@pytest.fixture
def offline_checks(monkeypatch, config):
    monkeypatch.setattr(doctor, "check_permissions", list)
    monkeypatch.setattr(doctor, "available_gb", lambda: 2.0)
    monkeypatch.setattr(doctor, "check_cloud", lambda _: doctor.Check("Model", True, "answers"))
    monkeypatch.setattr(native, "library", lambda: object())
    config.parent.mkdir()
    return config


@pytest.mark.parametrize("check", [doctor.check_all, doctor.check_system])
def test_configured_local_model_drives_speech_and_memory_checks(check, offline_checks, monkeypatch):
    offline_checks.write_text('[speech]\nmodel = "cohere-transcribe-2.0"\n')
    lookups = []

    def cached(files):
        lookups.append(files)
        return Path("silero.gguf") if files == native.VAD else None

    monkeypatch.setattr(native, "cached", cached)
    speech, memory = check()[-2:]
    assert set(lookups) == {COHERE, native.VAD}
    assert speech.name == "Speech model"
    assert not speech.ok and not speech.required
    assert "Cohere Transcribe 2.0" in speech.detail and "not downloaded" in speech.detail
    assert speech.state is doctor.CheckState.NOT_DOWNLOADED and memory.free_gb == 2.0
    assert not memory.ok and "about 2.5 GB needed" in memory.detail

    monkeypatch.setattr(native, "cached", lambda _: Path("cached.gguf"))
    speech = check()[-2]
    assert speech.ok and speech.state is doctor.CheckState.DOWNLOADED


def test_cloud_speech_does_not_check_local_speech_model_weights(offline_checks, monkeypatch):
    offline_checks.write_text('[speech]\nuse = "cloud"\nmodel = "gemini-audio"\n')
    lookups = []

    def cached(files):
        lookups.append(files)
        return Path("silero.gguf")

    monkeypatch.setattr(native, "cached", cached)
    speech, memory = doctor.check_system()[-2:]
    assert lookups == [native.VAD]
    assert speech.ok and "gemini-audio" in speech.detail and "Cloud" in speech.detail
    assert memory.ok and "about 0.1 GB needed" in memory.detail


def test_doctor_checks_gemini_but_system_checks_stay_offline(offline_checks, monkeypatch):
    offline_checks.write_text('[speech]\nuse = "cloud"\nmodel = "gemini-audio"\n')
    probes, lookups = [], []

    def probe(speech):
        probes.append(speech.model)
        return doctor.Check("Speech model connection", False, "Gemini unavailable", required=False)

    def cached(files):
        lookups.append(files)

    monkeypatch.setattr(doctor, "check_cloud_speech", probe)
    monkeypatch.setattr(native, "cached", cached)
    assert not any(c.name == "Speech model connection" for c in doctor.check_system())
    assert probes == []

    checks = doctor.check_all()
    assert probes == ["gemini-audio"]
    assert lookups == [native.VAD, native.VAD]
    assert any("Gemini unavailable" in c.detail for c in checks)
    assert "silence detector not downloaded" in checks[-2].detail
    assert "about 0.1 GB needed" in checks[-1].detail

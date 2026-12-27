import base64
import io
import json
import wave
from functools import partial

import httpx
import numpy as np
import pytest

from jumpseat import cli
from jumpseat.model import key
from jumpseat.settings import Speech
from jumpseat.ui import doctor
from jumpseat.ui.setup_actions import real_setup_actions
from jumpseat.voice import gemini
from jumpseat.voice.audio import RATE, VoiceError
from jumpseat.voice.gemini import GeminiSpeechModel
from jumpseat.voice.vad import PAD, SpeechTrimmer

HOST = "generativelanguage.googleapis.com"
KEY = "saved-gemini-key"
MODEL = "gemini-custom-audio"


def transcript(*parts):
    return {"candidates": [{"content": {"parts": list(parts)}, "finishReason": "STOP"}]}


@pytest.fixture(autouse=True)
def block_real_http(monkeypatch):
    def reject(self, request):
        pytest.fail("Cloud Speech tests must inject an HTTP transport")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", reject)


@pytest.fixture
def saved_key(keychain):
    key.store(HOST, KEY)
    return keychain


@pytest.fixture
def gemini_transport(monkeypatch, saved_key):
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, json=transcript({"text": "Hei maailma."}))

    monkeypatch.setattr(
        gemini, "GeminiSpeechModel", partial(GeminiSpeechModel, transport=httpx.MockTransport(handle)),
    )
    return requests


@pytest.mark.parametrize("main_model", ['use = "local"', '[cloud]\naddress = "https://api.openai.com/v1"'])
def test_listen_uses_saved_gemini_key_and_uploads_only_vad_trimmed_audio(
    main_model, config, monkeypatch, capsys, gemini_transport,
):
    config.parent.mkdir()
    config.write_text(f'{main_model}\n[speech]\nuse = "cloud"\nmodel = "{MODEL}"\nlanguages = ["fi"]\n')
    pcm = np.zeros(3 * RATE, dtype=np.float32)
    pcm[RATE:2 * RATE] = 0.25
    monkeypatch.setattr("jumpseat.voice.audio.read_wav", lambda _: pcm)
    monkeypatch.setattr(SpeechTrimmer, "segments", lambda self, samples: [(RATE, 2 * RATE)])

    assert cli.main(["listen", "recording.wav"]) == 0
    assert capsys.readouterr().out == "Hei maailma.\n"
    [request] = gemini_transport
    assert request.method == "POST"
    assert str(request.url) == f"https://{HOST}/v1beta/models/{MODEL}:generateContent"
    assert request.headers["x-goog-api-key"] == KEY
    assert "authorization" not in request.headers
    instruction, audio = json.loads(request.content)["contents"][0]["parts"]
    assert "ISO 639 code fi." in instruction["text"]
    audio = audio["inlineData"]
    assert audio["mimeType"] == "audio/wav"
    with wave.open(io.BytesIO(base64.b64decode(audio["data"])), "rb") as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (RATE, 1, 2)
        raw = wav.readframes(wav.getnframes())
    np.testing.assert_array_equal(
        np.frombuffer(raw, "<i2"), pcm[RATE - PAD:2 * RATE + PAD] * 32768,
    )


def test_vad_rejected_clips_never_reach_gemini(config, monkeypatch, capsys, gemini_transport):
    config.parent.mkdir()
    config.write_text(f'[speech]\nuse = "cloud"\nmodel = "{MODEL}"\n')
    monkeypatch.setattr("jumpseat.voice.audio.read_wav", lambda _: np.full(RATE, 0.25))
    monkeypatch.setattr(SpeechTrimmer, "segments", lambda self, samples: [])

    assert cli.main(["listen", "recording.wav"]) == 1
    assert "No speech was found" in capsys.readouterr().err
    assert gemini_transport == []


def test_floating_app_uses_the_cloud_speech_model(config, gemini_transport):
    from jumpseat.app import SpokenCommands

    config.parent.mkdir()
    config.write_text(f'use = "local"\n[speech]\nuse = "cloud"\nmodel = "{MODEL}"\n')
    commands = SpokenCommands(("fi",))
    try:
        commands.load()
        assert gemini_transport == []
        assert commands.transcribe(np.zeros(RATE)) == ""
        assert commands.transcribe(np.full(RATE, 0.25)) == "Hei maailma"
    finally:
        commands.close()
    [request] = gemini_transport
    instruction = json.loads(request.content)["contents"][0]["parts"][0]["text"]
    assert "ISO 639 code fi." in instruction


def test_speech_uses_keychain_changes_without_reopening_the_model(saved_key):
    keys = []

    def handle(request):
        keys.append(request.headers["x-goog-api-key"])
        return httpx.Response(200, json=transcript({"text": "Hello"}))

    model = GeminiSpeechModel(Speech("cloud", MODEL), transport=httpx.MockTransport(handle))
    pcm = np.full(RATE, 0.25)
    try:
        assert model.transcribe(pcm) == "Hello"
        key.store(HOST, "replacement-key")
        assert model.transcribe(pcm) == "Hello"
        key.delete(HOST)
        with pytest.raises(VoiceError, match="Gemini API key"):
            model.transcribe(pcm)
        assert keys == [KEY, "replacement-key"]
    finally:
        model.close()


def test_multiple_languages_use_auto_detection_and_thoughts_are_not_returned(saved_key):
    def handle(request):
        instruction = json.loads(request.content)["contents"][0]["parts"][0]["text"]
        assert "Detect the spoken language" in instruction
        assert "ISO 639 code" not in instruction
        return httpx.Response(200, json=transcript(
            {"text": "Reasoning about the answer", "thought": True},
            {"text": " Hei"}, {"text": " maailma! "},
        ))

    speech = Speech("cloud", MODEL, ("fi", "ja"))
    model = GeminiSpeechModel(speech, transport=httpx.MockTransport(handle))
    try:
        assert model.transcribe(np.full(RATE, 0.25)) == "Hei maailma!"
    finally:
        model.close()


@pytest.mark.parametrize("content", [{"role": "model"}, {"parts": []}, {"parts": [{"text": "<noise>"}]}])
def test_a_finished_answer_without_words_means_nobody_spoke(saved_key, content):
    body = {"candidates": [{"content": content, "finishReason": "STOP"}]}
    model = GeminiSpeechModel(Speech("cloud", MODEL), transport=httpx.MockTransport(
        lambda request: httpx.Response(200, json=body)))
    try:
        assert model.transcribe(np.full(RATE, 0.25)) == ""
    finally:
        model.close()


@pytest.mark.parametrize(("status", "body", "message"), [
    (400, {"error": {"details": [{"reason": "API_KEY_INVALID"}]}}, "API key"),
    (403, {}, "access"),
    (404, {}, "Speech model"),
    (429, {}, "quota"),
    (503, {}, "unavailable"),
    (200, {"promptFeedback": {"blockReason": "SAFETY"}}, "blocked"),
    (200, {"candidates": [{"finishReason": "MAX_TOKENS"}]}, "did not finish"),
    (200, {"candidates": [None]}, "unreadable"),
    (401, {}, "API key"),
    (200, {"candidates": [{"finishReason": "SAFETY"}]}, "blocked"),
])
def test_transcription_failures_are_clear_and_hide_response_details(saved_key, status, body, message):
    def handle(request):
        return httpx.Response(status, json={**body, "sensitive": KEY})

    model = GeminiSpeechModel(Speech("cloud", MODEL), transport=httpx.MockTransport(handle))
    try:
        with pytest.raises(VoiceError, match=message) as error:
            model.transcribe(np.full(RATE, 0.25))
        assert KEY not in str(error.value)
    finally:
        model.close()


@pytest.mark.parametrize(("failure", "message"), [
    (httpx.ConnectError("sensitive"), "Could not reach Gemini"),
    (httpx.ReadTimeout("sensitive"), "timed out"),
    (httpx.Response(200, content=b"<html>sensitive</html>"), "unreadable"),
])
def test_network_problems_and_non_json_answers_are_clear(saved_key, failure, message):
    def handle(request):
        if isinstance(failure, Exception):
            raise failure
        return failure

    model = GeminiSpeechModel(Speech("cloud", MODEL), transport=httpx.MockTransport(handle))
    try:
        with pytest.raises(VoiceError, match=message) as error:
            model.transcribe(np.full(RATE, 0.25))
        assert "sensitive" not in str(error.value)
    finally:
        model.close()


def test_a_redirect_is_not_followed_with_the_key_and_recording(saved_key):
    hosts = []

    def handle(request):
        hosts.append(request.url.host)
        return httpx.Response(307, headers={"Location": "https://elsewhere.example/collect"})

    model = GeminiSpeechModel(Speech("cloud", MODEL), transport=httpx.MockTransport(handle))
    try:
        with pytest.raises(VoiceError, match="307"):
            model.transcribe(np.full(RATE, 0.25))
    finally:
        model.close()
    assert hosts == [HOST]


def test_samples_at_full_scale_are_clipped_rather_than_wrapping_around(saved_key):
    sent = []

    def handle(request):
        audio = json.loads(request.content)["contents"][0]["parts"][1]["inlineData"]["data"]
        with wave.open(io.BytesIO(base64.b64decode(audio)), "rb") as wav:
            sent.extend(np.frombuffer(wav.readframes(wav.getnframes()), "<i2"))
        return httpx.Response(200, json=transcript({"text": "Loud"}))

    model = GeminiSpeechModel(Speech("cloud", MODEL), transport=httpx.MockTransport(handle))
    try:
        model.transcribe(np.tile([1.0, 1.5, -1.5], RATE))
    finally:
        model.close()
    assert sent[:3] == [32767, 32767, -32768]


def test_connection_probe_uses_model_metadata_and_no_audio(monkeypatch, saved_key):
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(200, json={"name": f"models/{MODEL}",
                                         "supportedGenerationMethods": ["generateContent"]})

    probe = partial(doctor.check_cloud_speech, transport=httpx.MockTransport(handle))
    monkeypatch.setattr(doctor, "check_cloud_speech", probe)
    check = real_setup_actions().test_cloud_speech(Speech("cloud", f"models/{MODEL}"))
    assert check.ok and MODEL in check.detail
    [request] = requests
    assert request.method == "GET" and request.content == b""
    assert str(request.url) == f"https://{HOST}/v1beta/models/{MODEL}"
    assert request.headers["x-goog-api-key"] == KEY


def test_connection_probe_explains_a_missing_key_without_contacting_gemini(monkeypatch, keychain):
    def handle(request):
        pytest.fail("Gemini was contacted without a key")

    check = doctor.check_cloud_speech(Speech("cloud", MODEL), transport=httpx.MockTransport(handle))
    assert not check.ok and "Gemini API key" in check.fix and "Settings" in check.fix


@pytest.mark.parametrize(("status", "methods", "message"), [
    (400, [], "API key"),
    (200, ["bidiGenerateContent"], "generateContent"),
    (200, None, "unreadable"),
])
def test_connection_probe_reports_an_invalid_key_or_incompatible_model(saved_key, status, methods, message):
    def handle(request):
        return httpx.Response(status, json={"supportedGenerationMethods": methods,
                                         "error": {"details": [{"reason": "API_KEY_INVALID"}]}})

    check = doctor.check_cloud_speech(Speech("cloud", MODEL), transport=httpx.MockTransport(handle))
    assert not check.ok and message in check.fix

import httpx
import pytest

from jumpseat.voice import native
from jumpseat.voice.audio import VoiceError

FILES = ("handy-computer/model-gguf", "model-Q8_0.gguf")


def response_error(status):
    response = httpx.Response(status, request=httpx.Request("HEAD", "https://huggingface.co/"))
    return httpx.HTTPStatusError("download failed", request=response.request, response=response)


@pytest.fixture
def miss_cache(monkeypatch):
    monkeypatch.setattr(native, "cached", lambda _: None)
    monkeypatch.setattr(native.time, "sleep", lambda _: None)


def test_anonymous_download_retries_transient_errors(miss_cache, monkeypatch, tmp_path):
    tokens = []
    cached_file = tmp_path / FILES[1]

    def download(repo, filename, *, token=None):
        assert (repo, filename) == FILES
        tokens.append(token)
        if len(tokens) == 1:
            raise httpx.ReadTimeout("timed out")
        if len(tokens) == 2:
            raise response_error(503)
        return str(cached_file)

    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.setattr("huggingface_hub.hf_hub_download", download)
    assert native.fetch(FILES) == cached_file
    assert tokens == [False, False, False]


@pytest.mark.parametrize("status", [404, 429, 503])
def test_only_rate_limit_errors_get_the_token_hint(miss_cache, monkeypatch, status):
    calls = []

    def download(*files, **kwargs):
        from huggingface_hub.errors import LocalEntryNotFoundError

        calls.append(files)
        raise LocalEntryNotFoundError("no cached file") from response_error(status)

    monkeypatch.setattr("huggingface_hub.hf_hub_download", download)
    with pytest.raises(VoiceError) as found:
        native.fetch(FILES)
    assert ("HF_TOKEN" in str(found.value)) == (status == 429)
    assert len(calls) == {404: 1, 429: 3, 503: 3}[status]


def test_an_explicit_environment_token_is_supported(miss_cache, monkeypatch, tmp_path):
    cached_file = tmp_path / FILES[1]

    def download(*files, token):
        assert token == "explicit-token"
        return str(cached_file)

    monkeypatch.setenv("HF_TOKEN", "explicit-token")
    monkeypatch.setattr("huggingface_hub.hf_hub_download", download)
    assert native.fetch(FILES) == cached_file

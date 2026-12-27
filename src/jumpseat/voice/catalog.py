"""Built-in local Speech models supported by transcribe-cpp 0.6.0."""
from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass

DEFAULT_SPEECH_MODEL = "parakeet-unified-en-0.6b"

EUROPEAN = frozenset({
    "bg", "cs", "da", "de", "el", "en", "es", "et", "fi", "fr", "hr", "hu", "it",
    "lt", "lv", "mt", "nl", "pl", "pt", "ro", "ru", "sk", "sl", "sv", "uk",
})
COHERE = frozenset({"ar", "de", "el", "en", "es", "fr", "it", "ja", "ko", "nl", "pl", "pt", "vi", "zh"})
QWEN = frozenset({
    "ar", "cs", "da", "de", "el", "en", "es", "fa", "fi", "fil", "fr", "hi", "hu", "id", "it",
    "ja", "ko", "mk", "ms", "nl", "pl", "pt", "ro", "ru", "sv", "th", "tr", "vi", "yue", "zh",
})
WHISPER_TURBO = frozenset({
    "af", "am", "ar", "as", "az", "ba", "be", "bg", "bn", "bo", "br", "bs", "ca", "cs", "cy",
    "da", "de", "el", "en", "es", "et", "eu", "fa", "fi", "fo", "fr", "gl", "gu", "haw", "ha",
    "he", "hi", "hr", "ht", "hu", "hy", "id", "is", "it", "ja", "jv", "ka", "kk", "km", "kn",
    "ko", "la", "lb", "ln", "lo", "lt", "lv", "mg", "mi", "mk", "ml", "mn", "mr", "ms", "mt",
    "my", "ne", "nl", "nn", "no", "oc", "pa", "pl", "ps", "pt", "ro", "ru", "sa", "sd", "si",
    "sk", "sl", "sn", "so", "sq", "sr", "su", "sv", "sw", "ta", "te", "tg", "th", "tk", "tl",
    "tr", "tt", "uk", "ur", "uz", "vi", "yi", "yo", "yue", "zh",
})
ENGLISH = frozenset({"en"})


@dataclass(frozen=True, slots=True)
class LocalSpeechModelSpec:
    id: str
    name: str
    repo: str
    filename: str
    languages: frozenset[str]
    language_summary: str
    download_bytes: int
    ram_gb: float
    speed: int
    accuracy: int

    @property
    def files(self) -> tuple[str, str]:
        return self.repo, self.filename

    def language_hint(self, languages: tuple[str, ...]) -> str | None:
        if len(languages) != 1 or languages[0] not in self.languages:
            return None
        # The Whisper tokenizer still uses the former ISO code for Javanese.
        return "jw" if languages[0] == "jv" else languages[0]


# The pinned runtime's per-model docs publish relative Metal timings and accuracy benchmarks
# (LibriSpeech and FLEURS). The 1–5 ratings and runtime memory budgets are approximate.
# https://github.com/handy-computer/transcribe.cpp/tree/v0.6.0/docs/models
# Download byte counts are from the Hugging Face file metadata for the exact GGUFs.
LOCAL_SPEECH_MODELS = (
    LocalSpeechModelSpec(
        DEFAULT_SPEECH_MODEL, "Parakeet Unified 0.6B",
        "handy-computer/parakeet-unified-en-0.6b-gguf", "parakeet-unified-en-0.6b-Q8_0.gguf",
        ENGLISH, "English only", 731_357_568, 1.0, 5, 4,
    ),
    LocalSpeechModelSpec(
        "parakeet-ultra", "Parakeet Ultra",
        "handy-computer/parakeet-ultra-gguf", "parakeet-ultra-Q8_0.gguf",
        EUROPEAN, "25 European languages", 740_363_168, 1.0, 5, 4,
    ),
    LocalSpeechModelSpec(
        "cohere-transcribe-2.0-nano", "Cohere Transcribe 2.0 Nano",
        "handy-computer/cohere-transcribe-2.0-nano-gguf", "cohere-transcribe-2.0-nano-Q8_0.gguf",
        COHERE, "14 languages", 527_797_280, 0.9, 4, 4,
    ),
    LocalSpeechModelSpec(
        "cohere-transcribe-2.0", "Cohere Transcribe 2.0",
        "handy-computer/cohere-transcribe-2.0-gguf", "cohere-transcribe-2.0-Q5_K_M.gguf",
        COHERE, "14 languages", 1_660_023_168, 2.5, 2, 5,
    ),
    LocalSpeechModelSpec(
        "qwen3-asr-0.6b", "Qwen3 0.6B",
        "handy-computer/Qwen3-ASR-0.6B-gguf", "Qwen3-ASR-0.6B-Q8_0.gguf",
        QWEN, "30 languages", 850_423_456, 1.4, 4, 3,
    ),
    LocalSpeechModelSpec(
        "qwen3-asr-1.7b", "Qwen3 1.7B",
        "handy-computer/Qwen3-ASR-1.7B-gguf", "Qwen3-ASR-1.7B-Q5_K_M.gguf",
        QWEN, "30 languages", 1_517_290_464, 2.3, 3, 5,
    ),
    LocalSpeechModelSpec(
        "whisper-large-v3-turbo", "Whisper Large v3 Turbo",
        "handy-computer/whisper-large-v3-turbo-gguf", "whisper-large-v3-turbo-Q8_0.gguf",
        WHISPER_TURBO, "100 languages", 886_381_728, 1.5, 3, 4,
    ),
    LocalSpeechModelSpec(
        "moonshine-streaming-small", "Moonshine Small",
        "handy-computer/moonshine-streaming-small-gguf", "moonshine-streaming-small-Q8_0.gguf",
        ENGLISH, "English only", 198_506_848, 0.4, 5, 3,
    ),
)
_BY_ID = {model.id: model for model in LOCAL_SPEECH_MODELS}


def local_speech_model(model_id: str) -> LocalSpeechModelSpec:
    return _BY_ID[model_id]


def rank_local_speech_models(
    languages: Collection[str], *,
    available_memory_gb: float | None = None,
    available_disk_gb: float | None = None,
    cached_ids: Collection[str] = (),
) -> tuple[LocalSpeechModelSpec, ...]:
    """Highest language overlap first, then hardware fit and accuracy, speed, and size."""
    wanted = set(languages)

    def fit(available: float | None, needed: float) -> int:
        if available is None or needed == 0 or available >= needed * 1.2:
            return 0
        return 1 if available >= needed else 2

    def rank(model: LocalSpeechModelSpec) -> tuple[int, int, float]:
        size_gb = model.download_bytes / 1e9
        disk_gb = 0 if model.id in cached_ids else size_gb
        fit_penalty = max(fit(available_memory_gb, model.ram_gb), fit(available_disk_gb, disk_gb))
        value = 2 * model.accuracy + model.speed - size_gb
        return -len(wanted & model.languages), fit_penalty, -value

    return tuple(sorted(LOCAL_SPEECH_MODELS, key=rank))

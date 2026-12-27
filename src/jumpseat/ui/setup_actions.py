"""Single injectable OS and network boundary shared by Settings and Onboarding.

Matches Controller's `Parts` pattern so offscreen tests never touch the real network, Keychain,
browser, System Settings, or disk downloads.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Any

from ..settings import Cloud, Speech
from .doctor import Check


@dataclass(frozen=True)
class SetupActions:
    """External side effects for Settings and Onboarding. Tests pass fakes."""

    # Per-host Keychain credentials (never written to config.toml).
    has_key: Callable[[str], bool]
    save_key: Callable[[str, str], None]
    delete_key: Callable[[str], bool]

    # Cloud connection probe returning a doctor.Check result.
    test_cloud: Callable[[Cloud], Check]

    # Extension points for OAuth (#4), local model (#6), system/permissions (#7), onboarding (#8).
    cached_chatgpt_models: Callable[[], list[tuple[str, str]] | None] = lambda: None
    login_chatgpt: Callable[..., Any] | None = None
    logout_chatgpt: Callable[[], bool] | None = None
    list_chatgpt_models: Callable[[], list[tuple[str, str]]] | None = None
    list_service_models: Callable[[str], list[tuple[str, str]]] | None = None
    login_openrouter: Callable[..., Any] | None = None
    logout_openrouter: Callable[[], bool] | None = None
    local_model_missing: Callable[[str], list[str]] | None = None
    check_local_server: Callable[[], Check] | None = None
    available_memory_gb: Callable[[], float | None] | None = None
    download_local_model: Callable[..., tuple[str, str]] | None = None
    check_system: Callable[[], list[Check]] | None = None
    open_system_settings: Callable[[str], None] | None = None
    open_config: Callable[[Path], None] | None = None
    open_logs: Callable[[Path], None] | None = None
    open_log: Callable[[Path], None] | None = None
    available_disk_gb: Callable[[], float | None] | None = None
    infer_speech_languages: Callable[[], tuple[str, ...]] | None = None
    speech_model_cached: Callable[[str], bool] | None = None
    download_speech_model: Callable[[str, Callable[[int, int], None], Event], None] | None = None
    remove_speech_model: Callable[[str], None] | None = None
    test_cloud_speech: Callable[[Speech], Check] | None = None


def _list_saved_chatgpt_models() -> list[tuple[str, str]]:
    from ..model import oauth
    from ..model.client import ModelError

    try:
        session = oauth.read_chatgpt_session()
        token = oauth.ChatGPTAuth(session).access_token()
    except ModelError:
        return []
    models = oauth.list_chatgpt_models(token)
    oauth.cache_chatgpt_models(session, models)
    return models


def _list_saved_service_models(service_id: str) -> list[tuple[str, str]]:
    from .. import settings
    from ..model import client, key

    service = settings.service_by_id(service_id)
    if service is None or service.id not in client.MODEL_LIST_SERVICES:
        return []
    api_key = key.read(service.host)
    return client.list_service_models(service.id, api_key)


def download_speech_model(model: str, on_progress: Callable[[int, int], None], cancel: Event) -> None:
    from ..voice import native
    from ..voice.catalog import local_speech_model

    native.download(local_speech_model(model).files, on_progress, cancel)


def real_setup_actions() -> SetupActions:
    """Production wiring backed by macOS Keychain, OAuth, doctor checks, and native launchers."""
    from ..model import key, oauth
    from ..settings import read_existing
    from ..voice import native as speech_cache
    from ..voice.audio import VoiceError
    from ..voice.catalog import local_speech_model
    from ..voice.languages import infer_languages
    from . import doctor, native

    def _download_local(
        model: str,
        on_progress: Callable[[Any], None] | None = None,
        cancel: Any = None,
    ) -> tuple[str, str]:
        from ..model.server import download_model_files, model_files

        return download_model_files(model_files(model), on_progress=on_progress, cancel=cancel)

    def _speech_cached(model: str) -> bool:
        return speech_cache.cached(local_speech_model(model).files) is not None

    def _remove_speech(model: str) -> None:
        speech = read_existing().speech
        if speech.use == "local" and speech.model == model:
            raise VoiceError("Choose a different Speech model before removing this one.")
        speech_cache.remove_cached(local_speech_model(model).files)

    return SetupActions(
        has_key=key.has,
        save_key=key.store,
        delete_key=key.delete,
        test_cloud=doctor.check_cloud,
        cached_chatgpt_models=oauth.cached_chatgpt_models,
        login_chatgpt=oauth.login_chatgpt,
        logout_chatgpt=oauth.logout_chatgpt,
        list_chatgpt_models=_list_saved_chatgpt_models,
        list_service_models=_list_saved_service_models,
        login_openrouter=oauth.login_openrouter,
        logout_openrouter=oauth.logout_openrouter,
        local_model_missing=doctor.missing_model_files,
        check_local_server=doctor.check_server,
        available_memory_gb=doctor.available_gb,
        download_local_model=_download_local,
        check_system=doctor.check_system,
        open_system_settings=native.open_system_settings,
        open_config=native.open_text,
        open_log=native.open_text,
        open_logs=native.open_folder,
        available_disk_gb=doctor.available_disk_gb,
        infer_speech_languages=infer_languages,
        speech_model_cached=_speech_cached,
        download_speech_model=download_speech_model,
        remove_speech_model=_remove_speech,
        test_cloud_speech=doctor.check_cloud_speech,
    )

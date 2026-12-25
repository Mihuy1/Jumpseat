"""Single injectable OS and network boundary shared by Settings and Onboarding.

Matches Controller's `Parts` pattern so offscreen tests never touch the real network, Keychain,
browser, System Settings, or disk downloads.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..settings import Cloud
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
    has_chatgpt_session: Callable[[], bool] = lambda: False
    login_chatgpt: Callable[..., Any] | None = None
    logout_chatgpt: Callable[[], bool] | None = None
    list_chatgpt_models: Callable[[], list[tuple[str, str]]] | None = None
    login_openrouter: Callable[..., Any] | None = None
    logout_openrouter: Callable[[], bool] | None = None
    check_system: Callable[[], list[Check]] | None = None
    open_system_settings: Callable[[str], None] | None = None
    open_config: Callable[[Path], None] | None = None
    open_logs: Callable[[], None] | None = None


def _list_saved_chatgpt_models() -> list[tuple[str, str]]:
    from ..model import oauth
    from ..model.client import ModelError

    try:
        session = oauth.read_chatgpt_session()
        token = oauth.ChatGPTAuth(session).access_token()
    except ModelError:
        return []
    return oauth.list_chatgpt_models(token)


def real_setup_actions() -> SetupActions:
    """Production wiring backed by macOS Keychain, OAuth, doctor checks, and native launchers."""
    from ..model import key, oauth
    from . import doctor, native

    return SetupActions(
        has_key=key.has,
        save_key=key.store,
        delete_key=key.delete,
        test_cloud=doctor.check_cloud,
        has_chatgpt_session=oauth.has_chatgpt_session,
        login_chatgpt=oauth.login_chatgpt,
        logout_chatgpt=oauth.logout_chatgpt,
        list_chatgpt_models=_list_saved_chatgpt_models,
        login_openrouter=oauth.login_openrouter,
        logout_openrouter=oauth.logout_openrouter,
        check_system=doctor.check_all,
        open_config=native.open_text,
    )

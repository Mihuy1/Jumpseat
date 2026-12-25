"""Offscreen QTest tests for browser OAuth sign-in (ChatGPT & OpenRouter) in Settings."""
from __future__ import annotations

import threading
import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest

from openskydive import settings
from openskydive.model import key, oauth
from openskydive.model.client import ModelError
from openskydive.ui.cloud_form import OTHER_MODEL
from openskydive.ui.doctor import Check
from openskydive.ui.settings_window import SettingsWindow
from openskydive.ui.setup_actions import SetupActions


class FakeOAuthActions:
    """In-memory SetupActions seam with controllable ChatGPT & OpenRouter OAuth flows."""

    def __init__(self, *, use_keychain: bool = False):
        self.keys: dict[str, str] = {}
        self.chatgpt_signed_in = False
        self.chatgpt_models: list[tuple[str, str]] = [
            ("gpt-6-luna", "GPT-6 Luna"),
            ("gpt-5.4-codex", "GPT-5.4 Codex"),
        ]
        self.chatgpt_url = "https://auth.openai.com/api/accounts/authorize?state=abc123"
        self.openrouter_url = "https://openrouter.ai/auth?callback_url=http%3A%2F%2F127.0.0.1"
        self.oauth_gate: threading.Event | None = None
        self.oauth_error: Exception | None = None
        self.logout_error: Exception | None = None
        self.url_emitted = threading.Event()
        self.cancelled_events: list[threading.Event] = []
        self.login_chatgpt_calls = 0
        self.logout_chatgpt_calls = 0
        self.login_openrouter_calls = 0
        self.logout_openrouter_calls = 0
        self.list_models_calls = 0
        self.use_keychain = use_keychain

        self.actions = SetupActions(
            has_key=key.has if use_keychain else (lambda host: host in self.keys),
            save_key=key.store if use_keychain else self._save_key,
            delete_key=key.delete if use_keychain else (lambda host: self.keys.pop(host, None) is not None),
            test_cloud=lambda cloud: Check("Model", True, f"{cloud.model} answers"),
            has_chatgpt_session=lambda: self.chatgpt_signed_in,
            login_chatgpt=self._login_chatgpt,
            logout_chatgpt=self._logout_chatgpt,
            list_chatgpt_models=self._list_chatgpt_models,
            login_openrouter=self._login_openrouter,
            logout_openrouter=self._logout_openrouter,
        )

    def _save_key(self, host: str, value: str) -> None:
        if not key.usable(value):
            raise ModelError("This is not a key.")
        self.keys[host] = value

    def _wait_or_cancel(self, cancel_event: threading.Event | None) -> None:
        if cancel_event is not None:
            self.cancelled_events.append(cancel_event)
        if self.oauth_gate is None:
            return
        deadline = time.monotonic() + 3.0
        while not self.oauth_gate.is_set():
            if cancel_event is not None and cancel_event.is_set():
                raise oauth.OAuthCancelledError("Sign-in was cancelled.")
            if time.monotonic() >= deadline:
                raise ModelError("Sign-in timed out.")
            time.sleep(0.01)

    def _login_chatgpt(self, *, on_url=None, cancel_event=None):
        self.login_chatgpt_calls += 1
        if on_url is not None:
            on_url(self.chatgpt_url)
            self.url_emitted.set()
        self._wait_or_cancel(cancel_event)
        if self.oauth_error is not None:
            raise self.oauth_error
        self.chatgpt_signed_in = True
        session = oauth.ChatGPTSession(
            access_token="access-secret-token",
            refresh_token="refresh-secret-token",
            client_id="oaiapp_test",
            ext_agent_host_id="host-uuid",
            expires_at=time.time() + 3600,
            scope=oauth.OPENAI_SCOPES,
            subject="user-1",
        )
        return session, list(self.chatgpt_models)

    def _logout_chatgpt(self) -> bool:
        self.logout_chatgpt_calls += 1
        self.chatgpt_signed_in = False
        if self.logout_error is not None:
            raise self.logout_error
        return True

    def _list_chatgpt_models(self) -> list[tuple[str, str]]:
        self.list_models_calls += 1
        return list(self.chatgpt_models) if self.chatgpt_signed_in else []

    def _login_openrouter(self, *, on_url=None, cancel_event=None) -> str:
        self.login_openrouter_calls += 1
        if on_url is not None:
            on_url(self.openrouter_url)
            self.url_emitted.set()
        self._wait_or_cancel(cancel_event)
        if self.oauth_error is not None:
            raise self.oauth_error
        if self.use_keychain:
            key.store("openrouter.ai", "sk-or-oauth-secret-123")
        else:
            self.keys["openrouter.ai"] = "sk-or-oauth-secret-123"
        return "openrouter.ai"

    def _logout_openrouter(self) -> bool:
        self.logout_openrouter_calls += 1
        if self.use_keychain:
            return key.delete("openrouter.ai")
        return self.keys.pop("openrouter.ai", None) is not None


@pytest.fixture
def make_window(app, config):
    windows: list[SettingsWindow] = []

    def create(actions: SetupActions, *, on_applied=None):
        win = SettingsWindow(actions, on_applied=on_applied)
        win.show()
        app.processEvents()
        windows.append(win)
        return win

    yield create
    for win in windows:
        win.close()


def _combo_data(combo) -> list[str]:
    return [str(combo.itemData(i)) for i in range(combo.count()) if combo.itemData(i) is not None]


def test_openai_chatgpt_sign_in_populates_live_models_applies_and_reloads(
    world, config, until, make_window
):
    reloaded = threading.Event()
    started = [0]

    def fake_start():
        started[0] += 1
        if started[0] >= 2:
            reloaded.set()
        return f"model-{started[0]}"

    world.server.start = fake_start
    world.controller.load()
    until(lambda: world.mode == "ready" and world.controller._voice_problem == "")

    fake = FakeOAuthActions()
    fake.oauth_gate = threading.Event()
    win = make_window(fake.actions, on_applied=world.controller.reload_model)
    form = win.model_form

    # Switch to OpenAI: auth mode switcher is shown, defaulting to Sign in with ChatGPT.
    form.service_combo.setCurrentIndex(form.service_combo.findData("openai"))
    assert not form.auth_mode_row.isHidden()
    assert form.auth_chatgpt_button.isChecked()
    assert not form.oauth_row.isHidden()
    assert form.key_row.isHidden()
    assert "Not signed in" in form.oauth_status.text()
    assert form.oauth_action_button.text() == "Sign in with ChatGPT"

    # Toggle to API key and back to Sign in with ChatGPT.
    QTest.mouseClick(form.auth_key_button, Qt.MouseButton.LeftButton)
    assert not form.key_row.isHidden()
    assert form.oauth_row.isHidden()
    QTest.mouseClick(form.auth_chatgpt_button, Qt.MouseButton.LeftButton)
    assert not form.oauth_row.isHidden()
    assert form.key_row.isHidden()

    # Start browser sign-in: waiting state + Copy link + Cancel appear.
    QTest.mouseClick(form.oauth_action_button, Qt.MouseButton.LeftButton)
    until(lambda: fake.url_emitted.is_set() and form.copy_link_button.isEnabled())
    assert not form.oauth_wait_row.isHidden()
    assert "Waiting" in form.oauth_wait_label.text()

    # Copy link places the authorization URL on the clipboard.
    QTest.mouseClick(form.copy_link_button, Qt.MouseButton.LeftButton)
    assert QGuiApplication.clipboard().text() == fake.chatgpt_url
    assert form.copy_link_button.text() == "Copied"

    # Finish sign-in: status updates, live model list populates with separated "Other model…".
    fake.oauth_gate.set()
    until(lambda: form.oauth_wait_row.isHidden() and fake.chatgpt_signed_in)
    assert "Signed in with ChatGPT" in form.oauth_status.text()
    assert form.oauth_action_button.text() == "Sign out"
    assert _combo_data(form.model_combo) == ["gpt-6-luna", "gpt-5.4-codex", OTHER_MODEL]
    assert form.model_combo.itemText(form.model_combo.count() - 1) == "Other model…"
    # Separator sits immediately before "Other model…".
    assert form.model_combo.itemData(form.model_combo.count() - 2) is None
    assert form.model_combo.currentData() == "gpt-6-luna"

    # Pick the second live model and Apply.
    form.model_combo.setCurrentIndex(form.model_combo.findData("gpt-5.4-codex"))
    assert win.apply_button.isEnabled()
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)
    until(reloaded.is_set)

    raw_toml = config.read_text(encoding="utf-8")
    assert "access-secret-token" not in raw_toml
    assert "refresh-secret-token" not in raw_toml
    saved = settings.parse(raw_toml)
    assert saved.cloud.address == "https://api.openai.com/v1"
    assert saved.cloud.auth == "chatgpt"
    assert saved.cloud.model == "gpt-5.4-codex"

    # Sign out clears ChatGPT status and returns to Sign in button.
    QTest.mouseClick(form.oauth_action_button, Qt.MouseButton.LeftButton)
    until(lambda: fake.logout_chatgpt_calls == 1 and "Not signed in" in form.oauth_status.text())
    assert form.oauth_action_button.text() == "Sign in with ChatGPT"


def test_openai_oauth_cancel_by_button_and_escape(app, until, make_window):
    fake = FakeOAuthActions()
    fake.oauth_gate = threading.Event()
    win = make_window(fake.actions)
    form = win.model_form
    form.service_combo.setCurrentIndex(form.service_combo.findData("openai"))

    # Cancel via button.
    QTest.mouseClick(form.oauth_action_button, Qt.MouseButton.LeftButton)
    until(lambda: fake.url_emitted.is_set() and not form.oauth_wait_row.isHidden())
    QTest.mouseClick(form.oauth_cancel_button, Qt.MouseButton.LeftButton)
    app.processEvents()
    assert form.oauth_wait_row.isHidden()
    assert fake.cancelled_events[0].is_set()
    assert "cancelled" in form.oauth_error.text().lower()
    assert win.isVisible()

    # Cancel via Esc key while waiting (leaves Settings window open).
    fake.url_emitted.clear()
    QTest.mouseClick(form.oauth_action_button, Qt.MouseButton.LeftButton)
    until(lambda: fake.url_emitted.is_set() and not form.oauth_wait_row.isHidden())
    QTest.keyClick(win, Qt.Key.Key_Escape)
    app.processEvents()
    assert form.oauth_wait_row.isHidden()
    assert fake.cancelled_events[1].is_set()
    assert "cancelled" in form.oauth_error.text().lower()
    assert win.isVisible()


def test_openai_oauth_error_and_reloaded_chatgpt_preserves_unlisted_model(
    config, until, make_window
):
    fake = FakeOAuthActions()
    fake.chatgpt_signed_in = True
    config.parent.mkdir(parents=True)
    config.write_text(
        'use = "cloud"\n'
        "[cloud]\n"
        'address = "https://api.openai.com/v1"\n'
        'model = "custom-gpt-vision"\n'
        'thinking = "low"\n'
        'tier = ""\n'
        'auth = "chatgpt"\n',
        encoding="utf-8",
    )
    win = make_window(fake.actions)
    form = win.model_form

    until(
        lambda: fake.list_models_calls == 1
        and _combo_data(form.model_combo) == ["gpt-6-luna", "gpt-5.4-codex", OTHER_MODEL]
    )
    assert form.auth_chatgpt_button.isChecked()
    assert "Signed in with ChatGPT" in form.oauth_status.text()
    assert form.model_combo.currentData() == OTHER_MODEL
    assert form.other_input.text() == "custom-gpt-vision"
    assert not form.other_box.isHidden()

    # Sign out surfaces unconfirmed revocation calmly while updating signed-out state.
    fake.logout_error = ModelError("Signed out locally. Remote revocation was not confirmed.")
    QTest.mouseClick(form.oauth_action_button, Qt.MouseButton.LeftButton)
    until(lambda: fake.logout_chatgpt_calls == 1 and "Not signed in" in form.oauth_status.text())
    assert "Remote revocation was not confirmed" in form.oauth_error.text()

    # Sign-in failure shows plain-language error without crashing.
    fake.oauth_error = ModelError("ChatGPT plan access was not granted during sign-in.")
    QTest.mouseClick(form.oauth_action_button, Qt.MouseButton.LeftButton)
    until(lambda: form.oauth_wait_row.isHidden() and "plan access" in form.oauth_error.text())
    assert "Not signed in" in form.oauth_status.text()


def test_openrouter_oauth_sign_in_cancel_manual_key_and_sign_out(
    keychain, config, app, until, make_window
):
    fake = FakeOAuthActions(use_keychain=True)
    fake.oauth_gate = threading.Event()
    win = make_window(fake.actions)
    form = win.model_form

    # Switch to OpenRouter: shows Sign in | API key toggle, defaults to Sign in.
    form.service_combo.setCurrentIndex(form.service_combo.findData("openrouter"))
    assert not form.auth_mode_row.isHidden()
    assert form.auth_oauth_button.isChecked()
    assert form.oauth_action_button.text() == "Sign in with OpenRouter"

    # Start OAuth, Copy link, then cancel via Esc.
    QTest.mouseClick(form.oauth_action_button, Qt.MouseButton.LeftButton)
    until(lambda: fake.url_emitted.is_set() and form.copy_link_button.isEnabled())
    QTest.mouseClick(form.copy_link_button, Qt.MouseButton.LeftButton)
    assert QGuiApplication.clipboard().text() == fake.openrouter_url
    QTest.keyClick(form.oauth_cancel_button, Qt.Key.Key_Escape)
    app.processEvents()
    assert form.oauth_wait_row.isHidden()
    assert key.has("openrouter.ai") is False

    # Happy path: completes OAuth, stores key in Keychain, never in config.toml.
    fake.oauth_gate.set()
    QTest.mouseClick(form.oauth_action_button, Qt.MouseButton.LeftButton)
    until(lambda: form.oauth_wait_row.isHidden() and key.has("openrouter.ai"))
    assert "Signed in with OpenRouter" in form.oauth_status.text()
    assert form.oauth_action_button.text() == "Sign out"
    assert key.read("openrouter.ai") == "sk-or-oauth-secret-123"

    # Applying OpenRouter keeps auth empty (key-backed, not "chatgpt").
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)
    raw = config.read_text(encoding="utf-8")
    assert "sk-or-oauth-secret-123" not in raw
    saved = settings.parse(raw)
    assert saved.cloud.address == "https://openrouter.ai/api/v1"
    assert saved.cloud.auth == ""

    # Sign out removes the Keychain key.
    QTest.mouseClick(form.oauth_action_button, Qt.MouseButton.LeftButton)
    assert fake.logout_openrouter_calls == 1
    assert key.has("openrouter.ai") is False
    assert form.oauth_action_button.text() == "Sign in with OpenRouter"

    # Manual API key entry still works on OpenRouter.
    QTest.mouseClick(form.auth_key_button, Qt.MouseButton.LeftButton)
    assert not form.key_row.isHidden()
    QTest.mouseClick(form.add_key_button, Qt.MouseButton.LeftButton)
    form.key_input.setText("sk-or-manual-456")
    QTest.mouseClick(form.save_key_button, Qt.MouseButton.LeftButton)
    assert key.read("openrouter.ai") == "sk-or-manual-456"
    QTest.mouseClick(form.remove_key_button, Qt.MouseButton.LeftButton)
    assert key.has("openrouter.ai") is False


def test_switching_to_saved_chatgpt_session_fetches_live_list(make_window, until):
    fake = FakeOAuthActions()
    fake.chatgpt_signed_in = True
    form = make_window(fake.actions).model_form
    form.service_combo.setCurrentIndex(form.service_combo.findData("openai"))
    until(lambda: form.model_combo.findData("gpt-6-luna") >= 0)
    assert fake.list_models_calls == 1
    form.auth_key_button.click()
    form.auth_chatgpt_button.click()
    until(lambda: fake.list_models_calls == 2)


def test_unknown_browser_error_does_not_echo_url_or_token(make_window, until):
    fake = FakeOAuthActions()
    fake.oauth_error = RuntimeError("https://example.org/callback?token=secret")
    form = make_window(fake.actions).model_form
    form.service_combo.setCurrentIndex(form.service_combo.findData("openai"))
    form.oauth_action_button.click()
    until(lambda: bool(form.oauth_error.text()))
    assert "secret" not in form.oauth_error.text()

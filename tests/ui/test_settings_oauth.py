"""Offscreen QTest tests for browser OAuth sign-in (ChatGPT & OpenRouter) in Settings."""
from __future__ import annotations

import threading
import time
from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest

from jumpseat import settings
from jumpseat.model import key, oauth
from jumpseat.model.client import ModelError
from jumpseat.ui.cloud_form import OTHER_MODEL
from jumpseat.ui.doctor import Check
from jumpseat.ui.settings_window import SettingsWindow
from jumpseat.ui.setup_actions import SetupActions


class FakeOAuthActions:
    """In-memory SetupActions seam with controllable ChatGPT & OpenRouter OAuth flows."""

    def __init__(self, *, use_keychain: bool = False):
        self.keys: dict[str, str] = {}
        self.chatgpt_signed_in = False
        self.cached_models: list[tuple[str, str]] = []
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
            cached_chatgpt_models=lambda: self.cached_models if self.chatgpt_signed_in else None,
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
        self.cached_models = list(self.chatgpt_models)
        return session, list(self.chatgpt_models)

    def _logout_chatgpt(self) -> bool:
        self.logout_chatgpt_calls += 1
        self.chatgpt_signed_in = False
        if self.logout_error is not None:
            raise self.logout_error
        return True

    def _list_chatgpt_models(self) -> list[tuple[str, str]]:
        self.list_models_calls += 1
        if self.chatgpt_signed_in and self.chatgpt_models:
            self.cached_models = list(self.chatgpt_models)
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


def test_chatgpt_cached_choices_precede_network_and_only_changes_rebuild(
    make_window, until, monkeypatch
):

    cloud = settings.Cloud(settings.OPENAI_ADDRESS, "saved-model", "low", "", "chatgpt")
    settings.save(settings.Settings(cloud=cloud))
    fake = FakeOAuthActions()
    fake.chatgpt_signed_in = True
    fake.cached_models = [("saved-model", "Saved model")]
    gate = threading.Event()

    def delayed_list():
        gate.wait(3)
        return list(fake.cached_models)

    form = make_window(replace(fake.actions, list_chatgpt_models=delayed_list)).model_form
    assert form.model_combo.currentText() == "Saved model"
    assert form.other_box.isHidden()
    resets = []
    form.model_combo.model().rowsRemoved.connect(lambda *args: resets.append(True))
    replies = []
    form._oauth_signals.models_loaded.connect(lambda *args: replies.append(args))
    gate.set()
    until(lambda: len(replies) == 1)
    assert not resets

    fake.cached_models = [("new", "New"), ("saved-model", "Renamed")]
    form.refresh_models()
    until(lambda: form.model_combo.currentText() == "Renamed")
    assert _combo_data(form.model_combo) == ["new", "saved-model", OTHER_MODEL]
    assert form.model_combo.currentData() == "saved-model"


def test_chatgpt_and_other_services_remember_chosen_model_in_session_and_across_restart(
    config, make_window, until
):
    fake = FakeOAuthActions()
    fake.chatgpt_signed_in = True
    win = make_window(fake.actions)
    form = win.model_form

    # Start on Gemini, choose gemini-3.6-flash and apply.
    form.model_combo.setCurrentIndex(form.model_combo.findData("gemini-3.6-flash"))
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)

    # Switch to OpenAI (ChatGPT), pick gpt-5.4-codex.
    form.service_combo.setCurrentIndex(form.service_combo.findData("openai"))
    until(lambda: form.model_combo.findData("gpt-5.4-codex") >= 0)
    form.model_combo.setCurrentIndex(form.model_combo.findData("gpt-5.4-codex"))

    # Before Apply: switch to Cerebras and back to OpenAI -> remembers gpt-5.4-codex in-session.
    form.service_combo.setCurrentIndex(form.service_combo.findData("cerebras"))
    form.service_combo.setCurrentIndex(form.service_combo.findData("openai"))
    assert form.model_combo.currentData() == "gpt-5.4-codex"
    assert form.other_box.isHidden()

    # Toggle API key -> choose gpt-5.4 -> toggle back to ChatGPT -> both auth modes remembered.
    form.auth_key_button.click()
    form.model_combo.setCurrentIndex(form.model_combo.findData("gpt-5.4"))
    form.auth_chatgpt_button.click()
    assert form.model_combo.currentData() == "gpt-5.4-codex"

    # Apply ChatGPT choice, then switch to Cerebras and Apply.
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)
    form.service_combo.setCurrentIndex(form.service_combo.findData("cerebras"))
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)

    # Verify config.toml persisted all applied per-service models.
    saved = settings.parse(config.read_text(encoding="utf-8"))
    assert dict(saved.cloud_models) == {
        "gemini": "gemini-3.6-flash",
        "openai_chatgpt": "gpt-5.4-codex",
        "cerebras": "qwen-3.8-27b",
    }

    # Simulate app restart with a fresh SettingsWindow loaded from config.toml.
    reopened = make_window(fake.actions)
    reopened_form = reopened.model_form
    assert reopened_form.service_combo.currentData() == "cerebras"

    # Switch back to OpenAI -> remembers gpt-5.4-codex from config.toml.
    reopened_form.service_combo.setCurrentIndex(reopened_form.service_combo.findData("openai"))
    until(lambda: reopened_form.model_combo.findData("gpt-5.4-codex") >= 0)
    assert reopened_form.model_combo.currentData() == "gpt-5.4-codex"
    assert reopened_form.other_box.isHidden()

    # Switch back to Gemini -> remembers gemini-3.6-flash from config.toml.
    reopened_form.service_combo.setCurrentIndex(reopened_form.service_combo.findData("gemini"))
    assert reopened_form.model_combo.currentData() == "gemini-3.6-flash"


def test_thinking_level_remembered_per_model_across_switches_and_restart(
    config, make_window, until
):
    fake = FakeOAuthActions()
    fake.chatgpt_signed_in = True
    fake.chatgpt_models = [
        ("gpt-6-luna", "GPT-6 Luna"),
        ("gpt-6.1-terra", "GPT-6.1 Terra"),
        ("gpt-6.1-sol", "GPT-6.1 Sol"),
    ]
    win = make_window(fake.actions)
    form = win.model_form

    # Gemini: set gemini-3.6-flash to high and apply.
    form.model_combo.setCurrentIndex(form.model_combo.findData("gemini-3.6-flash"))
    form.thinking_combo.setCurrentIndex(form.thinking_combo.findData("high"))
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)

    # Switch to OpenAI (ChatGPT): set gpt-6-luna to medium and apply.
    form.service_combo.setCurrentIndex(form.service_combo.findData("openai"))
    until(lambda: form.model_combo.findData("gpt-6.1-terra") >= 0)
    form.model_combo.setCurrentIndex(form.model_combo.findData("gpt-6-luna"))
    form.thinking_combo.setCurrentIndex(form.thinking_combo.findData("medium"))
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)

    # Switch to gpt-6.1-terra (never saved -> OpenAI default "low"), apply default explicitly.
    form.model_combo.setCurrentIndex(form.model_combo.findData("gpt-6.1-terra"))
    assert form.thinking_combo.currentData() == "low"
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)

    # In-session unsaved draft on gpt-6.1-sol is preserved when switching models and back.
    form.model_combo.setCurrentIndex(form.model_combo.findData("gpt-6.1-sol"))
    assert form.thinking_combo.currentData() == "low"
    form.thinking_combo.setCurrentIndex(form.thinking_combo.findData("xhigh"))
    form.model_combo.setCurrentIndex(form.model_combo.findData("gpt-6-luna"))
    assert form.thinking_combo.currentData() == "medium"
    form.model_combo.setCurrentIndex(form.model_combo.findData("gpt-6.1-sol"))
    assert form.thinking_combo.currentData() == "xhigh"

    # Verify config.toml persisted all applied per-model thinking levels (including default "low").
    saved = settings.parse(config.read_text(encoding="utf-8"))
    assert dict(saved.cloud_thinking) == {
        "gemini-3.6-flash": "high",
        "gpt-6-luna": "medium",
        "gpt-6.1-terra": "low",
    }

    # Simulate app restart with a fresh SettingsWindow loaded from config.toml.
    reopened = make_window(fake.actions)
    reopened_form = reopened.model_form
    assert reopened_form.service_combo.currentData() == "openai"
    assert reopened_form.model_combo.currentData() == "gpt-6.1-terra"
    assert reopened_form.thinking_combo.currentData() == "low"

    # Switching back to gpt-6-luna restores medium; gpt-6.1-sol (never applied) uses default low.
    until(lambda: reopened_form.model_combo.findData("gpt-6.1-sol") >= 0)
    reopened_form.model_combo.setCurrentIndex(reopened_form.model_combo.findData("gpt-6-luna"))
    assert reopened_form.thinking_combo.currentData() == "medium"
    reopened_form.model_combo.setCurrentIndex(reopened_form.model_combo.findData("gpt-6.1-sol"))
    assert reopened_form.thinking_combo.currentData() == "low"

    # Switching to Gemini restores gemini-3.6-flash and its saved high thinking level.
    reopened_form.service_combo.setCurrentIndex(reopened_form.service_combo.findData("gemini"))
    assert reopened_form.model_combo.currentData() == "gemini-3.6-flash"
    assert reopened_form.thinking_combo.currentData() == "high"


def test_fast_mode_tier_remembered_per_model_across_switches_and_restart(
    config, make_window, until
):
    fake = FakeOAuthActions()
    fake.chatgpt_signed_in = True
    fake.chatgpt_models = [
        ("gpt-6-luna", "GPT-6 Luna"),
        ("gpt-6.1-terra", "GPT-6.1 Terra"),
        ("gpt-6.1-sol", "GPT-6.1 Sol"),
    ]
    win = make_window(fake.actions)
    form = win.model_form

    # Gemini: set gemini-3.6-flash to Priority and apply.
    form.model_combo.setCurrentIndex(form.model_combo.findData("gemini-3.6-flash"))
    QTest.mouseClick(form.priority_tier_button, Qt.MouseButton.LeftButton)
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)

    # Switch to OpenAI (API key): set gpt-6-luna to Fast mode On and apply.
    form.service_combo.setCurrentIndex(form.service_combo.findData("openai"))
    form.auth_key_button.click()
    form.key_input.setText("sk-test")
    form.model_combo.setCurrentIndex(form.model_combo.findData("gpt-6-luna"))
    QTest.mouseClick(form.priority_tier_button, Qt.MouseButton.LeftButton)
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)

    # Switch to gpt-5.4-mini (never saved -> Fast mode Off) and apply.
    form.model_combo.setCurrentIndex(form.model_combo.findData("gpt-5.4-mini"))
    assert form.standard_tier_button.isChecked()
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)

    # In-session unsaved draft on gpt-5.4 is preserved when switching models and back.
    form.model_combo.setCurrentIndex(form.model_combo.findData("gpt-5.4"))
    assert form.standard_tier_button.isChecked()
    QTest.mouseClick(form.priority_tier_button, Qt.MouseButton.LeftButton)
    form.model_combo.setCurrentIndex(form.model_combo.findData("gpt-5.4-mini"))
    assert form.standard_tier_button.isChecked()
    form.model_combo.setCurrentIndex(form.model_combo.findData("gpt-6-luna"))
    assert form.priority_tier_button.isChecked()
    form.model_combo.setCurrentIndex(form.model_combo.findData("gpt-5.4"))
    assert form.priority_tier_button.isChecked()

    # Verify config.toml persisted all applied per-model tiers.
    saved = settings.parse(config.read_text(encoding="utf-8"))
    assert dict(saved.cloud_tiers) == {
        "gemini-3.6-flash": "priority",
        "gpt-6-luna": "priority",
        "gpt-5.4-mini": "",
    }

    # Simulate app restart with a fresh SettingsWindow loaded from config.toml.
    reopened = make_window(fake.actions)
    reopened_form = reopened.model_form
    assert reopened_form.service_combo.currentData() == "openai"
    assert reopened_form.model_combo.currentData() == "gpt-5.4-mini"
    assert reopened_form.standard_tier_button.isChecked()

    # Switching to gpt-6-luna restores Fast mode On; gpt-5.4 (never applied) stays Off.
    reopened_form.model_combo.setCurrentIndex(reopened_form.model_combo.findData("gpt-6-luna"))
    assert reopened_form.priority_tier_button.isChecked()
    reopened_form.model_combo.setCurrentIndex(reopened_form.model_combo.findData("gpt-5.4"))
    assert reopened_form.standard_tier_button.isChecked()

    # Switching to Gemini restores gemini-3.6-flash with Priority.
    reopened_form.service_combo.setCurrentIndex(reopened_form.service_combo.findData("gemini"))
    assert reopened_form.model_combo.currentData() == "gemini-3.6-flash"
    assert reopened_form.priority_tier_button.isChecked()


def test_applying_local_does_not_clobber_pending_chatgpt_fallback_or_clear_other_draft(
    make_window, until
):
    gate = threading.Event()
    fake = FakeOAuthActions()
    fake.chatgpt_signed_in = True
    fake.chatgpt_models = [
        ("gpt-5.4-codex", "GPT-5.4 Codex"),
        ("gpt-5.4", "GPT-5.4"),
    ]
    orig_list = fake._list_chatgpt_models

    def gated_list():
        gate.wait(3.0)
        return orig_list()

    fake.actions = SetupActions(
        has_key=fake.actions.has_key,
        save_key=fake.actions.save_key,
        delete_key=fake.actions.delete_key,
        test_cloud=fake.actions.test_cloud,
        cached_chatgpt_models=fake.actions.cached_chatgpt_models,
        login_chatgpt=fake.actions.login_chatgpt,
        logout_chatgpt=fake.actions.logout_chatgpt,
        list_chatgpt_models=gated_list,
        login_openrouter=fake.actions.login_openrouter,
        logout_openrouter=fake.actions.logout_openrouter,
    )
    win = make_window(fake.actions)
    form = win.model_form

    # Switch to OpenAI before live ChatGPT models arrive, then switch to Local and Apply.
    form.service_combo.setCurrentIndex(form.service_combo.findData("openai"))
    QTest.mouseClick(win.use_local_button, Qt.MouseButton.LeftButton)
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)

    # Return to Cloud and let live ChatGPT models arrive -> selects live model, not Other model….
    gate.set()
    QTest.mouseClick(win.use_cloud_button, Qt.MouseButton.LeftButton)
    until(lambda: form.model_combo.findData("gpt-5.4-codex") >= 0)
    assert form.model_combo.currentData() == "gpt-5.4-codex"
    assert form.other_box.isHidden()

    # Signing out while still on the fallback live model resets cleanly to OpenAI's default.
    form.oauth_action_button.click()
    until(lambda: form.oauth_action_button.text() == "Sign in with ChatGPT")
    assert form.model_combo.currentData() == "gpt-6-luna"
    assert form.other_box.isHidden()

    # Typing a custom model in Other model…, clearing it, and switching away drops the stale draft.
    form.service_combo.setCurrentIndex(form.service_combo.findData("gemini"))
    form.model_combo.setCurrentIndex(form.model_combo.findData(OTHER_MODEL))
    form.other_input.setText("gemini-custom-test")
    form.service_combo.setCurrentIndex(form.service_combo.findData("cerebras"))
    form.service_combo.setCurrentIndex(form.service_combo.findData("gemini"))
    assert form.model_combo.currentData() == OTHER_MODEL
    assert form.other_input.text() == "gemini-custom-test"

    form.other_input.clear()
    form.service_combo.setCurrentIndex(form.service_combo.findData("cerebras"))
    form.service_combo.setCurrentIndex(form.service_combo.findData("gemini"))
    assert form.model_combo.currentData() == "gemini-3.5-flash-lite"
    assert form.other_box.isHidden()


def test_chatgpt_login_fallback_clears_stale_draft_and_resets_cleanly_on_sign_out(
    make_window, until
):
    fake = FakeOAuthActions()
    fake.chatgpt_models = [
        ("gpt-5.4-codex", "GPT-5.4 Codex"),
        ("gpt-5.4", "GPT-5.4"),
    ]
    form = make_window(fake.actions).model_form

    # Before signing in, pick a static model absent from the live ChatGPT list and record a draft.
    form.service_combo.setCurrentIndex(form.service_combo.findData("openai"))
    form.model_combo.setCurrentIndex(form.model_combo.findData("gpt-5.4-mini"))
    form.service_combo.setCurrentIndex(form.service_combo.findData("cerebras"))
    form.service_combo.setCurrentIndex(form.service_combo.findData("openai"))
    assert form.model_combo.currentData() == "gpt-5.4-mini"

    # Signing in falls back to the first live ChatGPT model and clears the stale pre-login draft.
    form.oauth_action_button.click()
    until(lambda: fake.chatgpt_signed_in and form.model_combo.findData("gpt-5.4-codex") >= 0)
    assert form.model_combo.currentData() == "gpt-5.4-codex"
    assert form.other_box.isHidden()

    # Switching away and back keeps the live fallback rather than reviving gpt-5.4-mini in Other….
    form.service_combo.setCurrentIndex(form.service_combo.findData("cerebras"))
    form.service_combo.setCurrentIndex(form.service_combo.findData("openai"))
    assert form.model_combo.currentData() == "gpt-5.4-codex"
    assert form.other_box.isHidden()

    # Signing out while still on the fallback resets cleanly to OpenAI's default model.
    form.oauth_action_button.click()
    until(lambda: form.oauth_action_button.text() == "Sign in with ChatGPT")
    assert form.model_combo.currentData() == "gpt-6-luna"
    assert form.other_box.isHidden()


def test_chatgpt_failed_logout_and_in_flight_auth_switch_preserve_models(make_window, until):
    logout_gate = threading.Event()
    logout_started = threading.Event()
    keep_signed_in = [True]

    fake = FakeOAuthActions()
    fake.chatgpt_signed_in = True
    fake.chatgpt_models = [
        ("gpt-5.4-codex", "GPT-5.4 Codex"),
        ("gpt-5.4", "GPT-5.4"),
    ]

    def controlled_logout():
        logout_started.set()
        logout_gate.wait(3.0)
        if keep_signed_in[0]:
            raise ModelError("Keychain is locked.")
        fake.chatgpt_signed_in = False
        return True

    fake.actions = SetupActions(
        has_key=fake.actions.has_key,
        save_key=fake.actions.save_key,
        delete_key=fake.actions.delete_key,
        test_cloud=fake.actions.test_cloud,
        cached_chatgpt_models=fake.actions.cached_chatgpt_models,
        login_chatgpt=fake.actions.login_chatgpt,
        logout_chatgpt=controlled_logout,
        list_chatgpt_models=fake.actions.list_chatgpt_models,
        login_openrouter=fake.actions.login_openrouter,
        logout_openrouter=fake.actions.logout_openrouter,
    )
    form = make_window(fake.actions).model_form
    form.service_combo.setCurrentIndex(form.service_combo.findData("openai"))
    until(lambda: form.model_combo.findData("gpt-5.4-codex") >= 0)
    form.model_combo.setCurrentIndex(form.model_combo.findData("gpt-5.4-codex"))

    # If logout fails and session remains active, keep live ChatGPT models intact.
    logout_gate.set()
    form.oauth_action_button.click()
    until(lambda: "Keychain is locked." in form.oauth_error.text())
    assert form.model_combo.currentData() == "gpt-5.4-codex"
    assert form.other_box.isHidden()

    # If user switches to API key + empty Other model… while logout is in flight, preserve it.
    keep_signed_in[0] = False
    logout_started.clear()
    logout_gate.clear()
    form.oauth_action_button.click()
    until(lambda: logout_started.is_set())
    form.auth_key_button.click()
    form.model_combo.setCurrentIndex(form.model_combo.findData(OTHER_MODEL))
    assert form.other_input.text() == ""

    logout_gate.set()
    until(lambda: not fake.chatgpt_signed_in and not form._oauth_signing_out)
    assert form.model_combo.currentData() == OTHER_MODEL
    assert not form.other_box.isHidden()


def test_openai_chatgpt_fast_mode_toggle_defaults_off_and_persists(config, make_window, until):
    fake = FakeOAuthActions()
    fake.chatgpt_signed_in = True
    win = make_window(fake.actions)
    form = win.model_form

    # Fast mode is hidden for Sign in with ChatGPT (OpenAI ignores service_tier on that route).
    form.service_combo.setCurrentIndex(form.service_combo.findData("openai"))
    until(lambda: form.model_combo.findData("gpt-6-luna") >= 0)
    assert form.tier_row.isHidden()
    assert form.draft_cloud().tier == ""

    # Toggling to API key shows Fast mode with the API cost hint.
    form.auth_key_button.click()
    assert not form.tier_row.isHidden()
    assert form.tier_title.text() == "Fast mode"
    assert form.standard_tier_button.text() == "Off"
    assert form.priority_tier_button.text() == "On"
    assert "about 2× cost" in form.tier_hint.text()
    assert form.standard_tier_button.accessibleName() == "Fast mode off"
    assert form.priority_tier_button.accessibleName() == "Fast mode on"
    assert form.standard_tier_button.isChecked()

    # Turn Fast mode On with API key, apply, and reload from disk.
    form.key_input.setText("sk-test")
    QTest.mouseClick(form.priority_tier_button, Qt.MouseButton.LeftButton)
    assert form.draft_cloud().tier == "priority"
    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)
    saved = settings.parse(config.read_text(encoding="utf-8"))
    assert saved.cloud.auth == "key"
    assert saved.cloud.tier == "priority"

    reopened = make_window(fake.actions)
    assert not reopened.model_form.tier_row.isHidden()
    assert reopened.model_form.priority_tier_button.isChecked()
    assert reopened.model_form.draft_cloud().tier == "priority"

    # Switching from saved API key (Fast mode On) -> ChatGPT hides Fast mode and clears tier;
    # switching back to API key restores it and clears dirty state.
    reopened_form = reopened.model_form
    reopened_form.auth_chatgpt_button.click()
    assert reopened_form.tier_row.isHidden()
    assert reopened_form.draft_cloud().tier == ""
    assert reopened_form.is_dirty()

    reopened_form.auth_key_button.click()
    assert not reopened_form.tier_row.isHidden()
    assert reopened_form.priority_tier_button.isChecked()
    assert reopened_form.draft_cloud().tier == "priority"
    assert not reopened_form.is_dirty()

    # Turn Fast mode back Off and apply.
    QTest.mouseClick(reopened.model_form.standard_tier_button, Qt.MouseButton.LeftButton)
    QTest.mouseClick(reopened.apply_button, Qt.MouseButton.LeftButton)
    saved_off = settings.parse(config.read_text(encoding="utf-8"))
    assert saved_off.cloud.tier == ""


def test_openai_handwritten_fast_tier_normalizes_to_priority_while_flex_preserved(
    config, make_window
):
    fake = FakeOAuthActions()
    fake.chatgpt_signed_in = True
    fake.keys["api.openai.com"] = True
    config.parent.mkdir(parents=True)

    # Hand-written tier = "fast" with API key loads with Fast mode On and normalizes to "priority".
    config.write_text(
        'use = "cloud"\n'
        "[cloud]\n"
        'address = "https://api.openai.com/v1"\n'
        'model = "gpt-6-luna"\n'
        'thinking = "low"\n'
        'tier = "fast"\n'
        'auth = "key"\n',
        encoding="utf-8",
    )
    win = make_window(fake.actions)
    form = win.model_form
    assert not form.tier_row.isHidden()
    assert form.priority_tier_button.isChecked()
    assert form.draft_cloud().tier == "priority"
    assert form.is_dirty()

    # Switching away to ChatGPT hides Fast mode and clears tier; switching back restores On -> "priority".
    form.auth_chatgpt_button.click()
    assert form.tier_row.isHidden()
    assert form.draft_cloud().tier == ""
    form.auth_key_button.click()
    assert not form.tier_row.isHidden()
    assert form.priority_tier_button.isChecked()
    assert form.draft_cloud().tier == "priority"

    # Switching away to another service and back also treats saved "fast" as On -> "priority".
    form.service_combo.setCurrentIndex(form.service_combo.findData("gemini"))
    form.service_combo.setCurrentIndex(form.service_combo.findData("openai"))
    assert form.priority_tier_button.isChecked()
    assert form.draft_cloud().tier == "priority"

    QTest.mouseClick(win.apply_button, Qt.MouseButton.LeftButton)
    assert settings.parse(config.read_text(encoding="utf-8")).cloud.tier == "priority"

    # Unknown hand-written tier = "flex" stays Off in UI and is preserved untouched.
    config.write_text(
        'use = "cloud"\n'
        "[cloud]\n"
        'address = "https://api.openai.com/v1"\n'
        'model = "gpt-6-luna"\n'
        'thinking = "low"\n'
        'tier = "flex"\n'
        'auth = "chatgpt"\n',
        encoding="utf-8",
    )
    win_flex = make_window(fake.actions)
    flex_form = win_flex.model_form
    assert flex_form.tier_row.isHidden()
    assert flex_form.draft_cloud().tier == "flex"
    assert not flex_form.is_dirty()


def test_unknown_browser_error_does_not_echo_url_or_token(make_window, until):
    fake = FakeOAuthActions()
    fake.oauth_error = RuntimeError("https://example.org/callback?token=secret")
    form = make_window(fake.actions).model_form
    form.service_combo.setCurrentIndex(form.service_combo.findData("openai"))
    form.oauth_action_button.click()
    until(lambda: bool(form.oauth_error.text()))
    assert "secret" not in form.oauth_error.text()


OPENAI = settings.Cloud(address="https://api.openai.com/v1", model="gpt-6-luna", auth="chatgpt")


@pytest.mark.parametrize("error, said, logged", [
    (ModelError("The Keychain did not give the key (code 51)."), "(code 51)", ""),
    (KeyError("sk-secret"), "KeyError", "KeyError"),
])
def test_an_unreadable_keychain_does_not_look_signed_out(config, make_window, caplog, error, said, logged):
    def unreadable():
        raise error

    fake = FakeOAuthActions()
    form = make_window(replace(fake.actions, cached_chatgpt_models=unreadable)).model_form
    form.load_cloud(OPENAI)
    assert "Couldn’t check your ChatGPT sign-in" in form.oauth_status.text()
    assert said in form.oauth_status.text()
    assert "Not signed in" not in form.oauth_status.text()
    assert logged in caplog.text and "sk-secret" not in caplog.text + form.oauth_status.text()


@pytest.mark.parametrize("error, said", [
    (ModelError("Could not load ChatGPT models (503)."), "(503)"),
    (RuntimeError("token sk-secret"), "RuntimeError"),
])
def test_a_failed_chatgpt_model_list_says_why(config, make_window, until, caplog, error, said):
    failing = [True]

    def listed():
        if failing[0]:
            raise error
        return [("gpt-6-luna", "GPT-6 Luna")]

    fake = FakeOAuthActions()
    fake.chatgpt_signed_in = True
    fake.cached_models = [("gpt-6-luna", "GPT-6 Luna")]
    form = make_window(replace(fake.actions, list_chatgpt_models=listed)).model_form
    form.load_cloud(OPENAI)
    until(lambda: said in form.model_hint.text())
    assert "last loaded list" in form.model_hint.text()
    assert "sk-secret" not in caplog.text + form.model_hint.text()

    failing[0] = False  # the same list as before still takes the message away
    form.refresh_models()
    until(lambda: said not in form.model_hint.text())
